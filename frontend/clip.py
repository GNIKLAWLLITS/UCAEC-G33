"""示教原片的登记与回看。

用户在「录制示教」里得到一条 AVI，或在开发入口直接选定一条已有测试录像；两者
都登记为带 ``clipId`` 的原片。回看时按原视频媒体时间定位，选段与导出的时间语义
与 ``camera.video.export_clip`` 一致。
"""

import json
import re
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import cv2
import numpy as np


def sanitize_clip_id(text: str, fallback: str = "clip") -> str:
    """把文件名转成乙接受的片段 ID：只保留字母、数字、下划线与连字符。

    中文片名会被清空，此时追加原始名称的校验和，避免同一项目内多条原片撞名。
    """
    raw = str(text or "").strip()
    cleaned = re.sub(r"[^0-9A-Za-z_-]+", "-", raw).strip("-")
    if not cleaned:
        cleaned = f"{fallback}-{zlib.crc32(raw.encode('utf-8')) & 0xFFFF:04x}"
    return cleaned[:64]


@dataclass(frozen=True)
class Clip:
    """一条待标注原片。``file`` 相对于项目目录。"""

    clip_id: str
    file: str
    source: str
    duration_ms: int
    created_at: str = ""

    def path(self, project_dir: Path) -> Path:
        return (Path(project_dir) / self.file).resolve()

    def to_dict(self) -> dict:
        return {"clipId": self.clip_id, "file": self.file, "source": self.source,
                "durationMs": self.duration_ms, "createdAt": self.created_at}

    @classmethod
    def from_dict(cls, data: dict) -> "Clip":
        return cls(str(data["clipId"]), str(data["file"]), str(data.get("source", "camera")),
                   int(data.get("durationMs", 0)), str(data.get("createdAt", "")))


def probe_clip(path: Path) -> dict:
    """读出帧尺寸、帧率与时长，用于界面上的信息展示。"""
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        if not capture.isOpened():
            raise OSError(f"无法解码录像 {Path(path).name}")
        fps = float(capture.get(cv2.CAP_PROP_FPS)) or 0.0
        frames = float(capture.get(cv2.CAP_PROP_FRAME_COUNT)) or 0.0
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        duration_ms = int(round(frames * 1000.0 / fps)) if fps > 0 and frames > 0 else 0
        return {"fps": fps, "frames": int(frames), "width": width, "height": height,
                "durationMs": duration_ms}
    finally:
        capture.release()


class ClipReader:
    """按媒体时间取单帧，供选段界面预览。

    ``cv2.CAP_PROP_POS_MSEC`` 在部分编码上只能定位到关键帧，这里向后多读几帧，
    取第一个不早于目标时间的画面。
    """

    def __init__(self, path: Path, *, max_forward: int = 12):
        self.path = Path(path)
        self._capture = cv2.VideoCapture(str(self.path), cv2.CAP_FFMPEG)
        self._max_forward = max_forward
        self._fps = 0.0
        if not self._capture.isOpened():
            raise OSError(f"无法解码录像 {self.path.name}")
        self._fps = float(self._capture.get(cv2.CAP_PROP_FPS)) or 30.0
        frames = float(self._capture.get(cv2.CAP_PROP_FRAME_COUNT)) or 0.0
        self.width = int(self._capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self._capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self.duration_ms = int(round(frames * 1000.0 / self._fps)) if frames > 0 else 0

    @property
    def fps(self) -> float:
        return self._fps

    def frame_at(self, ms: float) -> Optional[np.ndarray]:
        """返回媒体时间 ``ms`` 附近的 BGR 帧；越界或解码失败返回 ``None``。"""
        if self.duration_ms:
            ms = max(0.0, min(float(ms), float(self.duration_ms)))
        self._capture.set(cv2.CAP_PROP_POS_MSEC, float(ms))
        image = None
        for _ in range(self._max_forward + 1):
            ok, current = self._capture.read()
            if not ok or current is None:
                break
            image = current
            if self._capture.get(cv2.CAP_PROP_POS_MSEC) >= float(ms) - 1e-6:
                break
        return image

    def close(self) -> None:
        self._capture.release()

    def __enter__(self) -> "ClipReader":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


class ClipLibrary:
    """项目目录下 ``clips/clips.json`` 的读写。"""

    def __init__(self, project_dir: Path):
        self.project_dir = Path(project_dir)
        self.index_path = self.project_dir / "clips" / "clips.json"

    def list(self) -> List[Clip]:
        if not self.index_path.is_file():
            return []
        try:
            rows = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [Clip.from_dict(row) for row in rows]

    def add(self, clip: Clip) -> Clip:
        clips = self.list()
        clips = [item for item in clips if item.clip_id != clip.clip_id]
        clips.append(clip)
        self._write(clips)
        return clip

    def register(self, path: Path, *, clip_id: str, source: str) -> Clip:
        """登记一条已存在的录像，路径相对项目目录保存；``clipId`` 会被清洗成合法值。"""
        clip_id = sanitize_clip_id(clip_id)
        path = Path(path).resolve()
        try:
            relative = path.relative_to(self.project_dir.resolve())
        except ValueError:
            relative = path  # 项目目录外的录像保存绝对路径
        info = probe_clip(path)
        return self.add(Clip(clip_id, str(relative), source, info["durationMs"],
                             datetime.now().isoformat(timespec="seconds")))

    def get(self, clip_id: str) -> Optional[Clip]:
        return next((item for item in self.list() if item.clip_id == clip_id), None)

    def _write(self, clips: List[Clip]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps([clip.to_dict() for clip in clips], ensure_ascii=False, indent=2)
        self.index_path.write_text(text, encoding="utf-8")
