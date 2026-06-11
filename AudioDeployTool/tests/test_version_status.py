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
from PySide6.QtWidgets import QApplication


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

    def test_update_status_compares_catalog_and_installed_versions(self) -> None:
        detector = InstallDetector({})
        status = detector._status_from_version("7.73", "7.69")

        self.assertTrue(status.installed)
        self.assertTrue(status.update_available)

    def test_compare_versions_handles_numeric_segments(self) -> None:
        self.assertEqual(compare_versions("1.10", "1.9"), 1)
        self.assertEqual(compare_versions("7.73", "7.73"), 0)
        self.assertEqual(compare_versions("7.69", "7.73"), -1)

    def test_hide_installed_filter_keeps_updates_missing_and_unconfigured(self) -> None:
        items = [
            MenuItem("installed.exe", Path("installed.exe"), {"name": "Installed", "category": "SOFTWARE"}, True, True),
            MenuItem("missing.exe", Path("missing.exe"), {"name": "Missing", "category": "SOFTWARE"}, True, False),
            MenuItem(
                "update.exe",
                Path("update.exe"),
                {"name": "Update", "category": "SOFTWARE"},
                True,
                True,
                installed_version="1.0",
                target_version="2.0",
                update_available=True,
            ),
            MenuItem("unconfigured.exe", Path("unconfigured.exe"), {"name": "Unconfigured", "category": "SOFTWARE"}, False, False),
        ]
        window = MainWindow(
            items,
            {
                "title": "Test",
                "gui_window_title": "Test",
                "gui_tree_column": "Component",
                "gui_tree_status_column": "Status",
                "gui_hide_installed": "Hide installed",
            },
            Path("."),
            Path("."),
            InstallDetector({}),
        )
        window.show()
        self.app.processEvents()

        window._hide_installed.setChecked(True)
        self.app.processEvents()

        visibility = {}
        for path, item in window._by_path.items():
            leaf = window._tree.findItems(
                item.display_name,
                Qt.MatchFlag.MatchRecursive | Qt.MatchFlag.MatchExactly,
                0,
            )[0]
            visibility[item.display_name] = not leaf.isHidden()

        self.assertFalse(visibility["Installed"])
        self.assertTrue(visibility["Missing"])
        self.assertTrue(visibility["Update"])
        self.assertTrue(visibility["Unconfigured"])
        window.close()


if __name__ == "__main__":
    unittest.main()
