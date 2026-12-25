import json
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook

from .paths import data_root, resource_path


BUILTIN_TEMPLATES = (
    {
        "id": "builtin_comprehensive_6h",
        "test_type": "6小时综合续航测试",
        "template_name": "6小时综合续航模板.xlsx",
        "stage_names": [
            "1小时本地视频播放",
            "1小时视频通话",
            "1小时短视频浏览",
            "1小时社交浏览",
            "1小时电商浏览",
            "1小时休闲游戏",
        ],
    },
    {
        "id": "builtin_game_3h",
        "test_type": "3小时游戏续航测试",
        "template_name": "3小时游戏续航模板.xlsx",
        "stage_names": [
            "1小时休闲游戏",
            "1小时角色扮演游戏",
            "1小时开放世界游戏",
        ],
    },
    {
        "id": "builtin_example_3h",
        "test_type": "3小时通用续航范例",
        "template_name": "3小时通用续航范例模板.xlsx",
        "stage_names": [
            "30分钟待机测试",
            "1小时在线视频播放",
            "1小时网页浏览",
            "30分钟高负载游戏",
        ],
    },
)

RESERVED_SHEETS = {"测试信息", "采集明细", "电量曲线"}
DEFAULT_STAGE_DURATION_MINUTES = 60
MAX_STAGE_DURATION_MINUTES = 24 * 60
EXPORT_OPTIONS = (
    ("top_summary", "测试摘要", "工作簿内的测试机型、时间、电量等摘要"),
    ("test_info", "测试信息", "设备、测试人、时长与各阶段汇总"),
    ("raw_samples", "采集明细", "完整采样记录"),
    ("battery_curve", "电量曲线", "连续电量折线图"),
    ("template_chart", "模板图表", "保留模板原有图表（按可用信息生成）"),
    ("raw_backup_path", "原始备份目录", "记录本次采集的本地备份路径"),
)
EXPORT_OPTION_KEYS = tuple(key for key, _, _ in EXPORT_OPTIONS)
DEFAULT_EXPORT_OPTIONS = {key: True for key in EXPORT_OPTION_KEYS}


def normalize_export_options(options=None) -> dict[str, bool]:
    if options is None:
        return dict(DEFAULT_EXPORT_OPTIONS)
    if not isinstance(options, dict):
        raise ValueError("导出内容设置格式无效。")
    unknown = set(options) - set(EXPORT_OPTION_KEYS)
    if unknown:
        raise ValueError("导出内容设置包含未知选项。")
    return {key: bool(options.get(key, True)) for key in EXPORT_OPTION_KEYS}


def normalize_stage_durations(durations, stage_count: int) -> tuple[int, ...]:
    if type(stage_count) is not int or stage_count < 1:
        raise ValueError("模板至少需要一个测试阶段。")
    if durations is None:
        return (DEFAULT_STAGE_DURATION_MINUTES,) * stage_count
    if isinstance(durations, (str, bytes)) or not hasattr(durations, "__iter__"):
        raise ValueError("请为每个测试阶段填写持续时间（分钟）。")
    values = list(durations)
    if len(values) != stage_count:
        raise ValueError(f"请为全部 {stage_count} 个阶段分别填写持续时间。")
    normalized = []
    for index, value in enumerate(values, 1):
        if isinstance(value, str):
            text = value.strip()
            if not re.fullmatch(r"[+-]?\d+", text):
                raise ValueError(f"第 {index} 个阶段的持续时间必须是整数分钟。")
            minutes = int(text)
        elif isinstance(value, bool):
            raise ValueError(f"第 {index} 个阶段的持续时间必须是整数分钟。")
        elif isinstance(value, int):
            minutes = value
        elif isinstance(value, float):
            if not value.is_integer():
                raise ValueError(f"第 {index} 个阶段的持续时间必须是整数分钟。")
            minutes = int(value)
        else:
            raise ValueError(f"第 {index} 个阶段的持续时间必须是整数分钟。")
        if not 1 <= minutes <= MAX_STAGE_DURATION_MINUTES:
            raise ValueError(f"第 {index} 个阶段的持续时间必须在 1—1440 分钟之间。")
        normalized.append(minutes)
    return tuple(normalized)


def format_duration(minutes: int) -> str:
    hours, remainder = divmod(minutes, 60)
    if hours and remainder:
        return f"{hours} 小时 {remainder} 分钟"
    if hours:
        return f"{hours} 小时"
    return f"{remainder} 分钟"


@dataclass(frozen=True)
class TestTemplate:
    template_id: str
    test_type: str
    stage_names: tuple[str, ...]
    path: Path
    built_in: bool = False
    template_name: str = ""
    display_name: str = ""
    stage_durations_minutes: tuple[int, ...] = ()
    export_options: dict[str, bool] | None = None

    def __post_init__(self):
        if not self.template_name:
            object.__setattr__(self, "template_name", Path(self.path).name)
        if not self.display_name:
            object.__setattr__(self, "display_name", self.test_type)
        normalized = normalize_stage_durations(self.stage_durations_minutes, len(self.stage_names))
        object.__setattr__(self, "stage_durations_minutes", normalized)
        object.__setattr__(self, "export_options", normalize_export_options(self.export_options))


class TemplateManager:
    """管理内置模板设置，以及复制到软件数据目录中的用户模板。"""

    def __init__(self, storage_dir: Path | None = None):
        self.storage_dir = storage_dir or data_root() / "templates"
        self.index_path = self.storage_dir / "index.json"
        self.load_warning = ""

    def _read_index(self) -> tuple[bool, dict]:
        if not self.index_path.exists():
            return False, {}
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return True, {"templates": data, "builtin_settings": {}, "hidden_builtin_ids": []}
            if not isinstance(data, dict):
                raise ValueError("模板索引格式无效")
            records = data.get("templates", [])
            builtin_settings = data.get("builtin_settings", {})
            hidden_builtin_ids = data.get("hidden_builtin_ids", [])
            if (
                not isinstance(records, list)
                or not isinstance(builtin_settings, dict)
                or not isinstance(hidden_builtin_ids, list)
            ):
                raise ValueError("模板索引格式无效")
            hidden_builtin_ids = [item_id for item_id in hidden_builtin_ids if isinstance(item_id, str)]
            return True, {
                "templates": records,
                "builtin_settings": builtin_settings,
                "hidden_builtin_ids": hidden_builtin_ids,
            }
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.load_warning = f"模板索引读取失败：{exc}"
            return False, {}

    def _records(self) -> list[dict]:
        return self._read_index()[1].get("templates", [])

    def _write_index(
        self,
        *,
        legacy: bool,
        templates: list[dict],
        builtin_settings: dict,
        hidden_builtin_ids=None,
    ) -> None:
        known_ids = {item["id"] for item in BUILTIN_TEMPLATES}
        hidden = [
            item_id
            for item_id in dict.fromkeys(hidden_builtin_ids or [])
            if item_id in known_ids
        ]
        if legacy and not builtin_settings and not hidden:
            payload = templates
        else:
            payload = {
                "version": 2,
                "builtin_settings": builtin_settings,
                "hidden_builtin_ids": hidden,
                "templates": templates,
            }
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        temp_path = self.index_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(self.index_path)

    @staticmethod
    def _parse_record(record: dict, template_id: str, test_type: str, stage_names: tuple[str, ...], path: Path, built_in: bool) -> TestTemplate:
        name = record.get("display_name", test_type)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("模板名称不能为空。")
        durations = normalize_stage_durations(record.get("stage_durations_minutes"), len(stage_names))
        options = normalize_export_options(record.get("export_options"))
        return TestTemplate(
            template_id,
            test_type,
            stage_names,
            path,
            built_in,
            display_name=name.strip(),
            stage_durations_minutes=durations,
            export_options=options,
        )

    def list_templates(self) -> list[TestTemplate]:
        legacy, data = self._read_index()
        old_records = {}
        records = data.get("templates", [])
        builtin_settings = data.get("builtin_settings", {})
        hidden_builtin_ids = set(data.get("hidden_builtin_ids", []))
        if legacy:
            old_records = {record.get("id"): record for record in records if isinstance(record, dict)}
        templates = []
        for item in BUILTIN_TEMPLATES:
            if item["id"] in hidden_builtin_ids:
                continue
            record = builtin_settings.get(item["id"], {})
            if not isinstance(record, dict):
                record = {}
            try:
                templates.append(self._parse_record(
                    record,
                    item["id"],
                    item["test_type"],
                    tuple(item["stage_names"]),
                    resource_path("assets", "templates", item["template_name"]),
                    True,
                ))
            except ValueError:
                templates.append(self._parse_record({}, item["id"], item["test_type"], tuple(item["stage_names"]), resource_path("assets", "templates", item["template_name"]), True))
        for record in records:
            try:
                path = self.storage_dir / record["template_name"]
                if not path.is_file():
                    continue
                record = old_records.get(record.get("id"), record)
                base_record = {key: record[key] for key in ("id", "test_type", "stage_names")}
                test_type = record["test_type"]
                stage_names = tuple(record["stage_names"])
                try:
                    template = self._parse_record(record, record["id"], test_type, stage_names, path, False)
                except ValueError:
                    template = self._parse_record(base_record, record["id"], test_type, stage_names, path, False)
                templates.append(template)
            except (KeyError, TypeError, ValueError):
                continue
        return templates

    def get(self, template_id: str) -> TestTemplate:
        for template in self.list_templates():
            if template.template_id == template_id:
                return template
        raise KeyError("找不到所选测试模板。")

    @staticmethod
    def _check_template_matches_stages(summary, stage_count: int) -> None:
        """校验模板中的图表是否超出已填写的阶段行数。"""
        last_stage_row = 12 + stage_count - 1
        pattern = re.compile(r"\$?B\$?(\d+)\s*:\s*\$?B\$?(\d+)")
        for chart in getattr(summary, "_charts", []):
            for series in getattr(chart, "ser", []):
                cat = getattr(series, "cat", None)
                for attr in ("strRef", "numRef"):
                    ref = getattr(cat, attr, None) if cat is not None else None
                    f = getattr(ref, "f", None) if ref is not None else None
                    if not f:
                        continue
                    match = pattern.search(f)
                    if match and int(match.group(2)) > last_stage_row:
                        raise ValueError(
                            f"模板中的图表引用了第 {match.group(2)} 行的阶段名称，"
                            f"但模板只填写了 {stage_count} 个阶段。请删减图表数据区域或补充阶段名称。"
                        )

    @staticmethod
    def inspect_template(source: Path | str) -> tuple[str, list[str]]:
        source = Path(source)
        if source.suffix.lower() != ".xlsx":
            raise ValueError("目前支持导入 .xlsx 模板，请先另存为该格式。")
        if not source.is_file():
            raise ValueError("所选模板文件不存在。")
        try:
            wb = load_workbook(source, data_only=False)
        except Exception as exc:
            raise ValueError(f"无法读取 Excel 模板：{exc}") from exc
        try:
            if RESERVED_SHEETS.intersection(wb.sheetnames):
                raise ValueError("请导入空白测试模板，而不是软件已经导出的结果工作簿。")
            summary = wb.active
            headers = [summary[cell].value for cell in ("B11", "C11", "D11")]
            if headers != ["项目", "消耗电量", "剩余电量"]:
                raise ValueError(
                    "模板结构不兼容：请保留 B11—D11 的“项目、消耗电量、剩余电量”表头，"
                    "并从 B12 开始依次填写阶段名称。"
                )
            stage_names = []
            for row in range(12, 112):
                value = summary.cell(row=row, column=2).value
                if value is None or not str(value).strip():
                    break
                stage_names.append(str(value).strip())
            if not stage_names:
                raise ValueError("模板没有测试阶段，请从 B12 开始填写至少一个阶段名称。")
            TemplateManager._check_template_matches_stages(summary, len(stage_names))
            test_type = summary.title.strip()
            if not test_type:
                raise ValueError("模板主工作表名称不能为空，它将作为测试类型显示。")
            return test_type, stage_names
        finally:
            wb.close()

    def _validate_settings(self, test_type: str, stage_names, display_name: str, durations, export_options, ignore_id: str | None = None, *, check_workbook: bool = True) -> tuple[str, tuple[int, ...], dict[str, bool]]:
        if not isinstance(display_name, str) or not display_name.strip():
            raise ValueError("模板名称不能为空。")
        display_name = display_name.strip()
        if any(ord(character) < 32 for character in display_name):
            raise ValueError("模板名称不能包含控制字符。")
        for existing in self.list_templates():
            if existing.template_id == ignore_id:
                continue
            if existing.display_name.casefold() == display_name.casefold():
                raise ValueError(f"已存在名为“{existing.display_name}”的模板，请填写其他名称。")
            if check_workbook and existing.test_type.casefold() == test_type.casefold():
                raise ValueError(f"已存在使用工作表“{test_type}”的模板，请将主工作表改名后再导入。")
        return display_name, normalize_stage_durations(durations, len(stage_names)), normalize_export_options(export_options)

    def update_template(self, template_id: str, display_name: str, stage_durations_minutes, export_options) -> TestTemplate:
        current = self.get(template_id)
        name, durations, options = self._validate_settings(
            current.test_type,
            current.stage_names,
            display_name,
            stage_durations_minutes,
            export_options,
            ignore_id=template_id,
            check_workbook=False,
        )
        legacy, data = self._read_index()
        records = data.get("templates", [])
        builtin_settings = data.get("builtin_settings", {})
        settings = {
            "display_name": name,
            "stage_durations_minutes": list(durations),
            "export_options": options,
        }
        if current.built_in:
            builtin_settings[template_id] = settings
        else:
            record = next((item for item in records if item.get("id") == template_id), None)
            if record is None:
                raise KeyError("找不到所选测试模板。")
            record.update(settings)
        self._write_index(
            legacy=legacy,
            templates=records,
            builtin_settings=builtin_settings,
            hidden_builtin_ids=data.get("hidden_builtin_ids", []),
        )
        return self.get(template_id)

    def import_template(self, source: Path | str, *, display_name: str | None = None, stage_durations_minutes=None, export_options=None) -> TestTemplate:
        source = Path(source).resolve()
        test_type, stage_names = self.inspect_template(source)
        legacy, data = self._read_index()
        name, durations, options = self._validate_settings(
            test_type,
            stage_names,
            source.stem if display_name is None else display_name,
            stage_durations_minutes,
            export_options,
        )
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        unique = uuid.uuid4().hex
        destination = self.storage_dir / f"{unique}.xlsx"
        shutil.copy2(source, destination)
        record = {
            "id": f"custom_{unique}",
            "test_type": test_type,
            "template_name": destination.name,
            "stage_names": stage_names,
            "display_name": name,
            "stage_durations_minutes": list(durations),
            "export_options": options,
        }
        records = data.get("templates", [])
        records.append(record)
        try:
            self._write_index(
                legacy=legacy,
                templates=records,
                builtin_settings=data.get("builtin_settings", {}),
                hidden_builtin_ids=data.get("hidden_builtin_ids", []),
            )
        except OSError:
            destination.unlink(missing_ok=True)
            raise
        return TestTemplate(
            record["id"], test_type, tuple(stage_names), destination, False,
            display_name=name, stage_durations_minutes=durations, export_options=options,
        )

    def delete_template(self, template_id: str) -> TestTemplate:
        template = self.get(template_id)
        legacy, data = self._read_index()
        records = data.get("templates", [])
        builtin_settings = data.get("builtin_settings", {})
        hidden_builtin_ids = list(data.get("hidden_builtin_ids", []))
        tombstone: Path | None = None
        path: Path | None = None
        if template.built_in:
            if template_id not in hidden_builtin_ids:
                hidden_builtin_ids.append(template_id)
        else:
            if not any(isinstance(item, dict) and item.get("id") == template_id for item in records):
                raise KeyError("找不到所选测试模板。")
            records = [
                item
                for item in records
                if not (isinstance(item, dict) and item.get("id") == template_id)
            ]
            path = template.path.resolve()
            storage_root = self.storage_dir.resolve()
            if path.is_relative_to(storage_root) and path.suffix.lower() == ".xlsx" and path.exists():
                tombstone = path.with_name(f"{path.stem}.{uuid.uuid4().hex}.delete")
                path.replace(tombstone)
        try:
            self._write_index(
                legacy=legacy,
                templates=records,
                builtin_settings=builtin_settings,
                hidden_builtin_ids=hidden_builtin_ids,
            )
        except OSError:
            if tombstone is not None and path is not None:
                tombstone.replace(path)
            raise
        if tombstone is not None:
            try:
                tombstone.unlink(missing_ok=True)
            except OSError:
                pass
        return template

    def has_hidden_builtins(self) -> bool:
        known_ids = {item["id"] for item in BUILTIN_TEMPLATES}
        hidden = self._read_index()[1].get("hidden_builtin_ids", [])
        return any(item_id in known_ids for item_id in hidden)

    def restore_builtin_templates(self) -> int:
        legacy, data = self._read_index()
        known_ids = {item["id"] for item in BUILTIN_TEMPLATES}
        hidden = [
            item_id
            for item_id in data.get("hidden_builtin_ids", [])
            if item_id in known_ids
        ]
        if not hidden:
            return 0
        self._write_index(
            legacy=legacy,
            templates=data.get("templates", []),
            builtin_settings=data.get("builtin_settings", {}),
            hidden_builtin_ids=[],
        )
        return len(set(hidden))

    @staticmethod
    def download_template(template: TestTemplate, destination: Path | str) -> Path:
        destination = Path(destination)
        if template.path.resolve() == destination.resolve():
            raise ValueError("下载位置不能覆盖当前正在使用的模板。")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(template.path, destination)
        return destination
