from pathlib import Path

from openpyxl import load_workbook


path = Path("artifacts/3小时游戏续航_模拟验证.xlsx")
wb = load_workbook(path, data_only=True)
summary = wb["3小时游戏续航测试"]
info = wb["测试信息"]
expected = {
    "C12": 0.05,
    "D12": 0.95,
    "C13": 0.06,
    "D13": 0.89,
    "C14": 0.04,
    "D14": 0.85,
}
for cell, value in expected.items():
    actual = summary[cell].value
    assert abs(actual - value) < 1e-9, (cell, actual, value)
    print(f"{cell}={actual}")
assert info["B9"].value == 1
assert info["B10"].value == 0.85
assert info["B11"].value == 6
print(f"初始电量={info['B9'].value}，最终电量={info['B10'].value}，采样数={info['B11'].value}")
wb.close()

structure = load_workbook(path, data_only=False)
assert len(structure["3小时游戏续航测试"]._charts) == 1
assert len(structure["电量曲线"]._charts) == 1
structure.close()
print("数值独立核对通过，原柱状图与新增折线图均保留。")
