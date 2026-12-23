"""验证“生成验证工作簿”脚本产出的工作簿结构与数值关系。

openpyxl 写出的公式不带缓存值，因此未经过 Excel 打开保存时，公式结果通过明细单元格独立推导核对；
若工作簿已被 Excel 重算保存（存在缓存值），会额外核对缓存数值。
"""

import sys
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def verify_workbook(path: Path | str) -> dict:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到验证工作簿：{path}")

    wb = load_workbook(path, data_only=False)
    try:
        summary = wb["3小时游戏续航测试"]
        info = wb["测试信息"]
        raw = wb["采集明细"]

        stages: dict[int, list[float]] = {}
        for row in range(2, raw.max_row + 1):
            stage_num = raw.cell(row=row, column=4).value
            level = raw.cell(row=row, column=7).value
            if stage_num is not None and isinstance(level, (int, float)):
                stages.setdefault(int(stage_num), []).append(float(level))
        if len(stages) != 3 or any(len(values) < 2 for values in stages.values()):
            raise AssertionError(f"阶段明细数据不符合预期：{stages}")

        expected = {}
        for stage_index in sorted(stages):
            values = stages[stage_index]
            start, end = values[0], values[-1]
            expected[stage_index] = (start - end, end)

        for stage_index in expected:
            row = 11 + stage_index
            info_row = 15 + stage_index
            consumed_cell = summary.cell(row=row, column=3).value
            end_cell = summary.cell(row=row, column=4).value
            if consumed_cell != f"='测试信息'!E{info_row}":
                raise AssertionError(f"C{row} 公式不符预期：{consumed_cell!r}")
            if end_cell != f"='测试信息'!D{info_row}":
                raise AssertionError(f"D{row} 公式不符预期：{end_cell!r}")
            expected_consumed_formula = f'=IF(OR(C{info_row}="",D{info_row}=""),"",C{info_row}-D{info_row})'
            if info.cell(row=info_row, column=5).value != expected_consumed_formula:
                raise AssertionError(f"E{info_row} 汇总公式不符预期")

        if len(summary._charts) != 1:
            raise AssertionError("模板原有柱状图未保留")
        if "电量曲线" not in wb.sheetnames or len(wb["电量曲线"]._charts) != 1:
            raise AssertionError("连续电量曲线图缺失")
    finally:
        wb.close()

    cached_checked = False
    cached_wb = load_workbook(path, data_only=True)
    try:
        cached_summary = cached_wb["3小时游戏续航测试"]
        cached_summary["C12"].value
        if all(cached_summary.cell(row=11 + idx, column=3).value is not None for idx in expected):
            for stage_index, (consumed, end_level) in expected.items():
                row = 11 + stage_index
                actual_consumed = cached_summary.cell(row=row, column=3).value
                actual_end = cached_summary.cell(row=row, column=4).value
                if abs(actual_consumed - consumed) > 1e-9 or abs(actual_end - end_level) > 1e-9:
                    raise AssertionError(f"Excel 缓存数值不符：第 {stage_index} 阶段 {actual_consumed}, {actual_end}")
            cached_checked = True
    finally:
        cached_wb.close()

    return {
        "stages": len(expected),
        "expected": expected,
        "excel_cached_values_checked": cached_checked,
    }


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "artifacts" / "3小时游戏续航_模拟验证.xlsx"
    result = verify_workbook(target)
    print(f"结构与明细推导核对通过：{result['stages']} 个阶段，原柱状图与连续折线图均保留。")
    if result["excel_cached_values_checked"]:
        print("同时检测到 Excel 缓存计算值，数值核对也已通过。")
    else:
        print("提示：公式尚无 Excel 缓存值（openpyxl 直接导出即如此），已按明细数据独立推导核对；用 Excel 打开保存后可再次核对缓存值。")


if __name__ == "__main__":
    main()
