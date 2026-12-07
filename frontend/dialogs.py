"""界面用到的对话框：新建项目、动作、规则、选段标注与事件回标。

字段与限制和 ``backend.store`` 的校验一致：项目名 1~40 字、类别/动作名 1~20 字、
有序步骤 2~8 步且相邻不同、步骤时限 0.5~10 秒。界面先自检一遍，避免提交后被后端拒绝。
"""

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                              QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                              QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                              QSlider, QStackedWidget, QVBoxLayout, QWidget)

from .clip import Clip, ClipReader
from .images import read_image
from .project import (MAX_PROJECT_NAME, MAX_SEQUENCE_STEPS, MAX_TEXT_NAME, MIN_SEQUENCE_STEPS,
                      MIN_STEP_TIMEOUT_MS, MAX_STEP_TIMEOUT_MS, RULE_TYPE_LABELS, class_name,
                      rule_problem, trainable_classes)

#: 纠正对话框里「不修改这一帧」的哨兵值。
SKIP = object()


def _localize(buttons: QDialogButtonBox, ok_text: str = "确定") -> QDialogButtonBox:
    """Qt 默认按钮是英文，统一改成本项目界面的中文文案。"""
    buttons.button(QDialogButtonBox.Ok).setText(ok_text)
    buttons.button(QDialogButtonBox.Cancel).setText("取消")
    return buttons


def _pixmap_from_bgr(bgr, width: int, height: int) -> QPixmap:
    image = QImage(bgr.data, bgr.shape[1], bgr.shape[0], bgr.strides[0],
                   QImage.Format_BGR888).copy()
    return QPixmap.fromImage(image).scaled(width, height, Qt.KeepAspectRatio,
                                           Qt.SmoothTransformation)


class NewProjectDialog(QDialog):
    def __init__(self, roi, parent=None):
        super().__init__(parent)
        self.setWindowTitle("新建项目")
        self._roi = tuple(roi)
        form = QFormLayout(self)
        self.name = QLineEdit()
        self.name.setMaxLength(MAX_PROJECT_NAME)
        self.name.setPlaceholderText("例如：课堂手势演示")
        form.addRow("项目名称", self.name)
        self.roi_label = QLabel("{:.2f} {:.2f} {:.2f} {:.2f}".format(*self._roi))
        form.addRow("初始取景框", self.roi_label)
        hint = QLabel("取景框取当前预览中的框选区域；没有框选时为整幅画面。"
                      "新项目自带一个「空闲」类别。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#5a6b73")
        form.addRow(hint)
        buttons = _localize(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel),
                            "创建项目")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _accept(self) -> None:
        if not self.name.text().strip():
            QMessageBox.warning(self, "新建项目", "请填写项目名称")
            return
        self.accept()

    def payload(self) -> dict:
        return {"name": self.name.text().strip(), "roi": self._roi}


class ActionDialog(QDialog):
    """为动作起名并选择本机程序（README §5.2）。"""

    def __init__(self, action: Optional[dict] = None, demo_dir: Optional[Path] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("响应动作")
        self.setMinimumWidth(520)
        self._action_id = (action or {}).get("actionId")
        form = QFormLayout(self)
        self.name = QLineEdit(action.get("name", "") if action else "")
        self.name.setMaxLength(MAX_TEXT_NAME)
        self.name.setPlaceholderText("例如：启动示例 1")
        form.addRow("动作名称", self.name)

        row = QHBoxLayout()
        self.program = QLineEdit(action.get("exePath", "") if action else "")
        self.program.setPlaceholderText("选择本机 .exe 或脚本")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        row.addWidget(self.program, 1)
        row.addWidget(browse)
        holder = QWidget()
        holder.setLayout(row)
        form.addRow("启动程序", holder)

        hint = QLabel(f"演示程序位于 {demo_dir}" if demo_dir
                      else "程序路径保存在项目中，换机器后可重新选择")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#5a6b73")
        form.addRow(hint)
        buttons = _localize(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel),
                            "保存动作")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse(self) -> None:
        start = self.program.text().strip()
        directory = str(Path(start).parent) if start else str(Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "选择要启动的程序", directory,
                                              "Windows 程序 (*.exe);;所有文件 (*)")
        if path:
            self.program.setText(path)

    def _accept(self) -> None:
        if not self.name.text().strip():
            QMessageBox.warning(self, "响应动作", "请填写动作名称")
            return
        program = self.program.text().strip()
        if not program:
            QMessageBox.warning(self, "响应动作", "请选择要启动的程序")
            return
        if not Path(program).is_file():
            answer = QMessageBox.question(
                self, "响应动作", "该文件当前不存在，仍要保存这个绑定吗？")
            if answer != QMessageBox.Yes:
                return
        self.accept()

    def payload(self) -> dict:
        payload = {"name": self.name.text().strip(), "exePath": self.program.text().strip()}
        if self._action_id:
            payload["actionId"] = self._action_id
        return payload


class RuleDialog(QDialog):
    """把类别（序列）绑定到动作，形成触发规则（README §1、§5.1）。"""

    def __init__(self, project: dict, rule: Optional[dict] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("触发规则")
        self.setMinimumSize(640, 480)
        self.project = project
        self._rule = rule
        self._original_id = (rule or {}).get("ruleId")

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.kind = QComboBox()
        for key, label in (("pose", "单姿态"), ("state_change", "状态变化"),
                           ("sequence", "有序步骤")):
            self.kind.addItem(label, key)
        if rule is not None:
            index = self.kind.findData(rule.get("type"))
            if index >= 0:
                self.kind.setCurrentIndex(index)
        self.kind.currentIndexChanged.connect(self._on_kind_changed)
        form.addRow("规则类型", self.kind)
        layout.addLayout(form)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_pose_page())
        self.stack.addWidget(self._build_state_page())
        self.stack.addWidget(self._build_sequence_page())
        layout.addWidget(self.stack, 1)

        tail = QFormLayout()
        self.action = QComboBox()
        for item in project.get("actions", []):
            self.action.addItem(item["name"], item["actionId"])
        if rule is not None:
            index = self.action.findData(rule.get("actionId"))
            if index >= 0:
                self.action.setCurrentIndex(index)
        tail.addRow("命中后启动", self.action)
        self.enabled = QCheckBox("启用这条规则")
        self.enabled.setChecked((rule or {}).get("enabled", True))
        tail.addRow(self.enabled)
        layout.addLayout(tail)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#5a6b73")
        layout.addWidget(self.hint)

        buttons = _localize(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel),
                            "保存规则")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if rule is not None:
            self._load_rule(rule)
        self._on_kind_changed()

    # --- 各类型页面 ---
    def _build_pose_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.pose_class = QComboBox()
        for item in trainable_classes(self.project):
            self.pose_class.addItem(item["name"], item["classId"])
        form.addRow("识别类别", self.pose_class)
        note = QLabel("稳定确认该姿态后触发一次；回到空闲后才能再次触发。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#5a6b73")
        form.addRow(note)
        return page

    def _build_state_page(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        self.state_from = QComboBox()
        self.state_to = QComboBox()
        for item in self.project.get("categories", []):
            label = item["name"] + ("（空闲）" if item.get("isIdle") else "")
            self.state_from.addItem(label, item["classId"])
            self.state_to.addItem(label, item["classId"])
        if self.state_to.count() > 1:
            self.state_to.setCurrentIndex(1)
        form.addRow("起始状态", self.state_from)
        form.addRow("目标状态", self.state_to)
        note = QLabel("首次稳定见到起始状态只建立基线；确认变为目标状态时触发一次。"
                      "短时遮挡保留基线，超过 1.5 秒未确认则清除。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#5a6b73")
        form.addRow(note)
        return page

    def _build_sequence_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        columns = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("项目类别"))
        self.available = QListWidget()
        for item in self.project.get("categories", []):
            entry = QListWidgetItem(item["name"] + ("（空闲）" if item.get("isIdle") else ""))
            entry.setData(Qt.UserRole, item["classId"])
            self.available.addItem(entry)
        left.addWidget(self.available)
        add = QPushButton("加入步骤 →")
        add.clicked.connect(self._add_step)
        left.addWidget(add)
        columns.addLayout(left)

        middle = QVBoxLayout()
        middle.addWidget(QLabel("步骤顺序"))
        self.steps = QListWidget()
        middle.addWidget(self.steps)
        row = QHBoxLayout()
        up = QPushButton("上移")
        down = QPushButton("下移")
        remove = QPushButton("移除")
        up.clicked.connect(lambda: self._move_step(-1))
        down.clicked.connect(lambda: self._move_step(1))
        remove.clicked.connect(self._remove_step)
        for button in (up, down, remove):
            row.addWidget(button)
        middle.addLayout(row)
        columns.addLayout(middle)
        layout.addLayout(columns)

        form = QFormLayout()
        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(MIN_STEP_TIMEOUT_MS / 1000, MAX_STEP_TIMEOUT_MS / 1000)
        self.timeout.setSingleStep(0.5)
        self.timeout.setSuffix(" 秒")
        self.timeout.setValue(2.0)
        form.addRow("相邻步骤时限", self.timeout)
        layout.addLayout(form)
        note = QLabel("按顺序确认全部步骤才触发；顺序不符或超时重置，"
                      "回到首个步骤后可以再试。")
        note.setWordWrap(True)
        note.setStyleSheet("color:#5a6b73")
        layout.addWidget(note)
        return page

    # --- 交互 ---
    def _on_kind_changed(self) -> None:
        kind = self.kind.currentData()
        self.stack.setCurrentIndex({"pose": 0, "state_change": 1, "sequence": 2}[kind])
        self.hint.setText({
            "pose": "稳定确认单个姿态后触发一次。",
            "state_change": "从起始状态变为目标状态时触发，首次入镜只建立基线。",
            "sequence": f"按顺序确认 {MIN_SEQUENCE_STEPS}~{MAX_SEQUENCE_STEPS} 个姿态后触发一次。",
        }[kind])

    def _add_step(self) -> None:
        item = self.available.currentItem()
        if item is None:
            return
        entry = QListWidgetItem(item.text())
        entry.setData(Qt.UserRole, item.data(Qt.UserRole))
        self.steps.addItem(entry)

    def _remove_step(self) -> None:
        row = self.steps.currentRow()
        if row >= 0:
            self.steps.takeItem(row)

    def _move_step(self, offset: int) -> None:
        row = self.steps.currentRow()
        target = row + offset
        if row < 0 or not 0 <= target < self.steps.count():
            return
        item = self.steps.takeItem(row)
        self.steps.insertItem(target, item)
        self.steps.setCurrentRow(target)

    def _load_rule(self, rule: dict) -> None:
        kind = rule.get("type")
        if kind == "pose":
            index = self.pose_class.findData(rule.get("classId"))
            if index >= 0:
                self.pose_class.setCurrentIndex(index)
        elif kind == "state_change":
            index = self.state_from.findData(rule.get("fromClassId"))
            if index >= 0:
                self.state_from.setCurrentIndex(index)
            index = self.state_to.findData(rule.get("toClassId"))
            if index >= 0:
                self.state_to.setCurrentIndex(index)
        elif kind == "sequence":
            for class_id in rule.get("classIds", []):
                entry = QListWidgetItem(class_name(self.project, class_id))
                entry.setData(Qt.UserRole, class_id)
                self.steps.addItem(entry)
            self.timeout.setValue(int(rule.get("stepTimeoutMs", 2000)) / 1000)

    # --- 提交 ---
    def payload(self) -> dict:
        kind = self.kind.currentData()
        payload = {"type": kind, "actionId": self.action.currentData(),
                   "enabled": self.enabled.isChecked()}
        if kind == "pose":
            payload["classId"] = self.pose_class.currentData()
        elif kind == "state_change":
            payload["fromClassId"] = self.state_from.currentData()
            payload["toClassId"] = self.state_to.currentData()
        else:
            payload["classIds"] = [self.steps.item(row).data(Qt.UserRole)
                                   for row in range(self.steps.count())]
            payload["stepTimeoutMs"] = int(round(self.timeout.value() * 1000))
        if self._original_id:
            payload["ruleId"] = self._original_id
        return payload

    def _accept(self) -> None:
        if self.action.count() == 0:
            QMessageBox.warning(self, "触发规则", "项目还没有响应动作，请先在「响应动作」里添加")
            return
        problem = rule_problem(self.payload(), self.project)
        if problem:
            QMessageBox.warning(self, "触发规则", problem)
            return
        self.accept()


class SegmentDialog(QDialog):
    """回看原片、选择稳定片段并绑定标签。"""

    def __init__(self, clip: Clip, project: dict, project_dir: Path,
                 create_class, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"选段与标注 · {clip.clip_id}")
        self.setMinimumSize(780, 660)
        self.clip = clip
        self.project = project
        self._create_class = create_class
        self.reader = ClipReader(clip.path(project_dir))
        self._duration = max(1, self.reader.duration_ms or clip.duration_ms or 1)
        self._timer = QTimer(self)
        self._timer.setInterval(66)
        self._timer.timeout.connect(self._advance)

        layout = QVBoxLayout(self)
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumHeight(360)
        self.view.setStyleSheet("background:#101820;color:#e8f1f5")
        layout.addWidget(self.view, 1)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, self._duration)
        self.slider.valueChanged.connect(self._seek)
        layout.addWidget(self.slider)

        info = QHBoxLayout()
        self.time_label = QLabel("0.00 秒")
        info.addWidget(self.time_label)
        info.addStretch(1)
        self.play = QPushButton("播放")
        self.play.setCheckable(True)
        self.play.toggled.connect(self._toggle_play)
        info.addWidget(self.play)
        layout.addLayout(info)

        form = QFormLayout()
        bounds = QHBoxLayout()
        self.start = QDoubleSpinBox()
        self.end = QDoubleSpinBox()
        for box in (self.start, self.end):
            box.setRange(0.0, self._duration / 1000.0)
            box.setDecimals(2)
            box.setSingleStep(0.1)
            box.setSuffix(" 秒")
        self.end.setValue(self._duration / 1000.0)
        mark_start = QPushButton("用当前位置作起点")
        mark_end = QPushButton("用当前位置作终点")
        mark_start.clicked.connect(lambda: self.start.setValue(self.slider.value() / 1000.0))
        mark_end.clicked.connect(lambda: self.end.setValue(self.slider.value() / 1000.0))
        bounds.addWidget(self.start)
        bounds.addWidget(mark_start)
        bounds.addSpacing(12)
        bounds.addWidget(self.end)
        bounds.addWidget(mark_end)
        holder = QWidget()
        holder.setLayout(bounds)
        form.addRow("选段", holder)

        label_row = QHBoxLayout()
        self.label = QComboBox()
        self._reload_labels()
        new_label = QPushButton("新建标签…")
        new_label.clicked.connect(self._new_class)
        label_row.addWidget(self.label, 1)
        label_row.addWidget(new_label)
        label_holder = QWidget()
        label_holder.setLayout(label_row)
        form.addRow("标签", label_holder)

        self.split = QComboBox()
        self.split.addItem("训练集 train", "train")
        self.split.addItem("验证集 val", "val")
        form.addRow("样本集合", self.split)

        self.sample = QDoubleSpinBox()
        self.sample.setRange(0.5, 30.0)
        self.sample.setValue(6.0)
        self.sample.setSuffix(" 帧/秒")
        form.addRow("抽帧频率", self.sample)
        layout.addLayout(form)

        hint = QLabel("导出的 JPEG 会被后端复制到项目的 samples/ 目录；"
                      "同一片段内重复导入的帧不会重复计数。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#5a6b73")
        layout.addWidget(hint)

        buttons = _localize(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel),
                            "导出并导入")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._seek(0)

    # --- 预览 ---
    def _reload_labels(self) -> None:
        current = self.label.currentData() if self.label.count() else None
        self.label.clear()
        for item in self.project.get("categories", []):
            text = item["name"] + ("（空闲）" if item.get("isIdle") else "")
            self.label.addItem(text, item["classId"])
        if current:
            index = self.label.findData(current)
            if index >= 0:
                self.label.setCurrentIndex(index)

    def _seek(self, ms: int) -> None:
        self.time_label.setText(f"{ms / 1000:.2f} 秒 / {self._duration / 1000:.2f} 秒")
        bgr = self.reader.frame_at(ms)
        if bgr is None:
            self.view.setText("该时间点没有可解码的画面")
            return
        width = max(320, self.view.width() - 8)
        self.view.setPixmap(_pixmap_from_bgr(bgr, width, max(240, self.view.height() - 8)))

    def _toggle_play(self, playing: bool) -> None:
        self.play.setText("暂停" if playing else "播放")
        if playing:
            self._timer.start()
        else:
            self._timer.stop()

    def _advance(self) -> None:
        position = self.slider.value() + self._timer.interval()
        if position >= self._duration:
            position = self._duration
            self._timer.stop()
            self.play.setChecked(False)
        self.slider.setValue(int(position))

    def _new_class(self) -> None:
        name, ok = QInputDialog.getText(self, "新建标签", "标签名称（例如 OK、杯盖打开）")
        if not ok or not name.strip():
            return
        item = self._create_class(name.strip())
        if item is None:
            return
        categories = list(self.project.get("categories", [])) + [item]
        self.project = {**self.project, "categories": categories}
        self.label.addItem(item["name"], item["classId"])
        self.label.setCurrentIndex(self.label.count() - 1)

    def _accept(self) -> None:
        if self.label.count() == 0:
            QMessageBox.warning(self, "选段与标注", "请先新建或选择标签")
            return
        if self.end.value() <= self.start.value():
            QMessageBox.warning(self, "选段与标注", "终点必须晚于起点")
            return
        self._timer.stop()
        self.accept()

    def payload(self) -> dict:
        return {"start_ms": self.start.value() * 1000.0, "end_ms": self.end.value() * 1000.0,
                "class_id": self.label.currentData(),
                "class_name": self.label.currentText(),
                "split": self.split.currentData(),
                "sample_hz": self.sample.value()}

    def closeEvent(self, event) -> None:
        self._timer.stop()
        self.reader.close()
        super().closeEvent(event)


class CorrectionDialog(QDialog):
    """事件回标：按帧修正标签或舍弃信息不足的帧（README §4.4）。"""

    def __init__(self, event: dict, project: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("纠正这次触发")
        self.setMinimumSize(760, 560)
        self.project = project
        self._rows: List[dict] = []
        self._frames = _unique_keyframes(event.get("keyframes") or [])

        layout = QVBoxLayout(self)
        header = QLabel(
            f"事件 {event.get('eventId', '?')} · 帧 {event.get('frameId', '?')} · "
            f"{_seconds(event.get('tMs'))} · "
            f"规则 {RULE_TYPE_LABELS.get(str(event.get('ruleType')), event.get('ruleType', '—'))} · "
            f"{event.get('launchResult', '—')}")
        header.setStyleSheet("font-weight:600")
        layout.addWidget(header)

        if not self._frames:
            note = QLabel(event.get("message") or "该事件没有可回看的关键帧，请重新演示后再回标。")
            note.setWordWrap(True)
            note.setStyleSheet("color:#a05000")
            layout.addWidget(note)
        else:
            hint = QLabel("触发帧默认沿用原标签，其余帧默认不修改；选择「舍弃」会把该帧从训练集移除。")
            hint.setWordWrap(True)
            hint.setStyleSheet("color:#5a6b73")
            layout.addWidget(hint)
            form = QFormLayout()
            for frame in self._frames:
                form.addRow(self._build_row(frame, event))
            layout.addLayout(form)

        buttons = _localize(QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel),
                            "提交修正")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _build_row(self, frame: dict, event: dict) -> QWidget:
        row = QHBoxLayout()
        thumb = QLabel()
        thumb.setFixedSize(180, 135)
        thumb.setStyleSheet("background:#101820")
        image = read_image(Path(frame["path"])) if frame.get("path") else None
        if image is not None:
            thumb.setPixmap(_pixmap_from_bgr(image, 180, 135))
        row.addWidget(thumb)

        row.addWidget(QLabel(f"{_stage_label(frame.get('stage'))}·帧 {frame.get('frameId', '?')}"))

        combo = QComboBox()
        combo.addItem("不修改", SKIP)
        combo.addItem("舍弃这一帧", None)
        for item in self.project.get("categories", []):
            combo.addItem(item["name"] + ("（空闲）" if item.get("isIdle") else ""),
                          item["classId"])
        default = event.get("classId") if frame.get("stage") == "trigger" else SKIP
        index = combo.findData(default)
        combo.setCurrentIndex(index if index >= 0 else 0)
        row.addWidget(combo, 1)

        holder = QWidget()
        holder.setLayout(row)
        self._rows.append({"frameId": frame.get("frameId"), "combo": combo})
        return holder

    def labels_by_frame(self) -> Dict[int, Optional[str]]:
        result: Dict[int, Optional[str]] = {}
        for row in self._rows:
            value = row["combo"].currentData()
            if value is SKIP or row["frameId"] is None:
                continue
            result[int(row["frameId"])] = value
        return result


def _unique_keyframes(frames: List[dict]) -> List[dict]:
    """同一帧号可能同时有触发帧与前后帧，优先保留触发帧。"""
    by_frame = {}
    for item in frames:
        frame_id = item.get("frameId")
        if frame_id is None:
            continue
        if frame_id not in by_frame or item.get("stage") == "trigger":
            by_frame[frame_id] = item
    order = {"before": 0, "trigger": 1, "after": 3}
    return sorted(by_frame.values(),
                  key=lambda item: (order.get(item.get("stage"), 2), item.get("frameId") or 0))


def _stage_label(stage: Optional[str]) -> str:
    if stage == "trigger":
        return "触发"
    if stage == "before":
        return "之前"
    if stage == "after":
        return "之后"
    if stage and stage.startswith("step"):
        return f"步骤 {stage[4:]}"
    return str(stage or "关键帧")


def _seconds(value) -> str:
    try:
        return f"{float(value) / 1000:.2f} 秒"
    except (TypeError, ValueError):
        return "—"
