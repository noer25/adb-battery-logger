import json
from pathlib import Path

from .paths import data_root


DEFAULT_SETTINGS = {
    "device_model": "",
    "tester": "",
    "connection_address": "",
    "test_type": "6小时综合续航测试",
    "template_id": "builtin_comprehensive_6h",
    "sample_interval": 1,
    "charging_tester": "",
    "charge_sample_interval": 2,
    "charge_follow_up": True,
    "charge_auto_stop": True,
    "active_mode": "discharge",
    "theme": "RED",
}


def _normalize_theme(value: object) -> str:
    if isinstance(value, str) and value.strip().upper() in {"RED", "BLUE"}:
        return value.strip().upper()
    return "RED"


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path or data_root() / "settings.json"

    def load(self) -> dict:
        if not self.path.exists():
            return dict(DEFAULT_SETTINGS)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return dict(DEFAULT_SETTINGS)
            merged = {**DEFAULT_SETTINGS, **data}
            merged["theme"] = _normalize_theme(merged.get("theme"))
            return merged
        except (OSError, json.JSONDecodeError):
            return dict(DEFAULT_SETTINGS)

    def save(self, values: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        merged = {**DEFAULT_SETTINGS, **values}
        merged["theme"] = _normalize_theme(merged.get("theme"))
        # 配对码属于一次性敏感信息，不写入设置。
        merged.pop("pairing_code", None)
        temp_path = self.path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(self.path)
