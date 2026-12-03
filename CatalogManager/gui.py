from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from .catalog import Catalog
from .metadata import preferred_display_name
from .models import NewPackageConfig, ScanResult
from .publisher import apply_changes, save_enriched_catalog
from .validator import save_validation_report, validate_install


STATUS_TEXT = {
    "duplicate": "重复文件",
    "update": "可更新",
    "same_version_repack": "同版本重打包",
    "downgrade": "疑似降级",
    "uncertain": "疑似已有软件",
    "new": "新增软件",
}


def runtime_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def default_production_dir(base_dir: Path) -> Path:
    candidates = (
        base_dir / "AudioDeployTool",
        base_dir.parent / "AudioDeployTool",
        base_dir,
    )
    for candidate in candidates:
        if (candidate / "packages.csv").is_file():
            return candidate
    return base_dir.parent / "AudioDeployTool"


class BasicInfoPage(QWizardPage):
    def __init__(self, name_edit: QLineEdit):
        super().__init__()
        self.name_edit = name_edit
        self.name_edit.textChanged.connect(self.completeChanged)

    def isComplete(self) -> bool:
        return bool(self.name_edit.text().strip())


class NewPackageDialog(QWizard):
    def __init__(
        self,
        result: ScanResult,
        catalog: Catalog,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.catalog = catalog
        self.result = result
        self._recommended_args = ""
        self.setWindowTitle("新增软件配置")
        self.setMinimumSize(680, 520)
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)

        metadata = result.incoming
        self.name_edit = QLineEdit(
            preferred_display_name(metadata.product_name, metadata.filename)
        )
        self.vendor_edit = QLineEdit(metadata.vendor)
        self.version_edit = QLineEdit(metadata.version)
        self.category_combo = QComboBox()
        self.category_combo.addItems(["SOFTWARE", "DAW", "PLUGIN", "DRIVER"])
        self.subfolder_edit = QLineEdit()
        self.args_edit = QLineEdit()
        self.absolute_edit = QLineEdit()
        self.registry_edit = QLineEdit(metadata.product_name)
        self.vst_file_edit = QLineEdit()
        self.vst_format_combo = QComboBox()
        self.vst_format_combo.addItems(["", "vst3_x64", "vst2_x64", "aax"])
        self.help_edit = QLineEdit()
        self.args_hint = QLabel()
        self.args_hint.setWordWrap(True)
        self.installer_type_label = QLabel()
        self.validation_output = QTextEdit()
        self.validation_output.setReadOnly(True)
        self.validation_output.setPlaceholderText("尚未执行静默安装验证。")
        recommend_button = QPushButton("按同厂牌重新推荐")
        recommend_button.clicked.connect(self._apply_silent_args_recommendation)
        validate_button = QPushButton("执行静默安装验证")
        validate_button.clicked.connect(self._validate_silent_install)

        self._apply_silent_args_recommendation()
        if not self.args_edit.text() and metadata.suggested_silent_args:
            self.args_edit.setText(metadata.suggested_silent_args)
            self.args_hint.setText(
                f"按安装器类型 {metadata.installer_type} 推荐，应用前请验证。"
            )
        self.installer_type_label.setText(
            f"{metadata.installer_type or '未知'}"
            f"（{metadata.installer_type_source or '未识别'}）"
        )

        self.addPage(self._basic_page(metadata))
        self.addPage(self._install_page(recommend_button))
        self.addPage(self._detection_page(validate_button))
        self.addPage(self._summary_page())

    def _basic_page(self, metadata) -> QWizardPage:
        page = BasicInfoPage(self.name_edit)
        page.setTitle("1. 基本信息")
        page.setSubTitle("确认安装包识别出的软件信息和分类。")
        form = QFormLayout(page)
        form.addRow("安装包", QLabel(metadata.filename))
        form.addRow("软件名称 *", self.name_edit)
        form.addRow("厂商", self.vendor_edit)
        form.addRow("版本", self.version_edit)
        form.addRow("分类 *", self.category_combo)
        form.addRow("菜单子分组", self.subfolder_edit)
        source = metadata.metadata_source or "未识别，需人工确认"
        form.addRow("元数据来源", QLabel(source))
        return page

    def _install_page(self, recommend_button: QPushButton) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("2. 安装方式")
        page.setSubTitle("优先采用同厂牌配置，其次按安装器类型推荐。")
        form = QFormLayout(page)
        form.addRow("安装器类型", self.installer_type_label)
        form.addRow("静默参数", self.args_edit)
        form.addRow("", recommend_button)
        form.addRow("推荐来源", self.args_hint)
        return page

    def _detection_page(self, validate_button: QPushButton) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("3. 检测与验证")
        page.setSubTitle("可执行一次真实安装，并从安装前后差异中发现检测目标。")
        layout = QVBoxLayout(page)
        form = QFormLayout()
        form.addRow("绝对路径", self.absolute_edit)
        form.addRow("注册表名称", self.registry_edit)
        form.addRow("VST 文件", self.vst_file_edit)
        form.addRow("VST 格式", self.vst_format_combo)
        layout.addLayout(form)
        layout.addWidget(validate_button)
        layout.addWidget(self.validation_output)
        return page

    def _summary_page(self) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("4. 确认")
        page.setSubTitle("完成后将作为新增软件配置加入待发布变更。")
        form = QFormLayout(page)
        form.addRow("帮助文本", self.help_edit)
        note = QLabel(
            "完成向导不会立即修改正式目录；仍需在主界面点击“应用选中的变更”。"
        )
        note.setWordWrap(True)
        form.addRow(note)
        return page

    def _apply_silent_args_recommendation(self) -> None:
        recommendation, sources = self.catalog.recommend_silent_args(
            self.vendor_edit.text().strip(),
            self.subfolder_edit.text().strip(),
        )
        if recommendation:
            self.args_edit.setText(recommendation)
            self._recommended_args = recommendation
            shown_sources = "、".join(sources[:4])
            suffix = f" 等 {len(sources)} 项" if len(sources) > 4 else ""
            self.args_hint.setText(
                f"采用同厂牌最常用参数，参考：{shown_sources}{suffix}"
            )
        else:
            self.args_hint.setText("未找到同厂牌已有静默参数，请人工填写并验证。")

    def _validate_silent_install(self) -> None:
        args = self.args_edit.text().strip()
        if not args:
            QMessageBox.warning(self, "缺少参数", "请先填写或选择静默安装参数。")
            return
        answer = QMessageBox.warning(
            self,
            "真实安装确认",
            "该操作会在当前 Windows 系统真实运行安装包，并可能修改系统。"
            "建议只在测试机或虚拟机中执行。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = validate_install(self.result.incoming, args)
            report_path = save_validation_report(
                result,
                self.result.incoming,
                self.catalog.csv_path.parent / "CatalogValidationReports",
            )
        except Exception as exc:
            QMessageBox.critical(self, "验证失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()

        lines = [
            f"验证结论：{result.verdict}",
            f"结论依据：{'；'.join(result.verdict_reasons) or '无'}",
            f"返回码：{result.return_code if result.return_code is not None else '无'}",
            f"是否超时：{'是' if result.timed_out else '否'}",
            f"执行耗时：{result.duration_seconds:.1f} 秒",
            f"发现可见窗口：{len(result.visible_windows)}",
            f"安装期间新进程：{len(result.observed_new_processes)}",
            f"新增服务：{len(result.new_services)}",
            f"新增程序目录：{len(result.new_program_paths)}",
            f"新增注册表应用：{len(result.new_registry_apps)}",
            f"新增 VST/AAX 文件：{len(result.new_vst_files)}",
            f"详细报告：{report_path}",
        ]
        if result.visible_windows:
            lines.append("\n可见窗口：\n" + "\n".join(result.visible_windows[:20]))
        if result.observed_new_processes:
            lines.append(
                "\n安装期间进程：\n"
                + "\n".join(result.observed_new_processes[:30])
            )
        if result.new_services:
            lines.append("\n新增服务：\n" + "\n".join(result.new_services[:20]))
        if result.new_registry_apps:
            lines.append("\n注册表：\n" + "\n".join(result.new_registry_apps[:20]))
            if not self.registry_edit.text().strip():
                self.registry_edit.setText(result.new_registry_apps[0])
            install_locations = [
                detail.get("install_location", "")
                for detail in result.registry_details
                if detail.get("install_location", "")
            ]
            if install_locations and not self.absolute_edit.text().strip():
                self.absolute_edit.setText(install_locations[0])
        if result.new_program_paths:
            lines.append("\n程序目录：\n" + "\n".join(result.new_program_paths[:20]))
            if not self.absolute_edit.text().strip():
                self.absolute_edit.setText(result.new_program_paths[0])
        if result.new_vst_files:
            lines.append("\n插件文件：\n" + "\n".join(result.new_vst_files[:30]))
            first_vst = Path(result.new_vst_files[0])
            if not self.vst_file_edit.text().strip():
                self.vst_file_edit.setText(first_vst.name)
            if first_vst.suffix.lower() == ".vst3":
                self.vst_format_combo.setCurrentText("vst3_x64")
            elif first_vst.suffix.lower() == ".aaxplugin":
                self.vst_format_combo.setCurrentText("aax")
            elif first_vst.suffix.lower() == ".dll":
                self.vst_format_combo.setCurrentText("vst2_x64")
        self.validation_output.setPlainText("\n".join(lines))

    def config(self) -> NewPackageConfig:
        return NewPackageConfig(
            name=self.name_edit.text().strip(),
            category=self.category_combo.currentText(),
            vendor=self.vendor_edit.text().strip(),
            version=self.version_edit.text().strip(),
            menu_subfolder=self.subfolder_edit.text().strip(),
            win32_args=self.args_edit.text().strip(),
            check_absolute_path=self.absolute_edit.text().strip(),
            check_registry_name=self.registry_edit.text().strip(),
            check_vst_file=self.vst_file_edit.text().strip(),
            vst_format=self.vst_format_combo.currentText(),
            help_text=self.help_edit.text().strip(),
        )


class CatalogManagerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AudioBox Catalog Manager")
        self.resize(1180, 720)
        self.catalog: Catalog | None = None
        self.results: list[ScanResult] = []
        self.new_configs: dict[int, NewPackageConfig] = {}

        base_dir = runtime_dir()
        self.production_edit = QLineEdit(str(default_production_dir(base_dir)))
        incoming_dir = (
            base_dir / "Incoming"
            if getattr(sys, "frozen", False)
            else base_dir / "CatalogManager" / "Incoming"
        )
        incoming_dir.mkdir(parents=True, exist_ok=True)
        self.incoming_edit = QLineEdit(str(incoming_dir))
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["应用", "状态", "新文件", "识别版本", "匹配软件", "当前版本", "可信度", "处理"]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.addLayout(self._path_row("正式目录", self.production_edit, self._pick_production))
        layout.addLayout(self._path_row("待导入目录", self.incoming_edit, self._pick_incoming))

        actions = QHBoxLayout()
        scan_button = QPushButton("扫描并识别")
        scan_button.clicked.connect(self.scan)
        enrich_button = QPushButton("补全现有 CSV 信息")
        enrich_button.clicked.connect(self.enrich)
        configure_button = QPushButton("配置选中的新增软件")
        configure_button.clicked.connect(self.configure_selected)
        associate_button = QPushButton("关联到现有软件")
        associate_button.clicked.connect(self.associate_selected)
        apply_button = QPushButton("应用选中的变更")
        apply_button.clicked.connect(self.apply_selected)
        actions.addWidget(scan_button)
        actions.addWidget(enrich_button)
        actions.addWidget(configure_button)
        actions.addWidget(associate_button)
        actions.addStretch()
        actions.addWidget(apply_button)

        self.summary_label = QLabel("请选择目录后开始扫描。")
        layout.addLayout(actions)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.table)
        self.setCentralWidget(root)

    def _path_row(self, title: str, edit: QLineEdit, callback) -> QHBoxLayout:
        layout = QHBoxLayout()
        layout.addWidget(QLabel(title))
        layout.addWidget(edit)
        button = QPushButton("选择")
        button.clicked.connect(callback)
        layout.addWidget(button)
        return layout

    def _pick_production(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "选择正式 AudioBox 目录", self.production_edit.text()
        )
        if selected:
            self.production_edit.setText(selected)

    def _pick_incoming(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "选择待导入安装包目录", self.incoming_edit.text()
        )
        if selected:
            self.incoming_edit.setText(selected)

    def _load_catalog(self) -> Catalog:
        return Catalog.load(Path(self.production_edit.text().strip()))

    def scan(self) -> None:
        try:
            catalog = self._load_catalog()
            incoming_dir = Path(self.incoming_edit.text().strip())
            if not incoming_dir.is_dir():
                raise FileNotFoundError(f"待导入目录不存在：{incoming_dir}")
            catalog.enrich_existing()
            results = catalog.scan_incoming(incoming_dir)
        except Exception as exc:
            QMessageBox.critical(self, "扫描失败", str(exc))
            return

        self.catalog = catalog
        self.results = results
        self.new_configs.clear()
        self.table.setRowCount(len(results))
        counts: dict[str, int] = {}
        for row, result in enumerate(results):
            counts[result.status] = counts.get(result.status, 0) + 1
            entry = result.matched_entry
            values = [
                preferred_display_name(
                    result.incoming.product_name, result.incoming.filename
                ),
                STATUS_TEXT[result.status],
                result.incoming.filename,
                result.incoming.version or "未知",
                entry.name if entry else "",
                entry.version if entry else "",
                f"{result.confidence:.0%}",
            ]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
            checkbox = QTableWidgetItem("应用")
            checkbox.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            checked = result.status in {"update", "new"}
            checkbox.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            self.table.setItem(row, 7, checkbox)

        summary = "，".join(
            f"{STATUS_TEXT[key]} {value} 项" for key, value in counts.items()
        )
        self.summary_label.setText(summary or "待导入目录中没有支持的安装包。")

    def enrich(self) -> None:
        try:
            catalog = self._load_catalog()
            warnings = catalog.enrich_existing()
            backup = save_enriched_catalog(catalog)
        except Exception as exc:
            QMessageBox.critical(self, "补全失败", str(exc))
            return
        detail = f"\n仍需处理：{len(warnings)} 项。" if warnings else ""
        QMessageBox.information(
            self,
            "补全完成",
            f"CSV 已补全，原文件备份到：\n{backup}{detail}",
        )

    def _selected_row(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else None

    def configure_selected(self) -> None:
        row = self._selected_row()
        if row is None or row >= len(self.results):
            QMessageBox.information(self, "未选择", "请先选择一行。")
            return
        result = self.results[row]
        if result.status not in {"new", "uncertain"}:
            QMessageBox.information(self, "无需配置", "该项目不是新增或疑似新增软件。")
            return
        if self.catalog is None:
            return
        dialog = NewPackageDialog(result, self.catalog, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.new_configs[row] = dialog.config()
            self.table.item(row, 7).setCheckState(Qt.CheckState.Checked)
            self.table.item(row, 1).setText("新增软件（已配置）")

    def associate_selected(self) -> None:
        row = self._selected_row()
        if row is None or row >= len(self.results):
            QMessageBox.information(self, "未选择", "请先选择一行。")
            return
        if self.catalog is None:
            return
        result = self.results[row]
        if result.status not in {"uncertain", "new"}:
            QMessageBox.information(
                self, "无需关联", "只有新增或疑似已有软件可以手动关联。"
            )
            return

        labels: list[str] = []
        entries_by_label = {}
        for entry in self.catalog.entries:
            label = f"{entry.name} | {entry.vendor or '未知厂商'} | {entry.version or '未知版本'}"
            labels.append(label)
            entries_by_label[label] = entry
        selected, accepted = QInputDialog.getItem(
            self,
            "关联现有软件",
            f"将 {result.incoming.filename} 关联到：",
            labels,
            editable=False,
        )
        if not accepted or not selected:
            return
        result.matched_entry = entries_by_label[selected]
        result.status = "update"
        result.confidence = 1.0
        result.reasons.append("manually associated by user")
        self.table.item(row, 1).setText("可更新（人工关联）")
        self.table.item(row, 4).setText(result.matched_entry.name)
        self.table.item(row, 5).setText(result.matched_entry.version)
        self.table.item(row, 6).setText("100%")
        self.table.item(row, 7).setCheckState(Qt.CheckState.Checked)

    def apply_selected(self) -> None:
        if self.catalog is None:
            QMessageBox.information(self, "尚未扫描", "请先扫描待导入目录。")
            return

        updates: list[ScanResult] = []
        additions: list[tuple[ScanResult, NewPackageConfig]] = []
        for row, result in enumerate(self.results):
            if self.table.item(row, 7).checkState() != Qt.CheckState.Checked:
                continue
            if result.status == "update":
                updates.append(result)
            elif result.status in {"new", "uncertain"}:
                config = self.new_configs.get(row)
                if config is None:
                    QMessageBox.warning(
                        self,
                        "配置未完成",
                        f"{result.incoming.filename} 尚未完成新增软件配置。",
                    )
                    return
                additions.append((result, config))
            else:
                QMessageBox.warning(
                    self,
                    "需要确认",
                    f"{result.incoming.filename} 的状态为“{STATUS_TEXT[result.status]}”，"
                    "当前版本不会自动应用。",
                )
                return

        if not updates and not additions:
            QMessageBox.information(self, "没有变更", "没有选择可应用的变更。")
            return
        message = f"将更新 {len(updates)} 项，新增 {len(additions)} 项。是否继续？"
        if (
            QMessageBox.question(self, "确认发布", message)
            != QMessageBox.StandardButton.Yes
        ):
            return
        try:
            backup_dir = apply_changes(self.catalog, updates, additions)
        except Exception as exc:
            QMessageBox.critical(self, "发布失败", str(exc))
            return
        QMessageBox.information(
            self,
            "发布完成",
            f"变更已应用，旧文件备份位于：\n{backup_dir}",
        )
        self.scan()


def run() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = CatalogManagerWindow()
    window.show()
    return app.exec()
