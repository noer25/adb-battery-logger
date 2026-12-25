from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

from .templates import (
    DEFAULT_EXPORT_OPTIONS,
    DEFAULT_STAGE_DURATION_MINUTES,
    EXPORT_OPTIONS,
    normalize_export_options,
    normalize_stage_durations,
)
from .ui_theme import icon, icon_label
from .ui_widgets import card_frame, field_label, section_label


class TemplateSettingsDialog(QDialog):
    """导入新模板和编辑已有模板时共用的设置表单。"""

    def __init__(self, stage_names, *, title: str, template=None, source_name: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(520)
        self.stage_names = list(stage_names)
        self.template = template
        self.result_data = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        heading = QHBoxLayout()
        heading.setSpacing(8)
        heading.addWidget(icon_label("sliders", "@accent", 16))
        title_label = QLabel(title)
        title_label.setObjectName("dialogTitle")
        heading.addWidget(title_label)
        sub = QLabel("TEMPLATE SETTINGS")
        sub.setObjectName("dialogSub")
        heading.addWidget(sub)
        heading.addStretch(1)
        layout.addLayout(heading)

        note_card, note_layout = card_frame()
        note_layout.setContentsMargins(14, 10, 14, 10)
        note_layout.setSpacing(4)
        if source_name is not None:
            source_label = QLabel(f"模板文件：{source_name}")
            source_label.setObjectName("cardTitle")
            source_label.setWordWrap(True)
            note_layout.addWidget(source_label)
        if template is not None:
            note = QLabel("设置仅保存到当前模板；重命名不会修改模板内的项目名称或工作表名称。")
        else:
            note = QLabel("请填写模板名称和各阶段持续时间，并选择导出内容。原模板文件不会被修改。")
        note.setObjectName("mutedText")
        note.setWordWrap(True)
        note_layout.addWidget(note)
        layout.addWidget(note_card)

        basic_card, basic_layout = card_frame()
        basic_layout.setContentsMargins(14, 12, 14, 12)
        basic_layout.setSpacing(6)
        basic_layout.addWidget(section_label("基本信息"))
        name_layout = QFormLayout()
        name_layout.setHorizontalSpacing(12)
        name_layout.setVerticalSpacing(8)
        name_layout.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.name_input = QLineEdit(template.display_name if template is not None else (source_name or ""))
        self.name_input.setPlaceholderText("请输入模板名称")
        name_layout.addRow(field_label("模板名称"), self.name_input)
        basic_layout.addLayout(name_layout)
        layout.addWidget(basic_card)

        duration_card, duration_layout = card_frame()
        duration_layout.setContentsMargins(14, 12, 14, 12)
        duration_layout.setSpacing(6)
        duration_layout.addWidget(section_label("阶段持续时间（整数分钟，1—1440）"))
        scroll = QScrollArea()
        scroll.setObjectName("dialogScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMinimumHeight(130)
        scroll.setMaximumHeight(220)
        duration_widget = QWidget()
        duration_widget.setObjectName("dialogScrollContent")
        duration_form = QFormLayout(duration_widget)
        duration_form.setContentsMargins(0, 0, 4, 0)
        duration_form.setHorizontalSpacing(12)
        duration_form.setVerticalSpacing(7)
        duration_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.duration_inputs = []
        for index, stage_name in enumerate(self.stage_names):
            if template is not None:
                default_minutes = template.stage_durations_minutes[index]
            else:
                default_minutes = DEFAULT_STAGE_DURATION_MINUTES
            input_widget = QLineEdit(str(default_minutes))
            input_widget.setObjectName(f"stage_duration_{index}")
            self.duration_inputs.append(input_widget)
            duration_form.addRow(field_label(f"{index + 1}. {stage_name}"), input_widget)
        scroll.setWidget(duration_widget)
        palette = scroll.palette()
        palette.setColor(QPalette.Window, QColor(0, 0, 0, 0))
        palette.setColor(QPalette.Base, QColor(0, 0, 0, 0))
        scroll.setPalette(palette)
        scroll.viewport().setAutoFillBackground(False)
        duration_widget.setAutoFillBackground(False)
        duration_layout.addWidget(scroll)
        layout.addWidget(duration_card)

        export_card, export_layout = card_frame()
        export_layout.setContentsMargins(14, 12, 14, 12)
        export_layout.setSpacing(8)
        export_layout.addWidget(section_label("导出 Excel 包含的信息"))
        self.export_checks = {}
        selected = (
            template.export_options
            if template is not None and template.export_options is not None
            else DEFAULT_EXPORT_OPTIONS
        )
        for key, label, description in EXPORT_OPTIONS:
            checkbox = QCheckBox(f"{label} — {description}")
            checkbox.setObjectName(f"export_{key}")
            checkbox.setChecked(bool(selected.get(key, True)))
            self.export_checks[key] = checkbox
            export_layout.addWidget(checkbox)
        layout.addWidget(export_card)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("ghostButton")
        self.cancel_button.setCursor(Qt.PointingHandCursor)
        self.ok_button = QPushButton("保存设置" if template is not None else "导入模板")
        self.ok_button.setObjectName("primaryButton")
        self.ok_button.setIcon(icon("check", "#FFFFFF", 13))
        self.ok_button.setCursor(Qt.PointingHandCursor)
        self.ok_button.setDefault(True)
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button.clicked.connect(self.submit)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        layout.addLayout(buttons)

    def submit(self) -> None:
        try:
            durations = normalize_stage_durations(
                [widget.text().strip() for widget in self.duration_inputs],
                len(self.stage_names),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "设置无效", str(exc))
            return
        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "设置无效", "模板名称不能为空。")
            return
        if any(ord(character) < 32 for character in name):
            QMessageBox.warning(self, "设置无效", "模板名称不能包含控制字符。")
            return
        try:
            options = normalize_export_options({
                key: checkbox.isChecked() for key, checkbox in self.export_checks.items()
            })
        except ValueError as exc:
            QMessageBox.warning(self, "设置无效", str(exc))
            return
        self.result_data = {
            "display_name": name,
            "stage_durations_minutes": durations,
            "export_options": options,
        }
        self.accept()
