"""安装执行引擎：排序、调用 subprocess、运行 post_install_cmd、推进进度条。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from detector import InstallDetector
from install_command import build_command, requires_installer_file
from logger import ErrorLogger
from menu import MenuItem


# Windows MSI/installer 返回码 3010 表示成功但需要重启
_SUCCESS_CODES = {0, 3010}


def _parse_success_codes(pkg_config: dict[str, Any]) -> set[int]:
    raw = str(pkg_config.get("success_codes", "")).strip()
    if not raw:
        return set(_SUCCESS_CODES)

    codes = set(_SUCCESS_CODES)
    for part in raw.replace(";", ",").replace(" ", ",").split(","):
        if not part:
            continue
        try:
            codes.add(int(part))
        except ValueError:
            continue
    return codes


@dataclass
class InstallResult:
    name: str
    success: bool
    return_code: int | None
    help_text: str
    skipped: bool = False


def _sort_by_priority(items: list[MenuItem]) -> list[MenuItem]:
    """is_priority=true 的排在最前，保持稳定排序。"""
    priority = [it for it in items if it.pkg_config.get("is_priority")]
    rest = [it for it in items if not it.pkg_config.get("is_priority")]
    return priority + rest


class Executor:
    def __init__(
        self,
        i18n: dict[str, str],
        logger: ErrorLogger,
        console: Console | None = None,
        base_dir: Path | None = None,
        dry_run: bool = False,
        detector: InstallDetector | None = None,
    ):
        self.i18n = i18n
        self.logger = logger
        self.console = console or Console()
        self.base_dir = base_dir or Path.cwd()
        self.dry_run = dry_run
        self.detector = detector

    def run(
        self,
        items: list[MenuItem],
        *,
        show_progress: bool = True,
        on_item_begin: Callable[[int, int, MenuItem], None] | None = None,
        on_item_end: Callable[[int, int], None] | None = None,
    ) -> list[InstallResult]:
        if not items:
            return []

        ordered = _sort_by_priority(items)
        results: list[InstallResult] = []
        n = len(ordered)

        if not show_progress:
            for i, item in enumerate(ordered):
                if on_item_begin:
                    on_item_begin(i, n, item)
                results.append(self._install_one(item))
                if on_item_end:
                    on_item_end(i, n)
            return results

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TimeElapsedColumn(),
            console=self.console,
        ) as progress:
            total_task = progress.add_task(
                f"[yellow]{self.i18n['progress_total']}", total=n
            )

            for i, item in enumerate(ordered):
                if on_item_begin:
                    on_item_begin(i, n, item)
                desc = self.i18n["progress_current"].format(app_name=item.display_name)
                progress.update(total_task, description=f"[cyan]{desc}")
                results.append(self._install_one(item))
                if on_item_end:
                    on_item_end(i, n)
                progress.advance(total_task)

        return results

    def _install_one(self, item: MenuItem) -> InstallResult:
        cmd = build_command(item.installer_path, item.pkg_config, self.base_dir)
        help_text = item.pkg_config.get("help_text", "")

        if self.dry_run:
            return InstallResult(
                name=item.display_name,
                success=True,
                return_code=0,
                help_text=self.i18n.get("dry_run_result", "Dry run: command not executed."),
            )

        if requires_installer_file(item.pkg_config) and not item.installer_path.exists():
            self.logger.log_install(
                app_name=item.display_name,
                cmd=cmd,
                return_code=None,
                success=False,
                exception=f"installer not found: {item.installer_path}",
            )
            return InstallResult(
                name=item.display_name,
                success=False,
                return_code=None,
                help_text=help_text or self.i18n["error_installer_missing"].format(
                    path=str(item.installer_path)
                ),
            )

        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
            )
        except Exception as exc:  # noqa: BLE001 - 顶层兜底
            self.logger.log_install(
                app_name=item.display_name,
                cmd=cmd,
                return_code=None,
                success=False,
                exception=repr(exc),
            )
            return InstallResult(
                name=item.display_name,
                success=False,
                return_code=None,
                help_text=help_text,
            )

        success = proc.returncode in _parse_success_codes(item.pkg_config)
        if not success:
            if self.detector is not None and self.detector.is_installed(item.pkg_config):
                self.logger.log_install(
                    app_name=item.display_name,
                    cmd=cmd,
                    return_code=proc.returncode,
                    success=True,
                    stdout=proc.stdout or "",
                    stderr=proc.stderr or "",
                    note="Installer returned a non-zero code, but post-install detection passed.",
                )
                return InstallResult(
                    name=item.display_name,
                    success=True,
                    return_code=proc.returncode,
                    help_text=self.i18n.get(
                        "install_verified_after_nonzero",
                        "Installer returned {code}, but post-install detection passed.",
                    ).format(code=proc.returncode),
                )

            self.logger.log_install(
                app_name=item.display_name,
                cmd=cmd,
                return_code=proc.returncode,
                success=False,
                stdout=proc.stdout or "",
                stderr=proc.stderr or "",
            )
            return InstallResult(
                name=item.display_name,
                success=False,
                return_code=proc.returncode,
                help_text=help_text,
            )

        self.logger.log_install(
            app_name=item.display_name,
            cmd=cmd,
            return_code=proc.returncode,
            success=True,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
        )

        # 成功后执行 post_install_cmd 钩子
        post_cmd = item.pkg_config.get("post_install_cmd")
        if post_cmd:
            try:
                subprocess.run(post_cmd, shell=True, capture_output=True, text=True)
            except Exception as exc:  # noqa: BLE001 - hook 失败不影响主流程
                self.logger.log_install(
                    app_name=f"{item.display_name} (post_install)",
                    cmd=post_cmd,
                    return_code=None,
                    success=False,
                    exception=repr(exc),
                )

        return InstallResult(
            name=item.display_name,
            success=True,
            return_code=proc.returncode,
            help_text=help_text,
        )
