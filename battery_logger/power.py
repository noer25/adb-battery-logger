"""电池侧充电功率估算：由电压与滑动窗口电荷计数平均斜率推算平均功率。

适用前提：设备通过 ADB shell 无法读取瞬时电流（如 sysfs 被 SELinux 拦截且无 get-charging-stats），
但每次 `dumpsys battery` 均提供电池电压（mV）与电荷计数（µAh，充电增加、放电减少）。

算法：在滑动时间窗口内对 (时间, 电荷计数) 做最小二乘线性回归得到平均电流斜率（µAh/秒），
换算为安培 I = slope * 3600 / 1e6，乘以窗口内平均电池电压 U 得到 P = U * I（瓦特 W）。
该值是电池侧的平均充电功率估算，不是充电器适配器端或插座市电输入功率；充电 IC 损耗不计在内。
"""

from datetime import datetime
from typing import Optional

POWER_WINDOW_SECONDS = 90.0
POWER_MIN_SPAN_SECONDS = 25.0
POWER_MIN_POINTS = 4
POWER_MAX_GAP_SECONDS = 30.0

POWER_CARD_TOOLTIP = (
    "电池侧充电功率估算值：电池平均电压 × 滑动时间窗口（约 90 秒）内电荷计数回归平均电流。\n"
    "不是充电器适配器端或插座的市电输入功率，未包含充电转换损耗；未充电显示 0 W，样本积累不足时显示 —。"
)


def _timestamp(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def compute_power_series(
    samples: list[dict],
    *,
    window_seconds: float = POWER_WINDOW_SECONDS,
    min_span_seconds: float = POWER_MIN_SPAN_SECONDS,
    min_points: int = POWER_MIN_POINTS,
    max_gap_seconds: float = POWER_MAX_GAP_SECONDS,
) -> list[Optional[float]]:
    """为每条采样返回电池侧估算充电功率（W）：未充电为 0.0，数据不足为 None。复杂度 O(N)。"""
    count = len(samples)
    result: list[Optional[float]] = [None] * count

    times = [_timestamp(s.get("timestamp")) for s in samples]
    counters = [s.get("charge_counter_uah") for s in samples]
    volts = [
        (s.get("voltage_mv") / 1000.0) if s.get("voltage_mv") is not None else None
        for s in samples
    ]

    left = 0
    t_ref: Optional[float] = None
    sum_dt = sum_dt2 = sum_c = sum_dtc = sum_v = 0.0
    n_pts = 0

    def valid_point(idx: int) -> bool:
        return times[idx] is not None and counters[idx] is not None and volts[idx] is not None

    def reset_window(new_left: int) -> None:
        nonlocal left, t_ref, sum_dt, sum_dt2, sum_c, sum_dtc, sum_v, n_pts
        left = new_left
        t_ref = None
        sum_dt = sum_dt2 = sum_c = sum_dtc = sum_v = 0.0
        n_pts = 0

    def rebuild_window(upto: int) -> None:
        nonlocal t_ref, sum_dt, sum_dt2, sum_c, sum_dtc, sum_v, n_pts
        t_ref = times[upto]
        sum_dt = sum_dt2 = sum_c = sum_dtc = sum_v = 0.0
        n_pts = 0
        for j in range(left, upto + 1):
            add_point(j)

    def add_point(idx: int) -> None:
        nonlocal t_ref, sum_dt, sum_dt2, sum_c, sum_dtc, sum_v, n_pts
        if not valid_point(idx):
            return
        if t_ref is None:
            t_ref = times[idx]
        dt = times[idx] - t_ref
        c = float(counters[idx])
        sum_dt += dt
        sum_dt2 += dt * dt
        sum_c += c
        sum_dtc += dt * c
        sum_v += float(volts[idx])
        n_pts += 1

    def remove_point(idx: int) -> None:
        nonlocal sum_dt, sum_dt2, sum_c, sum_dtc, sum_v, n_pts
        if not valid_point(idx) or n_pts == 0:
            return
        dt = times[idx] - t_ref
        c = float(counters[idx])
        sum_dt -= dt
        sum_dt2 -= dt * dt
        sum_c -= c
        sum_dtc -= dt * c
        sum_v -= float(volts[idx])
        n_pts -= 1

    for i in range(count):
        t_now = times[i]
        if t_now is None:
            if not samples[i].get("charging"):
                result[i] = 0.0
            continue

        if i > 0 and times[i - 1] is not None and t_now - times[i - 1] > max_gap_seconds:
            reset_window(i)

        if not samples[i].get("charging"):
            result[i] = 0.0
            reset_window(i + 1)
            continue

        while left <= i and (times[left] is None or t_now - times[left] > window_seconds):
            remove_point(left)
            left += 1
        add_point(i)
        if t_ref is not None and t_now - t_ref > 300.0:
            rebuild_window(i)

        result[i] = None
        if n_pts >= min_points:
            first_t = next((times[j] for j in range(left, i + 1) if valid_point(j)), None)
            span = (t_now - first_t) if first_t is not None else 0.0
            if span >= min_span_seconds:
                mean_dt = sum_dt / n_pts
                mean_c = sum_c / n_pts
                sxx = sum_dt2 - n_pts * mean_dt * mean_dt
                sxy = sum_dtc - n_pts * mean_dt * mean_c
                if sxx > 1e-9:
                    slope_uah_per_sec = sxy / sxx
                    current_a = slope_uah_per_sec * 3600.0 / 1_000_000.0
                    mean_v = sum_v / n_pts
                    result[i] = round(max(0.0, mean_v * current_a), 4)
    return result


def latest_power_watts(samples: list[dict]) -> Optional[float]:
    if not samples:
        return None
    series = compute_power_series(samples[-600:])
    return series[-1] if series else None
