"""实时识别的提交节流与频率统计。

README §5.1：识别端每 100 毫秒尝试提交一帧，推理空闲且有新帧时才提交，忙时跳过，
下一次取最新帧。这里只做时间门槛，是否空闲由调用方判断。
"""

from collections import deque
from typing import Deque, Optional


class InferenceGate:
    """按时间间隔放行单帧提交。

    时间基准由调用方给出：摄像头会话用采集单调时钟，录像回放用原视频媒体时间。
    媒体时间倒退（切换片段、重播）时自动重新计时。
    """

    def __init__(self, interval_ms: float = 100.0):
        if interval_ms <= 0:
            raise ValueError("提交间隔必须大于零")
        self._interval_ms = float(interval_ms)
        self._last_ms: Optional[float] = None

    @property
    def interval_ms(self) -> float:
        return self._interval_ms

    @property
    def last_ms(self) -> Optional[float]:
        return self._last_ms

    def reset(self) -> None:
        self._last_ms = None

    def due(self, t_ms: float, *, busy: bool = False) -> bool:
        """是否应当提交这一帧。``busy`` 为真时直接跳过，不消耗时间窗口。"""
        if busy:
            return False
        if self._last_ms is None:
            return True
        elapsed = float(t_ms) - self._last_ms
        if elapsed < 0:  # 媒体时间重排或换了片段，重新计时
            self._last_ms = None
            return True
        return elapsed + 1e-6 >= self._interval_ms

    def mark(self, t_ms: float) -> None:
        self._last_ms = float(t_ms)

    def allow(self, t_ms: float, *, busy: bool = False) -> bool:
        """``due`` 通过时同时记下本次时间，相当于提交成功。"""
        if not self.due(t_ms, busy=busy):
            return False
        self.mark(t_ms)
        return True


class RateMeter:
    """滑动窗口统计每秒提交次数，用于界面显示实际推理频率。"""

    def __init__(self, window: int = 30):
        if window < 2:
            raise ValueError("统计窗口至少需要两帧")
        self._times: Deque[float] = deque(maxlen=window)

    def tick(self, t_ms: float) -> None:
        self._times.append(float(t_ms))

    def reset(self) -> None:
        self._times.clear()

    def rate_hz(self) -> float:
        if len(self._times) < 2:
            return 0.0
        span_ms = self._times[-1] - self._times[0]
        if span_ms <= 0:
            return 0.0
        return (len(self._times) - 1) * 1000.0 / span_ms
