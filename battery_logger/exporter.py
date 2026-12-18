from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .templates import normalize_export_options


RAW_HEADERS = [
    "序号",
    "时间",
    "总经过秒",
    "阶段序号",
    "测试项目",
    "阶段经过秒",
    "电量",
    "电压 (mV)",
    "温度 (°C)",
    "充放电状态",
    "电源连接",
    "健康状态",
    "电池技术",
    "电荷计数 (µAh)",
]


def _excel_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None)


def _style_header(ws, row: int, start_col: int, end_col: int) -> None:
    fill = PatternFill("solid", fgColor="182347")
    for col in range(start_col, end_col + 1):
        cell = ws.cell(row=row, column=col)
        cell.fill = fill
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")


def _replace_chart_title(chart, device_model: str) -> None:
    try:
        paragraphs = chart.title.tx.rich.p
        for paragraph in paragraphs:
            for run in paragraph.r or []:
                if run.t:
                    run.t = run.t.replace("（测试机型名称）", f"{device_model} ")
    except (AttributeError, TypeError):
        # 无法识别标题结构时保留原图表，不影响原始数据导出。
        pass


def export_session(session, output_path: Path | str, template_path: Path | str) -> Path:
    output_path = Path(output_path)
    template_path = Path(template_path)
    if output_path.resolve() == template_path.resolve():
        raise ValueError("导出文件不能覆盖原始模板，请另选文件名。")
    if not session.samples:
        raise ValueError("没有有效采样，无法生成 Excel。")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not template_path.is_file():
        raise ValueError(f"找不到模板文件：{template_path}")
    options = normalize_export_options(getattr(session, "export_options", None))
    wb = load_workbook(template_path)
    if session.test_type not in wb.sheetnames:
        wb.close()
        raise ValueError(
            f"模板中找不到名为“{session.test_type}”的工作表，请确认测试模板未被修改。"
        )
    summary_ws = wb[session.test_type]
    # 范例模板在顶部说明和阶段下方使用 B:D 合并单元格，导出需要写入这些列，先解除模板合并再备份文字。
    for merged_range in list(summary_ws.merged_cells.ranges):
        if merged_range.min_col <= 4 and merged_range.max_row >= 2:
            summary_ws.unmerge_cells(str(merged_range))
    want_info = options["test_info"] or options["top_summary"]
    info_ws = wb.create_sheet("测试信息") if want_info else None
    raw_ws = wb.create_sheet("采集明细") if options["raw_samples"] or options["battery_curve"] else None
    chart_ws = wb.create_sheet("电量曲线") if options["battery_curve"] else None
    display_name = getattr(session, "template_display_name", session.test_type)

    last_raw_row = len(session.samples) + 1

    if info_ws is not None:
        # 测试信息：输入值与公式分开，后续修改原始数据时汇总可以自动更新。
        info_ws["A1"] = "ADB 电量记录仪｜测试信息"
        info_ws["A1"].font = Font(size=16, bold=True, color="182347")
        metadata = [
            (3, "设备型号", session.device_model),
            (4, "测试类型", display_name),
            (5, "测试人", session.tester),
            (6, "开始时间", _excel_datetime(session.started_at.isoformat())),
            (7, "结束时间", _excel_datetime(session.ended_at.isoformat()) if session.ended_at else None),
        ]
        for row, label, value in metadata:
            info_ws.cell(row=row, column=1, value=label)
            info_ws.cell(row=row, column=2, value=value)
        info_ws["B6"].number_format = "yyyy-mm-dd hh:mm:ss"
        info_ws["B7"].number_format = "yyyy-mm-dd hh:mm:ss"
        info_ws["A8"] = "测试时长"
        info_ws["B8"] = '=IF(OR(B6="",B7=""),"",B7-B6)'
        info_ws["B8"].number_format = "[h]:mm:ss"
        info_ws["A9"] = "初始电量"
        info_ws["A10"] = "最终电量"
        info_ws["A11"] = "有效采样数"
        if raw_ws is not None:
            info_ws["B9"] = "='采集明细'!G2"
            info_ws["B10"] = f"='采集明细'!G{last_raw_row}"
            info_ws["B11"] = f"=COUNT('采集明细'!$A$2:$A${last_raw_row})"
        else:
            info_ws["B9"] = session.samples[0].get("level", 0) / (session.samples[0].get("scale") or 100) if session.samples[0].get("level") is not None else None
            info_ws["B10"] = session.samples[-1].get("level", 0) / (session.samples[-1].get("scale") or 100) if session.samples[-1].get("level") is not None else None
            info_ws["B11"] = len(session.samples)
        info_ws["A12"] = "原始备份目录"
        info_ws["B12"] = str(session.directory) if options["raw_backup_path"] else ""
        info_ws["B9"].number_format = "0%"
        info_ws["B10"].number_format = "0%"

    # 原模板顶部信息区。
    if options["top_summary"]:
        if options["test_info"] and info_ws is not None:
            top_info = [
                (2, "测试机型", "='测试信息'!B3", "General"),
                (3, "测试类型", "='测试信息'!B4", "General"),
                (4, "测试人", "='测试信息'!B5", "General"),
                (5, "开始时间", "='测试信息'!B6", "yyyy-mm-dd hh:mm:ss"),
                (6, "结束时间", "='测试信息'!B7", "yyyy-mm-dd hh:mm:ss"),
                (7, "测试时长", "='测试信息'!B8", "[h]:mm:ss"),
                (8, "初始电量", "='测试信息'!B9", "0%"),
                (9, "最终电量", "='测试信息'!B10", "0%"),
            ]
        else:
            started = _excel_datetime(session.started_at.isoformat())
            ended = _excel_datetime(session.ended_at.isoformat()) if session.ended_at else None
            first = session.samples[0]
            last = session.samples[-1]
            first_level = first.get("level") / (first.get("scale") or 100) if first.get("level") is not None else None
            last_level = last.get("level") / (last.get("scale") or 100) if last.get("level") is not None else None
            top_info = [
                (2, "测试机型", session.device_model, "General"),
                (3, "测试类型", display_name, "General"),
                (4, "测试人", session.tester, "General"),
                (5, "开始时间", started, "yyyy-mm-dd hh:mm:ss"),
                (6, "结束时间", ended, "yyyy-mm-dd hh:mm:ss"),
                (7, "测试时长", ended - started if ended and started else "", "[h]:mm:ss"),
                (8, "初始电量", first_level, "0%"),
                (9, "最终电量", last_level, "0%"),
            ]
        for row, label, formula, number_format in top_info:
            summary_ws.cell(row=row, column=2, value=label)
            summary_ws.cell(row=row, column=3, value=formula)
            summary_ws.cell(row=row, column=3).number_format = number_format

    if raw_ws is not None:
        # 原始采样记录。
        raw_ws.append(RAW_HEADERS)
        for index, sample in enumerate(session.samples, 1):
            scale = sample.get("scale") or 100
            level = sample.get("level")
            raw_ws.append([
                index,
                _excel_datetime(sample["timestamp"]),
                sample.get("elapsed_seconds"),
                sample.get("stage_index", 0) + 1,
                sample.get("stage_name", ""),
                sample.get("stage_elapsed_seconds"),
                level / scale if level is not None and scale else None,
                sample.get("voltage_mv"),
                sample.get("temperature_c"),
                sample.get("status"),
                sample.get("plugged"),
                sample.get("health"),
                sample.get("technology"),
                sample.get("charge_counter_uah"),
            ])
        for cell in raw_ws["B"][1:]:
            cell.number_format = "yyyy-mm-dd hh:mm:ss"
        for cell in raw_ws["G"][1:]:
            cell.number_format = "0%"
        raw_ws.freeze_panes = "A2"
        raw_ws.auto_filter.ref = f"A1:N{last_raw_row}"
        _style_header(raw_ws, 1, 1, len(RAW_HEADERS))
        raw_widths = [9, 21, 13, 11, 30, 14, 11, 13, 12, 15, 17, 15, 15, 18]
        for index, width in enumerate(raw_widths, 1):
            raw_ws.column_dimensions[get_column_letter(index)].width = width
        raw_ws.sheet_view.showGridLines = False

    stage_header_row = 15
    results_by_index = {result["stage_index"]: result for result in session.stage_results}
    stage_values = {}
    for stage_index in range(len(session.stage_names)):
        result = results_by_index.get(stage_index)
        if not result:
            continue
        start_level = session.samples[result["start_sample_index"]].get("level")
        end_level = session.samples[result["end_sample_index"]].get("level")
        start_scale = session.samples[result["start_sample_index"]].get("scale") or 100
        end_scale = session.samples[result["end_sample_index"]].get("scale") or 100
        start_value = start_level / start_scale if start_level is not None else None
        end_value = end_level / end_scale if end_level is not None else None
        consumed_value = None
        if start_value is not None and end_value is not None:
            consumed_value = start_value - end_value
        stage_values[stage_index] = (consumed_value, end_value)

    if info_ws is not None:
        # 阶段汇总只引用原始采样单元格，消耗与剩余电量均由 Excel 公式计算。
        stage_headers = ["阶段", "测试项目", "开始电量", "结束电量", "消耗电量", "开始时间", "结束时间", "状态", "原始数据行"]
        for col, value in enumerate(stage_headers, 1):
            info_ws.cell(row=stage_header_row, column=col, value=value)
        _style_header(info_ws, stage_header_row, 1, len(stage_headers))
        for stage_index, stage_name in enumerate(session.stage_names):
            row = stage_header_row + 1 + stage_index
            result = results_by_index.get(stage_index)
            info_ws.cell(row=row, column=1, value=stage_index + 1)
            info_ws.cell(row=row, column=2, value=stage_name)
            if result:
                start_row = result["start_sample_index"] + 2
                end_row = result["end_sample_index"] + 2
                if raw_ws is not None:
                    info_ws.cell(row=row, column=3, value=f"='采集明细'!G{start_row}")
                    info_ws.cell(row=row, column=4, value=f"='采集明细'!G{end_row}")
                    info_ws.cell(row=row, column=5, value=f'=IF(OR(C{row}="",D{row}=""),"",C{row}-D{row})')
                    info_ws.cell(row=row, column=6, value=f"='采集明细'!B{start_row}")
                    info_ws.cell(row=row, column=7, value=f"='采集明细'!B{end_row}")
                    info_ws.cell(row=row, column=9, value=f"{start_row}—{end_row}")
                else:
                    start_level = session.samples[result["start_sample_index"]].get("level")
                    end_level = session.samples[result["end_sample_index"]].get("level")
                    start_scale = session.samples[result["start_sample_index"]].get("scale") or 100
                    end_scale = session.samples[result["end_sample_index"]].get("scale") or 100
                    start_value = start_level / start_scale if start_level is not None else None
                    consumed_value, end_value = stage_values[stage_index]
                    info_ws.cell(row=row, column=3, value=start_value)
                    info_ws.cell(row=row, column=4, value=end_value)
                    info_ws.cell(row=row, column=5, value=consumed_value)
                    info_ws.cell(row=row, column=6, value=_excel_datetime(result.get("started_at")))
                    info_ws.cell(row=row, column=7, value=_excel_datetime(result.get("ended_at")))
                info_ws.cell(row=row, column=8, value="已完成" if result["completed"] else "提前结束")
            else:
                info_ws.cell(row=row, column=3, value=None)
                info_ws.cell(row=row, column=4, value=None)
                info_ws.cell(row=row, column=5, value=None)
                info_ws.cell(row=row, column=6, value=None)
                info_ws.cell(row=row, column=7, value=None)
                info_ws.cell(row=row, column=8, value="未开始")
                info_ws.cell(row=row, column=9, value="")
            for col in (3, 4, 5):
                info_ws.cell(row=row, column=col).number_format = "0%"
            for col in (6, 7):
                info_ws.cell(row=row, column=col).number_format = "yyyy-mm-dd hh:mm:ss"

    for stage_index in range(len(session.stage_names)):
        summary_row = 12 + stage_index
        result = results_by_index.get(stage_index)
        if result and options["test_info"] and raw_ws is not None:
            summary_ws.cell(row=summary_row, column=3, value=f"='测试信息'!E{stage_header_row + 1 + stage_index}")
            summary_ws.cell(row=summary_row, column=4, value=f"='测试信息'!D{stage_header_row + 1 + stage_index}")
        elif result:
            consumed, end_value = stage_values[stage_index]
            summary_ws.cell(row=summary_row, column=3, value=consumed)
            summary_ws.cell(row=summary_row, column=4, value=end_value)
        else:
            summary_ws.cell(row=summary_row, column=3, value=None)
            summary_ws.cell(row=summary_row, column=4, value=None)
        summary_ws.cell(row=summary_row, column=3).number_format = "0%"
        summary_ws.cell(row=summary_row, column=4).number_format = "0%"

    # 范例模板在阶段行下方带有说明文字和合并单元格，导出时只清理位于 B—D 列的模板示例文字，避免把说明带入结果。
    below_first_row = 12 + len(session.stage_names)
    for row in summary_ws.iter_rows(min_row=below_first_row, min_col=2, max_col=4):
        for cell in row:
            if type(cell).__name__ == "Cell" and isinstance(cell.value, str):
                cell.value = None

    if chart_ws is not None and raw_ws is not None:
        # 新增连续采样折线图，保留模板原有项目柱状图。
        line_chart = LineChart()
        line_chart.title = f"{session.device_model} {display_name}｜连续电量曲线"
        line_chart.style = 13
        line_chart.y_axis.title = "电量"
        line_chart.x_axis.title = "总经过时间（秒）"
        line_chart.y_axis.numFmt = "0%"
        line_chart.y_axis.scaling.min = 0
        line_chart.y_axis.scaling.max = 1
        line_chart.height = 14
        line_chart.width = 27
        data = Reference(raw_ws, min_col=7, min_row=1, max_row=last_raw_row)
        categories = Reference(raw_ws, min_col=3, min_row=2, max_row=last_raw_row)
        line_chart.add_data(data, titles_from_data=True)
        line_chart.set_categories(categories)
        line_chart.legend = None
        chart_ws.add_chart(line_chart, "A1")
        chart_ws.sheet_view.showGridLines = False

    if options["template_chart"]:
        # 内置模板图表引用主工作表阶段行；关闭测试信息时阶段汇总仍写入固定数值，关闭采集明细时也不依赖明细表。
        for chart in summary_ws._charts:
            _replace_chart_title(chart, session.device_model)
    else:
        summary_ws._charts = []

    if info_ws is not None:
        info_ws.column_dimensions["A"].width = 18
        info_ws.column_dimensions["B"].width = 34
        for col in range(3, 10):
            info_ws.column_dimensions[get_column_letter(col)].width = 21
        info_ws.freeze_panes = "A15"
        info_ws.sheet_view.showGridLines = False
    summary_ws.sheet_view.showGridLines = False

    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True
    wb.calculation.forceFullCalc = True
    temp_path = output_path.with_name(f".{output_path.stem}.tmp.xlsx")
    wb.save(temp_path)
    wb.close()
    temp_path.replace(output_path)

    check = load_workbook(output_path, data_only=False)
    assert session.test_type in check.sheetnames
    if chart_ws is not None:
        assert len(check["电量曲线"]._charts) == 1
        assert check["电量曲线"]._charts[0].series
    check.close()
    return output_path
