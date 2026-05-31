"""已安装状态检测。

策略：
- Windows：支持绝对路径检测 + VST 池遍历检测 + 已安装程序注册表检测
- macOS / 其他平台：本期不参与检测，统一返回 False（保留扩展点）
"""

from __future__ import annotations

import os
import re
import sys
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


class InstallDetector:
    def __init__(self, global_settings: dict[str, Any]):
        self.vst_paths: dict[str, list[str]] = global_settings.get("vst_paths", {})
        self.registry_detection = global_settings.get("registry_detection", True) is not False
        self.platform = sys.platform

    def is_installed(self, pkg_config: dict[str, Any]) -> bool:
        if self.platform != "win32":
            # macOS 暂不参与检测，留待后续扩展
            return False

        absolute = pkg_config.get("check_absolute_path")
        if absolute and Path(_expand(absolute)).exists():
            return True

        vst_file = pkg_config.get("check_vst_file")
        vst_format = pkg_config.get("vst_format")
        if vst_file and vst_format:
            for base in self.vst_paths.get(vst_format, []):
                candidate = Path(_expand(base)) / vst_file
                if candidate.exists():
                    return True

        if self.registry_detection and self._is_registered_app(pkg_config):
            return True

        return False

    def _is_registered_app(self, pkg_config: dict[str, Any]) -> bool:
        expected = str(
            pkg_config.get("check_registry_name")
            or pkg_config.get("name")
            or ""
        ).strip()
        if not expected:
            return False

        try:
            import winreg
        except ImportError:
            return False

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
                        except OSError:
                            continue
                        if _name_matches(expected, str(display_name)):
                            return True
            except OSError:
                continue

        return False
