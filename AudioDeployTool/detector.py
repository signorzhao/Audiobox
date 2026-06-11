"""Installed-state and installed-version detection."""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _expand(path: str) -> str:
    return os.path.expandvars(os.path.expanduser(path))


def _tokens(value: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", value.lower())
    out: set[str] = set()
    for token in raw:
        if len(token) < 3:
            continue
        if token.isdigit():
            continue
        if re.fullmatch(r"v?\d+", token):
            continue
        out.add(token)
    return out


def _name_matches(expected: str, display_name: str) -> bool:
    expected_tokens = _tokens(expected)
    display_tokens = _tokens(display_name)
    if not expected_tokens or not display_tokens:
        return False

    if expected_tokens <= display_tokens:
        return True

    long_expected = {token for token in expected_tokens if len(token) >= 6}
    return bool(long_expected & display_tokens)


def compare_versions(left: str, right: str) -> int | None:
    """Return 1/0/-1 when left is greater/equal/less than right."""

    if not left.strip() or not right.strip():
        return None

    def parts(value: str) -> tuple[int | str, ...]:
        tokens = re.findall(r"\d+|[a-z]+", value.lower())
        return tuple(int(token) if token.isdigit() else token for token in tokens)

    left_parts = parts(left)
    right_parts = parts(right)
    if not left_parts or not right_parts:
        return None
    try:
        return (left_parts > right_parts) - (left_parts < right_parts)
    except TypeError:
        return None


@dataclass(frozen=True)
class InstallStatus:
    installed: bool
    installed_version: str = ""
    target_version: str = ""
    update_available: bool = False


class InstallDetector:
    def __init__(self, global_settings: dict[str, Any]):
        self.vst_paths: dict[str, list[str]] = global_settings.get("vst_paths", {})
        self.registry_detection = global_settings.get("registry_detection", True) is not False
        self.platform = sys.platform

    def is_installed(self, pkg_config: dict[str, Any]) -> bool:
        return self.get_status(pkg_config).installed

    def get_status(self, pkg_config: dict[str, Any]) -> InstallStatus:
        target_version = str(pkg_config.get("version", "")).strip()
        if self.platform != "win32":
            return InstallStatus(False, target_version=target_version)

        detected_installed = False
        detected_version = ""

        absolute = pkg_config.get("check_absolute_path")
        if absolute:
            absolute_path = Path(_expand(absolute))
            if absolute_path.exists():
                detected_installed = True
                detected_version = self._file_version(absolute_path)
                if detected_version or not target_version:
                    return self._status_from_version(target_version, detected_version)

        vst_file = pkg_config.get("check_vst_file")
        vst_format = pkg_config.get("vst_format")
        if vst_file and vst_format:
            for base in self.vst_paths.get(vst_format, []):
                candidate = Path(_expand(base)) / vst_file
                if candidate.exists():
                    detected_installed = True
                    detected_version = self._file_version(candidate)
                    if detected_version or not target_version:
                        return self._status_from_version(target_version, detected_version)

        if self.registry_detection:
            registered_version = self._registered_app_version(pkg_config)
            if registered_version is not None:
                return self._status_from_version(target_version, registered_version)

        if detected_installed:
            return self._status_from_version(target_version, detected_version)

        return InstallStatus(False, target_version=target_version)

    def _status_from_version(
        self,
        target_version: str,
        installed_version: str = "",
    ) -> InstallStatus:
        comparison = compare_versions(target_version, installed_version)
        return InstallStatus(
            installed=True,
            installed_version=installed_version,
            target_version=target_version,
            update_available=comparison is not None and comparison > 0,
        )

    def _file_version(self, path: Path) -> str:
        if self.platform != "win32" or not path.is_file():
            return ""
        try:
            import ctypes
            from ctypes import wintypes
        except ImportError:
            return ""

        try:
            version = ctypes.windll.version
            size = version.GetFileVersionInfoSizeW(str(path), None)
            if not size:
                return ""
            buffer = ctypes.create_string_buffer(size)
            if not version.GetFileVersionInfoW(str(path), 0, size, buffer):
                return ""
            value_ptr = ctypes.c_void_p()
            value_len = wintypes.UINT()
            for key in ("ProductVersion", "FileVersion"):
                for language in ("040904b0", "040904e4", "000004b0"):
                    query = rf"\StringFileInfo\{language}\{key}"
                    if version.VerQueryValueW(
                        buffer,
                        query,
                        ctypes.byref(value_ptr),
                        ctypes.byref(value_len),
                    ):
                        value = ctypes.wstring_at(value_ptr, value_len.value)
                        value = value.rstrip("\x00").strip()
                        if value:
                            return value
        except Exception:
            return ""
        return ""

    def _is_registered_app(self, pkg_config: dict[str, Any]) -> bool:
        return self._registered_app_version(pkg_config) is not None

    def _registered_app_version(self, pkg_config: dict[str, Any]) -> str | None:
        expected = str(
            pkg_config.get("check_registry_name")
            or pkg_config.get("name")
            or ""
        ).strip()
        if not expected:
            return None

        try:
            import winreg
        except ImportError:
            return None

        roots = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]

        for root, subkey in roots:
            try:
                with winreg.OpenKey(root, subkey) as key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            child_name = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, child_name) as child:
                                display_name, _ = winreg.QueryValueEx(child, "DisplayName")
                                try:
                                    display_version, _ = winreg.QueryValueEx(
                                        child,
                                        "DisplayVersion",
                                    )
                                except OSError:
                                    display_version = ""
                        except OSError:
                            continue
                        if _name_matches(expected, str(display_name)):
                            return str(display_version).strip()
            except OSError:
                continue

        return None
