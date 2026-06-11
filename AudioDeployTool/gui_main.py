"""PySide6 图形界面入口：树形多选 + 安装队列（复用 config / 扫描 / Executor）。"""

from __future__ import annotations

import locale
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config_loader import ConfigLoader, runtime_base_dir
from detector import InstallDetector
from executor import Executor, InstallResult
from logger import ErrorLogger
from menu import MenuItem, scan_installers
from privilege import ensure_admin, is_admin

DEFAULT_LANG = "zh-CN"
SUPPORTED_LANGS = ("zh-CN", "en-US")

def _tree_hierarchy_fonts(tree: QTreeWidget) -> tuple[QFont, QFont]:
    """分类 > 子文件夹 > 包名：字号递增 + 字重递减，与颜色/行底配合。"""
    base = QFont(tree.font())
    size = base.pointSize()
    if size <= 0:
        size = 9
        base.setPointSize(size)
    sub = QFont(base)
    sub.setPointSize(size + 4)
    sub.setWeight(QFont.Weight.Medium)
    cat = QFont(base)
    cat.setPointSize(size + 8)
    cat.setWeight(QFont.Weight.Bold)
    return cat, sub


def _status_color(_tree: QTreeWidget, kind: str) -> QColor:
    app = QApplication.instance()
    hints = app.styleHints() if app is not None else None
    dark = (
        hints is not None and hints.colorScheme() == Qt.ColorScheme.Dark
    )
    if kind == "installed":
        return QColor(129, 199, 132) if dark else QColor(46, 125, 50)
    return QColor(255, 183, 77) if dark else QColor(237, 108, 2)


def _leaf_status_display(
    it: MenuItem, i18n: dict[str, str], tree: QTreeWidget
) -> tuple[str, QColor | None]:
    parts: list[str] = []
    if it.installed:
        parts.append(i18n.get("gui_tag_installed", "已安装"))
    if not it.configured:
        parts.append(i18n.get("gui_tag_unconfigured", "未配置"))
    if not parts:
        return "", None
    text = " · ".join(parts)
    if not it.configured:
        return text, _status_color(tree, "unconfigured")
    return text, _status_color(tree, "installed")


def _leaf_status_display(
    it: MenuItem, i18n: dict[str, str], tree: QTreeWidget
) -> tuple[str, QColor | None]:
    parts: list[str] = []
    update_color = QColor(255, 213, 79) if (
        QApplication.instance() is not None
        and QApplication.instance().styleHints().colorScheme() == Qt.ColorScheme.Dark
    ) else QColor(245, 124, 0)
    if it.update_available:
        if it.installed_version and it.target_version:
            parts.append(
                i18n.get(
                    "gui_tag_update_available_with_versions",
                    "可更新 {installed} -> {target}",
                ).format(installed=it.installed_version, target=it.target_version)
            )
        else:
            parts.append(i18n.get("gui_tag_update_available", "可更新"))
    elif it.installed:
        if it.installed_version:
            parts.append(
                i18n.get(
                    "gui_tag_installed_with_version",
                    "已安装 {version}",
                ).format(version=it.installed_version)
            )
        else:
            parts.append(i18n.get("gui_tag_installed", "已安装"))
    elif it.target_version:
        parts.append(
            i18n.get("gui_tag_target_version", "目标 {version}").format(
                version=it.target_version
            )
        )
    if not it.configured:
        parts.append(i18n.get("gui_tag_unconfigured", "未配置"))
    if not parts:
        return "", None
    text = " / ".join(parts)
    if not it.configured:
        return text, _status_color(tree, "unconfigured")
    if it.update_available:
        return text, update_color
    return text, _status_color(tree, "installed")


def _apply_leaf_status(
    leaf: QTreeWidgetItem,
    it: MenuItem,
    i18n: dict[str, str],
    tree: QTreeWidget,
) -> None:
    leaf.setText(0, it.display_name)
    status, color = _leaf_status_display(it, i18n, tree)
    leaf.setText(1, status)
    leaf.setTextAlignment(
        1, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    )
    if color is not None:
        leaf.setForeground(1, color)
    else:
        leaf.setForeground(1, tree.palette().color(tree.foregroundRole()))
    tips: list[str] = []
    if it.installed:
        tips.append(i18n.get("gui_installed_tooltip", ""))
    if not it.configured:
        tips.append(i18n.get("gui_tag_unconfigured", "未配置"))
    if tips:
        leaf.setToolTip(1, "\n".join(t for t in tips if t))


def _find_leaf_by_path(tree: QTreeWidget, path: str) -> QTreeWidgetItem | None:
    def walk(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
        p = item.data(0, Qt.ItemDataRole.UserRole)
        if p == path:
            return item
        for i in range(item.childCount()):
            found = walk(item.child(i))
            if found is not None:
                return found
        return None

    for i in range(tree.topLevelItemCount()):
        found = walk(tree.topLevelItem(i))
        if found is not None:
            return found
    return None


def _refresh_tree_installed_state(
    tree: QTreeWidget,
    by_path: dict[str, MenuItem],
    detector: InstallDetector,
    i18n: dict[str, str],
) -> None:
    for path, item in by_path.items():
        if item.configured:
            status = detector.get_status(item.pkg_config)
            item.installed = status.installed
            item.installed_version = status.installed_version
            item.target_version = status.target_version
            item.update_available = status.update_available
        leaf = _find_leaf_by_path(tree, path)
        if leaf is not None:
            _apply_leaf_status(leaf, item, i18n, tree)


def _detect_default_lang() -> str:
    try:
        sys_lang, _ = locale.getlocale()
    except Exception:
        sys_lang = None
    if sys_lang and sys_lang.lower().startswith(("zh", "chinese")):
        return "zh-CN"
    if sys_lang and sys_lang.lower().startswith(("en", "english")):
        return "en-US"
    return DEFAULT_LANG


def _format_report_plain(results: list[InstallResult], i18n: dict[str, str]) -> str:
    lines = [i18n["report_title"], "=" * 40]
    for res in results:
        st = i18n["status_success"] if res.success else i18n["status_failed"]
        lines.append(f"{res.name}: {st}")
        if res.help_text:
            lines.append(f"  {res.help_text}")
    lines.append("")
    lines.append(i18n["msg_done"])
    return "\n".join(lines)


def _build_tree_widget(items: list[MenuItem], i18n: dict[str, str]) -> tuple[QTreeWidget, dict[str, MenuItem]]:
    """按 category → menu_subfolder 建树；仅叶子可勾选。返回 tree 与 path→MenuItem。"""
    tree = QTreeWidget()
    tree.setColumnCount(2)
    tree.setHeaderLabels(
        [
            i18n.get("gui_tree_column", "组件"),
            i18n.get("gui_tree_status_column", "状态"),
        ]
    )
    tree.setAlternatingRowColors(False)
    tree.setUniformRowHeights(False)
    tree.setIndentation(24)
    header = tree.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

    font_category, font_subfolder = _tree_hierarchy_fonts(tree)

    by_path: dict[str, MenuItem] = {str(it.installer_path): it for it in items}

    grouped: dict[str, list[MenuItem]] = defaultdict(list)
    for it in items:
        grouped[it.category or i18n["category_unknown"]].append(it)

    for category in sorted(grouped.keys()):
        cat_item = QTreeWidgetItem(tree, [category, ""])
        cat_item.setFlags(cat_item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
        cat_item.setFont(0, font_category)
        cat_item.setExpanded(True)

        by_sub: dict[str, list[MenuItem]] = defaultdict(list)
        for it in grouped[category]:
            sk = str(it.pkg_config.get("menu_subfolder", "")).strip()
            by_sub[sk].append(it)

        sub_keys: list[str] = []
        if "" in by_sub:
            sub_keys.append("")
        sub_keys.extend(sorted(k for k in by_sub if k != ""))

        for sk in sub_keys:
            group_items = sorted(
                by_sub[sk],
                key=lambda x: x.display_name.lower(),
            )
            if sk:
                sub_item = QTreeWidgetItem(
                    cat_item,
                    [i18n["gui_subfolder_label"].format(name=sk), ""],
                )
                sub_item.setFlags(sub_item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                sub_item.setFont(0, font_subfolder)
                sub_item.setExpanded(True)
                parent_for_leaves = sub_item
            else:
                parent_for_leaves = cat_item

            for it in group_items:
                leaf = QTreeWidgetItem(parent_for_leaves, ["", ""])
                leaf.setFlags(
                    leaf.flags()
                    | Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEnabled
                )
                leaf.setCheckState(0, Qt.CheckState.Unchecked)
                leaf.setData(0, Qt.ItemDataRole.UserRole, str(it.installer_path))
                _apply_leaf_status(leaf, it, i18n, tree)
                sub_for_search = str(it.pkg_config.get("menu_subfolder", "")).strip()
                status_bits = []
                if it.update_available:
                    status_bits.append(i18n.get("gui_tag_update_available", ""))
                elif it.installed:
                    status_bits.append(i18n.get("gui_tag_installed", ""))
                if not it.configured:
                    status_bits.append(i18n.get("gui_tag_unconfigured", ""))
                haystack = " ".join(
                    s
                    for s in (
                        it.filename,
                        it.display_name,
                        it.category,
                        sub_for_search,
                        it.target_version,
                        it.installed_version,
                        *status_bits,
                    )
                    if s
                ).lower()
                leaf.setData(0, Qt.ItemDataRole.UserRole + 1, haystack)

    tree.resizeColumnToContents(0)
    tree.resizeColumnToContents(1)
    return tree, by_path


def _set_all_leaves(tree: QTreeWidget, state: Qt.CheckState) -> None:
    def walk(item: QTreeWidgetItem) -> None:
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path is not None and isinstance(path, str):
            item.setCheckState(0, state)
        for i in range(item.childCount()):
            walk(item.child(i))

    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i))


def _collect_checked_items(tree: QTreeWidget, by_path: dict[str, MenuItem]) -> list[MenuItem]:
    out: list[MenuItem] = []

    def walk(item: QTreeWidgetItem) -> None:
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path is not None and isinstance(path, str):
            if item.checkState(0) == Qt.CheckState.Checked:
                it = by_path.get(path)
                if it is not None:
                    out.append(it)
        for i in range(item.childCount()):
            walk(item.child(i))

    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i))
    return out


class InstallWorker(QThread):
    """在后台线程执行安装，避免阻塞 UI。"""

    finished_ok = Signal(object)
    failed = Signal(str)
    item_started = Signal(int, int, str)
    item_finished = Signal(int, int)

    def __init__(
        self,
        items: list[MenuItem],
        i18n: dict[str, str],
        logs_dir: Path,
        base_dir: Path,
        detector: InstallDetector,
        dry_run: bool = False,
    ):
        super().__init__()
        self._items = items
        self._i18n = i18n
        self._logs_dir = logs_dir
        self._base_dir = base_dir
        self._detector = detector
        self._dry_run = dry_run

    def run(self) -> None:
        from rich.console import Console

        logger = ErrorLogger(self._logs_dir)
        try:
            console = Console(file=open(os.devnull, "w"), width=120, force_terminal=True)
            executor = Executor(
                self._i18n,
                logger,
                console=console,
                base_dir=self._base_dir,
                dry_run=self._dry_run,
                detector=self._detector,
            )

            def on_begin(i: int, total: int, item: MenuItem) -> None:
                self.item_started.emit(i, total, item.display_name)

            def on_end(i: int, total: int) -> None:
                self.item_finished.emit(i + 1, total)

            results = executor.run(
                self._items,
                show_progress=False,
                on_item_begin=on_begin,
                on_item_end=on_end,
            )
            log_path = str(logger.path) if logger.path else None
            self.finished_ok.emit((results, log_path))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(repr(exc))
        finally:
            logger.close()


class MainWindow(QMainWindow):
    def __init__(
        self,
        items: list[MenuItem],
        i18n: dict[str, str],
        logs_dir: Path,
        base_dir: Path,
        detector: InstallDetector,
        dry_run: bool = False,
    ):
        super().__init__()
        self._i18n = i18n
        self._logs_dir = logs_dir
        self._base_dir = base_dir
        self._detector = detector
        self._worker: InstallWorker | None = None
        self._dry_run_enabled = dry_run

        self.setWindowTitle(i18n.get("gui_window_title", i18n["title"]))
        self.resize(960, 640)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        self._search = QLineEdit()
        self._search.setPlaceholderText(
            i18n.get("gui_search_placeholder", "搜索文件名 / 名称 / 类型 / 厂牌")
        )
        self._search.setClearButtonEnabled(True)
        filter_row = QHBoxLayout()
        filter_row.addWidget(self._search, stretch=1)
        self._hide_installed = QCheckBox(
            i18n.get("gui_hide_installed", "隐藏已安装")
        )
        self._hide_installed.setToolTip(
            i18n.get(
                "gui_hide_installed_tip",
                "隐藏已安装且不可更新的项目；保留未安装、可更新和未配置项目。",
            )
        )
        filter_row.addWidget(self._hide_installed)
        layout.addLayout(filter_row)

        self._tree, self._by_path = _build_tree_widget(items, i18n)
        layout.addWidget(self._tree, stretch=1)

        self._filtering = False
        self._search.textChanged.connect(self._on_search_text_changed)
        self._hide_installed.stateChanged.connect(self._on_hide_installed_changed)
        self._tree.itemChanged.connect(self._on_tree_item_changed)

        btn_row = QHBoxLayout()
        self._btn_select_all = QPushButton(i18n.get("gui_select_all", "全选"))
        self._btn_clear = QPushButton(i18n.get("gui_clear", "清除勾选"))
        self._btn_install = QPushButton(i18n.get("gui_install", "开始安装"))
        btn_row.addWidget(self._btn_select_all)
        btn_row.addWidget(self._btn_clear)
        if self._dry_run_enabled:
            self._dry_run = QCheckBox(i18n.get("gui_dry_run", "模拟安装"))
            self._dry_run.setToolTip(
                i18n.get("gui_dry_run_tip", "不执行安装包和后置命令，只测试流程。")
            )
            self._dry_run.setChecked(True)
            self._dry_run.setEnabled(False)
            btn_row.addWidget(self._dry_run)
        else:
            self._dry_run = None
        btn_row.addStretch()
        btn_row.addWidget(self._btn_install)
        layout.addLayout(btn_row)

        self._progress = QProgressBar()
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._progress.setTextVisible(True)
        self._progress.setFormat("%v / %m")
        self._progress.setVisible(False)
        layout.addWidget(self._progress)

        self._status = QLabel("")
        layout.addWidget(self._status)

        self._btn_select_all.clicked.connect(self._on_select_all_clicked)
        self._btn_clear.clicked.connect(self._on_clear_clicked)
        self._btn_install.clicked.connect(self._on_install_clicked)

    def _on_select_all_clicked(self) -> None:
        self._tree.blockSignals(True)
        try:
            _set_all_leaves(self._tree, Qt.CheckState.Checked)
        finally:
            self._tree.blockSignals(False)
        if self._search.text().strip() or self._hide_installed.isChecked():
            self._apply_search_filter()

    def _on_clear_clicked(self) -> None:
        self._tree.blockSignals(True)
        try:
            _set_all_leaves(self._tree, Qt.CheckState.Unchecked)
        finally:
            self._tree.blockSignals(False)
        if self._search.text().strip() or self._hide_installed.isChecked():
            self._apply_search_filter()

    def _on_search_text_changed(self, _text: str) -> None:
        self._apply_search_filter()

    def _on_hide_installed_changed(self, _state: int) -> None:
        self._apply_search_filter()

    def _on_tree_item_changed(self, _item: QTreeWidgetItem, _column: int) -> None:
        if self._filtering:
            return
        if self._search.text().strip() or self._hide_installed.isChecked():
            self._apply_search_filter()

    def _apply_search_filter(self) -> None:
        tokens = [t for t in self._search.text().strip().lower().split() if t]
        self._filtering = True
        try:
            for i in range(self._tree.topLevelItemCount()):
                self._filter_node(self._tree.topLevelItem(i), tokens)
        finally:
            self._filtering = False

    def _filter_node(self, item: QTreeWidgetItem, tokens: list[str]) -> bool:
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(path, str):
            haystack = item.data(0, Qt.ItemDataRole.UserRole + 1) or ""
            matches = not tokens or all(tok in haystack for tok in tokens)
            checked = item.checkState(0) == Qt.CheckState.Checked
            menu_item = self._by_path.get(path)
            hidden_by_installed_filter = (
                self._hide_installed.isChecked()
                and menu_item is not None
                and menu_item.configured
                and menu_item.installed
                and not menu_item.update_available
            )
            visible = (matches or checked) and not hidden_by_installed_filter
            item.setHidden(not visible)
            return visible
        any_visible = False
        for i in range(item.childCount()):
            if self._filter_node(item.child(i), tokens):
                any_visible = True
        item.setHidden(not any_visible)
        if any_visible and tokens:
            item.setExpanded(True)
        return any_visible

    def _on_install_clicked(self) -> None:
        selected = _collect_checked_items(self._tree, self._by_path)
        if not selected:
            QMessageBox.information(
                self,
                self._i18n["title"],
                self._i18n.get("gui_no_selection", self._i18n["menu_no_selection"]),
            )
            return

        self._btn_install.setEnabled(False)
        self._btn_select_all.setEnabled(False)
        self._btn_clear.setEnabled(False)
        if self._dry_run is not None:
            self._dry_run.setEnabled(False)
        self._tree.setEnabled(False)
        n = len(selected)
        self._progress.setVisible(True)
        self._progress.setRange(0, n)
        self._progress.setValue(0)
        self._status.setText(self._i18n.get("gui_install_running", "正在安装…"))

        self._worker = InstallWorker(
            selected,
            self._i18n,
            self._logs_dir,
            self._base_dir,
            self._detector,
            dry_run=self._dry_run_enabled,
        )
        self._worker.item_started.connect(self._on_install_item_started)
        self._worker.item_finished.connect(self._on_install_item_finished)
        self._worker.finished_ok.connect(self._on_install_finished)
        self._worker.failed.connect(self._on_install_failed)
        self._worker.start()

    def _on_install_item_started(self, index0: int, total: int, app_name: str) -> None:
        self._progress.setMaximum(total)
        fmt = self._i18n.get(
            "gui_install_progress",
            "正在安装 ({current}/{total})：{app_name}",
        )
        self._status.setText(
            fmt.format(current=index0 + 1, total=total, app_name=app_name)
        )

    def _on_install_item_finished(self, completed: int, total: int) -> None:
        self._progress.setMaximum(total)
        self._progress.setValue(completed)

    def _on_install_finished(self, payload: object) -> None:
        results, log_path = payload  # type: ignore[misc]
        self._reset_install_ui()
        if not self._dry_run_enabled and any(r.success for r in results):
            _refresh_tree_installed_state(
                self._tree, self._by_path, self._detector, self._i18n
            )
        text = _format_report_plain(results, self._i18n)
        if log_path and any(not r.success for r in results):
            text += "\n\n" + self._i18n["msg_log_written"].format(path=log_path)

        dlg = QDialog(self)
        dlg.setWindowTitle(self._i18n.get("gui_report_title", self._i18n["report_title"]))
        v = QVBoxLayout(dlg)
        te = QTextEdit()
        te.setReadOnly(True)
        te.setPlainText(text)
        v.addWidget(te)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        bb.accepted.connect(dlg.accept)
        v.addWidget(bb)
        dlg.resize(560, 420)
        dlg.exec()

    def _on_install_failed(self, msg: str) -> None:
        self._reset_install_ui()
        QMessageBox.critical(self, self._i18n["title"], msg)

    def _reset_install_ui(self) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 1)
        self._progress.setValue(0)
        self._status.setText("")
        self._btn_install.setEnabled(True)
        self._btn_select_all.setEnabled(True)
        self._btn_clear.setEnabled(True)
        if self._dry_run is not None:
            self._dry_run.setEnabled(False)
        self._tree.setEnabled(True)


def run_gui(
    lang: str | None = None,
    *,
    skip_uac: bool = False,
    dry_run: bool = False,
) -> int:
    """启动 Qt 事件循环；返回进程退出码。"""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.FreeConsole()

    base_dir = runtime_base_dir()
    loader = ConfigLoader(base_dir)

    lang = lang or _detect_default_lang()
    try:
        i18n = loader.load_locale(lang)
    except FileNotFoundError:
        lang = DEFAULT_LANG
        i18n = loader.load_locale(lang)

    app = QApplication(sys.argv)

    import io, contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        from qfluentwidgets import setTheme, Theme
    setTheme(Theme.AUTO)

    if not skip_uac and not dry_run:
        if sys.platform == "win32" and not is_admin():
            QMessageBox.information(
                None,
                i18n.get("gui_uac_title", i18n["title"]),
                i18n.get("gui_uac_body", i18n["uac_request"]),
            )

        ensure_admin(notice=i18n["uac_request"])

    try:
        config = loader.load_config()
    except FileNotFoundError as exc:
        QMessageBox.critical(None, i18n["title"], str(exc))
        return 2

    detector = InstallDetector(config.get("global_settings", {}))
    items = scan_installers(loader.installers_dir, config.get("packages", {}), detector)

    if not items:
        QMessageBox.information(None, i18n["title"], i18n["no_installers_found"])
        return 0

    win = MainWindow(items, i18n, loader.logs_dir, base_dir, detector, dry_run=dry_run)
    win.show()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(run_gui())
