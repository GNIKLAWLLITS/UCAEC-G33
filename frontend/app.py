"""把界面、采集与后端组装成一个可运行的客户端。"""

import sys
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QApplication

from .paths import data_root, models_dir
from .service import DesktopService
from .window import MainWindow


def create_application(argv=None) -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("Teachable Reality")
    app.setOrganizationName("UCAEC")
    app.setApplicationDisplayName("Teachable Reality 手势与动作控制")
    return app


def build_window(*, device_id: int = 0, video: Optional[Path] = None,
                 autoconnect: bool = True, root: Optional[Path] = None,
                 model_dir: Optional[Path] = None):
    """创建服务与主窗口；调用方负责 ``window.show()`` 与事件循环。"""
    service = DesktopService(Path(root) if root else data_root(),
                             Path(model_dir) if model_dir else models_dir())
    window = MainWindow(service, device_id=device_id, video_path=video,
                        autoconnect=autoconnect)
    return window, service


def run(*, device_id: int = 0, video: Optional[Path] = None,
        autoconnect: bool = True, root: Optional[Path] = None,
        model_dir: Optional[Path] = None) -> int:
    app = create_application()
    window, _service = build_window(device_id=device_id, video=video,
                                    autoconnect=autoconnect, root=root,
                                    model_dir=model_dir)
    window.show()
    return app.exec()
