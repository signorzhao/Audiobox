from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from CatalogManager.catalog import Catalog, compare_versions, normalized_name
from CatalogManager.models import InstallerMetadata, ScanResult
from CatalogManager.publisher import apply_changes, save_enriched_catalog


FIELDS = [
    "filename",
    "name",
    "category",
    "win32_args",
]


class CatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.installers = self.root / "Installers" / "daw"
        self.installers.mkdir(parents=True)
        self.old_installer = self.installers / "reaper769_x64-install.exe"
        self.old_installer.write_bytes(b"old installer")
        with (self.root / "packages.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerow(
                {
                    "filename": self.old_installer.name,
                    "name": "REAPER",
                    "category": "DAW",
                    "win32_args": "/S",
                }
            )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_load_appends_managed_fields_without_losing_existing_fields(self) -> None:
        catalog = Catalog.load(self.root)
        self.assertEqual(catalog.entries[0].values["win32_args"], "/S")
        for field in ("id", "version", "vendor", "sha256"):
            self.assertIn(field, catalog.fieldnames)

    @patch("CatalogManager.catalog.inspect_installer")
    def test_enrich_existing_generates_stable_fields(self, inspect) -> None:
        inspect.return_value = InstallerMetadata(
            path=self.old_installer,
            filename=self.old_installer.name,
            product_name="REAPER",
            vendor="Cockos",
            version="7.69",
            sha256="abc123",
            metadata_source="test",
        )
        catalog = Catalog.load(self.root)
        warnings = catalog.enrich_existing()
        entry = catalog.entries[0]
        self.assertEqual(warnings, [])
        self.assertEqual(entry.package_id, "cockos-reaper")
        self.assertEqual(entry.version, "7.69")
        self.assertEqual(entry.vendor, "Cockos")
        self.assertEqual(entry.sha256, "abc123")

    @patch("CatalogManager.catalog.inspect_installer")
    def test_scan_classifies_higher_version_as_update(self, inspect) -> None:
        new_installer = self.root / "reaper780_x64-install.exe"
        new_installer.write_bytes(b"new installer")
        old_metadata = InstallerMetadata(
            path=self.old_installer,
            filename=self.old_installer.name,
            product_name="REAPER",
            vendor="Cockos",
            version="7.69",
            sha256="old",
        )
        new_metadata = InstallerMetadata(
            path=new_installer,
            filename=new_installer.name,
            product_name="REAPER",
            vendor="Cockos",
            version="7.80",
            sha256="new",
        )
        inspect.side_effect = [old_metadata, new_metadata]
        catalog = Catalog.load(self.root)
        catalog.enrich_existing()
        result = catalog.scan_incoming(self.root)[0]
        self.assertEqual(result.status, "update")
        self.assertEqual(result.matched_entry.name, "REAPER")

    @patch("CatalogManager.catalog.inspect_installer")
    def test_save_enriched_catalog_preserves_custom_columns(self, inspect) -> None:
        inspect.return_value = InstallerMetadata(
            path=self.old_installer,
            filename=self.old_installer.name,
            vendor="Cockos",
            version="7.69",
            sha256="hash",
        )
        catalog = Catalog.load(self.root)
        catalog.enrich_existing()
        backup = save_enriched_catalog(catalog)
        self.assertTrue(backup.is_file())
        reloaded = Catalog.load(self.root)
        self.assertEqual(reloaded.entries[0].values["win32_args"], "/S")
        self.assertEqual(reloaded.entries[0].values["version"], "7.69")

    def test_version_and_name_helpers(self) -> None:
        self.assertEqual(compare_versions("7.80", "7.69"), 1)
        self.assertEqual(compare_versions("1.9", "1.10"), -1)
        self.assertEqual(
            normalized_name("reaper780_x64-install.exe"),
            "reaper780",
        )

    def test_recommend_silent_args_uses_most_common_vendor_configuration(
        self,
    ) -> None:
        catalog = Catalog.load(self.root)
        catalog.entries[0].values["vendor"] = "Cockos Incorporated"
        catalog.entries[0].values["win32_args"] = "/S"
        second = dict(catalog.entries[0].values)
        second["filename"] = "reaper-extra.exe"
        second["name"] = "REAPER Extra"
        from CatalogManager.models import CatalogEntry

        catalog.entries.append(CatalogEntry(row_index=1, values=second))

        recommendation, sources = catalog.recommend_silent_args("Cockos")

        self.assertEqual(recommendation, "/S")
        self.assertEqual(sources, ["REAPER", "REAPER Extra"])

    def test_recommend_silent_args_falls_back_to_brand_subfolder(self) -> None:
        catalog = Catalog.load(self.root)
        catalog.entries[0].values["vendor"] = ""
        catalog.entries[0].values["menu_subfolder"] = "fabfilter"
        catalog.entries[0].values["win32_args"] = "/VERYSILENT"

        recommendation, sources = catalog.recommend_silent_args(
            "FabFilter", "fabfilter"
        )

        self.assertEqual(recommendation, "/VERYSILENT")
        self.assertEqual(sources, ["REAPER"])

    @patch("CatalogManager.catalog.inspect_installer")
    def test_apply_update_replaces_installer_and_preserves_configuration(
        self, inspect
    ) -> None:
        incoming_dir = self.root / "Incoming"
        incoming_dir.mkdir()
        new_installer = incoming_dir / "reaper780_x64-install.exe"
        new_installer.write_bytes(b"new installer")
        inspect.side_effect = [
            InstallerMetadata(
                path=self.old_installer,
                filename=self.old_installer.name,
                product_name="REAPER",
                vendor="Cockos",
                version="7.69",
                sha256="old",
            ),
            InstallerMetadata(
                path=new_installer,
                filename=new_installer.name,
                product_name="REAPER",
                vendor="Cockos",
                version="7.80",
                sha256="new",
            ),
        ]
        catalog = Catalog.load(self.root)
        catalog.enrich_existing()
        result = catalog.scan_incoming(incoming_dir)[0]

        backup_dir = apply_changes(catalog, [result], [])

        self.assertTrue((self.installers / new_installer.name).is_file())
        self.assertFalse(self.old_installer.exists())
        self.assertTrue(
            (backup_dir / "Installers" / "daw" / self.old_installer.name).is_file()
        )
        reloaded = Catalog.load(self.root)
        self.assertEqual(reloaded.entries[0].filename, new_installer.name)
        self.assertEqual(reloaded.entries[0].version, "7.80")
        self.assertEqual(reloaded.entries[0].name, "REAPER")
        self.assertEqual(reloaded.entries[0].values["win32_args"], "/S")

    def test_manual_update_can_publish_when_old_installer_is_missing(self) -> None:
        self.old_installer.unlink()
        incoming_dir = self.root / "Incoming"
        incoming_dir.mkdir()
        new_installer = incoming_dir / "reaper773_x64-installer.exe"
        new_installer.write_bytes(b"new installer")
        catalog = Catalog.load(self.root)
        entry = catalog.entries[0]
        self.assertIsNone(entry.installer_path)
        result = ScanResult(
            incoming=InstallerMetadata(
                path=new_installer,
                filename=new_installer.name,
                product_name="REAPER",
                version="7.73",
                sha256="new",
            ),
            status="update",
            matched_entry=entry,
            confidence=1.0,
            reasons=["manually associated by user"],
        )

        apply_changes(catalog, [result], [])

        published = self.root / "Installers" / "daw" / new_installer.name
        self.assertTrue(published.is_file())
        reloaded = Catalog.load(self.root)
        self.assertEqual(reloaded.entries[0].filename, new_installer.name)
        self.assertEqual(reloaded.entries[0].version, "7.73")
        self.assertEqual(reloaded.entries[0].values["win32_args"], "/S")

    def test_apply_update_renames_only_when_name_matches_old_filename_stem(
        self,
    ) -> None:
        catalog = Catalog.load(self.root)
        entry = catalog.entries[0]
        entry.values["name"] = Path(entry.filename).stem
        entry.values["id"] = "valhalla-supermassive-v1-3-0"
        incoming_dir = self.root / "Incoming"
        incoming_dir.mkdir()
        new_installer = incoming_dir / "ValhallaSupermassiveWin_V6_0_1.exe"
        new_installer.write_bytes(b"new installer")
        result = ScanResult(
            incoming=InstallerMetadata(
                path=new_installer,
                filename=new_installer.name,
                version="6.0.1",
                sha256="new",
            ),
            status="update",
            matched_entry=entry,
            confidence=1.0,
            reasons=["manually associated by user"],
        )

        apply_changes(catalog, [result], [])

        reloaded = Catalog.load(self.root)
        self.assertEqual(reloaded.entries[0].name, "ValhallaSupermassive")
        self.assertEqual(reloaded.entries[0].filename, new_installer.name)
        self.assertEqual(reloaded.entries[0].package_id, "valhalla-supermassive-v1-3-0")

    def test_apply_update_keeps_custom_name_even_if_filename_is_versioned(
        self,
    ) -> None:
        catalog = Catalog.load(self.root)
        entry = catalog.entries[0]
        entry.values["name"] = "ValhallaDelay"
        incoming_dir = self.root / "Incoming"
        incoming_dir.mkdir()
        new_installer = incoming_dir / "ValhallaDelayWin_V3_0_5.exe"
        new_installer.write_bytes(b"new installer")
        result = ScanResult(
            incoming=InstallerMetadata(
                path=new_installer,
                filename=new_installer.name,
                version="3.0.5",
                sha256="new",
            ),
            status="update",
            matched_entry=entry,
            confidence=1.0,
            reasons=["manually associated by user"],
        )

        apply_changes(catalog, [result], [])

        reloaded = Catalog.load(self.root)
        self.assertEqual(reloaded.entries[0].name, "ValhallaDelay")
        self.assertEqual(reloaded.entries[0].filename, new_installer.name)


if __name__ == "__main__":
    unittest.main()
