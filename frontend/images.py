"""图像读写的小工具。

OpenCV 的 ``imread`` / ``imwrite`` 在 Windows 上按 ANSI 路径打开文件，遇到中文目录
会失败（本仓库的 ``fixtures/local/摄像头样例`` 一类路径就会踩到）。统一走
``imdecode`` / ``imencode`` + ``Path`` 读写，路径不再受限。
"""

from pathlib import Path
from typing import Optional

import cv2
import numpy as np


def read_image(path: Path, flags: int = cv2.IMREAD_COLOR):
    """读取图片；文件缺失或无法解码时返回 ``None``。"""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if not data:
        return None
    return cv2.imdecode(np.frombuffer(data, np.uint8), flags)


def write_image(path: Path, bgr, *, quality: int = 95) -> bool:
    """把 BGR 数组编码为 JPEG 写入磁盘。"""
    ok, buffer = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return False
    Path(path).write_bytes(buffer.tobytes())
    return True


def to_pixmap_source(bgr) -> Optional[np.ndarray]:
    """保证传给 Qt 的数组是连续的 ``uint8``。"""
    if bgr is None:
        return None
    return np.ascontiguousarray(bgr, dtype=np.uint8)
