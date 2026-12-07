"""预览控件的几何换算。

预览按等比缩放把原帧居中显示，因此存在缩放、留白（黑边）以及可选的显示翻转。
用户在窗口里拖出的框要换算回**原帧**的归一化取景框 ``(左, 上, 右, 下)``，坐标
含义与 ``camera.stream`` 一致，范围 0 到 1。相机镜像在采集端完成，这里只处理
窗口与画面之间的映射，便于单独测试。
"""

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

Roi = Tuple[float, float, float, float]

FULL_FRAME: Roi = (0.0, 0.0, 1.0, 1.0)

#: 拖出的框小于该边长时视为误触，不改变取景框。
MIN_ROI_SIDE = 0.04


@dataclass(frozen=True)
class ViewBox:
    """画面在控件内实际占用的像素区域。"""

    left: float
    top: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.left + self.width

    @property
    def bottom(self) -> float:
        return self.top + self.height

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom


def fit_view(frame_size: Sequence[int], widget_size: Sequence[int]) -> ViewBox:
    """等比缩放并居中，返回画面在控件内的显示区域。"""
    frame_w, frame_h = float(frame_size[0]), float(frame_size[1])
    widget_w, widget_h = float(widget_size[0]), float(widget_size[1])
    if min(frame_w, frame_h, widget_w, widget_h) <= 0:
        return ViewBox(0.0, 0.0, 0.0, 0.0)
    scale = min(widget_w / frame_w, widget_h / frame_h)
    width, height = frame_w * scale, frame_h * scale
    return ViewBox((widget_w - width) / 2, (widget_h - height) / 2, width, height)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return low if value < low else high if value > high else value


def to_normalized(x: float, y: float, frame_size, widget_size, flip: bool = False) -> Tuple[float, float]:
    """控件坐标 → 原帧归一化坐标，落在画面外时贴边。"""
    view = fit_view(frame_size, widget_size)
    if view.width <= 0 or view.height <= 0:
        return 0.0, 0.0
    u = _clamp((float(x) - view.left) / view.width)
    v = _clamp((float(y) - view.top) / view.height)
    return (1.0 - u, v) if flip else (u, v)


def roi_from_drag(start, end, frame_size, widget_size, *, flip: bool = False,
                  min_side: float = MIN_ROI_SIDE) -> Optional[Roi]:
    """两个控件坐标点 → 归一化取景框；框太小或退化时返回 ``None``。"""
    x0, y0 = to_normalized(start[0], start[1], frame_size, widget_size, flip)
    x1, y1 = to_normalized(end[0], end[1], frame_size, widget_size, flip)
    roi = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    if roi[2] - roi[0] < min_side or roi[3] - roi[1] < min_side:
        return None
    return tuple(round(value, 4) for value in roi)


def to_widget_rect(roi: Roi, frame_size, widget_size, *, flip: bool = False) -> Tuple[float, float, float, float]:
    """归一化取景框 → 控件像素矩形 ``(x, y, 宽, 高)``，用于叠加绘制。"""
    view = fit_view(frame_size, widget_size)
    left, top, right, bottom = roi
    if flip:
        left, right = 1.0 - right, 1.0 - left
    x = view.left + left * view.width
    y = view.top + top * view.height
    return x, y, (right - left) * view.width, (bottom - top) * view.height


def clamp_roi(roi: Sequence[float], min_side: float = MIN_ROI_SIDE) -> Roi:
    """把外部传入的框收进 [0, 1] 并保证左上小于右下，可直接交给 ``camera``。"""
    if len(roi) != 4:
        raise ValueError("取景框需要四个归一化坐标：左、上、右、下")
    left, top, right, bottom = (float(value) for value in roi)
    if not all(map(_is_finite, (left, top, right, bottom))):
        raise ValueError("取景框坐标必须是有限数值")
    left, right = sorted((_clamp(left), _clamp(right)))
    top, bottom = sorted((_clamp(top), _clamp(bottom)))
    if right - left < min_side or bottom - top < min_side:
        raise ValueError("取景框太小，请重新框选")
    return (left, top, right, bottom)


def _is_finite(value: float) -> bool:
    return value == value and abs(value) != float("inf")


def describe_roi(roi: Roi) -> str:
    """界面上的取景框说明，整幅画面时给出中文提示。"""
    if tuple(round(v, 3) for v in roi) == (0.0, 0.0, 1.0, 1.0):
        return "取景框：整幅画面"
    return "取景框：{:.2f} {:.2f} {:.2f} {:.2f}".format(*roi)
