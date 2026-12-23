import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import load_workbook

from battery_logger.speed_curve import (
    SPEED_CURVE_SHEET_TITLE,
    build_speed_curve_workbook_bytes,
    chart_axis_limits,
    event_curve_nodes,
    fill_speed_curve_template,
    format_curve_level,
    merge_template_workbooks,
    speed_curve_template_path,
    title_for,
)

CN = timezone(timedelta(hours=8))


def _iso(minutes: float) -> str:
    return (datetime(2026, 8, 1, 10, 0, 0, tzinfo=CN) + timedelta(minutes=minutes)).isoformat()


def test_event_curve_nodes_uses_five_minute_nodes_and_final_partial_segment():
    samples = [
        {"timestamp": _iso(-3), "level": 5, "charging": True},   # 开始前采样应忽略
        {"timestamp": _iso(0), "level": 18, "charging": True},
        {"timestamp": _iso(4.9), "level": 28, "charging": True},
        {"timestamp": _iso(5.0), "level": 29, "charging": True},
        {"timestamp": _iso(9.8), "level": 36, "charging": True},
        {"timestamp": _iso(10.2), "level": 37, "charging": True},
        {"timestamp": _iso(12.5), "level": 95, "charging": False},  # 非充电中采样不参与曲线
    ]
    nodes = event_curve_nodes(samples, _iso(0), 18, _iso(12), 45)
    # 10 分钟节点取该时刻之前最近一条采样（9.8 分钟，36%）；12 分钟为结束时刻的结束电量。
    assert [(n["minutes"], n["level"]) for n in nodes] == [
        (0, 18.0), (5, 29.0), (10, 36.0), (12, 45.0),
    ]
    assert [n["final"] for n in nodes] == [False, False, False, True]


def test_event_curve_nodes_origin_is_fixed_at_start_level_and_ignores_prestart_samples():
    samples = [
        {"timestamp": _iso(-10), "level": 90, "charging": True},
        {"timestamp": _iso(0.5), "level": 21, "charging": True},
        {"timestamp": _iso(6), "level": 33, "charging": True},
    ]
    nodes = event_curve_nodes(samples, _iso(0), 20, _iso(7), 35)
    assert nodes[0] == {"minutes": 0, "level": 20.0, "final": False}
    assert nodes[1] == {"minutes": 5, "level": 21.0, "final": False}
    assert nodes[-1] == {"minutes": 7, "level": 35.0, "final": True}


def test_event_curve_nodes_without_end_uses_last_charging_sample():
    samples = [
        {"timestamp": _iso(0), "level": 50, "charging": True},
        {"timestamp": _iso(11), "level": 60, "charging": True},
        {"timestamp": _iso(15), "level": 61, "charging": False},
    ]
    nodes = event_curve_nodes(samples, _iso(0), 50, None, None)
    assert [(n["minutes"], n["level"]) for n in nodes] == [(0, 50.0), (5, 50.0), (10, 50.0), (11, 60.0)]
    assert nodes[-1]["final"] is True


def test_event_curve_nodes_exact_five_minute_end_not_duplicated():
    samples = [
        {"timestamp": _iso(0), "level": 10, "charging": True},
        {"timestamp": _iso(5), "level": 20, "charging": True},
        {"timestamp": _iso(10), "level": 30, "charging": True},
    ]
    nodes = event_curve_nodes(samples, _iso(0), 10, _iso(10), 30)
    assert [(n["minutes"], n["level"]) for n in nodes] == [(0, 10.0), (5, 20.0), (10, 30.0)]


def test_format_and_axis_limits():
    assert format_curve_level(18.0) == "18%"
    assert format_curve_level(18.5) == "18.5%"
    assert title_for("PMW110") == "PMW110充电速度曲线"
    assert title_for("  ") == "充电速度曲线"
    step, upper = chart_axis_limits([{"minutes": 0}, {"minutes": 58.095}])
    assert step == 5.0 and upper == 60.0
    step, upper = chart_axis_limits([{"minutes": 0}, {"minutes": 95}])
    assert step > 5.0 and upper >= 95


def _real_like_nodes():
    return [
        {"minutes": 0, "level": 18.0, "final": False},
        {"minutes": 5, "level": 29.0, "final": False},
        {"minutes": 58.095, "level": 95.0, "final": True},
    ]


def test_fill_speed_curve_template_writes_cells_and_keeps_template(tmp_path):
    template = speed_curve_template_path()
    before = template.read_bytes()
    output = tmp_path / "curve.xlsx"
    result = fill_speed_curve_template(template, output, _real_like_nodes(), "PMW110")
    assert result == {"written": 3, "title": "PMW110充电速度曲线"}
    assert template.read_bytes() == before

    with zipfile.ZipFile(output) as archive:
        chart_xml = archive.read("xl/charts/chart1.xml").decode("utf-8")
    assert "PMW110充电速度曲线" in chart_xml
    assert "<c:ptCount val=\"3\"/>" in chart_xml
    assert '<c:max val="60"/>' in chart_xml

    wb = load_workbook(output)
    ws = wb.active
    assert ws["B3"].value == 0
    assert ws["F3"].value == pytest.approx(0.18)
    assert ws["B4"].value == 5
    assert ws["F4"].value == pytest.approx(0.29)
    assert ws["B5"].value == pytest.approx(58.095)
    assert ws["F5"].value == pytest.approx(0.95)
    assert ws["B6"].value is None and ws["F6"].value is None
    assert ws["F3"].number_format == "0%"
    assert len(ws._charts) == 1
    assert ws._charts[0].x_axis.scaling.max == 60
    wb.close()


def test_merge_template_workbooks_appends_styled_sheet_and_chart(tmp_path):
    from openpyxl import Workbook

    nodes = _real_like_nodes()
    payload, sheet_title = build_speed_curve_workbook_bytes(nodes, "PMW110")
    assert sheet_title == SPEED_CURVE_SHEET_TITLE
    target = tmp_path / "book.xlsx"
    wb = Workbook()
    wb.active.title = "充电信息"
    wb.save(target)

    merge_template_workbooks(target, [payload])

    merged = load_workbook(target)
    assert merged.sheetnames == ["充电信息", SPEED_CURVE_SHEET_TITLE]
    ws = merged[SPEED_CURVE_SHEET_TITLE]
    assert ws["B2"].value == "时间" and ws["B2"].font.b
    assert ws["F2"].value == "电量"
    assert ws["F3"].value == pytest.approx(0.18)
    assert ws["F3"].number_format == "0%"
    assert ws["B5"].value == pytest.approx(58.095)
    assert ws["F5"].value == pytest.approx(0.95)
    assert len(ws._charts) == 1
    chart = ws._charts[0]
    assert type(chart).__name__ == "ScatterChart"
    assert chart.legend is None
    assert chart.x_axis.scaling.max == 60
    assert chart.x_axis.majorUnit == 5
    series = chart.series[0]
    assert series.xVal.numRef.numCache.ptCount == 3
    assert series.yVal.numRef.numCache.ptCount == 3
    merged.close()


def test_long_charging_curve_extends_beyond_template_rows(tmp_path):
    template = speed_curve_template_path()
    before = template.read_bytes()
    nodes = [
        {"minutes": index * 5, "level": min(100.0, 20.0 + index * 3), "final": False}
        for index in range(24)
    ]
    nodes.append({"minutes": 120.5, "level": 92.5, "final": True})

    direct = tmp_path / "long_direct.xlsx"
    fill_speed_curve_template(template, direct, nodes, "PMW110")
    assert template.read_bytes() == before

    payload, _ = build_speed_curve_workbook_bytes(nodes, "PMW110")
    target = tmp_path / "book_long.xlsx"
    wb = __import__("openpyxl").Workbook()
    wb.active.title = "充电信息"
    wb.save(target)
    wb.close()
    merge_template_workbooks(target, [payload])

    merged = load_workbook(target)
    assert merged.sheetnames == ["充电信息", SPEED_CURVE_SHEET_TITLE]
    ws = merged[SPEED_CURVE_SHEET_TITLE]
    assert ws["B59"].value == "时间" and ws["F59"].value == "电量"
    for idx, node in enumerate(nodes):
        row = 60 + idx
        assert ws[f"B{row}"].value == pytest.approx(node["minutes"])
        assert ws[f"F{row}"].value == pytest.approx(node["level"] / 100)
        assert ws[f"F{row}"].number_format == "0%"
    last_row = 60 + len(nodes) - 1
    assert ws[f"B{last_row + 1}"].value is None
    for row in range(3, 25):
        assert ws[f"B{row}"].value is None and ws[f"F{row}"].value is None

    chart = ws._charts[0]
    series = chart.series[0]
    assert series.xVal.numRef.f.endswith(f"$B$60:$B${last_row}")
    assert series.yVal.numRef.f.endswith(f"$F$60:$F${last_row}")
    assert series.xVal.numRef.numCache.ptCount == len(nodes)
    assert series.yVal.numRef.numCache.ptCount == len(nodes)
    merged.close()

    direct_wb = load_workbook(direct)
    direct_ws = direct_wb.active
    assert direct_ws["B60"].value == 0
    assert direct_ws[f"B{last_row}"].value == pytest.approx(120.5)
    direct_wb.close()
