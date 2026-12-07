"""客户端集成层：把界面操作接到采集、示教导出、训练与实时会话上。

所有耗时操作（打开设备、录像、导出、启用版本、建立会话、导出验收记录）都跑在工作
线程里，结果通过 Qt 信号回到主线程；界面只与 ``DesktopService`` 打交道。乙的后端
（``frontend/bridge.py``）负责项目配置、训练、推理与触发，这里不重复实现。

推理循环按 README §5.1：每 100 毫秒尝试提交一张最新裁剪图，推理忙时跳过，下一次取
最新帧。乙在 ``submit_frame`` 内部完成稳定判定、规则裁决与程序启动。
"""

import shutil
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QObject, Signal

from backend import store
from camera import crop_frame

from . import paths
from .bridge import BackendBridge, BackendError
from .clip import Clip, ClipLibrary
from .dataset import describe_import, export_segment
from .frame_source import CameraSource, SourceFinished, VideoSource
from .project import event_row, sample_summary
from .sequence_hint import SequenceHint
from .throttle import InferenceGate, RateMeter


class DesktopService(QObject):
    projectsChanged = Signal()
    projectChanged = Signal(object)
    statusChanged = Signal(object)
    sourceChanged = Signal(object)
    sourceFailed = Signal(str)
    sourceFinished = Signal()
    recordingStarted = Signal(str)
    recordingFinished = Signal(object)
    recordingFailed = Signal(str)
    importFinished = Signal(object)
    importFailed = Signal(str)
    predictionReady = Signal(object)
    eventRaised = Signal(object)
    trainingEvent = Signal(object)
    versionsChanged = Signal(object)
    sessionChanged = Signal(str)
    sessionFailed = Signal(str)
    performanceUpdated = Signal(object)
    inferenceRate = Signal(float)
    reportExported = Signal(object)
    notice = Signal(str)
    error = Signal(str)

    def __init__(self, root: Optional[Path] = None, model_dir: Optional[Path] = None,
                 parent: Optional[QObject] = None):
        super().__init__(parent)
        self.bridge = BackendBridge(root, model_dir)
        self.bridge.bind_training(self._on_training_event)
        self.project: Optional[dict] = None
        self.project_dir: Optional[Path] = None
        self.source = None
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="client")
        self._source_pending = False
        self._close_future = None
        self._source_done = False
        self._record_stop: Optional[threading.Event] = None
        self._session_id: Optional[str] = None
        self._session_mode = ""
        self._session_roi = None
        self._infer_stop: Optional[threading.Event] = None
        self._infer_thread: Optional[threading.Thread] = None
        self._gate = InferenceGate(100)
        self._meter = RateMeter()
        self._busy = False
        self._hint = SequenceHint(None)
        self._training_task: Optional[str] = None

    # ---------------------------------------------------------------- 项目
    @property
    def root(self) -> Path:
        return self.bridge.root

    def projects(self) -> List[dict]:
        try:
            return self.bridge.list_projects()
        except Exception as exc:
            self.error.emit(f"读取项目失败：{exc}")
            return []

    def open_project(self, project_id: str) -> None:
        self.stop_control()
        try:
            project = self.bridge.load_project(project_id)
        except BackendError as exc:
            self.error.emit(f"打开项目失败：{exc}")
            return
        except Exception as exc:  # noqa: BLE001 - 结构损坏时也要给出提示
            self.error.emit(f"打开项目失败：{exc}")
            return
        self._set_project(project)
        self.projectsChanged.emit()

    def create_project(self, name: str, roi) -> Optional[dict]:
        try:
            project = self.bridge.create_project(name, roi)
        except BackendError as exc:
            self.error.emit(f"新建项目失败：{exc}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"新建项目失败：{exc}")
            return None
        self._set_project(project)
        self.projectsChanged.emit()
        self.notice.emit(f"已创建项目「{project['name']}」，自带空闲类别")
        return project

    def _set_project(self, project: Optional[dict]) -> None:
        self.project = project
        self.project_dir = None
        if project is not None:
            self.project_dir = store.project_dir(project["projectId"], root=self.bridge.root)
        self._hint.reset(project)
        self.projectChanged.emit(project)
        self.refresh_status()

    def refresh_project(self) -> None:
        if self.project is None:
            return
        try:
            self._set_project(self.bridge.load_project(self.project["projectId"]))
        except BackendError as exc:
            self.error.emit(f"读取项目失败：{exc}")

    def set_roi(self, roi) -> None:
        if self.project is None:
            return
        try:
            self.bridge.save_roi(self.project["projectId"], roi)
        except BackendError as exc:
            self.error.emit(f"保存取景框失败：{exc}")
            return
        self.refresh_project()
        self.notice.emit("取景框已更新")
        if self._session_id:
            self.notice.emit("取景框已更改：请停止控制后重新开始")

    def add_class(self, name: str) -> Optional[dict]:
        if self.project is None:
            return None
        try:
            item = self.bridge.add_class(self.project["projectId"], name)
        except BackendError as exc:
            self.error.emit(f"新增类别失败：{exc}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"新增类别失败：{exc}")
            return None
        self.refresh_project()
        return item

    def save_action(self, action: dict) -> Optional[dict]:
        if self.project is None:
            return None
        try:
            item = self.bridge.save_action(self.project["projectId"], action)
        except BackendError as exc:
            self.error.emit(f"保存动作失败：{exc}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"保存动作失败：{exc}")
            return None
        self.refresh_project()
        return item

    def save_rule(self, rule: dict) -> Optional[dict]:
        if self.project is None:
            return None
        try:
            item = self.bridge.save_rule(self.project["projectId"], rule)
        except BackendError as exc:
            self.error.emit(f"保存规则失败：{exc}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"保存规则失败：{exc}")
            return None
        self.refresh_project()
        return item

    def set_rule_enabled(self, rule_id: str, enabled: bool) -> None:
        if self.project is None:
            return
        try:
            self.bridge.set_rule_enabled(self.project["projectId"], rule_id, enabled)
        except BackendError as exc:
            self.error.emit(f"更新规则失败：{exc}")
            return
        self.refresh_project()

    def refresh_status(self) -> None:
        """把乙的 ``get_status`` 转成界面状态；含模型、会话与程序就绪情况。"""
        if self.project is None:
            self.statusChanged.emit({})
            return
        session = None
        if self._session_id:
            try:
                session = self.bridge.session_info(self._session_id)
            except Exception:  # noqa: BLE001
                session = None
        try:
            status = self.bridge.get_status(self.project["projectId"], session=session)
        except Exception as exc:  # noqa: BLE001
            status = {"ready": False, "model": {"ready": False, "reason": str(exc)},
                      "missingActionIds": [], "actions": []}
        status["sessionId"] = self._session_id
        self.statusChanged.emit(status)

    # ---------------------------------------------------------------- 采集
    def connect_source(self, kind: str, *, device_id: int = 0, path: Optional[Path] = None,
                       mirror: bool = True, speed: float = 1.0) -> None:
        """在工作线程里先释放旧帧源，再打开新帧源（设备句柄不能并行打开）。"""
        if self._source_pending:
            self.notice.emit("正在切换帧源，请稍候")
            return
        self.stop_control()
        self.stop_recording()
        previous, self.source = self.source, None
        self.sourceChanged.emit(None)
        self._source_done = False
        self._source_pending = True

        def job():
            if previous is not None:
                try:
                    previous.close()
                except Exception:  # noqa: BLE001
                    pass
            closing, self._close_future = self._close_future, None
            if closing is not None:
                try:
                    closing.result()
                except Exception:  # noqa: BLE001
                    pass
            if kind == "camera":
                return CameraSource(device_id, mirror=mirror).start()
            if path is None:
                raise ValueError("请选择录像文件")
            return VideoSource(Path(path), speed=speed).start()

        future = self._executor.submit(job)
        future.add_done_callback(self._source_opened)

    def _source_opened(self, future) -> None:
        self._source_pending = False
        try:
            source = future.result()
        except Exception as exc:  # noqa: BLE001
            self.sourceFailed.emit(f"打开帧源失败：{exc}")
            return
        self.source = source
        self.sourceChanged.emit(source.info())

    def disconnect_source(self) -> None:
        self.stop_control()
        self.stop_recording()
        source, self.source = self.source, None
        self.sourceChanged.emit(None)
        if source is None:
            return
        self._close_future = self._executor.submit(self._close_quietly, source)

    def _close_quietly(self, source) -> None:
        try:
            source.close()
        except Exception as exc:  # noqa: BLE001
            self.sourceFailed.emit(f"关闭帧源失败：{exc}")

    def pull_frame(self, after_id: int, timeout: float = 0.0):
        """界面预览用的非阻塞取帧，超时返回 ``None``。"""
        if self.source is None:
            return None
        try:
            return self.source.wait_for_frame(after_id, timeout=timeout)
        except TimeoutError:
            return None
        except SourceFinished:
            if not self._source_done:
                self._source_done = True
                self.sourceFinished.emit()
            return None
        except RuntimeError as exc:
            if not self._source_done:
                self._source_done = True
                self.sourceFailed.emit(str(exc))
            return None

    # ---------------------------------------------------------------- 示教录制
    def clips(self) -> List[Clip]:
        if self.project_dir is None:
            return []
        return ClipLibrary(self.project_dir).list()

    def register_clip(self, path: Path) -> Optional[Clip]:
        if self.project_dir is None:
            self.error.emit("请先打开或新建项目")
            return None
        library = ClipLibrary(self.project_dir)
        try:
            clip = library.register(Path(path), clip_id=Path(path).stem, source="file")
        except (OSError, ValueError) as exc:
            self.error.emit(f"登记原片失败：{exc}")
            return None
        self.notice.emit(f"已登记原片 {clip.clip_id}（{clip.duration_ms / 1000:.1f} 秒）")
        return clip

    def start_recording(self) -> None:
        if self.project is None or self.project_dir is None:
            self.error.emit("请先打开或新建项目")
            return
        if self.source is None:
            self.error.emit("请先连接摄像头或选择录像")
            return
        if self._record_stop is not None:
            return
        clip_id = f"cap-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        project_dir = self.project_dir
        target = project_dir / "clips" / f"{clip_id}.avi"
        stop = threading.Event()
        self._record_stop = stop
        self.recordingStarted.emit(clip_id)
        source = self.source
        origin = "camera" if getattr(source, "live", False) else "video"

        def job():
            from camera import record_clip  # 延迟导入，便于无 OpenCV 环境下测试界面

            try:
                record_clip(source, target, seconds=None, stop_event=stop)
            except Exception as exc:  # noqa: BLE001
                self._record_stop = None
                self.recordingFailed.emit(f"录像未保存：{exc}")
                return
            self._record_stop = None
            try:
                clip = ClipLibrary(project_dir).register(target, clip_id=clip_id, source=origin)
            except Exception as exc:  # noqa: BLE001
                self.recordingFailed.emit(f"录像已保存但登记失败：{exc}")
                return
            self.recordingFinished.emit(clip)

        self._executor.submit(job)

    def stop_recording(self) -> None:
        if self._record_stop is not None:
            self._record_stop.set()

    @property
    def is_recording(self) -> bool:
        return self._record_stop is not None

    # ---------------------------------------------------------------- 选段与样本
    def export_selection(self, clip: Clip, start_ms: float, end_ms: float, class_id: str,
                         split: str = "train", sample_hz: float = 6.0) -> None:
        if self.project is None or self.project_dir is None:
            self.error.emit("请先打开项目")
            return
        project = self.project
        project_id = project["projectId"]
        video = clip.path(self.project_dir)
        roi = project.get("roi") or (0.0, 0.0, 1.0, 1.0)

        def job():
            workdir = Path(tempfile.mkdtemp(prefix="ucaec-seg-"))
            try:
                images, records = export_segment(
                    video, clip_id=clip.clip_id, class_id=class_id, split=split, roi=roi,
                    start_ms=start_ms, end_ms=end_ms, sample_hz=sample_hz, workdir=workdir,
                )
                result = self.bridge.import_clip(project_id, images, records)
            except Exception as exc:  # noqa: BLE001
                self.importFailed.emit(f"选段导入失败：{exc}")
                return
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
            self.notice.emit(describe_import(result))
            self.importFinished.emit({"result": result, "classId": class_id,
                                      "summary": self.sample_summary()})

        self._executor.submit(job)

    def sample_summary(self) -> dict:
        if self.project is None:
            return sample_summary([])
        try:
            return sample_summary(self.bridge.list_clips(self.project["projectId"]))
        except Exception:  # noqa: BLE001
            return sample_summary([])

    def sample_clips(self) -> List[dict]:
        if self.project is None:
            return []
        try:
            return self.bridge.list_clips(self.project["projectId"])
        except Exception:  # noqa: BLE001
            return []

    # ---------------------------------------------------------------- 训练
    def start_training(self) -> Optional[str]:
        if self.project is None:
            self.error.emit("请先打开项目")
            return None
        summary = self.sample_summary()
        if summary["frames"] == 0:
            self.error.emit("项目还没有示教样本，请先录制并导入选段")
            return None
        if not any(bucket["val"] for bucket in summary["perClass"].values()):
            self.error.emit("缺少验证集样本：再把一组选段的集合改成 val 导入，训练才有验证损失")
            return None
        try:
            task_id = self.bridge.start_training(self.project["projectId"])
        except BackendError as exc:
            self.error.emit(f"提交训练失败：{exc}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"提交训练失败：{exc}")
            return None
        self._training_task = task_id
        self.notice.emit(f"已提交训练任务 {task_id}")
        return task_id

    def _on_training_event(self, event: dict) -> None:
        """乙在后台训练线程里回调；通过 Qt 信号转回主线程。"""
        self.trainingEvent.emit(event)
        if event.get("type") in ("finished", "failed"):
            self._training_task = None
            self.refresh_versions()

    def refresh_versions(self) -> None:
        if self.project is None:
            return
        try:
            versions = self.bridge.list_versions(self.project["projectId"])
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"读取模型版本失败：{exc}")
            return
        self.versionsChanged.emit(versions)

    def activate_version(self, version_id: str) -> None:
        if self.project is None:
            return
        project_id = self.project["projectId"]

        def job():
            try:
                self.bridge.activate_version(project_id, version_id)
            except BackendError as exc:
                self.error.emit(f"启用版本失败：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                self.error.emit(f"启用版本失败：{exc}")
                return
            self.notice.emit(f"已启用模型版本 {version_id}")
            self._set_project(self.bridge.load_project(project_id))
            self.refresh_versions()

        self._executor.submit(job)

    # ---------------------------------------------------------------- 实时会话
    @property
    def session_id(self) -> Optional[str]:
        return self._session_id

    @property
    def session_mode(self) -> str:
        return self._session_mode

    def start_control(self) -> bool:
        if self.project is None:
            self.error.emit("请先打开项目")
            return False
        if self.source is None:
            self.error.emit("请先连接摄像头或选择录像")
            return False
        if self._session_id:
            return True
        project_id = self.project["projectId"]
        live = bool(getattr(self.source, "live", False))
        source_kind = "camera" if live else "replay"
        mode = "control" if live else "preview"
        self.notice.emit("正在加载模型…")

        def job():
            try:
                session_id = self.bridge.start_session(project_id, source_kind, mode)
            except BackendError as exc:
                self.sessionFailed.emit(f"建立会话失败：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                self.sessionFailed.emit(f"建立会话失败：{exc}")
                return
            self._session_id = session_id
            self._session_mode = mode
            self._session_roi = self.project.get("roi") if self.project else (0.0, 0.0, 1.0, 1.0)
            self._gate.reset()
            self._meter.reset()
            self._start_inference()
            self.sessionChanged.emit(session_id)
            self.refresh_status()
            self.notice.emit("已开启程序触发" if mode == "control" else "录像回放：仅产生预览事件")

        self._executor.submit(job)
        return True

    def stop_control(self) -> None:
        self._stop_inference()
        session, self._session_id = self._session_id, None
        self._session_mode = ""
        self._session_roi = None
        if session:
            try:
                self.bridge.stop_session(session)
            except Exception:  # noqa: BLE001
                pass
        if session:
            self.sessionChanged.emit("")
        self.refresh_status()

    def _start_inference(self) -> None:
        source, session = self.source, self._session_id
        if source is None or session is None:
            return
        roi = self._session_roi or (0.0, 0.0, 1.0, 1.0)
        stop = threading.Event()
        self._infer_stop = stop

        def loop():
            after = 0
            while not stop.is_set():
                try:
                    frame = source.wait_for_frame(after, timeout=0.2)
                except TimeoutError:
                    continue
                except (SourceFinished, RuntimeError):
                    return
                after = frame.frame_id
                if not self._gate.due(frame.t_ms, busy=self._busy):
                    continue
                self._gate.mark(frame.t_ms)
                try:
                    crop = crop_frame(frame.bgr, roi)
                except ValueError:
                    continue
                if session != self._session_id:  # 会话已切换，丢弃这一帧
                    return
                self._busy = True
                try:
                    result = self.bridge.submit_frame(session, frame.frame_id, frame.t_ms, crop)
                except BackendError as exc:
                    self.sessionFailed.emit(f"识别中断：{exc}")
                    return
                except Exception as exc:  # noqa: BLE001
                    self.sessionFailed.emit(f"识别出错：{exc}")
                    return
                finally:
                    self._busy = False
                if session != self._session_id or stop.is_set():
                    return
                self._meter.tick(frame.t_ms)
                self.predictionReady.emit(result)
                for event in result.get("events") or []:
                    self.eventRaised.emit(event_row(self.project, event))
                self.inferenceRate.emit(self._meter.rate_hz())

        self._infer_thread = threading.Thread(target=loop, name="inference", daemon=True)
        self._infer_thread.start()

    def _stop_inference(self) -> None:
        if self._infer_stop is not None:
            self._infer_stop.set()
        thread, self._infer_thread = self._infer_thread, None
        self._infer_stop = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._busy = False

    def sequence_hint(self, t_ms: float, result: dict) -> str:
        """由稳定类别推出「下一步」，仅用于界面提示。"""
        return self._hint.update(t_ms, result.get("stableClassId"),
                                 bool(result.get("stableChanged")))

    def refresh_performance(self) -> None:
        if not self._session_id:
            return
        try:
            summary = self.bridge.performance(self._session_id)
        except Exception:  # noqa: BLE001
            return
        self.performanceUpdated.emit(summary)

    # ---------------------------------------------------------------- 事件
    def get_event(self, event_id: str) -> Optional[dict]:
        if self.project is None:
            return None
        try:
            return self.bridge.get_event(self.project["projectId"], event_id)
        except BackendError as exc:
            self.error.emit(f"读取事件失败：{exc}")
            return None
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"读取事件失败：{exc}")
            return None

    def correct_frames(self, event_id: str, labels_by_frame: dict) -> None:
        if self.project is None:
            return
        if not labels_by_frame:
            self.notice.emit("没有需要提交的修正标签")
            return
        project_id = self.project["projectId"]

        def job():
            try:
                summary = self.bridge.correct_frames(project_id, event_id, labels_by_frame)
            except BackendError as exc:
                self.error.emit(f"提交修正失败：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                self.error.emit(f"提交修正失败：{exc}")
                return
            text = (f"纠正已保存：新增 {summary['added']}，更新 {summary['updated']}，"
                    f"舍弃 {summary['discarded']}")
            self.notice.emit(text)
            self.importFinished.emit({"result": summary, "correction": True,
                                      "summary": self.sample_summary()})

        self._executor.submit(job)

    # ---------------------------------------------------------------- 验收
    def export_report(self, results_dir: Optional[Path] = None) -> None:
        if self.project is None:
            self.error.emit("请先打开项目")
            return
        project_id = self.project["projectId"]
        performance = None
        if self._session_id:
            try:
                performance = self.bridge.performance(self._session_id)
            except Exception:  # noqa: BLE001
                performance = None

        def job():
            try:
                exported = self.bridge.export_report(
                    project_id,
                    results_dir=Path(results_dir) if results_dir else paths.results_dir(),
                    performance=performance,
                )
            except BackendError as exc:
                self.error.emit(f"导出验收记录失败：{exc}")
                return
            except Exception as exc:  # noqa: BLE001
                self.error.emit(f"导出验收记录失败：{exc}")
                return
            self.reportExported.emit(exported)

        self._executor.submit(job)

    # ---------------------------------------------------------------- 收尾
    def shutdown(self) -> None:
        self.stop_control()
        self.stop_recording()
        source, self.source = self.source, None
        if source is not None:
            try:
                source.close()
            except Exception:  # noqa: BLE001
                pass
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._source_pending = False
