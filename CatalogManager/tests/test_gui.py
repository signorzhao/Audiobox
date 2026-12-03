from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QWizard

from CatalogManager.catalog import Catalog
from CatalogManager.gui import NewPackageDialog
from CatalogManager.models import InstallerMetadata, ScanResult


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        (root / "Installers").mkdir()
        (root / "packages.csv").write_text(
            "filename,name,category\n",
            encoding="utf-8",
        )
        self.catalog = Catalog.load(root)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_prefilled_package_name_enables_next_button(self) -> None:
        metadata = InstallerMetadata(
            path=Path("test.exe"),
            filename="test.exe",
            product_name="Test Plugin",
        )
        wizard = NewPackageDialog(ScanResult(metadata, "new"), self.catalog)
        wizard.show()
        self.app.processEvents()

        self.assertTrue(wizard.currentPage().isComplete())
        self.assertTrue(
            wizard.button(QWizard.WizardButton.NextButton).isEnabled()
        )
        wizard.close()

    def test_blank_package_name_disables_next_button(self) -> None:
        metadata = InstallerMetadata(
            path=Path("test.exe"),
            filename="test.exe",
        )
        wizard = NewPackageDialog(ScanResult(metadata, "new"), self.catalog)
        wizard.show()
        wizard.name_edit.setText("   ")
        self.app.processEvents()

        self.assertFalse(wizard.currentPage().isComplete())
        self.assertFalse(
            wizard.button(QWizard.WizardButton.NextButton).isEnabled()
        )
        wizard.close()

    def test_prefilled_name_uses_cleaned_filename_when_product_name_missing(
        self,
    ) -> None:
        metadata = InstallerMetadata(
            path=Path("ValhallaSupermassiveWin_V1_3_0.exe"),
            filename="ValhallaSupermassiveWin_V1_3_0.exe",
        )
        wizard = NewPackageDialog(ScanResult(metadata, "new"), self.catalog)
        wizard.show()
        self.app.processEvents()

        self.assertEqual(wizard.name_edit.text(), "ValhallaSupermassive")
        self.assertTrue(
            any(
                label.text() == metadata.filename
                for label in wizard.findChildren(QLabel)
            )
        )
        wizard.close()

    def test_prefilled_name_prefers_product_name(self) -> None:
        metadata = InstallerMetadata(
            path=Path("ValhallaDelayWin_V3_0_5.exe"),
            filename="ValhallaDelayWin_V3_0_5.exe",
            product_name="ValhallaDelay",
        )
        wizard = NewPackageDialog(ScanResult(metadata, "new"), self.catalog)
        wizard.show()
        self.app.processEvents()

        self.assertEqual(wizard.name_edit.text(), "ValhallaDelay")
        wizard.close()


if __name__ == "__main__":
    unittest.main()
