"""主窗口：预览 + 示教/规则/训练/控制面板 + 事件记录。

README §2 的用户流程在这里串起来：连接帧源 → 录制示教 → 选段标签 → 绑定动作与规则 →
训练并启用 → 开始控制 → 回看事件并纠正。窗口只在主线程操作控件；采集、训练、建立会话
等耗时操作通过 ``DesktopService`` 的 Qt 信号回到这里。
"""

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView,
                              QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton,
                              QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
                              QTabWidget, QVBoxLayout, QWidget)

from .dialogs import (ActionDialog, CorrectionDialog, NewProjectDialog, RuleDialog,
                      SegmentDialog)
from .geometry import FULL_FRAME
from .panels import ControlPanel, RulesPanel, TeachPanel, TrainingPanel
from .paths import data_root, demo_programs_dir
from .preview import PreviewWidget
from .project import describe_launch, prediction_text
from .service import DesktopService

PREVIEW_INTERVAL_MS = 33
PERFORMANCE_INTERVAL_MS = 1000


class MainWindow(QMainWindow):
    def __init__(self, service: DesktopService, *, device_id: int = 0,
                 video_path: Optional[Path] = None, autoconnect: bool = False):
        super().__init__()
        self.service = service
        self.settings = QSettings("UCAEC", "TeachableReality")
        self._frame_id = 0
        self._project: Optional[dict] = None
        self._status: dict = {}
        self._versions = []
        self._autoconnect_video = video_path

        self.setWindowTitle("Teachable Reality · 现场自定义手势与动作控制")
        self.resize(1360, 880)
        self.setMinimumSize(1024, 640)

        self.preview = PreviewWidget()
        self.preview.roiEdited.connect(self._on_roi_edited)

        self.teach = TeachPanel(service)
        self.rules = RulesPanel(service)
        self.training = TrainingPanel(service)
        self.control = ControlPanel(service)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.teach, "示教")
        self.tabs.addTab(self.rules, "规则与动作")
        self.tabs.addTab(self.training, "训练")
        self.tabs.addTab(self.control, "控制")

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.preview)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 4)
        splitter.setSizes([760, 560])

        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.addWidget(self._build_toolbar())
        outer.addWidget(splitter, 1)
        outer.addWidget(self._build_events())
        self.setCentralWidget(central)
        self._build_menu()
        self._build_status()

        self.timer = QTimer(self)
        self.timer.setInterval(PREVIEW_INTERVAL_MS)
        self.timer.timeout.connect(self._pull_frame)
        self.performance_timer = QTimer(self)
        self.performance_timer.setInterval(PERFORMANCE_INTERVAL_MS)
        self.performance_timer.timeout.connect(self.service.refresh_performance)

        self._connect_signals()
        self._restore_projects()
        self._apply_source_controls()
        self._refresh_start_button()

        if autoconnect:
            QTimer.singleShot(120, self._autoconnect)

    # ------------------------------------------------------------ 构建
    def _build_toolbar(self) -> QWidget:
        bar = QWidget()
        grid = QGridLayout(bar)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        grid.addWidget(QLabel("项目"), 0, 0)
        self.project_box = QComboBox()
        self.project_box.setMinimumWidth(210)
        self.project_box.currentIndexChanged.connect(self._project_selected)
        grid.addWidget(self.project_box, 0, 1)
        new_project = QPushButton("新建…")
        new_project.clicked.connect(self._new_project)
        grid.addWidget(new_project, 0, 2)

        grid.addWidget(QLabel("帧源"), 0, 3)
        self.source_box = QComboBox()
        self.source_box.addItem("摄像头", "camera")
        self.source_box.addItem("录像文件", "video")
        self.source_box.currentIndexChanged.connect(self._apply_source_controls)
        grid.addWidget(self.source_box, 0, 4)

        self.source_stack = QStackedWidget()
        camera_page = QWidget()
        camera_row = QHBoxLayout(camera_page)
        camera_row.setContentsMargins(0, 0, 0, 0)
        camera_row.addWidget(QLabel("编号"))
        self.device = QSpinBox()
        self.device.setRange(0, 9)
        self.device.setValue(0)
        camera_row.addWidget(self.device)
        camera_row.addStretch(1)
        self.source_stack.addWidget(camera_page)

        video_page = QWidget()
        video_row = QHBoxLayout(video_page)
        video_row.setContentsMargins(0, 0, 0, 0)
        self.video_path = QLineEdit()
        self.video_path.setPlaceholderText("选择用于替代摄像头的测试录像")
        video_row.addWidget(self.video_path, 1)
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse_video)
        video_row.addWidget(browse)
        self.source_stack.addWidget(video_page)
        grid.addWidget(self.source_stack, 0, 5)

        self.connect_button = QPushButton("连接")
        self.connect_button.clicked.connect(self._toggle_source)
        grid.addWidget(self.connect_button, 0, 6)

        self.roi_label = QLabel("取景框：整幅画面")
        self.roi_label.setStyleSheet("color:#5a6b73")
        grid.addWidget(self.roi_label, 1, 0, 1, 3)
        reset = QPushButton("重置取景")
        reset.clicked.connect(self._reset_roi)
        grid.addWidget(reset, 1, 3)
        hint = QLabel("在预览上拖出取景框，双击恢复整幅画面；取景框内的画面才送入识别。")
        hint.setStyleSheet("color:#7b8b93")
        grid.addWidget(hint, 1, 4, 1, 3)
        grid.setColumnStretch(5, 1)
        return bar

    def _build_events(self) -> QWidget:
        box = QWidget()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        title = QLabel("动作事件")
        title.setStyleSheet("font-weight:600")
        header.addWidget(title)
        self.event_hint = QLabel("命中稳定动作后在此记录；录像回放只产生预览事件。")
        self.event_hint.setStyleSheet("color:#5a6b73")
        header.addWidget(self.event_hint, 1)
        self.correct_button = QPushButton("纠正这次触发")
        self.correct_button.setEnabled(False)
        self.correct_button.clicked.connect(self._correct_event)
        header.addWidget(self.correct_button)
        layout.addLayout(header)

        self.events = QTableWidget(0, 7)
        self.events.setHorizontalHeaderLabels(
            ["时间", "事件号", "稳定类别", "规则", "动作", "程序", "结果"])
        self.events.verticalHeader().setVisible(False)
        self.events.setEditTriggers(QTableWidget.NoEditTriggers)
        self.events.setSelectionBehavior(QTableWidget.SelectRows)
        self.events.horizontalHeader().setStretchLastSection(True)
        self.events.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.events.setMaximumHeight(150)
        self.events.itemSelectionChanged.connect(
            lambda: self.correct_button.setEnabled(bool(self.events.selectedItems())))
        layout.addWidget(self.events)
        return box

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("文件")
        new_project = QAction("新建项目…", self)
        new_project.triggered.connect(self._new_project)
        file_menu.addAction(new_project)
        export_report = QAction("导出验收记录", self)
        export_report.triggered.connect(self.service.export_report)
        file_menu.addAction(export_report)
        open_data = QAction("打开数据目录", self)
        open_data.triggered.connect(self._open_data_dir)
        file_menu.addAction(open_data)
        file_menu.addSeparator()
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        help_menu = self.menuBar().addMenu("帮助")
        guide = QAction("操作步骤", self)
        guide.triggered.connect(self._show_guide)
        help_menu.addAction(guide)
        about = QAction("后端状态", self)
        about.triggered.connect(self._show_backend_status)
        help_menu.addAction(about)

    def _build_status(self) -> None:
        self.status_backend = QLabel("后端：未连接")
        self.status_source = QLabel("帧源：未连接")
        self.status_rate = QLabel("推理频率：—")
        bar = self.statusBar()
        bar.addWidget(self.status_backend, 1)
        bar.addPermanentWidget(self.status_source)
        bar.addPermanentWidget(self.status_rate)

    def _connect_signals(self) -> None:
        service = self.service
        service.projectsChanged.connect(self._reload_projects)
        service.projectChanged.connect(self._on_project_changed)
        service.statusChanged.connect(self._on_status)
        service.sourceChanged.connect(self._on_source_changed)
        service.sourceFailed.connect(self._on_source_failed)
        service.sourceFinished.connect(self._on_source_finished)
        service.recordingStarted.connect(self.teach.on_recording_started)
        service.recordingFinished.connect(lambda _clip: self.teach.on_recording_finished())
        service.recordingFailed.connect(self.teach.on_recording_failed)
        service.importFinished.connect(self._on_import_finished)
        service.importFailed.connect(self._on_error)
        service.predictionReady.connect(self._on_prediction)
        service.eventRaised.connect(self._on_event)
        service.trainingEvent.connect(self._on_training_event)
        service.versionsChanged.connect(self._on_versions)
        service.sessionChanged.connect(self._on_session_changed)
        service.sessionFailed.connect(self._on_session_failed)
        service.performanceUpdated.connect(self.control.on_performance)
        service.reportExported.connect(self._on_report)
        service.notice.connect(lambda text: self.statusBar().showMessage(text, 6000))
        service.error.connect(self._on_error)
        service.inferenceRate.connect(self._on_rate)

        self.teach.segmentRequested.connect(self._open_segment)
        self.teach.importRequested.connect(self._import_clip)
        self.rules.classAdded.connect(self._add_class)
        self.rules.actionRequested.connect(self._edit_action)
        self.rules.ruleRequested.connect(self._edit_rule)
        self.rules.ruleEnabledChanged.connect(self.service.set_rule_enabled)
        self.training.trainRequested.connect(self._start_training)
        self.training.activateRequested.connect(self.service.activate_version)
        self.training.refreshRequested.connect(self.service.refresh_versions)
        self.control.startRequested.connect(self._start_control)
        self.control.stopRequested.connect(self._stop_control)

    # ------------------------------------------------------------ 项目
    def _restore_projects(self) -> None:
        self._reload_projects()
        last = self.settings.value("lastProject", "", type=str)
        index = self.project_box.findData(last) if last else -1
        if index >= 0:
            self.project_box.setCurrentIndex(index)

    def _reload_projects(self) -> None:
        projects = self.service.projects()
        current = self.project_box.currentData() or (
            self._project.get("projectId") if self._project else None)
        self.project_box.blockSignals(True)
        self.project_box.clear()
        for item in projects:
            self.project_box.addItem(item["name"], item["projectId"])
        if not projects:
            self.project_box.addItem("（还没有项目，点「新建…」）", None)
        self.project_box.blockSignals(False)
        if current:
            index = self.project_box.findData(current)
            if index >= 0:
                self.project_box.setCurrentIndex(index)

    def _project_selected(self, index: int) -> None:
        project_id = self.project_box.itemData(index)
        if project_id:
            self.settings.setValue("lastProject", project_id)
            self.service.open_project(project_id)

    def _on_project_changed(self, project: Optional[dict]) -> None:
        self._project = project
        if project is None:
            self.preview.set_roi(FULL_FRAME)
            self.roi_label.setText("取景框：整幅画面")
        else:
            roi = tuple(project.get("roi") or FULL_FRAME)
            self.preview.set_roi(roi)
            self.roi_label.setText(self.preview.roi_text())
        self.teach.refresh(project)
        self.rules.refresh(project)
        self.training.refresh(project, self._versions)
        if project is not None:
            self.service.refresh_versions()
        self._refresh_start_button()

    def _new_project(self) -> None:
        roi = self.preview.roi() if self.preview.has_frame else FULL_FRAME
        dialog = NewProjectDialog(roi, self)
        if dialog.exec() != dialog.Accepted:
            return
        payload = dialog.payload()
        project = self.service.create_project(payload["name"], payload["roi"])
        if project is None:
            return
        self._reload_projects()
        index = self.project_box.findData(project["projectId"])
        if index >= 0:
            self.project_box.setCurrentIndex(index)

    def _add_class(self, name: str) -> None:
        if self.service.add_class(name) is not None:
            self.statusBar().showMessage(f"已新增类别「{name}」", 5000)

    def _edit_action(self, action: Optional[dict]) -> None:
        if self._project is None:
            return
        dialog = ActionDialog(action, demo_programs_dir(), self)
        if dialog.exec() != dialog.Accepted:
            return
        self.service.save_action(dialog.payload())

    def _edit_rule(self, rule: Optional[dict]) -> None:
        if self._project is None:
            return
        if not self._project.get("categories"):
            QMessageBox.information(self, "触发规则", "项目还没有类别")
            return
        if not self._project.get("actions"):
            QMessageBox.information(self, "触发规则", "请先在「响应动作」里添加动作并绑定程序")
            return
        dialog = RuleDialog(self._project, rule, self)
        if dialog.exec() != dialog.Accepted:
            return
        self.service.save_rule(dialog.payload())

    # ------------------------------------------------------------ 帧源
    def _apply_source_controls(self) -> None:
        video = self.source_box.currentData() == "video"
        self.source_stack.setCurrentIndex(1 if video else 0)
        self.video_path.setEnabled(video)

    def _browse_video(self) -> None:
        start = self.video_path.text().strip() or str(Path.cwd() / "fixtures" / "test-videos")
        path, _ = QFileDialog.getOpenFileName(self, "选择测试录像", start,
                                              "视频 (*.avi *.mp4 *.mkv);;所有文件 (*)")
        if path:
            self.video_path.setText(path)

    def _toggle_source(self) -> None:
        if self.service.source is not None or self.connect_button.text() == "断开":
            self.timer.stop()
            self.service.disconnect_source()
            self.connect_button.setText("连接")
            self.preview.clear_frame("已断开帧源")
            self._refresh_start_button()
            return
        kind = self.source_box.currentData()
        if kind == "camera":
            self.service.connect_source("camera", device_id=self.device.value())
        else:
            path = Path(self.video_path.text().strip())
            if not path.is_file():
                QMessageBox.warning(self, "帧源", "请先选择一个存在的录像文件")
                return
            self.service.connect_source("video", path=path)
        self.connect_button.setText("正在连接…")
        self.connect_button.setEnabled(False)

    def _autoconnect(self) -> None:
        if self._autoconnect_video is not None:
            self.source_box.setCurrentIndex(1)
            self.video_path.setText(str(self._autoconnect_video))
        self._toggle_source()

    def _on_source_changed(self, info) -> None:
        self.connect_button.setEnabled(True)
        if info is None:
            self.timer.stop()
            self.connect_button.setText("连接")
            self.status_source.setText("帧源：未连接")
            self.preview.set_badge("仅预览", active=False)
            self._refresh_start_button()
            return
        self.connect_button.setText("断开")
        self.status_source.setText(f"帧源：{info.describe()}")
        self._frame_id = 0
        self.preview.clear_frame("等待画面…")
        self.timer.start()
        self._refresh_start_button()

    def _on_source_failed(self, message: str) -> None:
        self.connect_button.setEnabled(True)
        self.timer.stop()
        self.connect_button.setText("连接")
        self.preview.clear_frame(message)
        self._on_error(message)

    def _on_source_finished(self) -> None:
        self.timer.stop()
        self.statusBar().showMessage("录像已播放结束；可重新连接或换一条录像", 8000)
        self.preview.set_badge("回放结束", active=False)
        self.service.stop_control()
        self.control.set_running(False, live=False)
        self.performance_timer.stop()

    def _pull_frame(self) -> None:
        frame = self.service.pull_frame(self._frame_id)
        if frame is None:
            return
        self._frame_id = frame.frame_id
        self.preview.set_frame(frame.bgr)

    def _on_roi_edited(self, roi) -> None:
        self.preview.set_roi(roi)
        self.roi_label.setText(self.preview.roi_text())
        self.service.set_roi(roi)

    def _reset_roi(self) -> None:
        self.preview.set_roi(FULL_FRAME)
        self._on_roi_edited(FULL_FRAME)

    # ------------------------------------------------------------ 示教
    def _open_segment(self, clip) -> None:
        if self._project is None or self.service.project_dir is None:
            return
        dialog = SegmentDialog(clip, self._project, self.service.project_dir,
                               self.service.add_class, self)
        if dialog.exec() != dialog.Accepted:
            return
        payload = dialog.payload()
        self._project = self.service.project
        self.service.export_selection(clip, payload["start_ms"], payload["end_ms"],
                                      payload["class_id"], payload["split"], payload["sample_hz"])

    def _import_clip(self) -> None:
        start = str(Path.cwd() / "fixtures" / "test-videos")
        path, _ = QFileDialog.getOpenFileName(self, "导入示教原片", start,
                                              "视频 (*.avi *.mp4 *.mkv);;所有文件 (*)")
        if path and self.service.register_clip(Path(path)) is not None:
            self.teach.refresh(self._project)

    def _on_import_finished(self, summary: dict) -> None:
        result = summary.get("result") or {}
        if summary.get("correction"):
            self.statusBar().showMessage(
                f"纠正样本已入库：新增 {result.get('added', 0)}，"
                f"更新 {result.get('updated', 0)}", 8000)
        else:
            self.statusBar().showMessage(
                f"已接收 {result.get('acceptedCount', 0)} 帧"
                f"（此前已导入 {result.get('existingCount', 0)}）", 8000)
        self.teach.reload_samples(self._project)
        self.training.refresh(self._project, self._versions)

    # ------------------------------------------------------------ 训练
    def _start_training(self) -> None:
        if self.service.session_id:
            self._stop_control()
        self.service.start_training()

    def _on_training_event(self, event: dict) -> None:
        self.training.on_event(event)
        if event.get("type") in ("finished", "failed"):
            self.training.refresh(self._project, self._versions)

    def _on_versions(self, versions) -> None:
        self._versions = list(versions or [])
        self.training.set_versions(self._versions)
        self._refresh_start_button()

    # ------------------------------------------------------------ 控制
    def _refresh_start_button(self) -> None:
        if self.service.session_id:
            return
        if self._project is None:
            self.control.set_start_enabled(False, "未打开项目")
            return
        status = self._status or {}
        model = status.get("model") or {}
        source_ready = self.service.source is not None
        if not model.get("ready"):
            reason = model.get("reason") or "尚未启用模型"
            self.control.set_start_enabled(False, f"无法开始控制：{reason}")
        elif not source_ready:
            self.control.set_start_enabled(False, "未连接帧源")
        else:
            self.control.set_start_enabled(True)
            self.control.mode_label.setText("模型已启用，可以开始控制")

    def _start_control(self) -> None:
        if not self.service.start_control():
            return
        self.performance_timer.start()
        self.preview.set_badge("加载模型…", active=False)

    def _stop_control(self) -> None:
        self.performance_timer.stop()
        self.service.stop_control()
        self.control.set_running(False, live=False)
        self.preview.set_badge("仅预览", active=False)
        self.preview.set_prediction("")
        self._refresh_start_button()

    def _on_session_changed(self, session_id: str) -> None:
        if session_id:
            live = self.service.session_mode == "control"
            self.control.set_running(True, live=live, session_id=session_id)
            self.preview.set_badge("已开启触发" if live else "仅预览", active=live)
            self.performance_timer.start()
        else:
            self.control.set_running(False, live=False)
            self.preview.set_badge("仅预览", active=False)
            self.preview.set_prediction("")
            self.performance_timer.stop()
            self._refresh_start_button()

    def _on_session_failed(self, message: str) -> None:
        self._on_error(message)
        if self.service.session_id:
            self._stop_control()
        else:
            self.performance_timer.stop()
            self.preview.set_badge("仅预览", active=False)
            self._refresh_start_button()

    def _on_prediction(self, result: dict) -> None:
        hint = self.service.sequence_hint(result.get("tMs", 0), result)
        self.control.on_result(self._project, result, hint)
        text, uncertain, _detail = prediction_text(self._project, result)
        self.preview.set_prediction(text, uncertain=uncertain)

    def _on_rate(self, rate: float) -> None:
        self.control.on_rate(rate)
        self.status_rate.setText(f"推理频率：{rate:.1f} 次/秒")

    def _on_event(self, row: dict) -> None:
        self.control.on_event(row)
        self._append_event(row)

    def _append_event(self, row: dict) -> None:
        index = self.events.rowCount()
        self.events.insertRow(index)
        values = [
            f"{float(row.get('tMs') or 0) / 1000:.2f} 秒",
            str(row.get("eventId", "—")),
            str(row.get("className", "—")),
            str(row.get("ruleType", "—")),
            str(row.get("actionName", "—")),
            Path(str(row.get("program") or "")).name or "—",
            describe_launch(row),
        ]
        for column, text in enumerate(values):
            cell = QTableWidgetItem(text)
            if column == 1:
                cell.setData(Qt.UserRole, row.get("eventId"))
            if column == 6 and row.get("result") == "FAILED":
                cell.setForeground(Qt.darkRed)
            self.events.setItem(index, column, cell)
        self.events.scrollToBottom()

    def _correct_event(self) -> None:
        index = self.events.currentRow()
        if index < 0 or self._project is None:
            return
        cell = self.events.item(index, 1)
        event_id = cell.data(Qt.UserRole) if cell else None
        if not event_id:
            return
        event = self.service.get_event(str(event_id))
        if event is None:
            event = {"eventId": event_id, "message": "后端没有返回该事件的记录。"}
        dialog = CorrectionDialog(event, self._project, self)
        if dialog.exec() != dialog.Accepted:
            return
        mapping = dialog.labels_by_frame()
        if not mapping:
            self.statusBar().showMessage("没有修改任何帧", 5000)
            return
        self.service.correct_frames(str(event_id), mapping)

    # ------------------------------------------------------------ 杂项
    def _on_status(self, status: dict) -> None:
        self._status = status or {}
        if not status:
            self.status_backend.setText("后端：未打开项目")
            return
        model = status.get("model") or {}
        parts = []
        if model.get("ready"):
            parts.append(f"模型 {model.get('activeVersion')} 已启用")
        else:
            parts.append(f"模型未就绪（{model.get('reason') or '未启用'}）")
        missing = status.get("missingActionIds") or []
        if missing:
            parts.append(f"{len(missing)} 个绑定程序缺失")
        if status.get("sessionId"):
            parts.append(f"会话 {status['sessionId']}")
        self.status_backend.setText("后端：" + " · ".join(parts))
        self._refresh_start_button()

    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message, 10000)

    def _on_report(self, exported: dict) -> None:
        path = exported.get("reportPath") if isinstance(exported, dict) else None
        self.statusBar().showMessage(f"验收记录已导出：{path}", 12000)
        if path:
            QMessageBox.information(self, "验收记录", f"已写入：\n{path}")

    def _open_data_dir(self) -> None:
        path = data_root()
        path.mkdir(parents=True, exist_ok=True)
        if not _reveal(path):
            QMessageBox.information(self, "数据目录", str(path))

    def _show_guide(self) -> None:
        QMessageBox.information(self, "操作步骤", (
            "1. 新建项目，框选取景区域（取景框内的画面才送入识别）。\n"
            "2. 点「开始录制」，对着摄像头做要识别的手势，完成后点「停止并保存」。\n"
            "3. 在「示教原片」里选段，新建或选择标签，导出并导入样本。\n"
            "4. 在「规则与动作」里添加响应动作（选择 .exe）与触发规则。\n"
            "5. 点「开始训练」，完成后在「模型版本」里启用。\n"
            "6. 点「开始控制」后重新做动作；录像回放只产生预览事件。"
        ))

    def _show_backend_status(self) -> None:
        status = self._status or {}
        model = status.get("model") or {}
        missing = status.get("missingActionIds") or []
        QMessageBox.information(self, "后端状态", (
            f"项目：{status.get('name') or '—'}\n"
            f"模型：{'已启用 ' + str(model.get('activeVersion')) if model.get('ready') else '未就绪（' + str(model.get('reason') or '未启用') + '）'}\n"
            f"绑定程序缺失：{', '.join(missing) if missing else '无'}\n"
            f"数据目录：{self.service.root}\n"
            f"模型目录：{self.service.bridge.model_dir}"
        ))

    def closeEvent(self, event: QCloseEvent) -> None:
        self.timer.stop()
        self.performance_timer.stop()
        self.service.shutdown()
        super().closeEvent(event)


def _reveal(path: Path) -> bool:
    """在资源管理器中打开目录；无桌面环境时返回 False。"""
    try:
        import subprocess
        import sys

        if sys.platform == "win32":
            subprocess.Popen(["explorer", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except Exception:  # noqa: BLE001
        return False
