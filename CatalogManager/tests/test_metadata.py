from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from CatalogManager.metadata import (
    detect_installer_type,
    display_name_from_filename,
    preferred_display_name,
)
from CatalogManager.models import InstallerMetadata, ValidationResult
from CatalogManager.validator import (
    _determine_verdict,
    _snapshot_files,
    build_install_command,
    save_validation_report,
)


class MetadataTests(unittest.TestCase):
    def test_detects_inno_setup_signature(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / "setup.exe"
            installer.write_bytes(b"MZ" + b"\0" * 32 + b"Inno Setup Setup Data")

            installer_type, args, source = detect_installer_type(installer)

        self.assertEqual(installer_type, "inno")
        self.assertEqual(args, "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART")
        self.assertEqual(source, "binary signature")

    def test_detects_nsis_signature(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            installer = Path(directory) / "setup.exe"
            installer.write_bytes(b"MZ Nullsoft Install System")

            installer_type, args, _ = detect_installer_type(installer)

        self.assertEqual(installer_type, "nsis")
        self.assertEqual(args, "/S")

    def test_extracts_compact_reaper_version_from_filename(self) -> None:
        from CatalogManager.metadata import version_from_filename

        self.assertEqual(
            version_from_filename("reaper773_x64-install.exe"),
            "7.73",
        )

    def test_msi_command_uses_msiexec(self) -> None:
        metadata = InstallerMetadata(
            path=Path(r"C:\Incoming\plugin.msi"),
            filename="plugin.msi",
            installer_type="msi",
        )

        command = build_install_command(metadata, "/qn /norestart")

        self.assertEqual(command[0:3], ["msiexec.exe", "/i", str(metadata.path)])
        self.assertIn("/qn", command)

    def test_exe_command_does_not_use_shell(self) -> None:
        metadata = InstallerMetadata(
            path=Path(r"C:\Incoming\plugin setup.exe"),
            filename="plugin setup.exe",
        )

        command = build_install_command(metadata, "/S /NORESTART")

        self.assertEqual(command[0], str(metadata.path))
        self.assertEqual(command[1:], ["/S", "/NORESTART"])

    def test_snapshot_includes_directory_plugin_bundles(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "Example.vst3"
            bundle.mkdir()

            snapshot = _snapshot_files((root,), {".vst3"})

        self.assertEqual(snapshot, {str(bundle)})

    def test_verdict_requires_success_evidence_and_no_visible_window(self) -> None:
        verdict, reasons = _determine_verdict(0, False, [], 2)
        self.assertEqual(verdict, "passed")
        self.assertTrue(reasons)

        verdict, _ = _determine_verdict(0, False, ["Setup"], 2)
        self.assertEqual(verdict, "suspicious")

        verdict, _ = _determine_verdict(0, False, [], 0)
        self.assertEqual(verdict, "failed")

    def test_validation_report_contains_installer_and_evidence(self) -> None:
        metadata = InstallerMetadata(
            path=Path(r"C:\Incoming\plugin.exe"),
            filename="plugin.exe",
            product_name="Example Plugin",
            sha256="abc",
        )
        result = ValidationResult(
            command=["plugin.exe", "/S"],
            return_code=0,
            verdict="passed",
            new_vst_files=[r"C:\Program Files\Common Files\VST3\Example.vst3"],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = save_validation_report(result, metadata, Path(directory))
            content = path.read_text(encoding="utf-8")

        self.assertIn('"Example Plugin"', content)
        self.assertIn('"passed"', content)
        self.assertIn("Example.vst3", content)

class DisplayNameTests(unittest.TestCase):
    def test_strips_version_and_platform_tokens_from_stem(self) -> None:
        self.assertEqual(
            display_name_from_filename("ValhallaSupermassiveWin_V1_3_0.exe"),
            "ValhallaSupermassive",
        )
        self.assertEqual(
            display_name_from_filename("ValhallaSupermassiveWin_V6_0_1.exe"),
            "ValhallaSupermassive",
        )
        self.assertEqual(
            display_name_from_filename("ValhallaPlateWin_1_6_3b3.exe"),
            "ValhallaPlate",
        )
        self.assertEqual(
            display_name_from_filename("vlc-3.0.23-win64.exe"),
            "vlc",
        )
        self.assertEqual(
            display_name_from_filename("OBS-Studio-32.1.2-Windows-x64-Installer.exe"),
            "OBS-Studio",
        )
        self.assertEqual(
            display_name_from_filename("soothe2_v133_Win.exe"),
            "soothe2",
        )
        self.assertEqual(
            display_name_from_filename("Infected Mushroom - Manipulator Setup (v1.4.9).exe"),
            "Infected Mushroom - Manipulator",
        )
        self.assertEqual(
            display_name_from_filename("GLM_5_2_0_Setup_May12.2025.exe"),
            "GLM",
        )

    def test_keeps_already_clean_names(self) -> None:
        self.assertEqual(display_name_from_filename("ValhallaDelay.exe"), "ValhallaDelay")
        self.assertEqual(display_name_from_filename("soothe2.exe"), "soothe2")
        self.assertEqual(display_name_from_filename("DeepL.exe"), "DeepL")

    def test_prefers_product_name_over_filename(self) -> None:
        self.assertEqual(
            preferred_display_name(
                "ValhallaDelay",
                "ValhallaDelayWin_V3_0_5.exe",
            ),
            "ValhallaDelay",
        )
        self.assertEqual(
            preferred_display_name("", "ValhallaDelayWin_V3_0_5.exe"),
            "ValhallaDelay",
        )
        self.assertEqual(
            preferred_display_name("   ", "ValhallaSupermassiveWin_V1_3_0.exe"),
            "ValhallaSupermassive",
        )

if __name__ == "__main__":
    unittest.main()
