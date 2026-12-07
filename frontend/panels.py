"""右侧功能面板：示教、规则与动作、训练、控制。

面板只调用 ``DesktopService`` 的方法，需要对话框的操作以信号交给主窗口，
保持「面板负责展示、主窗口负责流程」的分工。
"""

from typing import List, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFormLayout, QGridLayout, QGroupBox,
                              QHBoxLayout, QHeaderView, QInputDialog, QLabel, QProgressBar,
                              QPushButton, QScrollArea, QSizePolicy, QTableWidget,
                              QTableWidgetItem, QVBoxLayout, QWidget)

from .clip import Clip
from .project import (RULE_TYPE_LABELS, class_map, missing_action_ids, prediction_text,
                      rule_summary)

TABLE = """
QTableWidget { border: 1px solid #d7dee3; gridline-color: #e6ecf0; }
QHeaderView::section { background: #f2f6f8; padding: 4px; border: 0; }
"""

MUTED = "color:#5a6b73"
SEQUENCE = "color:#2b5d4b"


def _wrap(text: str, style: str = MUTED) -> QLabel:
    """自动换行的说明文字。

    中文没有空格，QLabel 的 ``minimumSizeHint`` 会把整行当成一个词，放进滚动区后会撑出
    横向滚动条；这里改成忽略宽度提示，让它按可用宽度换行。
    """
    label = QLabel(text)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    label.setStyleSheet(style)
    return label


def _table(headers: List[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.horizontalHeader().setStretchLastSection(False)
    table.setStyleSheet(TABLE)
    return table


def _fit_rows(table: QTableWidget, minimum: int, maximum: int) -> None:
    """按行数给表格一个确定高度，避免多个表在同一面板里互相挤压。"""
    height = table.horizontalHeader().height() + 6
    for row in range(table.rowCount()):
        height += table.rowHeight(row)
    table.setFixedHeight(max(minimum, min(height, maximum)))


def _columns(table: QTableWidget, stretch: int, widths: dict) -> None:
    """固定窄列、让内容列自适应；``stretch`` 指定吸收剩余宽度的列。"""
    header = table.horizontalHeader()
    for index, width in widths.items():
        header.setSectionResizeMode(index, QHeaderView.Fixed)
        table.setColumnWidth(index, width)
    header.setSectionResizeMode(stretch, QHeaderView.Stretch)


class TeachPanel(QWidget):
    """录制示教、回看选段、把选段绑定到标签。"""

    segmentRequested = Signal(object)
    importRequested = Signal()

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self._elapsed = QTimer(self)
        self._elapsed.setInterval(500)
        self._elapsed.timeout.connect(self._tick)
        self._seconds = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        record = QGroupBox("录制示教")
        grid = QGridLayout(record)
        self.record_button = QPushButton("开始录制")
        self.record_button.setMinimumHeight(38)
        self.record_button.clicked.connect(self._toggle_record)
        self.timer = QLabel("00:00")
        self.timer.setStyleSheet("font-family:Consolas; font-size:20px; color:#2b3b45")
        self.hint = QLabel("录制期间只记录画面，不做识别。停止后回看原片选段并绑定标签。")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(MUTED)
        grid.addWidget(self.record_button, 0, 0, 1, 2)
        grid.addWidget(self.timer, 1, 0)
        grid.addWidget(self.hint, 1, 1)
        grid.setColumnStretch(1, 1)
        layout.addWidget(record)

        clips_box = QGroupBox("示教原片")
        clips_layout = QVBoxLayout(clips_box)
        self.clips = _table(["原片", "时长", "来源"])
        _columns(self.clips, 0, {1: 80, 2: 72})
        self.clips.itemSelectionChanged.connect(self._update_buttons)
        self.clips.doubleClicked.connect(lambda _index: self._request_segment())
        clips_layout.addWidget(self.clips, 1)
        row = QHBoxLayout()
        self.segment = QPushButton("选段并绑定标签")
        self.segment.clicked.connect(self._request_segment)
        self.import_button = QPushButton("导入已有录像…")
        self.import_button.clicked.connect(self.importRequested.emit)
        row.addWidget(self.segment)
        row.addWidget(self.import_button)
        clips_layout.addLayout(row)
        layout.addWidget(clips_box, 1)

        samples_box = QGroupBox("已导入示教样本（后端 samples/）")
        samples_layout = QVBoxLayout(samples_box)
        self.samples = _table(["片段", "集合", "帧数", "类别分布"])
        _columns(self.samples, 3, {0: 150, 1: 64, 2: 56})
        samples_layout.addWidget(self.samples)
        layout.addWidget(samples_box, 1)

        self._clips: List[Clip] = []
        self._update_buttons()

    # --- 刷新 ---
    def refresh(self, project: Optional[dict]) -> None:
        enabled = project is not None
        self.record_button.setEnabled(enabled)
        self.import_button.setEnabled(enabled)
        self._reload_clips()
        self.reload_samples(project)

    def _reload_clips(self) -> None:
        self._clips = self.service.clips()
        self.clips.setRowCount(len(self._clips))
        for row, clip in enumerate(self._clips):
            self.clips.setItem(row, 0, QTableWidgetItem(clip.clip_id))
            self.clips.setItem(row, 1, QTableWidgetItem(f"{clip.duration_ms / 1000:.2f} 秒"))
            self.clips.setItem(row, 2, QTableWidgetItem(
                "文件" if clip.source == "file" else "录制"))
        if self._clips and not self.clips.selectedItems():
            self.clips.selectRow(0)
        self._update_buttons()

    def reload_samples(self, project: Optional[dict]) -> None:
        names = class_map(project)
        clips = self.service.sample_clips()
        self.samples.setRowCount(len(clips))
        for row, clip in enumerate(clips):
            frames = clip.get("frames", [])
            splits = sorted({str(frame.get("split")) for frame in frames})
            counts = {}
            for frame in frames:
                label = names.get(frame.get("label"), frame.get("label"))
                counts[label] = counts.get(label, 0) + 1
            self.samples.setItem(row, 0, QTableWidgetItem(str(clip.get("clipId"))))
            self.samples.setItem(row, 1, QTableWidgetItem("/".join(splits)))
            self.samples.setItem(row, 2, QTableWidgetItem(str(len(frames))))
            self.samples.setItem(row, 3, QTableWidgetItem(
                "、".join(f"{key} {value}" for key, value in sorted(counts.items()))))

    def selected_clip(self) -> Optional[Clip]:
        row = self.clips.currentRow()
        if 0 <= row < len(self._clips):
            return self._clips[row]
        return None

    def _update_buttons(self) -> None:
        self.segment.setEnabled(self.selected_clip() is not None)

    def _request_segment(self) -> None:
        clip = self.selected_clip()
        if clip is not None:
            self.segmentRequested.emit(clip)

    # --- 录制 ---
    def _toggle_record(self) -> None:
        if self.service.is_recording:
            self.service.stop_recording()
            self.hint.setText("正在保存录像…")
            self.record_button.setEnabled(False)
            return
        self.service.start_recording()

    def on_recording_started(self, clip_id: str) -> None:
        self._seconds = 0
        self.timer.setText("00:00")
        self._elapsed.start()
        self.record_button.setText("停止并保存")
        self.record_button.setEnabled(True)
        self.hint.setText(f"正在录制 {clip_id}；完成后点「停止并保存」。")

    def on_recording_finished(self) -> None:
        self._elapsed.stop()
        self.record_button.setText("开始录制")
        self.record_button.setEnabled(True)
        self.hint.setText("已保存原片，可以选段并绑定标签。")
        self._reload_clips()

    def on_recording_failed(self, message: str) -> None:
        self._elapsed.stop()
        self.record_button.setText("开始录制")
        self.record_button.setEnabled(True)
        self.hint.setText(message)

    def _tick(self) -> None:
        self._seconds += 1
        self.timer.setText(f"{self._seconds // 60:02d}:{self._seconds % 60:02d}")


class RulesPanel(QWidget):
    """类别、响应动作与触发规则（后端 categories / actions / rules）。"""

    classAdded = Signal(str)
    actionRequested = Signal(object)
    ruleRequested = Signal(object)
    ruleEnabledChanged = Signal(str, bool)

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer.addWidget(scroll)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)

        classes_box = QGroupBox("识别类别")
        classes_layout = QVBoxLayout(classes_box)
        self.classes = _table(["类别名称", "classId"])
        _columns(self.classes, 0, {1: 96})
        classes_layout.addWidget(self.classes)
        class_row = QHBoxLayout()
        self.add_class = QPushButton("新增类别")
        self.add_class.clicked.connect(self._add_class)
        class_row.addWidget(self.add_class)
        note = QLabel("空白项目自带「空闲」类，不能改名或删除。")
        note.setStyleSheet(MUTED)
        class_row.addWidget(note, 1)
        classes_layout.addLayout(class_row)
        layout.addWidget(classes_box)

        actions_box = QGroupBox("响应动作")
        actions_layout = QVBoxLayout(actions_box)
        self.actions = _table(["动作", "程序", "状态"])
        _columns(self.actions, 1, {0: 110, 2: 52})
        self.actions.doubleClicked.connect(lambda _index: self._edit_action())
        actions_layout.addWidget(self.actions)
        action_row = QHBoxLayout()
        self.add_action = QPushButton("新增动作")
        self.add_action.clicked.connect(lambda: self.actionRequested.emit(None))
        self.edit_action = QPushButton("修改绑定")
        self.edit_action.clicked.connect(self._edit_action)
        action_row.addWidget(self.add_action)
        action_row.addWidget(self.edit_action)
        action_row.addStretch(1)
        actions_layout.addLayout(action_row)
        layout.addWidget(actions_box)

        rules_box = QGroupBox("触发规则")
        rules_layout = QVBoxLayout(rules_box)
        self.rules = _table(["类型", "条件与动作", "状态"])
        _columns(self.rules, 1, {0: 74, 2: 52})
        self.rules.doubleClicked.connect(lambda _index: self._edit_rule())
        rules_layout.addWidget(self.rules)
        rule_row = QHBoxLayout()
        self.add_rule = QPushButton("新增规则")
        self.add_rule.clicked.connect(lambda: self.ruleRequested.emit(None))
        self.edit_rule = QPushButton("修改规则")
        self.edit_rule.clicked.connect(self._edit_rule)
        self.toggle_rule = QPushButton("启用 / 停用")
        self.toggle_rule.clicked.connect(self._toggle_rule)
        rule_row.addWidget(self.add_rule)
        rule_row.addWidget(self.edit_rule)
        rule_row.addWidget(self.toggle_rule)
        rule_row.addStretch(1)
        rules_layout.addLayout(rule_row)
        layout.addWidget(rules_box)
        layout.addStretch(1)

        self._project: Optional[dict] = None

    def refresh(self, project: Optional[dict]) -> None:
        self._project = project
        enabled = project is not None
        for button in (self.add_class, self.add_action, self.add_rule):
            button.setEnabled(enabled)
        self.classes.setRowCount(0)
        self.actions.setRowCount(0)
        self.rules.setRowCount(0)
        if project is None:
            return

        categories = project.get("categories", [])
        self.classes.setRowCount(len(categories))
        for row, item in enumerate(categories):
            name = item["name"] + ("（空闲）" if item.get("isIdle") else "")
            self.classes.setItem(row, 0, QTableWidgetItem(name))
            self.classes.setItem(row, 1, QTableWidgetItem(item["classId"]))

        missing = set(missing_action_ids(project))
        actions = project.get("actions", [])
        self.actions.setRowCount(len(actions))
        for row, item in enumerate(actions):
            name_cell = QTableWidgetItem(item["name"])
            path_cell = QTableWidgetItem(item.get("exePath", ""))
            path_cell.setToolTip(item.get("exePath", ""))
            self.actions.setItem(row, 0, name_cell)
            self.actions.setItem(row, 1, path_cell)
            cell = QTableWidgetItem("缺失" if item["actionId"] in missing else "就绪")
            if item["actionId"] in missing:
                cell.setForeground(Qt.darkRed)
            self.actions.setItem(row, 2, cell)

        rules = project.get("rules", [])
        self.rules.setRowCount(len(rules))
        for row, item in enumerate(rules):
            kind = RULE_TYPE_LABELS.get(item.get("type"), item.get("type", "—"))
            self.rules.setItem(row, 0, QTableWidgetItem(kind))
            self.rules.setItem(row, 1, QTableWidgetItem(rule_summary(project, item)))
            self.rules.setItem(row, 2, QTableWidgetItem(
                "启用" if item.get("enabled", True) else "停用"))

        _fit_rows(self.classes, 112, 260)
        _fit_rows(self.actions, 110, 240)
        _fit_rows(self.rules, 110, 260)

    def _selected_rule(self) -> Optional[dict]:
        if self._project is None:
            return None
        row = self.rules.currentRow()
        rules = self._project.get("rules", [])
        if 0 <= row < len(rules):
            return rules[row]
        return None

    def _add_class(self) -> None:
        if self._project is None:
            return
        name, ok = QInputDialog.getText(self, "新增类别", "类别名称（例如 OK、握拳、杯盖打开）")
        if ok and name.strip():
            self.classAdded.emit(name.strip())

    def _edit_action(self) -> None:
        if self._project is None:
            return
        row = self.actions.currentRow()
        actions = self._project.get("actions", [])
        self.actionRequested.emit(actions[row] if 0 <= row < len(actions) else None)

    def _edit_rule(self) -> None:
        rule = self._selected_rule()
        if rule is not None:
            self.ruleRequested.emit(rule)

    def _toggle_rule(self) -> None:
        rule = self._selected_rule()
        if rule is not None:
            self.ruleEnabledChanged.emit(rule["ruleId"], not rule.get("enabled", True))


class TrainingPanel(QWidget):
    """训练候选分类头、启用或回退模型版本。"""

    trainRequested = Signal()
    activateRequested = Signal(str)
    refreshRequested = Signal()

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer.addWidget(scroll)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)

        info_box = QGroupBox("训练输入")
        form = QFormLayout(info_box)
        self.classes_label = _wrap("—", "color:#2b3b45")
        self.samples_label = _wrap("—", "color:#2b3b45")
        self.version_label = _wrap("—", "color:#2b3b45")
        form.addRow("类别数", self.classes_label)
        form.addRow("已导入样本", self.samples_label)
        form.addRow("当前启用版本", self.version_label)
        layout.addWidget(info_box)

        self.train = QPushButton("开始训练")
        self.train.setMinimumHeight(36)
        self.train.clicked.connect(self.trainRequested.emit)
        layout.addWidget(self.train)

        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.stage = _wrap("尚未训练")
        layout.addWidget(self.stage)

        versions_box = QGroupBox("模型版本")
        versions_layout = QVBoxLayout(versions_box)
        self.versions = _table(["版本", "验证准确率", "创建时间", "状态"])
        _columns(self.versions, 2, {0: 84, 1: 84, 3: 60})
        self.versions.setMinimumHeight(150)
        versions_layout.addWidget(self.versions)
        row = QHBoxLayout()
        self.activate = QPushButton("启用所选版本")
        self.activate.clicked.connect(self._activate)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refreshRequested.emit)
        row.addWidget(self.activate)
        row.addWidget(refresh)
        row.addStretch(1)
        versions_layout.addLayout(row)
        layout.addWidget(versions_box, 1)

        self._project: Optional[dict] = None
        self._versions: List[dict] = []
        self._project_id: Optional[str] = None

    def refresh(self, project: Optional[dict], versions: Optional[List[dict]] = None) -> None:
        self._project = project
        self.train.setEnabled(project is not None)
        if project is None:
            self.classes_label.setText("—")
            self.samples_label.setText("—")
            self.version_label.setText("—")
            self.versions.setRowCount(0)
            return
        self.classes_label.setText(f"{len(project.get('categories', []))} 类（含空闲）")
        summary = self.service.sample_summary()
        train = sum(bucket["train"] for bucket in summary["perClass"].values())
        val = sum(bucket["val"] for bucket in summary["perClass"].values())
        self.samples_label.setText(
            f"{summary['clips']} 组 / {summary['frames']} 帧（train {train} / val {val}）")
        active = project.get("activeVersion")
        self.version_label.setText(active or "未启用")
        if project.get("projectId") != self._project_id:
            # 换项目时提示当前状态；本次运行中的训练进度由事件覆盖
            self._project_id = project.get("projectId")
            self.stage.setText(f"当前使用 {active}，可继续训练候选版本" if active else "尚未训练")
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
        if versions is not None:
            self._versions = versions
        self._reload_versions()

    def _reload_versions(self) -> None:
        self.versions.setRowCount(len(self._versions))
        for row, item in enumerate(self._versions):
            metrics = item.get("metrics") or {}
            accuracy = metrics.get("valAccuracy")
            self.versions.setItem(row, 0, QTableWidgetItem(item.get("versionId", "—")))
            self.versions.setItem(row, 1, QTableWidgetItem(
                f"{accuracy:.3f}" if isinstance(accuracy, (int, float)) else "—"))
            self.versions.setItem(row, 2, QTableWidgetItem(str(item.get("createdAt") or "—")))
            self.versions.setItem(row, 3, QTableWidgetItem(
                "已启用" if item.get("active") else "候选"))

    def set_versions(self, versions: List[dict]) -> None:
        self._versions = versions
        self._reload_versions()

    def on_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "started":
            self.train.setEnabled(False)
            self.progress.setRange(0, 0)
            self.stage.setText(f"训练任务 {event.get('taskId', '')} 已开始")
        elif kind == "stage":
            stage = event.get("stage")
            if stage == "validating":
                self.progress.setRange(0, 0)
                self.stage.setText("校验项目与样本…")
            elif stage == "extracting":
                index, total = event.get("index"), event.get("total")
                self.progress.setRange(0, 0)
                self.stage.setText(f"提取特征 {index}/{total}（{event.get('clipId')}）"
                                   if index and total else "提取冻结骨干特征…")
            elif stage == "training":
                self.progress.setRange(0, 0)
                self.stage.setText("训练分类头…")
        elif kind == "epoch":
            epoch, total = int(event.get("epoch", 0)), int(event.get("epochs", 0) or 0)
            self.progress.setRange(0, max(1, total))
            self.progress.setValue(epoch)
            loss = event.get("val_loss", event.get("loss"))
            detail = f"，loss {float(loss):.3f}" if isinstance(loss, (int, float)) else ""
            self.stage.setText(f"训练中 {epoch}/{total}{detail}")
        elif kind == "finished":
            result = event.get("result") or {}
            metrics = result.get("metrics") or {}
            accuracy = metrics.get("valAccuracy")
            self.progress.setRange(0, 1)
            self.progress.setValue(1)
            self.train.setEnabled(self._project is not None)
            text = f"训练完成，候选版本 {result.get('versionId', '?')}"
            if isinstance(accuracy, (int, float)):
                text += f"，验证准确率 {accuracy:.3f}"
            self.stage.setText(text + "（在下方启用后才用于识别）")
        elif kind == "failed":
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.train.setEnabled(self._project is not None)
            issues = event.get("issues") or []
            reason = event.get("reason") or "训练失败"
            if issues:
                reason += f"（{issues[0]}）"
            self.stage.setText(reason)

    def _activate(self) -> None:
        row = self.versions.currentRow()
        if 0 <= row < len(self._versions):
            self.activateRequested.emit(self._versions[row]["versionId"])


class ControlPanel(QWidget):
    """开启实控、显示当前预测、有序步骤提示与性能。"""

    startRequested = Signal()
    stopRequested = Signal()

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer.addWidget(scroll)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)

        self.mode_label = _wrap("未开始")
        layout.addWidget(self.mode_label)

        self.start = QPushButton("开始控制")
        self.start.setMinimumHeight(38)
        self.start.clicked.connect(self.startRequested.emit)
        self.stop = QPushButton("停止控制")
        self.stop.setMinimumHeight(32)
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.stopRequested.emit)
        layout.addWidget(self.start)
        layout.addWidget(self.stop)

        current_box = QGroupBox("当前识别")
        current_layout = QVBoxLayout(current_box)
        self.current = QLabel("—")
        self.current.setStyleSheet("font-size:22px; font-weight:600; color:#12333f")
        self.current.setWordWrap(True)
        self.detail = _wrap("等待开始控制")
        current_layout.addWidget(self.current)
        current_layout.addWidget(self.detail)
        layout.addWidget(current_box)

        self.sequence = _wrap("", SEQUENCE)
        layout.addWidget(self.sequence)
        self.rate = QLabel("推理频率：—")
        self.rate.setStyleSheet(MUTED)
        layout.addWidget(self.rate)
        self.performance = _wrap("")
        layout.addWidget(self.performance)
        layout.addStretch(1)

    def set_running(self, running: bool, *, live: bool, session_id: str = "") -> None:
        self.start.setEnabled(not running)
        self.stop.setEnabled(running)
        if running:
            mode = "已开启程序触发" if live else "仅预览（录像回放，不启动程序）"
            self.mode_label.setText(f"{mode} · 会话 {session_id}")
        else:
            self.mode_label.setText("未开始")
            self.sequence.setText("")
            self.performance.setText("")

    def set_start_enabled(self, enabled: bool, reason: str = "") -> None:
        if self.stop.isEnabled():
            return
        self.start.setEnabled(enabled)
        if not enabled and reason:
            self.mode_label.setText(reason)

    def on_result(self, project: Optional[dict], result: dict, hint: str) -> None:
        text, _uncertain, detail = prediction_text(project, result)
        self.current.setText(text)
        self.detail.setText(detail)
        self.sequence.setText(hint or "")

    def on_event(self, row: dict) -> None:
        self.detail.setText(f"命中 {row.get('className')} · {row.get('actionName')}："
                            f"{row.get('result')}")

    def on_rate(self, rate: float) -> None:
        self.rate.setText(f"推理频率：{rate:.1f} 次/秒")

    def on_performance(self, summary: dict) -> None:
        if not summary:
            return
        self.performance.setText(
            f"本会话 {summary.get('count', 0)} 帧 · P50 {summary.get('p50Ms', 0)} ms · "
            f"P95 {summary.get('p95Ms', 0)} ms · 约 {summary.get('ratePerSec', 0)} 次/秒")
