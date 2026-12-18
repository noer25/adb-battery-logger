from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .templates import (
    DEFAULT_EXPORT_OPTIONS,
    DEFAULT_STAGE_DURATION_MINUTES,
    EXPORT_OPTIONS,
    normalize_export_options,
    normalize_stage_durations,
)


class TemplateSettingsDialog(QDialog):
    """导入新模板和编辑已有模板时共用的设置表单。"""

    def __init__(self, stage_names, *, title: str, template=None, source_name: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(490)
        self.stage_names = list(stage_names)
        self.template = template
        self.result_data = None
        layout = QVBoxLayout(self)

        if source_name is not None:
            source_label = QLabel(f"模板文件：{source_name}")
            source_label.setWordWrap(True)
            layout.addWidget(source_label)
        if template is not None:
            note = QLabel("设置仅保存到当前模板；重命名不会修改模板内的项目名称或工作表名称。")
            note.setWordWrap(True)
            layout.addWidget(note)
        else:
            note = QLabel("请填写模板名称和各阶段持续时间，并选择导出内容。原模板文件不会被修改。")
            note.setWordWrap(True)
            layout.addWidget(note)

        name_layout = QFormLayout()
        self.name_input = QLineEdit(template.display_name if template is not None else (source_name or ""))
        self.name_input.setPlaceholderText("请输入模板名称")
        name_layout.addRow("模板名称", self.name_input)
        layout.addLayout(name_layout)

        duration_title = QLabel("每个测试阶段的持续时间（整数分钟，1—1440）")
        layout.addWidget(duration_title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(140)
        scroll.setMaximumHeight(240)
        duration_widget = QWidget()
        duration_form = QFormLayout(duration_widget)
        self.duration_inputs = []
        for index, stage_name in enumerate(self.stage_names):
            if template is not None:
                default_minutes = template.stage_durations_minutes[index]
            else:
                default_minutes = DEFAULT_STAGE_DURATION_MINUTES
            input_widget = QLineEdit(str(default_minutes))
            input_widget.setObjectName(f"stage_duration_{index}")
            self.duration_inputs.append(input_widget)
            duration_form.addRow(f"{index + 1}. {stage_name}（分钟）", input_widget)
        scroll.setWidget(duration_widget)
        layout.addWidget(scroll)

        export_title = QLabel("导出 Excel 包含的信息")
        layout.addWidget(export_title)
        export_form = QVBoxLayout()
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
            export_form.addWidget(checkbox)
        layout.addLayout(export_form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.ok_button = QPushButton("保存设置" if template is not None else "导入模板")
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
