from __future__ import annotations

import csv
import ctypes
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .models import InstallerMetadata, ValidationResult


VST_ROOTS = (
    Path(r"C:\Program Files\Common Files\VST3"),
    Path(r"C:\Program Files\VSTPlugins"),
    Path(r"C:\Program Files\Steinberg\VstPlugins"),
    Path(r"C:\Program Files\Common Files\Avid\Audio\Plug-Ins"),
)
PROGRAM_ROOTS = (
    Path(r"C:\Program Files"),
    Path(r"C:\Program Files (x86)"),
)
SUCCESS_CODES = {0, 1641, 3010}


def _snapshot_files(roots: tuple[Path, ...], suffixes: set[str]) -> set[str]:
    found: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for path in root.rglob("*"):
                if path.suffix.lower() in suffixes and (
                    path.is_file() or path.is_dir()
                ):
                    found.add(str(path))
        except (OSError, PermissionError):
            continue
    return found


def _snapshot_top_level_programs() -> set[str]:
    found: set[str] = set()
    for root in PROGRAM_ROOTS:
        if not root.is_dir():
            continue
        try:
            found.update(str(path) for path in root.iterdir() if path.is_dir())
        except (OSError, PermissionError):
            continue
    return found


def _query_registry_value(key, name: str) -> str:
    try:
        import winreg

        value, _ = winreg.QueryValueEx(key, name)
        return str(value).strip()
    except OSError:
        return ""


def _snapshot_registry_apps() -> dict[str, dict[str, str]]:
    if sys.platform != "win32":
        return {}
    try:
        import winreg
    except ImportError:
        return {}

    found: dict[str, dict[str, str]] = {}
    roots = (
        ("HKLM64", winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ("HKLM32", winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        ("HKCU", winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for root_name, root, subkey in roots:
        try:
            with winreg.OpenKey(root, subkey) as key:
                for index in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        child_name = winreg.EnumKey(key, index)
                        with winreg.OpenKey(key, child_name) as child:
                            display_name = _query_registry_value(child, "DisplayName")
                            if not display_name:
                                continue
                            identity = f"{root_name}\\{child_name}"
                            found[identity] = {
                                "display_name": display_name,
                                "display_version": _query_registry_value(
                                    child, "DisplayVersion"
                                ),
                                "publisher": _query_registry_value(child, "Publisher"),
                                "install_location": _query_registry_value(
                                    child, "InstallLocation"
                                ),
                                "uninstall_string": _query_registry_value(
                                    child, "UninstallString"
                                ),
                                "quiet_uninstall_string": _query_registry_value(
                                    child, "QuietUninstallString"
                                ),
                                "registry_key": identity,
                            }
                    except OSError:
                        continue
        except OSError:
            continue
    return found


def _snapshot_services() -> set[str]:
    if sys.platform != "win32":
        return set()
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services"
        ) as key:
            return {
                winreg.EnumKey(key, index)
                for index in range(winreg.QueryInfoKey(key)[0])
            }
    except OSError:
        return set()


def _snapshot_processes() -> set[str]:
    if sys.platform != "win32":
        return set()
    try:
        output = subprocess.check_output(
            ["tasklist.exe", "/fo", "csv", "/nh"],
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    rows = csv.reader(output.splitlines())
    return {row[0].strip() for row in rows if row}


def _visible_windows() -> set[str]:
    if sys.platform != "win32":
        return set()
    user32 = ctypes.windll.user32
    titles: set[str] = set()
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.strip()
        if title:
            titles.add(title)
        return True

    user32.EnumWindows(callback_type(callback), 0)
    return titles


def build_install_command(metadata: InstallerMetadata, silent_args: str) -> list[str]:
    args = shlex.split(silent_args, posix=False)
    if metadata.path.suffix.lower() == ".msi":
        return ["msiexec.exe", "/i", str(metadata.path), *args]
    return [str(metadata.path), *args]


def _determine_verdict(
    return_code: int | None,
    timed_out: bool,
    visible_windows: list[str],
    evidence_count: int,
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if timed_out:
        return "failed", ["安装进程超过等待时间"]
    if visible_windows:
        reasons.append("安装期间出现新的可见窗口，可能并非完全静默")
    if return_code not in SUCCESS_CODES:
        reasons.append(f"安装器返回码 {return_code} 不在已知成功码中")
    if evidence_count == 0:
        reasons.append("未发现程序目录、注册表、服务或插件文件变化")

    if return_code in SUCCESS_CODES and evidence_count > 0 and not visible_windows:
        return "passed", ["成功返回、未发现交互窗口且检测到安装证据"]
    if return_code in SUCCESS_CODES and evidence_count > 0:
        return "suspicious", reasons
    if evidence_count > 0:
        reasons.append("虽然返回码异常，但检测到了安装证据")
        return "suspicious", reasons
    return "failed", reasons


def validate_install(
    metadata: InstallerMetadata,
    silent_args: str,
    timeout_seconds: int = 600,
    settle_seconds: int = 5,
) -> ValidationResult:
    before_programs = _snapshot_top_level_programs()
    before_vst = _snapshot_files(VST_ROOTS, {".dll", ".vst3", ".aaxplugin"})
    before_registry = _snapshot_registry_apps()
    before_services = _snapshot_services()
    before_processes = _snapshot_processes()
    before_windows = _visible_windows()
    command = build_install_command(metadata, silent_args)
    observed_processes: set[str] = set()
    observed_windows: set[str] = set()
    started = time.monotonic()

    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
        env=os.environ.copy(),
    )
    timed_out = False
    while process.poll() is None:
        if time.monotonic() - started > timeout_seconds:
            timed_out = True
            process.kill()
            break
        observed_processes.update(_snapshot_processes() - before_processes)
        observed_windows.update(_visible_windows() - before_windows)
        time.sleep(0.5)
    stdout, stderr = process.communicate()
    settle_deadline = time.monotonic() + settle_seconds
    while not timed_out and time.monotonic() < settle_deadline:
        observed_processes.update(_snapshot_processes() - before_processes)
        observed_windows.update(_visible_windows() - before_windows)
        time.sleep(0.5)
    duration = time.monotonic() - started
    return_code = None if timed_out else process.returncode

    after_programs = _snapshot_top_level_programs()
    after_vst = _snapshot_files(VST_ROOTS, {".dll", ".vst3", ".aaxplugin"})
    after_registry = _snapshot_registry_apps()
    after_services = _snapshot_services()
    changed_registry_keys = sorted(
        key
        for key, details in after_registry.items()
        if key not in before_registry or before_registry[key] != details
    )
    registry_details = [after_registry[key] for key in changed_registry_keys]
    new_programs = sorted(after_programs - before_programs)
    new_vst = sorted(after_vst - before_vst)
    new_services = sorted(after_services - before_services)
    evidence_count = (
        len(new_programs)
        + len(new_vst)
        + len(registry_details)
        + len(new_services)
    )
    verdict, reasons = _determine_verdict(
        return_code,
        timed_out,
        sorted(observed_windows),
        evidence_count,
    )
    return ValidationResult(
        command=command,
        return_code=return_code,
        timed_out=timed_out,
        duration_seconds=duration,
        verdict=verdict,
        verdict_reasons=reasons,
        visible_windows=sorted(observed_windows),
        observed_new_processes=sorted(observed_processes),
        new_services=new_services,
        new_program_paths=new_programs,
        new_vst_files=new_vst,
        new_registry_apps=[
            detail["display_name"] for detail in registry_details
        ],
        registry_details=registry_details,
        stdout=stdout or "",
        stderr=stderr or "",
    )


def save_validation_report(
    result: ValidationResult,
    metadata: InstallerMetadata,
    report_dir: Path,
) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_name = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in Path(metadata.filename).stem
    ).strip("-")
    path = report_dir / f"{timestamp}-{safe_name or 'installer'}.json"
    payload = {
        "installer": {
            "filename": metadata.filename,
            "path": str(metadata.path),
            "sha256": metadata.sha256,
            "product_name": metadata.product_name,
            "vendor": metadata.vendor,
            "version": metadata.version,
            "installer_type": metadata.installer_type,
        },
        "validation": asdict(result),
    }
    with path.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    return path
