"""丙的桌面客户端：PySide6 界面、采集接入与后端桥接。

统一入口是仓库根目录的 ``main.py``。本包依赖 ``camera``（丁）、``backend``（乙）与
PySide6；界面只经 ``frontend.service.DesktopService`` 调用后端。
"""

from .bridge import BackendBridge
from .paths import app_dir, data_root, models_dir, resource_root, results_dir
from .project import RULE_TYPE_LABELS, class_map, rule_summary

__all__ = [
    "BackendBridge",
    "RULE_TYPE_LABELS",
    "app_dir",
    "class_map",
    "data_root",
    "models_dir",
    "resource_root",
    "results_dir",
    "rule_summary",
]
