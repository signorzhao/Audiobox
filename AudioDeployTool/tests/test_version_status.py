from __future__ import annotations

import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from detector import InstallDetector, compare_versions
from gui_main import MainWindow
from menu import MenuItem
from packages_csv import load_packages_csv

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTreeWidgetItem


def _leaf_for(window: MainWindow, display_name: str) -> QTreeWidgetItem:
    return window._tree.findItems(
        display_name,
        Qt.MatchFlag.MatchRecursive | Qt.MatchFlag.MatchExactly,
        0,
    )[0]


class VersionStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_load_packages_csv_infers_version_from_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packages.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["filename", "name", "category"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "filename": "reaper769_x64-install.exe",
                        "name": "REAPER v7.69",
                        "category": "DAW",
                    }
                )

            packages = load_packages_csv(path)

        self.assertEqual(packages["reaper769_x64-install.exe"]["version"], "7.69")
        self.assertEqual(packages["reaper769_x64-install.exe"]["catalog_version"], "")

    def test_load_packages_csv_infers_compact_reaper_version_from_filename(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packages.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["filename", "name", "category"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "filename": "reaper773_x64-install.exe",
                        "name": "REAPER",
                        "category": "DAW",
                    }
                )

            packages = load_packages_csv(path)

        self.assertEqual(packages["reaper773_x64-install.exe"]["version"], "7.73")
        self.assertEqual(packages["reaper773_x64-install.exe"]["catalog_version"], "")

    def test_load_packages_csv_keeps_explicit_table_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "packages.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["filename", "name", "category", "version"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "filename": "plugin.exe",
                        "name": "Plugin",
                        "category": "PLUGIN",
                        "version": "2.1.0",
                    }
                )

            packages = load_packages_csv(path)

        self.assertEqual(packages["plugin.exe"]["version"], "2.1.0")
        self.assertEqual(packages["plugin.exe"]["catalog_version"], "2.1.0")

    def test_update_status_compares_catalog_and_installed_versions(self) -> None:
        detector = InstallDetector({})
        status = detector._status_from_version("7.73", "7.69")

        self.assertTrue(status.installed)
        self.assertTrue(status.update_available)

    def test_compare_versions_handles_numeric_segments(self) -> None:
        self.assertEqual(compare_versions("1.10", "1.9"), 1)
        self.assertEqual(compare_versions("7.73", "7.73"), 0)
        self.assertEqual(compare_versions("7.69", "7.73"), -1)

    def _make_window(self, items: list[MenuItem], i18n: dict[str, str] | None = None) -> MainWindow:
        window = MainWindow(
            items,
            {
                "title": "Test",
                "gui_window_title": "Test",
                "gui_tree_column": "Component",
                "gui_tree_version_column": "Version",
                "gui_tag_unconfigured": "未配置",
                "gui_search_placeholder": "Search",
                **(i18n or {}),
            },
            Path("."),
            Path("."),
            InstallDetector({}),
        )
        window.show()
        self.app.processEvents()
        return window

    def test_selection_ui_shows_table_version_and_keeps_unconfigured(self) -> None:
        items = [
            MenuItem(
                "table.exe",
                Path("table.exe"),
                {
                    "name": "FromTable",
                    "category": "SOFTWARE",
                    "version": "2.1.0",
                    "catalog_version": "2.1.0",
                },
                True,
                True,
                installed_version="1.0",
                target_version="2.1.0",
                update_available=True,
            ),
            MenuItem(
                "reaper773_x64-install.exe",
                Path("reaper773_x64-install.exe"),
                {
                    "name": "InferredOnly",
                    "category": "SOFTWARE",
                    "version": "7.73",
                    "catalog_version": "",
                },
                True,
                True,
                installed_version="7.69",
                target_version="7.73",
                update_available=True,
            ),
            MenuItem(
                "unconfigured.exe",
                Path("unconfigured.exe"),
                {"name": "Unconfigured", "category": "SOFTWARE"},
                False,
                False,
            ),
        ]
        window = self._make_window(items)
        try:
            self.assertFalse(hasattr(window, "_hide_installed"))

            table_leaf = _leaf_for(window, "FromTable")
            inferred_leaf = _leaf_for(window, "InferredOnly")
            unconfigured_leaf = _leaf_for(window, "Unconfigured")

            self.assertEqual(table_leaf.text(1), "2.1.0")
            self.assertEqual(inferred_leaf.text(1), "")
            self.assertEqual(unconfigured_leaf.text(1), "未配置")

            for leaf in (table_leaf, inferred_leaf, unconfigured_leaf):
                self.assertNotIn("可更新", leaf.text(1))
                self.assertNotIn("已安装", leaf.text(1))
                self.assertNotIn("Update available", leaf.text(1))
                self.assertNotIn("Installed", leaf.text(1))
        finally:
            window.close()

    def test_search_matches_catalog_version_but_not_inferred_version(self) -> None:
        items = [
            MenuItem(
                "table.exe",
                Path("table.exe"),
                {
                    "name": "FromTable",
                    "category": "SOFTWARE",
                    "version": "2.1.0",
                    "catalog_version": "2.1.0",
                },
                True,
                False,
                target_version="2.1.0",
            ),
            MenuItem(
                "reaper773_x64-install.exe",
                Path("reaper773_x64-install.exe"),
                {
                    "name": "InferredOnly",
                    "category": "SOFTWARE",
                    "version": "7.73",
                    "catalog_version": "",
                },
                True,
                False,
                target_version="7.73",
            ),
        ]
        window = self._make_window(items)
        try:
            window._search.setText("2.1.0")
            self.app.processEvents()
            self.assertFalse(_leaf_for(window, "FromTable").isHidden())
            self.assertTrue(_leaf_for(window, "InferredOnly").isHidden())

            window._search.setText("7.73")
            self.app.processEvents()
            self.assertTrue(_leaf_for(window, "FromTable").isHidden())
            self.assertTrue(_leaf_for(window, "InferredOnly").isHidden())
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
