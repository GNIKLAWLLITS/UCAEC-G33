"""把「用户确认的一条选段」转成乙可导入的图片组与标注清单。

丙在用户选段并确认标签后才调用丁的导出接口（README §4.2），随后立刻把清单交给
``backend.samples.import_clip``。两边的字段约定有三处差异，在这里一次抹平：

* 丁的 ``frameId`` 是 ``"<clipId>:<源帧序号>"`` 字符串，乙要求非负整数帧号；
* 丁的导出只接受代码里列出的固定标签，乙要求清单的 ``label`` 是项目 ``classId``；
* 丁允许 ``split="test"``，乙的示教样本只接受 ``train`` / ``val``。

导出的图片组先落到临时目录，乙导入时会复制到 ``projects/<projectId>/samples/<clipId>/``，
因此工程里不保留重复的 JPEG。
"""

import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from camera import export_clip

from .geometry import FULL_FRAME, clamp_roi

TRAINABLE_SPLITS = ("train", "val")
_CLIP_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class SegmentError(ValueError):
    """选段无法导出（时间范围、标签或文件问题）。"""


def export_segment(video: Path, *, clip_id: str, class_id: str, split: str,
                   roi: Sequence[float] = FULL_FRAME, start_ms: float = 0.0,
                   end_ms: Optional[float] = None, sample_hz: float = 6.0,
                   workdir: Optional[Path] = None) -> Tuple[List[Path], List[dict]]:
    """导出选段，返回 ``(图片路径, 标注记录)``；调用方负责导入与清理临时目录。"""
    video = Path(video)
    if not video.is_file():
        raise SegmentError(f"示教原片不存在：{video.name}")
    if split not in TRAINABLE_SPLITS:
        raise SegmentError("示教样本只能导出为 train 或 val")
    if not class_id:
        raise SegmentError("请先选择或新建标签")
    if not _CLIP_ID.fullmatch(clip_id or ""):
        raise SegmentError(f"片段 ID 不合法：{clip_id!r}")
    roi = clamp_roi(roi)
    if end_ms is not None and end_ms <= start_ms:
        raise SegmentError("选段终点必须晚于起点")

    owned = workdir is None
    workdir = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="ucaec-seg-"))
    workdir.mkdir(parents=True, exist_ok=True)
    group = workdir / "group"
    if group.exists():
        shutil.rmtree(group)
    try:
        manifest = export_clip(video, group, clip_id=clip_id, label=None, split="test", roi=roi,
                               start_ms=start_ms, end_ms=end_ms, sample_hz=sample_hz)
        rows = json.loads(Path(manifest).read_text(encoding="utf-8"))
        records = [_convert(row, class_id=class_id, split=split) for row in rows]
        images = [group / row["fileName"] for row in records]
        return images, records
    except Exception:
        if owned:
            shutil.rmtree(workdir, ignore_errors=True)
        raise


def _convert(row: dict, *, class_id: str, split: str) -> dict:
    """丁的清单记录 → 乙的字段约定。"""
    t_ms = float(row["tMs"])
    return {
        "fileName": Path(row["fileName"]).name,
        "clipId": str(row["clipId"]),
        "frameId": frame_index(row.get("frameId")),
        "tMs": round(t_ms, 3),
        "label": class_id,
        "split": split,
    }


def frame_index(value) -> int:
    """``"clip:12"`` 或 ``12`` → 12；非法值抛 ``SegmentError``。"""
    if isinstance(value, bool):
        raise SegmentError(f"帧号不合法：{value!r}")
    if isinstance(value, int):
        index = value
    else:
        try:
            index = int(str(value).rsplit(":", 1)[-1])
        except ValueError as exc:
            raise SegmentError(f"帧号不合法：{value!r}") from exc
    if index < 0:
        raise SegmentError(f"帧号不能为负：{value!r}")
    return index


def describe_import(result: dict) -> str:
    """乙的导入结果 → 一句界面提示。"""
    accepted = int(result.get("acceptedCount") or 0)
    existing = int(result.get("existingCount") or 0)
    invalid = result.get("invalid") or []
    text = f"已接收 {accepted} 帧"
    if existing:
        text += f"，{existing} 帧此前已导入"
    if invalid:
        first = invalid[0]
        reason = first.get("reason") if isinstance(first, dict) else str(first)
        text += f"，剔除 {len(invalid)} 条（{reason}）"
    return text
