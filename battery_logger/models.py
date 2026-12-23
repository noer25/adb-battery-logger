from dataclasses import asdict, dataclass
from typing import Optional


@dataclass(slots=True)
class BatteryReading:
    level: Optional[int] = None
    scale: Optional[int] = None
    voltage_mv: Optional[int] = None
    temperature_c: Optional[float] = None
    status: str = "未知"
    plugged: str = "未知"
    health: str = "未知"
    technology: str = ""
    charge_counter_uah: Optional[int] = None
    plugged_mask: Optional[int] = None
    status_code: Optional[int] = None

    @property
    def battery_fraction(self) -> Optional[float]:
        if self.level is None:
            return None
        scale = self.scale or 100
        return self.level / scale if scale else None

    def to_dict(self) -> dict:
        return asdict(self)


STATUS_LABELS = {
    1: "未知",
    2: "充电中",
    3: "放电中",
    4: "未充电",
    5: "已充满",
}

HEALTH_LABELS = {
    1: "未知",
    2: "良好",
    3: "过热",
    4: "失效",
    5: "过压",
    6: "未指明故障",
    7: "过冷",
}

PLUGGED_LABELS = {
    0: "未连接电源",
    1: "交流电源",
    2: "USB",
    4: "无线充电",
    8: "底座充电",
}


def status_label(code: Optional[int]) -> str:
    return STATUS_LABELS.get(code, f"未知（{code}）") if code is not None else "未知"


def health_label(code: Optional[int]) -> str:
    return HEALTH_LABELS.get(code, f"未知（{code}）") if code is not None else "未知"


def plugged_label(code: Optional[int]) -> str:
    if code is None:
        return "未知"
    if code == 0:
        return PLUGGED_LABELS[0]
    labels = [label for bit, label in PLUGGED_LABELS.items() if bit and code & bit]
    return " + ".join(labels) if labels else f"其他（{code}）"
