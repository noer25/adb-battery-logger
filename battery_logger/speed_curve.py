"""充电速度曲线：按 5 分钟节点从充电采样中提取“时间（分钟）—电量（%）”数据，并填充用户的 Excel 模板。

节点规则（软件界面曲线与导出 Excel 使用同一份数据）：
- 起点固定在开始充电时的电量（0 分钟）；
- 之后每 5 分钟取一个节点，记录该时刻的电量；
- 最后一段不足 5 分钟时，在充电结束（测试结束）时刻补一个终点。

Excel 导出以 assets/templates/充电曲线模板.xlsx（用户提供的模板）为底稿：
模板中 Sheet1 的 B3:B24 为“时间（分钟）”、F3:F24 为“电量”，内嵌一张平滑散点图
“（测试机型）充电速度曲线”。导出时写入节点数据，并把标题中的“（测试机型）”替换为设备型号。
节点超过模板 22 行容量时，完整节点表自动写到图表下方第 60 行起，图表引用同步扩展。
"""

import io
import math
import posixpath
import re
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape, quoteattr

from .paths import resource_path
from .session import CN_TIMEZONE

CURVE_INTERVAL_SECONDS = 300
SPEED_CURVE_TEMPLATE_NAME = "充电曲线模板.xlsx"
SPEED_CURVE_SHEET_TITLE = "充电速度曲线"
SPEED_CURVE_TITLE_PLACEHOLDER = "（测试机型）"
SPEED_CURVE_SHEET_NAME = "Sheet1"
DEFAULT_AXIS_STEP = 5.0

TEMPLATE_FIRST_ROW = 3
TEMPLATE_LAST_ROW = 24
TEMPLATE_MAX_POINTS = TEMPLATE_LAST_ROW - TEMPLATE_FIRST_ROW + 1
TEMPLATE_TIME_COLUMN = "B"
TEMPLATE_LEVEL_COLUMN = "F"
TEMPLATE_TIME_RANGE = f"Sheet1!${TEMPLATE_TIME_COLUMN}${TEMPLATE_FIRST_ROW}:${TEMPLATE_TIME_COLUMN}${TEMPLATE_LAST_ROW}"
TEMPLATE_LEVEL_RANGE = f"Sheet1!${TEMPLATE_LEVEL_COLUMN}${TEMPLATE_FIRST_ROW}:${TEMPLATE_LEVEL_COLUMN}${TEMPLATE_LAST_ROW}"
EXTENDED_HEADER_ROW = 59
EXTENDED_FIRST_ROW = 60


def parse_curve_time(value) -> Optional[float]:
    """把 ISO 字符串或带时区的 datetime 统一换算为北京时间戳（秒）。"""
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        value = value.isoformat()
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CN_TIMEZONE)
    return parsed.astimezone(CN_TIMEZONE).timestamp()


def _node_minutes(index: int, interval_minutes: float) -> float | int:
    minutes = round(index * interval_minutes, 3)
    return int(minutes) if float(minutes).is_integer() else minutes


def event_curve_nodes(
    samples: list[dict],
    start_time: str | None,
    start_level=None,
    end_time: str | None = None,
    end_level=None,
    interval_seconds: float = CURVE_INTERVAL_SECONDS,
) -> list[dict]:
    """返回一次充电事件的曲线节点：[{"minutes": float, "level": float, "final": bool}, ...]。

    level 为电量百分比数值（18 表示 18%）。某时刻的电量取该时刻之前最近一条充电采样
    （或结束时刻）的电量；早于开始时刻的采样不参与，避免混入上一段充电。
    """
    start_ts = parse_curve_time(start_time)
    end_ts = parse_curve_time(end_time) if end_time is not None else None
    observations: list[tuple[float, float]] = []
    for sample in samples:
        if start_ts is not None and not sample.get("charging"):
            continue
        level = sample.get("level")
        ts = parse_curve_time(sample.get("timestamp"))
        if level is None or ts is None:
            continue
        if start_ts is not None and ts < start_ts:
            continue
        observations.append((ts, float(level)))
    observations.sort(key=lambda item: item[0])
    if end_ts is not None and end_level is not None:
        observations.append((end_ts, float(end_level)))
        observations.sort(key=lambda item: item[0])
    if start_ts is None:
        if not observations:
            return []
        start_ts = observations[0][0]
    if start_level is not None:
        origin_level = float(start_level)
    else:
        origin_level = next((level for ts, level in observations if ts >= start_ts), None)
        if origin_level is None:
            return []
    if end_ts is not None:
        end_ts = max(end_ts, start_ts)
    elif observations:
        end_ts = max(start_ts, observations[-1][0])
    else:
        end_ts = start_ts
    interval_minutes = interval_seconds / 60
    duration = max(0.0, end_ts - start_ts)

    def level_at(target_ts: float) -> float:
        current = origin_level
        for ts, level in observations:
            if ts <= target_ts + 1e-6:
                current = level
            else:
                break
        return current

    nodes: list[dict] = [{"minutes": 0, "level": origin_level, "final": False}]
    index = 1
    while index * interval_seconds < duration - 1e-6:
        target = start_ts + index * interval_seconds
        nodes.append({"minutes": _node_minutes(index, interval_minutes), "level": level_at(target), "final": False})
        index += 1
    last_minutes = round(duration / 60, 3)
    last_minutes = int(last_minutes) if float(last_minutes).is_integer() else last_minutes
    end_level_value = float(end_level) if end_level is not None else level_at(end_ts)
    if duration > 0 or end_level is not None:
        nodes.append({"minutes": last_minutes, "level": end_level_value, "final": True})
    return nodes


def event_curve_for_session(session) -> list[dict]:
    """取当前（或最近一次）充电事件的曲线节点：进行中区间优先，其次最近结束的事件、未结束区间。"""
    samples = getattr(session, "samples", []) or []
    last = getattr(session, "last_sample", None)
    active = getattr(session, "active_event", None)
    if active is not None:
        end_time = last.get("timestamp") if last and last.get("charging") else active.get("start_time")
        end_level = last.get("level") if last and last.get("charging") else None
        return event_curve_nodes(samples, active.get("start_time"), active.get("start_level"), end_time, end_level)
    events = list(getattr(session, "events", []) or [])
    if events:
        event = events[-1]
        return event_curve_nodes(
            samples, event.get("start_time"), event.get("start_level"), event.get("end_time"), event.get("end_level")
        )
    resumable = getattr(session, "resumable_event", None)
    if resumable:
        end_time = last.get("timestamp") if last and last.get("charging") else None
        end_level = last.get("level") if last and last.get("charging") else None
        return event_curve_nodes(samples, resumable.get("start_time"), resumable.get("start_level"), end_time, end_level)
    return []


def format_curve_level(level: float) -> str:
    value = float(level)
    return f"{value:.0f}%" if value.is_integer() else f"{value:.1f}%"


def chart_axis_limits(nodes: list[dict], default_step: float = DEFAULT_AXIS_STEP) -> tuple[float, float]:
    """横轴刻度间隔与上限：间隔默认沿用模板的 5 分钟，时长过长时适当放大，上限覆盖最后一个节点。"""
    last_minute = max((float(node["minutes"]) for node in nodes), default=0.0)
    step = default_step
    while last_minute > step * 12:
        step += default_step
    upper = math.ceil(last_minute / step) * step if last_minute > 0 else step
    return step, max(float(upper), step)


def _format_number(value: float) -> str:
    value = float(value)
    if value.is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _node_ranges(node_count: int) -> tuple[str, str]:
    if node_count <= TEMPLATE_MAX_POINTS:
        return TEMPLATE_TIME_RANGE, TEMPLATE_LEVEL_RANGE
    last_row = EXTENDED_FIRST_ROW + node_count - 1
    time_range = f"Sheet1!${TEMPLATE_TIME_COLUMN}${EXTENDED_FIRST_ROW}:${TEMPLATE_TIME_COLUMN}${last_row}"
    level_range = f"Sheet1!${TEMPLATE_LEVEL_COLUMN}${EXTENDED_FIRST_ROW}:${TEMPLATE_LEVEL_COLUMN}${last_row}"
    return time_range, level_range


def _patch_sheet(xml: str, nodes: list[dict]) -> str:
    """把节点写入 B/F 列（分钟与电量小数），超出模板 22 行时写到图表下方的扩展区域。"""
    extended = len(nodes) > TEMPLATE_MAX_POINTS
    values: dict[str, Optional[float]] = {}
    for offset in range(TEMPLATE_MAX_POINTS):
        row = TEMPLATE_FIRST_ROW + offset
        if not extended and offset < len(nodes):
            node = nodes[offset]
            values[f"{TEMPLATE_TIME_COLUMN}{row}"] = float(node["minutes"])
            values[f"{TEMPLATE_LEVEL_COLUMN}{row}"] = float(node["level"]) / 100
        else:
            values[f"{TEMPLATE_TIME_COLUMN}{row}"] = None
            values[f"{TEMPLATE_LEVEL_COLUMN}{row}"] = None
    row_group = "|".join(str(item) for item in range(TEMPLATE_FIRST_ROW, TEMPLATE_LAST_ROW + 1))
    cell_pattern = re.compile(rf'<c r="([BF])({row_group})"([^>]*?)(?:/>|>.*?</c>)')
    found = cell_pattern.findall(xml)
    if len(found) != TEMPLATE_MAX_POINTS * 2:
        raise ValueError(
            f"充电曲线模板结构已变化：B/F 列数据区应为 {TEMPLATE_MAX_POINTS * 2} 个单元格，实际 {len(found)} 个"
        )

    def replace(match: re.Match) -> str:
        column, row, attrs = match.group(1), match.group(2), match.group(3)
        key = f"{column}{row}"
        value = values[key]
        if value is None:
            return f'<c r="{key}"{attrs}/>'
        return f'<c r="{key}"{attrs}><v>{_format_number(value)}</v></c>'

    xml = cell_pattern.sub(replace, xml)
    if extended:
        header_row = (
            f'<row r="{EXTENDED_HEADER_ROW}" ht="16.5" spans="2:6">'
            f'<c r="B{EXTENDED_HEADER_ROW}" s="2" t="s"><v>1</v></c>'
            f'<c r="F{EXTENDED_HEADER_ROW}" s="2" t="s"><v>2</v></c></row>'
        )
        body_rows = []
        for offset, node in enumerate(nodes):
            row = EXTENDED_FIRST_ROW + offset
            body_rows.append(
                f'<row r="{row}" ht="16.5" spans="2:6">'
                f'<c r="{TEMPLATE_TIME_COLUMN}{row}" s="5"><v>{_format_number(float(node["minutes"]))}</v></c>'
                f'<c r="{TEMPLATE_LEVEL_COLUMN}{row}" s="8"><v>{_format_number(float(node["level"]) / 100)}</v></c>'
                f'</row>'
            )
        last_row = EXTENDED_FIRST_ROW + len(nodes) - 1
        extra = header_row + "".join(body_rows)
        xml = xml.replace("</sheetData>", extra + "</sheetData>", 1)
        xml = re.sub(
            r'(<dimension\s+ref="[A-Z]+\d+:[A-Z]+)\d+(")',
            lambda m: f"{m.group(1)}{max(53, last_row)}{m.group(2)}",
            xml,
            count=1,
        )
    return xml


def _reorder_scaling(inner: str) -> str:
    orientation = re.search(r"<c:orientation[^>]*/>", inner)
    maximum = re.search(r"<c:max[^>]*/>", inner)
    minimum = re.search(r"<c:min[^>]*/>", inner)
    log = re.search(r"<c:logBase[^>]*/>", inner)
    parts = [item.group(0) for item in (log, orientation, maximum, minimum) if item]
    return "<c:scaling>" + "".join(parts) + "</c:scaling>"


def _fill_series_cache(series: str, nodes: list[dict]) -> str:
    count = len(nodes)
    time_range, level_range = _node_ranges(count)
    x_points = "".join(
        f'<c:pt idx="{index}"><c:v>{_format_number(node["minutes"])}</c:v></c:pt>' for index, node in enumerate(nodes)
    )
    y_points = "".join(
        f'<c:pt idx="{index}"><c:v>{_format_number(float(node["level"]) / 100)}</c:v></c:pt>'
        for index, node in enumerate(nodes)
    )
    series = series.replace('<c:tx><c:strRef><c:f>#REF!</c:f>', "<c:tx><c:strRef><c:f>Series</c:f>", 1)
    series = re.sub(r"<c:xVal>(.*?)</c:xVal>",
                    lambda m: "<c:xVal>" + _replace_cache(m.group(1), "General", time_range, count, x_points) + "</c:xVal>",
                    series, count=1, flags=re.S)
    series = re.sub(r"<c:yVal>(.*?)</c:yVal>",
                    lambda m: "<c:yVal>" + _replace_cache(m.group(1), "0%", level_range, count, y_points) + "</c:yVal>",
                    series, count=1, flags=re.S)
    return series


def _replace_cache(block: str, format_code: str, cell_range: str, count: int, points: str) -> str:
    block = re.sub(r"<c:f>[^<]*</c:f>", f"<c:f>{escape(cell_range)}</c:f>", block, count=1)
    replacement = (
        f'<c:numCache><c:formatCode>{format_code}</c:formatCode>'
        f'<c:ptCount val="{count}"/>{points}</c:numCache>'
    )
    if re.search(r"<c:numCache>.*?</c:numCache>", block, flags=re.S):
        return re.sub(r"<c:numCache>.*?</c:numCache>", lambda _: replacement, block, count=1, flags=re.S)
    return re.sub(r"</c:numRef>", lambda _: replacement + "</c:numRef>", block, count=1)


def _patch_chart(xml: str, nodes: list[dict], title: str) -> str:
    start = xml.index("<c:ser>")
    end = xml.index("</c:ser>", start) + len("</c:ser>")
    series = _fill_series_cache(xml[start:end], nodes)
    xml = xml[:start] + series + xml[end:]
    # 模板文件是柱状图模板改写而来：图表标题里残留的是柱状图标题文字，这里换成“<型号>充电速度曲线”。
    kept_title = False

    def replace_chart_title(match: re.Match) -> str:
        nonlocal kept_title
        if kept_title:
            return match.group(0)
        kept_title = True
        return match.group(1) + escape(title) + match.group(3)

    xml = re.sub(r"(<a:t>)([^<]*)(</a:t>)", replace_chart_title, xml, count=1, flags=re.S)
    # 散点图自带图例设置，隐藏图例避免出现空白的“系列 1”。
    xml = re.sub(r"<c:legend>.*?</c:legend>", "", xml, count=1, flags=re.S)
    step, upper = chart_axis_limits(nodes)
    for match in re.finditer(r'<c:valAx>(?:(?!</c:valAx>).)*?<c:axPos val="b"/>.*?</c:valAx>', xml, flags=re.S):
        block = match.group(0)
        scaling = re.search(r"<c:scaling>(.*?)</c:scaling>", block, flags=re.S).group(1)
        scaling = re.sub(r'<c:max val="[^"]*"/>', "", scaling)
        scaling = re.sub(r"(<c:orientation[^>]*/>)", rf'\1<c:max val="{_format_number(upper)}"/>', scaling, count=1)
        block = re.sub(r"<c:scaling>.*?</c:scaling>", lambda _: _reorder_scaling(scaling), block, count=1, flags=re.S)
        block = re.sub(r'<c:majorUnit val="[^"]*"/>', f'<c:majorUnit val="{_format_number(step)}"/>', block, count=1)
        xml = xml[:match.start()] + block + xml[match.end():]
        break
    return xml


def title_for(device_model: str) -> str:
    model = (device_model or "").strip()
    return f"{model}充电速度曲线" if model else "充电速度曲线"


def fill_speed_curve_template(
    template_path: Path | str,
    output_path: Path | str,
    nodes: list[dict],
    device_model: str = "",
) -> dict:
    """以模板为底稿写入曲线节点并另存到 output_path（不修改模板本身）。"""
    template_path = Path(template_path)
    output_path = Path(output_path)
    if not template_path.is_file():
        raise ValueError(f"找不到充电曲线模板：{template_path}")
    if output_path.resolve() == template_path.resolve():
        raise ValueError("导出目标不能覆盖充电曲线模板本身。")
    if not nodes:
        raise ValueError("没有可用于绘制充电速度曲线的节点。")
    title = title_for(device_model)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(f".{output_path.stem}.speed.tmp.xlsx")
    with zipfile.ZipFile(template_path, "r") as source, zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "xl/worksheets/sheet1.xml":
                data = _patch_sheet(data.decode("utf-8"), nodes).encode("utf-8")
            elif info.filename == "xl/charts/chart1.xml":
                data = _patch_chart(data.decode("utf-8"), nodes, title).encode("utf-8")
            target.writestr(info, data)
    temp_path.replace(output_path)
    return {"written": len(nodes), "title": title}


def speed_curve_template_path() -> Path:
    return resource_path("assets", "templates", SPEED_CURVE_TEMPLATE_NAME)


def build_speed_curve_workbook_bytes(
    nodes: list[dict],
    device_model: str = "",
    template_path: Path | str | None = None,
) -> tuple[bytes, str]:
    """生成只有一页（模板图表页，工作表名为“充电速度曲线”）的工作簿字节，用于合并进充电记录导出工作簿。"""
    source = Path(template_path) if template_path else speed_curve_template_path()
    with tempfile.TemporaryDirectory() as temp_dir:
        filled = Path(temp_dir) / "speed_curve.xlsx"
        fill_speed_curve_template(source, filled, nodes, device_model)
        buffer = io.BytesIO()
        with zipfile.ZipFile(filled, "r") as archive, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
            for name in archive.namelist():
                data = archive.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    text = data.decode("utf-8")
                    text = re.sub(r'\s+tabSelected="[^"]*"', "", text, count=1)
                    data = text.encode("utf-8")
                elif name == "xl/workbook.xml":
                    text = data.decode("utf-8")
                    text = text.replace(f'name="{SPEED_CURVE_SHEET_NAME}"', f'name="{SPEED_CURVE_SHEET_TITLE}"', 1)
                    data = text.encode("utf-8")
                elif name in ("xl/worksheets/sheet1.xml", "xl/charts/chart1.xml"):
                    text = data.decode("utf-8").replace(SPEED_CURVE_SHEET_NAME + "!", "'" + SPEED_CURVE_SHEET_TITLE + "'!")
                    data = text.encode("utf-8")
                out.writestr(name, data)
        buffer.seek(0)
        return buffer.getvalue(), SPEED_CURVE_SHEET_TITLE


REL_TYPE_PREFIX = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
_SAFE_PART = re.compile(r"^[A-Za-z0-9_./\-\[\]]+$")
_REL_ELEMENT = re.compile(r"<Relationship\b[^>]*?/>")


def _xml_attr(element: str, name: str) -> str:
    match = re.search(rf'\b{name}="([^"]*)"', element)
    return match.group(1) if match else ""


def _rels_base_dir(rels_name: str) -> str:
    """.rels 文件所在目录对应的源部件目录：xl/_rels/workbook.xml.rels → xl，_rels/.rels → 包根。"""
    folder = posixpath.dirname(rels_name)
    return posixpath.dirname(folder) if posixpath.basename(folder) == "_rels" else folder


def _resolve_target(rels_name: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(_rels_base_dir(rels_name), target))


def _relative_target(rels_name: str, target_part: str) -> str:
    return posixpath.relpath(target_part, _rels_base_dir(rels_name) or ".")


def _rels_path(part: str) -> str:
    return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")


def _next_index(names: set[str], pattern: str) -> int:
    compiled = re.compile(pattern)
    indexes = [int(match.group(1)) for name in names if (match := compiled.match(name))]
    return max(indexes, default=0) + 1


def _next_rel_id(rels_xml: str) -> str:
    indexes = [int(value) for value in re.findall(r'\bId="rId(\d+)"', rels_xml)]
    return f"rId{max(indexes, default=0) + 1}"


def _extract_payload(payload: bytes, title: str) -> dict:
    """把单页图页工作簿拆成 {工作表 xml, 样式 xml, 图表部件, 关系}，供合并进其他工作簿。"""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
        readable = {name: archive.read(name) for name in names if _SAFE_PART.match(name)}
    rels_name = "xl/_rels/workbook.xml.rels"
    rels = {}
    for element in _REL_ELEMENT.findall(readable[rels_name].decode("utf-8")):
        rels[_xml_attr(element, "Id")] = (
            _xml_attr(element, "Type").rsplit("/", 1)[-1],
            _resolve_target(rels_name, _xml_attr(element, "Target")),
        )
    workbook_xml = readable["xl/workbook.xml"].decode("utf-8")
    sheets = re.findall(r"<sheet\b[^>]*?/>", workbook_xml)
    if len(sheets) != 1:
        raise ValueError("充电速度曲线图页应只包含一个工作表。")
    sheet_part = rels[_xml_attr(sheets[0], "r:id")][1]
    shared_strings: list[str] = []
    if "xl/sharedStrings.xml" in readable:
        shared_strings = re.findall(r"<si>(.*?)</si>", readable["xl/sharedStrings.xml"].decode("utf-8"), flags=re.S)
    parts: dict[str, bytes] = {}
    sheet_rels = _rels_path(sheet_part)
    for element in _REL_ELEMENT.findall(readable[sheet_rels].decode("utf-8")):
        kind = _xml_attr(element, "Type").rsplit("/", 1)[-1]
        target = _resolve_target(sheet_rels, _xml_attr(element, "Target"))
        if kind not in ("drawing", "chart", "image"):
            continue
        parts[target] = readable[target]
        nested_rels = _rels_path(target)
        if nested_rels in readable:
            for nested in _REL_ELEMENT.findall(readable[nested_rels].decode("utf-8")):
                nested_target = _resolve_target(nested_rels, _xml_attr(nested, "Target"))
                parts[nested_target] = readable[nested_target]
        if nested_rels in readable:
            parts[nested_rels] = readable[nested_rels]
    parts[sheet_rels] = readable[sheet_rels]
    return {
        "sheet_part": sheet_part,
        "sheet_xml": readable[sheet_part].decode("utf-8"),
        "sheet_rels": readable[sheet_rels].decode("utf-8"),
        "parts": parts,
        "shared_strings": shared_strings,
        "title": title,
    }


def _inline_shared_strings(sheet_xml: str, shared_strings: list[str]) -> str:
    def replace(match: re.Match) -> str:
        ref, attrs, index = match.group(1), match.group(2), int(match.group(3))
        if not 0 <= index < len(shared_strings):
            raise ValueError("充电速度曲线模板的共享字符串索引超出范围。")
        attrs = re.sub(r'\s+t="[^"]*"', "", attrs)
        return f'<c r="{ref}"{attrs} t="inlineStr"><is>{shared_strings[index]}</is></c>'

    return re.sub(r'<c r="([A-Z]+\d+)"([^>]*?)><v>(\d+)</v></c>',
                  lambda m: replace(m) if ' t="s"' in m.group(2) else m.group(0), sheet_xml)


def _read_template_styles(payload: bytes) -> str | None:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        if "xl/styles.xml" not in archive.namelist():
            return None
        return archive.read("xl/styles.xml").decode("utf-8")


_STYLE_TAGS = {
    "numFmts": "numFmt",
    "fonts": "font",
    "fills": "fill",
    "borders": "border",
    "cellStyleXfs": "xf",
    "cellXfs": "xf",
}
_STYLE_SECTIONS = tuple(_STYLE_TAGS)
_ITEM_TAGS = {
    "numFmts": "numFmt",
    "fonts": "font",
    "fills": "fill",
    "borders": "border",
    "cellStyleXfs": "xf",
    "cellXfs": "xf",
    "dxfs": "dxf",
    "cellStyles": "cellStyle",
}


def _section_pattern(section: str) -> re.Pattern:
    """匹配 <fonts count="n">…</fonts> 或自闭合的 <numFmts count="0"/>。"""
    return re.compile(rf"<{section}\b([^>]*?)(?:/>|>(.*?)</{section}>)", flags=re.S)


def _style_section_items(styles_xml: str, section: str) -> list[str]:
    """返回某个样式节内的全部子元素 XML 片段（如 <fonts> 下的 <font> 列表）。"""
    match = _section_pattern(section).search(styles_xml)
    if not match or match.group(2) is None:
        return []
    return _split_items(match.group(2), _STYLE_TAGS[section])


def _split_items(body: str, tag: str) -> list[str]:
    return re.findall(rf"<{tag}\b[^>]*?(?:/>|>.*?</{tag}>)", body, flags=re.S)


def _append_section(styles_xml: str, section: str, items: list[str]) -> str:
    """把 items 追加到 styles_xml 的 section 末尾，并同步 count 属性。"""
    pattern = _section_pattern(section)
    match = pattern.search(styles_xml)
    if match is None:
        raise ValueError(f"工作簿样式缺少 {section} 节点，无法合并充电曲线样式。")
    existing = _split_items(match.group(2) or "", _STYLE_TAGS[section])
    total = len(existing) + len(items)
    attrs = re.sub(r'\bcount="\d+"', "", match.group(1)).rstrip()
    open_tag = f"<{section}{attrs} count=\"{total}\">"
    replacement = f"{open_tag}{''.join(existing)}{''.join(items)}</{section}>"
    return styles_xml[: match.start()] + replacement + styles_xml[match.end():]


def _remap_xf(item: str, maps: dict[str, dict[int, int]], builtin_fmts: set[int], numfmt_map: dict[int, int]) -> str:
    """把模板 xf 的子索引平移到基础样式表里对应的新索引。"""
    for attr, key in (("fontId", "fonts"), ("fillId", "fills"), ("borderId", "borders")):
        item = re.sub(
            rf'\b{attr}="(\d+)"',
            lambda m: f'{attr}="{maps[key].get(int(m.group(1)), int(m.group(1)))}"',
            item,
            count=1,
        )
    if "xfId" in item:
        item = re.sub(r'\bxfId="(\d+)"', lambda m: f'xfId="{maps["cellStyleXfs"].get(int(m.group(1)), int(m.group(1)))}"', item, count=1)
    match = re.search(r'\bnumFmtId="(\d+)"', item)
    if match:
        old_id = int(match.group(1))
        # 内置格式 id（0–163，如 9=0%）在两个工作簿里含义一致；只有自定义格式需要重新分配。
        if old_id in builtin_fmts:
            new_id = old_id
        else:
            new_id = numfmt_map.get(old_id, old_id)
        if new_id != old_id:
            item = item[: match.start(1)] + str(new_id) + item[match.end(1):]
            if "applyNumberFormat" not in item:
                item = re.sub(r"<xf\b", '<xf applyNumberFormat="1"', item, count=1)
    return item


def _merge_styles(base_xml: str, extra_xml: str) -> tuple[str, int]:
    """把 extra_xml（模板样式表）中的字体、填充、边框、格式和 cellXfs 追加进 base_xml（openpyxl 样式表）。

    返回 (合并后的 styles.xml, cellXfs 偏移量)：模板工作表单元格里的 s 索引需要加上该偏移才能指向追加后的 xf。
    numFmts 中与基础表同 formatCode 的复用原 id，其余自定义格式（id≥164）分配新的 id。
    """
    base_items = {section: _style_section_items(base_xml, section) for section in _STYLE_SECTIONS}
    extra_items = {section: _style_section_items(extra_xml, section) for section in _STYLE_SECTIONS}
    offsets = {section: len(base_items[section]) for section in ("fonts", "fills", "borders", "cellStyleXfs")}
    xf_offset = len(base_items["cellXfs"])
    maps = {
        section: {index: offsets[section] + index for index in range(len(extra_items[section]))}
        for section in offsets
    }

    base_numfmts = base_items["numFmts"]
    code_to_id = {_xml_attr(item, "formatCode"): int(_xml_attr(item, "numFmtId")) for item in base_numfmts}
    used_ids = {int(m.group(1)) for m in re.finditer(r'\bnumFmtId="(\d+)"', base_xml + extra_xml)}
    builtin_fmts = set(range(164))  # 0–163 为 Excel 内置格式（含 9=0%）
    next_id = max(used_ids | set(range(163, 164))) + 1
    numfmt_map: dict[int, int] = {}
    new_numfmts: list[str] = []
    for item in extra_items["numFmts"]:
        old_id = int(_xml_attr(item, "numFmtId"))
        code = _xml_attr(item, "formatCode")
        if old_id in builtin_fmts:
            numfmt_map[old_id] = old_id
            continue
        if code in code_to_id:
            numfmt_map[old_id] = code_to_id[code]
            continue
        code_to_id[code] = next_id
        numfmt_map[old_id] = next_id
        new_numfmts.append(re.sub(r'\bnumFmtId="\d+"', f'numFmtId="{next_id}"', item, count=1))
        next_id += 1

    result = base_xml
    if new_numfmts:
        result = _append_section(result, "numFmts", new_numfmts)
    for section in ("fonts", "fills", "borders"):
        if extra_items[section]:
            result = _append_section(result, section, extra_items[section])
    if extra_items["cellStyleXfs"]:
        remapped = []
        for item in extra_items["cellStyleXfs"]:
            for attr, key in (("fontId", "fonts"), ("fillId", "fills"), ("borderId", "borders")):
                item = re.sub(
                    rf'\b{attr}="(\d+)"',
                    lambda m: f'{attr}="{maps[key].get(int(m.group(1)), int(m.group(1)))}"',
                    item,
                    count=1,
                )
            match = re.search(r'\bnumFmtId="(\d+)"', item)
            if match:
                old_id = int(match.group(1))
                new_id = old_id if old_id in builtin_fmts else numfmt_map.get(old_id, old_id)
                if new_id != old_id:
                    item = item[: match.start(1)] + str(new_id) + item[match.end(1):]
            remapped.append(item)
        result = _append_section(result, "cellStyleXfs", remapped)
    if extra_items["cellXfs"]:
        remapped = [_remap_xf(item, maps, builtin_fmts, numfmt_map) for item in extra_items["cellXfs"]]
        result = _append_section(result, "cellXfs", remapped)
    return result, xf_offset


def _offset_sheet_style_indices(sheet_xml: str, offset: int) -> str:
    """把单元格上的 s="N" 样式索引统一加上 offset，指向合并后追加的 cellXfs。"""
    if offset == 0:
        return sheet_xml
    return re.sub(
        r'(<c\b[^>]*?\bs=")(\d+)(")',
        lambda m: f'{m.group(1)}{int(m.group(2)) + offset}{m.group(3)}',
        sheet_xml,
    )


def merge_template_workbooks(path: Path | str, payloads: list[bytes]) -> None:
    """把 build_speed_curve_workbook_bytes 生成的图页（工作表 + 原生图表）作为一个新工作表追加进已有 xlsx。

    openpyxl 不支持向工作簿注入外部工作表部件，因此在 openpyxl 保存之后于 zip 层面合并：
    追加工作表/绘图/图表 XML 及各自的 rels，扩展 workbook.xml 的 <sheets>、workbook.xml.rels 与 [Content_Types].xml。
    """
    if not payloads:
        return
    path = Path(path)
    with zipfile.ZipFile(path, "r") as archive:
        entries = {info.filename: archive.read(info.filename) for info in archive.infolist()}
    workbook_xml = entries["xl/workbook.xml"].decode("utf-8")
    workbook_rels = entries["xl/_rels/workbook.xml.rels"].decode("utf-8")
    content_types = entries["[Content_Types].xml"].decode("utf-8")
    template_styles = entries["xl/styles.xml"]
    style_offsets: list[int] = []
    for payload in payloads:
        styles = _read_template_styles(payload)
        if styles is None:
            style_offsets.append(0)
            continue
        merged, offset = _merge_styles(template_styles.decode("utf-8"), styles)
        template_styles = merged.encode("utf-8")
        style_offsets.append(offset)
    entries["xl/styles.xml"] = template_styles

    def topic(sheet_name: str) -> str:
        match = re.search(rf'<Override\b[^>]*?\bPartName="/{re.escape(sheet_name)}"[^>]*?/>', content_types)
        return _xml_attr(match.group(0), "ContentType") if match else ""

    for payload, style_offset in zip(payloads, style_offsets):
        data = _extract_payload(payload, SPEED_CURVE_SHEET_TITLE)
        old_sheet_part = data["sheet_part"]
        sheet_xml = _offset_sheet_style_indices(data["sheet_xml"], style_offset)
        if 't="s"' in sheet_xml:
            sheet_xml = _inline_shared_strings(sheet_xml, data["shared_strings"])
        sheet_xml = re.sub(r'\s(?:tabSelected|workbookViewId)="[^"]*"', "", sheet_xml)
        sheet_xml = re.sub(r'(<sheetView\b[^>]*?)(/?>)', r'\1 workbookViewId="0"\2', sheet_xml, count=1)
        parts = dict(data["parts"])
        parts[old_sheet_part] = sheet_xml.encode("utf-8")
        taken = set(entries) | set(parts)
        sheet_number = _next_index(taken, r"xl/worksheets/sheet(\d+)\.xml")
        renames = {old_sheet_part: f"xl/worksheets/sheet{sheet_number}.xml"}
        for old_part in sorted(parts):
            if old_part.endswith(".rels"):
                continue
            folder, base = posixpath.split(old_part)
            match = re.search(r"(\d+)\.xml$", base)
            if folder in ("xl/drawings", "xl/charts", "xl/media") and match:
                number = _next_index(taken | set(renames.values()), rf"{re.escape(folder)}/[^/]+?(\d+)\.[A-Za-z]+$")
                renames[old_part] = f"{folder}/{base[: match.start()]}{number}.xml"
        for old_part in list(renames):
            renames.setdefault(_rels_path(old_part), _rels_path(renames[old_part]))
        sheet_part = renames[old_sheet_part]
        # sheet1.xml.rels 不在 parts 中，但同样需要重建并改写到新工作表名。
        if _rels_path(old_sheet_part) not in renames:
            renames[_rels_path(old_sheet_part)] = _rels_path(sheet_part)
        parts.setdefault(_rels_path(old_sheet_part), data["sheet_rels"].encode("utf-8"))
        for old_rel, new_rel in renames.items():
            if not old_rel.endswith(".rels"):
                continue
            content = parts.get(old_rel, b"").decode("utf-8")
            if not content.strip():
                continue
            for old_target, new_target in renames.items():
                if old_target.endswith(".rels") or old_target not in parts:
                    continue
                content = content.replace(f'Target="{_relative_target(old_rel, old_target)}"',
                                          f'Target="{_relative_target(new_rel, new_target)}"')
                content = content.replace(f'Target="/{old_target}"', f'Target="/{new_target}"')
            parts[old_rel] = content.encode("utf-8")
        for old_part in list(parts):
            if old_part.endswith(".rels"):
                parts[old_part] = parts[old_part].decode("utf-8").replace(f'Target="{_relative_target(old_part, old_sheet_part)}"',
                                                                          f'Target="{_relative_target(old_part, sheet_part)}"', 1).encode("utf-8")
        for old_part, new_part in renames.items():
            if old_part not in parts:
                continue
            if old_part.endswith(".rels") and not parts[old_part].strip():
                continue
            entries[new_part] = parts[old_part]
            content_type = topic(old_part)
            if content_type and f'PartName="/{new_part}"' not in content_types:
                content_types = re.sub(
                    r"</Types>\s*$",
                    lambda _: f'<Override PartName="/{new_part}" ContentType="{content_type}"/></Types>',
                    content_types,
                    count=1,
                )

        sheet_id = max([int(value) for value in re.findall(r'<sheet\b[^>]*?\bsheetId="(\d+)"', workbook_xml)] or [0]) + 1
        rel_id = _next_rel_id(workbook_rels)
        used_titles = {_xml_attr(element, "name") for element in re.findall(r"<sheet\b[^>]*?/>", workbook_xml)}
        title = SPEED_CURVE_SHEET_TITLE
        suffix = 2
        while title in used_titles:
            title = f"{SPEED_CURVE_SHEET_TITLE}{suffix}"
            suffix += 1
        workbook_xml = re.sub(
            r"</sheets>",
            lambda _: f'<sheet name={quoteattr(title)} sheetId="{sheet_id}" state="visible" r:id="{rel_id}"/></sheets>',
            workbook_xml,
            count=1,
        )
        workbook_rels = workbook_rels.replace(
            "</Relationships>",
            f'<Relationship Id="{rel_id}" Type="{REL_TYPE_PREFIX}worksheet" Target="/{sheet_part}"/></Relationships>',
            1,
        )

    entries["xl/workbook.xml"] = workbook_xml.encode("utf-8")
    entries["xl/_rels/workbook.xml.rels"] = workbook_rels.encode("utf-8")
    entries["[Content_Types].xml"] = content_types.encode("utf-8")
    temp_path = path.with_name(f".{path.stem}.merge.tmp.xlsx")
    with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in entries.items():
            target.writestr(name, content)
    temp_path.replace(path)
