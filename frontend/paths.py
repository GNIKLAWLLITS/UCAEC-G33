"""发布目录与本地数据目录的定位。

从仓库根目录运行时，资源在仓库内（``models/``、``demo-programs/``），可写数据
落到 ``projects/``；PyInstaller 目录模式下，两者都相对主程序所在目录解析。
"""

import os
import sys
from pathlib import Path

DATA_ENV = "UCAEC_DATA_ROOT"


def resource_root() -> Path:
    """只读资源（模型、示例程序、发布目录）的根。

    PyInstaller 目录模式把 ``--add-data`` 的内容放在 ``_internal``（``sys._MEIPASS``），
    因此冻结后优先用它，用户可见的数据目录仍取主程序所在目录。
    """
    if getattr(sys, "frozen", False):
        bundled = getattr(sys, "_MEIPASS", None)
        return Path(bundled) if bundled else Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def app_dir() -> Path:
    """主程序所在目录：发布目录或仓库根。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def data_root() -> Path:
    """项目、示教原片和样本的保存根目录。"""
    override = os.environ.get(DATA_ENV)
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return app_dir() / "data"
    return app_dir() / "projects"


def results_dir() -> Path:
    """验收记录与事件 CSV 的输出目录（README §8 的 ``results/``）。"""
    return app_dir() / "results"


def models_dir() -> Path:
    return resource_root() / "models" / "mobilenetv3-small"


def demo_programs_dir() -> Path:
    """示例程序目录：发布时随主程序复制，开发时在仓库根。"""
    beside_app = app_dir() / "demo-programs"
    if beside_app.is_dir():
        return beside_app
    return resource_root() / "demo-programs"

