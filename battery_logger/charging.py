"""充电记录：独立于耗电（续航阶段）测试的充电过程跟踪。

判定规则：
- 能识别为电源连接（有线／无线／底座等）且充放电状态不为“放电中／未充电／已充满”即视为充电中；
- 充电方式按 plugged 归类为有线／无线／底座；
- 充电区间由相邻两次有效采样之间的状态变化切分：未充电 → 充电（开始），
  充电 → 未充电／已充满（结束）；充电方式改变时也切分为新的事件；
- 程序在充电中停止记录时，该区间作为“未结束区间”保存在 session.json 的
  resumable_event 中，下次在同一设备上开始充电记录时可选择接续。
"""

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .paths import data_root
from .session import CN_TIMEZONE, _safe_name, now_cn


def charging_sessions_root() -> Path:
    path = data_root() / "charging_sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _create_unique_directory(base_path: Path) -> Path:
    """创建会话目录；同一秒内启动的会话追加序号，避免目录冲突。"""
    for suffix in range(0, 1000):
        candidate = base_path if suffix == 0 else base_path.with_name(f"{base_path.name}_{suffix}")
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise OSError(f"无法创建充电记录目录：{base_path}")

MODE_LABELS = {
    "wired": "有线充电",
    "wireless": "无线充电",
    "dock": "底座充电",
    "other": "其他充电",
}

ACTIVE_STATUSES = {"recording", "stopped"}

# 电荷计数在插拔或重启后可能归零重置，本段差值超过该阈值时不计入估算电量。
COUNTER_RESET_THRESHOLD_UAH = 1_000_000


def power_mode(plugged: str, plugged_mask: Optional[int] = None) -> Optional[str]:
    """把电源连接信息归类为充电方式；未连接电源或无法识别的连接方式返回 None。"""
    if isinstance(plugged_mask, int):
        if plugged_mask == 0:
            return None
        if plugged_mask & 4:
            return "wireless"
        if plugged_mask & 8:
            return "dock"
        if plugged_mask & 3:
            return "wired"
        return None
    text = (plugged or "").strip()
    if not text or text in {"未知", "未连接电源"} or text.startswith("其他"):
        return None
    if "无线" in text:
        return "wireless"
    if "底座" in text:
        return "dock"
    if "交流" in text or "USB" in text.upper():
        return "wired"
    return "other"


def is_unplugged(reading) -> bool:
    """只有明确读到 plugged == 0（或旧数据明确写“未连接电源”）才判定为物理断开电源。"""
    mask = getattr(reading, "plugged_mask", None)
    if isinstance(mask, int):
        return mask == 0
    return (getattr(reading, "plugged", "") or "").strip() == "未连接电源"


def is_charging(status: str, plugged: str) -> bool:
    """插着电源且不是放电／已充满，即视为正在充电。"""
    if power_mode(plugged) is None:
        return False
    return status not in {"放电中", "未充电", "已充满"}


def format_charge_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "—"
    total = max(0, int(round(seconds)))
    minutes, sec = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{sec:02d}"


def _parse_time(value: str | None) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CN_TIMEZONE)
    return parsed.astimezone(CN_TIMEZONE)


def _elapsed_between(start: str | None, end: str | None) -> Optional[float]:
    first, last = _parse_time(start), _parse_time(end)
    if first is None or last is None:
        return None
    return max(0.0, (last - first).total_seconds())


def _counter_ok(previous: Optional[int], current: Optional[int]) -> bool:
    return previous is not None and current is not None and 0 <= current - previous < COUNTER_RESET_THRESHOLD_UAH


def finalize_event(event: dict) -> dict:
    """补全充电区间的时长、充入百分点和估算充入电量；时长与电量均扣除未观测的离线间隔。"""
    span = _elapsed_between(event.get("start_time"), event.get("end_time"))
    gap = max(0.0, float(event.get("resumed_gap_seconds") or 0.0))
    event["duration_seconds"] = round(max(0.0, span - gap), 3) if span is not None else None
    start, end = event.get("start_level"), event.get("end_level")
    event["added_percentage_points"] = end - start if start is not None and end is not None else None
    event["estimated_charge_ah"] = None
    if event.get("counter_segment_valid"):
        observed = event.get("observed_charge_uah")
        if isinstance(observed, (int, float)):
            event["estimated_charge_ah"] = round(max(0.0, float(observed)) / 1_000_000, 4)
        elif _counter_ok(event.get("start_counter_uah"), event.get("end_counter_uah")):
            event["estimated_charge_ah"] = round((event["end_counter_uah"] - event["start_counter_uah"]) / 1_000_000, 4)
    return event


class ChargingSession:
    def __init__(
        self,
        device_model: str,
        tester: str = "",
        base_dir: Path | None = None,
        continue_from: dict | None = None,
        resumed: bool = False,
    ):
        self.device_model = device_model.strip()
        self.tester = tester.strip()
        started = now_cn()
        root = base_dir or charging_sessions_root()
        session_id = f"{started:%Y%m%d_%H%M%S}_充电_{_safe_name(self.device_model)}"
        self.directory = _create_unique_directory(root / session_id)
        self.samples_path = self.directory / "samples.jsonl"
        self.metadata_path = self.directory / "session.json"
        self.started_at = started
        self.ended_at: Optional[datetime] = None
        self.status = "recording"
        self.samples: list[dict] = []
        self.events: list[dict] = []
        self.notes: list[str] = []
        self.resumed = False
        self.next_event_id = 1
        self.active_event: Optional[dict] = None
        self.last_sample: Optional[dict] = None
        self._last_counter_uah: Optional[int] = None
        self._last_charge_time: Optional[datetime] = None
        self.resumable_event: Optional[dict] = None
        self._resumed_from: Optional[str] = None
        self._supersedes: list[str] = []
        self._sample_file = self.samples_path.open("a", encoding="utf-8", buffering=1)
        self._metadata_lock = threading.Lock()
        if continue_from:
            self._restore_from(continue_from)
        self._write_metadata()

    def _restore_from(self, record: dict) -> None:
        # 上次会话里停止时仍在充电的区间会出现在 events 中，接续后它由 active_event 承担，
        # 完成后才会重新计入 events，避免同一区间重复结算。
        self.events = [
            dict(event)
            for event in record.get("events", [])
            if event.get("outcome") != "stopped"
        ]
        self.next_event_id = max([event.get("event_id", 0) for event in self.events], default=0) + 1
        self.last_sample = record.get("last_sample")
        source_session = record.get("source_session")
        if source_session:
            self._resumed_from = Path(source_session).resolve().as_posix()
            self._supersedes = list(record.get("supersedes") or [])
            self._supersedes.append(self._resumed_from)
            self._supersedes = list(dict.fromkeys(self._supersedes))
        resumed_event = record.get("resumable_event")
        if resumed_event:
            suspended_at = _parse_time(resumed_event.get("suspended_at"))
            last_charge_time = _parse_time(resumed_event.get("last_charge_time"))
            reference = last_charge_time or suspended_at
            source = Path(record["source_session"]).name if record.get("source_session") else "未知会话"
            event = {k: v for k, v in resumed_event.items() if k not in {"suspended_at", "last_charge_time"}}
            event["resumed"] = True
            previous_gap = max(0.0, float(event.get("resumed_gap_seconds") or 0.0))
            current_gap = (
                round(max(0.0, (self.started_at - reference).total_seconds()), 3) if reference is not None else 0.0
            )
            event["resumed_gap_seconds"] = round(previous_gap + current_gap, 3) if (reference is not None or previous_gap) else None
            if "observed_charge_uah" not in event or not isinstance(event.get("observed_charge_uah"), (int, float)):
                last_counter = (self.last_sample or {}).get("charge_counter_uah")
                start_counter = event.get("start_counter_uah")
                event["observed_charge_uah"] = (
                    last_counter - start_counter
                    if isinstance(last_counter, int) and _counter_ok(start_counter, last_counter)
                    else 0
                )
            event["note"] = (
                "接续上次会话记录的未结束区间；两次记录之间的离线间隔不计入充电时长，"
                "估算充入电量只累计已观测采样的相邻差值（充入百分点仍按区间首末电量差计算）。"
            )
            previous_sample = self.last_sample or {}
            if event.get("max_level") is None:
                event["max_level"] = previous_sample.get("level")
            if event.get("max_voltage_mv") is None:
                event["max_voltage_mv"] = previous_sample.get("voltage_mv")
            if event.get("max_temperature_c") is None:
                event["max_temperature_c"] = previous_sample.get("temperature_c")
            event.setdefault("sample_count", 0)
            self.active_event = event
            self.next_event_id = max(self.next_event_id, int(event.get("event_id") or 0) + 1)
            self.resumed = True
            self._last_charge_time = last_charge_time
            self.notes.append(
                f"接续上次会话 {source} 的未结束充电区间（起始 {event.get('start_time')}，"
                f"起始电量 {event.get('start_level')}%）。"
            )

    @property
    def active(self) -> bool:
        return self.status == "recording"

    @property
    def charging(self) -> bool:
        return self.active_event is not None

    @property
    def active_duration_seconds(self) -> float:
        if not self.active_event or not self.last_sample:
            return 0.0
        last_time = _parse_time(self.last_sample.get("timestamp"))
        if last_time is not None and self.last_sample.get("charging"):
            duration = _elapsed_between(self.active_event.get("start_time"), last_time.isoformat())
            if duration is not None:
                gap = max(0.0, float(self.active_event.get("resumed_gap_seconds") or 0.0))
                return max(0.0, duration - gap)
        return self.active_event.get("duration_seconds") or 0.0

    def add_reading(self, reading, details: dict | None = None) -> dict:
        """写入一条充电监测采样；返回本次采样产生的充电事件变化。

        返回字典可能包含：
        - "event_started": 新开始的充电事件
        - "event_finished": 刚结束的充电事件（方式切换时会连续结算多个，只返回最后一个）
        """
        if not self.active:
            raise RuntimeError("充电记录已停止，不能继续写入采样。")
        timestamp = now_cn()
        plugged_mask = getattr(reading, "plugged_mask", None)
        mode = power_mode(reading.plugged, plugged_mask)
        charging = mode is not None and reading.status not in {"放电中", "未充电", "已充满"}
        level = reading.level
        if level is not None and reading.scale and reading.scale != 100:
            level = round(reading.level / reading.scale * 100, 2)
        sample = {
            "timestamp": timestamp.isoformat(),
            "elapsed_seconds": round(max(0.0, (timestamp - self.started_at).total_seconds()), 3),
            "level": level,
            "voltage_mv": reading.voltage_mv,
            "temperature_c": reading.temperature_c,
            "status": reading.status,
            "plugged": reading.plugged,
            "mode": mode,
            "mode_label": MODE_LABELS.get(mode) if mode else None,
            "charging": charging,
            "health": reading.health,
            "technology": reading.technology,
            "charge_counter_uah": reading.charge_counter_uah,
        }
        if details:
            sample["system_charging_stats"] = details
        changes: dict = {}
        finished: list[dict] = []
        if charging:
            if self.active_event is not None and self.active_event.get("mode") != mode:
                finished.append(self._finish_active(timestamp.isoformat(), "mode_changed", level, reading.charge_counter_uah))
            if self.active_event is None:
                self.active_event = self._new_event(sample)
                changes["event_started"] = self.active_event
            else:
                self._update_active(sample)
        elif self.active_event is not None:
            if reading.status == "已充满":
                outcome = "full"
            elif is_unplugged(reading):
                outcome = "unplugged"
            else:
                outcome = "not_charging"
            finished.append(self._finish_active(timestamp.isoformat(), outcome, level, reading.charge_counter_uah))
        if finished:
            changes["event_finished"] = finished[-1] if len(finished) == 1 else finished
        self._append_sample(sample)
        return changes

    def _append_sample(self, sample: dict) -> None:
        self.samples.append(sample)
        self.last_sample = sample
        self._sample_file.write(json.dumps(sample, ensure_ascii=False) + "\n")
        self._sample_file.flush()

    def _new_event(self, sample: dict) -> dict:
        event = {
            "event_id": self.next_event_id,
            "mode": sample["mode"],
            "mode_label": sample["mode_label"],
            "plugged": sample["plugged"],
            "start_time": sample["timestamp"],
            "end_time": None,
            "duration_seconds": None,
            "outcome": None,
            "start_level": sample["level"],
            "end_level": None,
            "added_percentage_points": None,
            "max_level": sample["level"],
            "max_voltage_mv": sample["voltage_mv"],
            "max_temperature_c": sample["temperature_c"],
            "start_counter_uah": sample["charge_counter_uah"],
            "end_counter_uah": None,
            "counter_segment_valid": sample["charge_counter_uah"] is not None,
            "estimated_charge_ah": None,
            "observed_charge_uah": 0,
            "sample_count": 1,
            "resumed": False,
            "resumed_gap_seconds": None,
            "note": "",
        }
        self.next_event_id += 1
        self._last_counter_uah = sample["charge_counter_uah"]
        self._last_charge_time = _parse_time(sample["timestamp"])
        return event

    def _update_active(self, sample: dict) -> None:
        event = self.active_event
        event["sample_count"] = event.get("sample_count", 0) + 1
        event["end_level"] = sample["level"]
        level = sample.get("level")
        if level is not None and (event.get("max_level") is None or level > event["max_level"]):
            event["max_level"] = level
        voltage = sample.get("voltage_mv")
        if voltage is not None and (event.get("max_voltage_mv") is None or voltage > event["max_voltage_mv"]):
            event["max_voltage_mv"] = voltage
        temperature = sample.get("temperature_c")
        if temperature is not None and (event.get("max_temperature_c") is None or temperature > event["max_temperature_c"]):
            event["max_temperature_c"] = temperature
        counter = sample["charge_counter_uah"]
        if counter is not None:
            previous_counter = self._last_counter_uah
            if previous_counter is not None:
                if _counter_ok(previous_counter, counter):
                    event["observed_charge_uah"] = event.get("observed_charge_uah", 0) + (counter - previous_counter)
                else:
                    event["counter_segment_valid"] = False
            event["end_counter_uah"] = counter
            self._last_counter_uah = counter
        self._last_charge_time = _parse_time(sample["timestamp"])

    def _finish_active(self, end_time: str, outcome: str, end_level, end_counter) -> dict:
        event = self.active_event
        if event is None:
            raise RuntimeError("当前没有进行中的充电区间。")
        event["end_time"] = end_time
        if end_level is not None:
            event["end_level"] = end_level
        elif event.get("end_level") is None:
            event["end_level"] = event.get("max_level")
        if end_counter is not None:
            if self._last_counter_uah is not None:
                if _counter_ok(self._last_counter_uah, end_counter):
                    event["observed_charge_uah"] = event.get("observed_charge_uah", 0) + (end_counter - self._last_counter_uah)
                else:
                    event["counter_segment_valid"] = False
            event["end_counter_uah"] = end_counter
        event["outcome"] = outcome
        finalize_event(event)
        self.events.append(event)
        self.active_event = None
        self._last_counter_uah = None
        self._last_charge_time = None
        return event

    def finish(self, outcome: str = "stopped") -> dict:
        """停止充电记录；进行中的充电区间按 `outcome` 结算。

        outcome 默认 "stopped"（停止时仍在充电，保留为可接续的未结束区间）；
        传入 "unplugged" 时按“断开电源”结算，不再生成可接续区间。
        """
        if not self.active:
            return {}
        changes: dict = {}
        if self.active_event is not None:
            # 未结束区间保留停止时的累计状态，供下次接续；有效期从最后一次有效充电采样起算。
            last_charge_time = self._last_charge_time
            event = self._finish_active(now_cn().isoformat(), outcome, None, None)
            changes["event_finished"] = event
            if outcome == "stopped":
                resumable = {k: v for k, v in event.items() if k not in {
                    "end_time", "duration_seconds", "outcome", "end_level",
                    "added_percentage_points", "estimated_charge_ah", "end_counter_uah",
                }}
                resumable["resumed"] = False
                resumable["suspended_at"] = event["end_time"]
                resumable["last_charge_time"] = last_charge_time.isoformat() if last_charge_time is not None else None
                self.resumable_event = resumable
            else:
                self.resumable_event = None
        else:
            self.resumable_event = None
        for event in self.events:
            finalize_event(event)
        self.status = "stopped"
        self.ended_at = now_cn()
        self._sample_file.close()
        self._write_metadata()
        return changes

    @classmethod
    def load(cls, directory: Path | str) -> "ChargingSession":
        """从会话目录重新载入已保存的充电记录，用于重新展示曲线或导出。"""
        directory = Path(directory)
        metadata = json.loads((directory / "session.json").read_text(encoding="utf-8"))
        if metadata.get("kind") != "charging":
            raise ValueError(f"不是充电记录目录：{directory}")
        session = cls.__new__(cls)
        session._metadata_lock = threading.Lock()
        session.device_model = metadata.get("device_model", "")
        session.tester = metadata.get("tester", "")
        session.directory = directory
        session.samples_path = directory / "samples.jsonl"
        if not session.samples_path.is_file():
            # 兼容历史目录中因编码问题出现的乱码文件名，按内容识别采样文件。
            for candidate in sorted(directory.glob("*.jsonl")):
                session.samples_path = candidate
                break
        session.metadata_path = directory / "session.json"
        session.started_at = _parse_time(metadata.get("started_at")) or now_cn()
        session.ended_at = _parse_time(metadata.get("ended_at"))
        session.status = metadata.get("status", "stopped")
        session.samples = []
        if session.samples_path.is_file():
            for line in session.samples_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    session.samples.append(json.loads(line))
                except ValueError:
                    continue
        session.events = list(metadata.get("events") or [])
        session.notes = list(metadata.get("notes") or [])
        session.resumed = bool(metadata.get("resumed"))
        session.resumable_event = metadata.get("resumable_event")
        session.active_event = None
        session._supersedes = list(metadata.get("supersedes") or [])
        session._resumed_from = None
        session.next_event_id = max([event.get("event_id", 0) for event in session.events], default=0) + 1
        session.last_sample = session.samples[-1] if session.samples else None
        session._last_counter_uah = None
        session._last_charge_time = None
        session._sample_file = session.samples_path.open("a", encoding="utf-8", buffering=1)
        session._sample_file.close()
        return session

    def _write_metadata(self) -> None:
        with self._metadata_lock:
            self._write_metadata_impl()

    def _write_metadata_impl(self) -> None:
        resumable = None
        if self.active and self.active_event is not None:
            resumable = {k: v for k, v in self.active_event.items()}
            resumable["last_charge_time"] = (
                self._last_charge_time.isoformat() if self._last_charge_time is not None else None
            )
        elif getattr(self, "resumable_event", None):
            resumable = self.resumable_event
        metadata = {
            "version": 1,
            "kind": "charging",
            "device_model": self.device_model,
            "tester": self.tester,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "status": self.status,
            "resumed": self.resumed,
            "notes": self.notes,
            "events": self.events,
            "resumable_event": resumable,
            "supersedes": self._supersedes,
            "sample_count": len(self.samples),
        }
        temp_path = self.metadata_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(self.metadata_path)

    def checkpoint(self) -> None:
        """采样过程中落盘，避免程序异常退出时丢失事件信息。"""
        if self.active:
            self._write_metadata()

    def close(self) -> None:
        if not self._sample_file.closed:
            self._sample_file.close()


def _last_sample_from_file(samples_path: Path) -> Optional[dict]:
    if not samples_path.is_file():
        return None
    last_line = None
    for line in samples_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            last_line = line
    if not last_line:
        return None
    try:
        return json.loads(last_line)
    except ValueError:
        return None


def find_resumable_session(device_model: str, max_age_hours: float = 12, base_dir: Path | None = None) -> Optional[dict]:
    """查找同一设备最近一次未结束充电区间（手动停止或可恢复异常退出记录），避开仍活跃或被接续的会话。"""
    root = base_dir or charging_sessions_root()
    if not root.is_dir():
        return None
    wanted = device_model.strip().lower()
    candidates = sorted(root.glob("*/session.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    loaded: list[tuple[Path, dict]] = []
    superseded: set[str] = set()
    for metadata_path in candidates[:60]:
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if metadata.get("kind") != "charging":
            continue
        loaded.append((metadata_path, metadata))
        for old in metadata.get("supersedes") or []:
            superseded.add(str(old))
    now = now_cn()
    for metadata_path, metadata in loaded:
        status = metadata.get("status")
        if status not in ("stopped", "recording"):
            continue
        if metadata_path.parent.resolve().as_posix() in superseded:
            continue
        if (metadata.get("device_model") or "").strip().lower() != wanted:
            continue
        resumable = metadata.get("resumable_event")
        if not resumable:
            continue
        if status == "stopped":
            ended = _parse_time(metadata.get("ended_at"))
            if ended is None or (now - ended) > timedelta(hours=max_age_hours):
                continue
        else:
            try:
                checkpoint_age_seconds = now.timestamp() - metadata_path.stat().st_mtime
            except OSError:
                continue
            # 正常记录中的会话约每 30 个采样周期落盘一次；90 秒内仍更新视为仍在运行，避免两个实例互相接续。
            if not 90 <= checkpoint_age_seconds <= max_age_hours * 3600:
                continue
        last_sample = _last_sample_from_file(metadata_path.parent / "samples.jsonl")
        if last_sample is None:
            continue
        return {
            "source_session": str(metadata_path.parent),
            "device_model": metadata.get("device_model", ""),
            "last_sample": last_sample,
            "resumable_event": resumable,
            "events": metadata.get("events", []),
            "supersedes": list(metadata.get("supersedes") or []),
            "ended_at": metadata.get("ended_at"),
        }
    return None
