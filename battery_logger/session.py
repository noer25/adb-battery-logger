import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import BatteryReading
from .paths import sessions_root
from .templates import DEFAULT_EXPORT_OPTIONS, normalize_export_options, normalize_stage_durations

CN_TIMEZONE = timezone(timedelta(hours=8))

WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def now_cn() -> datetime:
    return datetime.now(CN_TIMEZONE)


def _elapsed_between(start: Optional[datetime], end: Optional[datetime]) -> float:
    """两个时间点之间的秒数差；任一为空时返回 0，并兼容无时区的时间。"""
    if start is None or end is None:
        return 0.0
    if (start.tzinfo is None) != (end.tzinfo is None):
        start, end = start.replace(tzinfo=None), end.replace(tzinfo=None)
    return max(0.0, (end - start).total_seconds())


def _safe_name(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]+', "_", value.strip())
    cleaned = cleaned.strip(" .")[:40].rstrip(" .")
    if not cleaned:
        return "未命名设备"
    if cleaned.upper() in WINDOWS_RESERVED_NAMES:
        return f"_{cleaned}"
    return cleaned


class RecordingSession:
    def __init__(
        self,
        device_model: str,
        tester: str,
        test_type: str,
        stage_names: list[str],
        template_name: str,
        template_path: Path | str | None = None,
        base_dir: Path | None = None,
        template_display_name: str | None = None,
        stage_durations_minutes=None,
        export_options=None,
    ):
        self.device_model = device_model.strip()
        self.tester = tester.strip()
        self.test_type = test_type
        self.stage_names = list(stage_names)
        self.template_display_name = (template_display_name or test_type).strip() or test_type
        self.stage_durations_minutes = normalize_stage_durations(stage_durations_minutes, len(self.stage_names))
        self.export_options = normalize_export_options(export_options)
        self.template_name = template_name
        self.template_path = str(Path(template_path).resolve()) if template_path else None
        started = now_cn()
        session_id = f"{started:%Y%m%d_%H%M%S}_{_safe_name(self.device_model)}"
        root = base_dir or sessions_root()
        self.directory = self._create_unique_directory(root / session_id)
        self.samples_path = self.directory / "samples.jsonl"
        self.metadata_path = self.directory / "session.json"
        self.started_at = started
        self.ended_at: Optional[datetime] = None
        self.status = "recording"
        self.samples: list[dict] = []
        self.stage_results: list[dict] = []
        self.current_stage_index = 0
        self.stage_active = False
        self._started_monotonic = time.monotonic()
        self._stage_started_monotonic = self._started_monotonic
        self._sample_file = self.samples_path.open("a", encoding="utf-8", buffering=1)
        self._metadata_lock = threading.Lock()
        self.start_stage()
        self._write_metadata()

    @staticmethod
    def _create_unique_directory(base_path: Path) -> Path:
        """创建会话目录；同一秒内启动的会话追加序号，避免目录冲突。"""
        for suffix in range(0, 1000):
            candidate = base_path if suffix == 0 else base_path.with_name(f"{base_path.name}_{suffix}")
            try:
                candidate.mkdir(parents=True, exist_ok=False)
                return candidate
            except FileExistsError:
                continue
        raise OSError(f"无法创建会话备份目录：{base_path}")

    @property
    def active(self) -> bool:
        return self.status == "recording"

    @property
    def current_stage_name(self) -> str:
        if self.current_stage_index < len(self.stage_names):
            return self.stage_names[self.current_stage_index]
        return "全部阶段已结束"

    @property
    def stage_elapsed_seconds(self) -> float:
        if not self.stage_active:
            return 0.0
        return max(0.0, time.monotonic() - self._stage_started_monotonic)

    def start_stage(self) -> None:
        if not self.active:
            raise RuntimeError("测试已停止。")
        if self.current_stage_index >= len(self.stage_names):
            raise RuntimeError("所有测试阶段均已结束。")
        if self.stage_active:
            raise RuntimeError("当前阶段正在记录。")
        self.stage_active = True
        self._stage_started_monotonic = time.monotonic()
        self._write_metadata()

    def add_reading(self, reading: BatteryReading) -> dict | None:
        if not self.active:
            raise RuntimeError("测试已停止，不能继续写入采样。")
        if not self.stage_active:
            return None
        monotonic_now = time.monotonic()
        sample = {
            "timestamp": now_cn().isoformat(),
            "elapsed_seconds": round(monotonic_now - self._started_monotonic, 3),
            "stage_index": self.current_stage_index,
            "stage_name": self.current_stage_name,
            "stage_elapsed_seconds": round(monotonic_now - self._stage_started_monotonic, 3),
            **reading.to_dict(),
        }
        self.samples.append(sample)
        self._sample_file.write(json.dumps(sample, ensure_ascii=False) + "\n")
        self._sample_file.flush()
        return sample

    def end_stage(self, completed: bool = True) -> dict:
        if not self.active:
            raise RuntimeError("测试已停止。")
        if self.current_stage_index >= len(self.stage_names):
            raise RuntimeError("所有测试阶段均已结束。")
        if not self.stage_active:
            raise RuntimeError("当前阶段尚未开始记录。")
        stage_sample_indexes = [i for i, s in enumerate(self.samples) if s["stage_index"] == self.current_stage_index]
        if not stage_sample_indexes:
            raise RuntimeError("当前阶段还没有有效采样，无法结算。")
        start_index, end_index = stage_sample_indexes[0], stage_sample_indexes[-1]
        first, last = self.samples[start_index], self.samples[end_index]
        start_level = first.get("level")
        end_level = last.get("level")
        result = {
            "stage_index": self.current_stage_index,
            "stage_name": self.current_stage_name,
            "start_sample_index": start_index,
            "end_sample_index": end_index,
            "start_level": start_level,
            "end_level": end_level,
            "consumed_percentage_points": (
                start_level - end_level if start_level is not None and end_level is not None else None
            ),
            "started_at": first["timestamp"],
            "ended_at": last["timestamp"],
            "completed": completed,
        }
        self.stage_results.append(result)
        self.current_stage_index += 1
        self.stage_active = False
        self._stage_started_monotonic = time.monotonic()
        self._write_metadata()
        return result

    def finish(self) -> None:
        if not self.active:
            return
        if self.current_stage_index < len(self.stage_names):
            has_current_samples = any(s["stage_index"] == self.current_stage_index for s in self.samples)
            if has_current_samples:
                if not self.stage_active:
                    self.stage_active = True
                self.end_stage(completed=False)
        self.status = "finished"
        self.stage_active = False
        self.ended_at = now_cn()
        self._sample_file.close()
        self._write_metadata()

    def rebind_template(self, template_path: Path | str) -> None:
        self.template_path = str(Path(template_path).resolve())
        self._write_metadata()

    def _write_metadata(self) -> None:
        with self._metadata_lock:
            self._write_metadata_impl()

    def _write_metadata_impl(self) -> None:
        metadata = {
            "version": 1,
            "device_model": self.device_model,
            "tester": self.tester,
            "test_type": self.test_type,
            "template_name": self.template_name,
            "template_path": self.template_path,
            "stage_names": self.stage_names,
            "template_display_name": self.template_display_name,
            "stage_durations_minutes": list(self.stage_durations_minutes),
            "export_options": self.export_options,
            "started_at": self.started_at.isoformat(),
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "status": self.status,
            "current_stage_index": self.current_stage_index,
            "stage_active": self.stage_active,
            "stage_results": self.stage_results,
            "sample_count": len(self.samples),
        }
        temp_path = self.metadata_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(self.metadata_path)

    def close(self) -> None:
        if not self._sample_file.closed:
            self._sample_file.close()
