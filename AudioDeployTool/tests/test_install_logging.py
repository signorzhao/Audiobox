from __future__ import annotations

import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from executor import Executor, InstallResult
from logger import ErrorLogger
from menu import MenuItem
from reporter import render_report

from rich.console import Console


I18N = {
    "progress_total": "total",
    "progress_current": "installing {app_name}",
    "error_installer_missing": "missing: {path}",
    "install_verified_after_nonzero": "Installer returned {code}, but post-install detection passed.",
    "dry_run_result": "Dry run: command not executed.",
    "report_title": "Summary",
    "col_app": "App",
    "col_status": "Status",
    "col_help": "Help",
    "status_success": "Success",
    "status_failed": "Failed",
    "msg_log_written": "Install log written to: {path}",
    "msg_done": "Done",
}


def _item(directory: Path, name: str = "ValhallaDelay", filename: str = "plugin.exe", **pkg) -> MenuItem:
    installer = directory / filename
    installer.write_text("installer", encoding="utf-8")
    pkg_config = {"name": name, "category": "PLUGIN", **pkg}
    return MenuItem(filename, installer, pkg_config, True, False)


def _run(logger: ErrorLogger, items: list[MenuItem], **kwargs) -> list[InstallResult]:
    executor = Executor(I18N, logger, console=Console(file=StringIO()), **kwargs)
    return executor.run(items, show_progress=False)


class LoggerTests(unittest.TestCase):
    def test_log_install_creates_logs_dir_and_install_filename(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            logs_dir = Path(directory) / "logs"
            logger = ErrorLogger(logs_dir)
            self.assertIsNone(logger.path)
            self.assertFalse(logs_dir.exists())

            logger.log_install(
                "ValhallaDelay",
                '"C:\\\\Installers\\\\ValhallaDelayWin_V3_0_5.exe" /VERYSILENT',
                0,
                success=True,
            )
            logger.close()

            self.assertTrue(logs_dir.is_dir())
            self.assertIsNotNone(logger.path)
            assert logger.path is not None
            self.assertTrue(logger.path.name.startswith("install_"))
            self.assertTrue(logger.path.name.endswith(".log"))
            self.assertFalse(logger.path.name.startswith("error_"))
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("install log", text)
            self.assertIn("SUCCESS: ValhallaDelay", text)
            self.assertIn("cmd        :", text)
            self.assertIn("ValhallaDelayWin_V3_0_5.exe", text)
            self.assertIn("return_code: 0", text)

    def test_log_failure_wrapper_writes_failed_details(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            logger = ErrorLogger(Path(directory) / "logs")
            logger.log_failure(
                "Broken",
                "broken.exe",
                1,
                stdout="out",
                stderr="err",
                exception="boom",
            )
            logger.close()
            assert logger.path is not None
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("FAILED: Broken", text)
            self.assertIn("return_code: 1", text)
            self.assertIn("exception  : boom", text)
            self.assertIn("stderr     :\nerr", text)
            self.assertIn("stdout     :\nout", text)


class ExecutorLoggingTests(unittest.TestCase):
    def test_successful_return_code_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = _item(root)
            logger = ErrorLogger(root / "logs")
            with patch("executor.subprocess.run") as run:
                run.return_value = SimpleNamespace(returncode=0, stdout="ok", stderr="")
                results = _run(logger, [item])
            logger.close()

            self.assertTrue(results[0].success)
            self.assertEqual(results[0].return_code, 0)
            assert logger.path is not None
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("SUCCESS: ValhallaDelay", text)
            self.assertIn("return_code: 0", text)
            self.assertIn(str(item.installer_path), text)
            self.assertIn("stdout     :\nok", text)

    def test_missing_installer_is_logged_as_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = root / "gone.exe"
            item = MenuItem(
                "gone.exe",
                missing,
                {"name": "GoneApp", "category": "PLUGIN"},
                True,
                False,
            )
            logger = ErrorLogger(root / "logs")
            results = _run(logger, [item])
            logger.close()

            self.assertFalse(results[0].success)
            assert logger.path is not None
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("FAILED: GoneApp", text)
            self.assertIn("installer not found:", text)
            self.assertIn("return_code: None", text)

    def test_exception_is_logged_as_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = _item(root)
            logger = ErrorLogger(root / "logs")
            with patch("executor.subprocess.run", side_effect=OSError("cannot start")):
                results = _run(logger, [item])
            logger.close()

            self.assertFalse(results[0].success)
            assert logger.path is not None
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("FAILED: ValhallaDelay", text)
            self.assertIn("cannot start", text)

    def test_failed_return_code_is_logged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = _item(root)
            logger = ErrorLogger(root / "logs")
            with patch("executor.subprocess.run") as run:
                run.return_value = SimpleNamespace(returncode=2, stdout="", stderr="nope")
                results = _run(logger, [item])
            logger.close()

            self.assertFalse(results[0].success)
            assert logger.path is not None
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("FAILED: ValhallaDelay", text)
            self.assertIn("return_code: 2", text)
            self.assertIn("stderr     :\nnope", text)

    def test_nonzero_with_detection_override_is_logged_as_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = _item(root)
            logger = ErrorLogger(root / "logs")
            detector = SimpleNamespace(is_installed=lambda _pkg: True)
            with patch("executor.subprocess.run") as run:
                run.return_value = SimpleNamespace(returncode=7, stdout="", stderr="warn")
                results = _run(logger, [item], detector=detector)
            logger.close()

            self.assertTrue(results[0].success)
            self.assertEqual(results[0].return_code, 7)
            assert logger.path is not None
            text = logger.path.read_text(encoding="utf-8")
            self.assertIn("SUCCESS: ValhallaDelay", text)
            self.assertIn("return_code: 7", text)
            self.assertIn("post-install detection passed", text)
            self.assertIn("stderr     :\nwarn", text)

    def test_dry_run_does_not_write_a_log(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            item = _item(root)
            logger = ErrorLogger(root / "logs")
            results = _run(logger, [item], dry_run=True)
            logger.close()
            self.assertTrue(results[0].success)
            self.assertIsNone(logger.path)
            self.assertFalse((root / "logs").exists())


class ReporterTests(unittest.TestCase):
    def test_report_shows_log_path_when_all_succeeded(self) -> None:
        buf = StringIO()
        console = Console(file=buf, width=120, color_system=None)
        results = [InstallResult("ValhallaDelay", True, 0, "")]
        render_report(results, I18N, log_path="/tmp/logs/install_20261203_123000.log", console=console)
        output = buf.getvalue()
        self.assertIn("Install log written to: /tmp/logs/install_20261203_123000.log", output)
        self.assertIn("Success", output)

    def test_report_shows_log_path_on_failure(self) -> None:
        buf = StringIO()
        console = Console(file=buf, width=120, color_system=None)
        results = [InstallResult("Broken", False, 1, "help")]
        render_report(results, I18N, log_path="C:\\logs\\install_1.log", console=console)
        self.assertIn("Install log written to: C:\\logs\\install_1.log", buf.getvalue())

    def test_report_omits_log_line_when_path_is_missing(self) -> None:
        buf = StringIO()
        console = Console(file=buf, width=120, color_system=None)
        results = [InstallResult("ValhallaDelay", True, 0, "")]
        render_report(results, I18N, log_path=None, console=console)
        self.assertNotIn("Install log written to:", buf.getvalue())


class GuiReportMessageTests(unittest.TestCase):
    def test_format_report_plain_includes_log_path_on_success(self) -> None:
        from gui_main import _format_report_plain

        text = _format_report_plain(
            [InstallResult("ValhallaDelay", True, 0, "")],
            {
                "report_title": "Summary",
                "status_success": "Success",
                "status_failed": "Failed",
                "msg_done": "Done",
                "msg_log_written": "Install log written to: {path}",
            },
            log_path="/app/logs/install_20261203_123000.log",
        )
        self.assertIn("ValhallaDelay: Success", text)
        self.assertIn("Install log written to: /app/logs/install_20261203_123000.log", text)

    def test_format_report_plain_omits_log_line_without_path(self) -> None:
        from gui_main import _format_report_plain

        text = _format_report_plain(
            [InstallResult("ValhallaDelay", True, 0, "")],
            {
                "report_title": "Summary",
                "status_success": "Success",
                "status_failed": "Failed",
                "msg_done": "Done",
                "msg_log_written": "Install log written to: {path}",
            },
        )
        self.assertNotIn("Install log written to:", text)


if __name__ == "__main__":
    unittest.main()
