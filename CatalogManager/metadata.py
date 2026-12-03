from __future__ import annotations

import ctypes
import hashlib
import re
import sys
from ctypes import wintypes
from pathlib import Path

from .models import InstallerMetadata


_VERSION_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])v?(\d+(?:[._-]\d+){1,4})(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_INSTALLER_SIGNATURES = (
    ("inno", (b"Inno Setup",), "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART"),
    ("nsis", (b"Nullsoft", b"NSIS"), "/S"),
    ("wix-burn", (b"WiX Burn", b"Burn engine"), "/quiet /norestart"),
    ("installshield", (b"InstallShield",), "/s"),
    ("7zip-sfx", (b"7-Zip SFX", b"7zS.sfx"), "-y"),
)


def calculate_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version_from_filename(filename: str) -> str:
    match = _VERSION_PATTERN.search(Path(filename).stem)
    if not match:
        compact = re.search(r"\breaper\s*(\d)(\d{2})(?=\D|$)", Path(filename).stem, re.I)
        if compact:
            return f"{compact.group(1)}.{compact.group(2)}"
        return ""
    return match.group(1).replace("_", ".").replace("-", ".")


# Slightly broader than _VERSION_PATTERN so display names can drop patch
# suffixes such as b3, v2, or a, plus compact tokens like v144.
_DISPLAY_VERSION_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:v?\d+(?:[._-]\d+){1,4}(?:[a-z]\d*)?|v\d{2,4})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_DATE_TOKEN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"\s*\d{1,2}[._-]\d{2,4}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_FILENAME_NOISE_SUFFIXES = (
    "Installer",
    "Install",
    "Setup",
    "Win64",
    "Win32",
    "Windows",
    "Win",
    "x64",
    "x86",
    "64bit",
    "32bit",
)
_SEPARATOR_RE = re.compile(r"[\s._-]+")


def _squeeze_separators(match: re.Match[str]) -> str:
    token = match.group(0)
    if "-" in token and " " in token:
        return " - "
    if " " in token:
        return " "
    if "-" in token:
        return "-"
    if "_" in token:
        return "_"
    return token[0]


def display_name_from_filename(filename: str) -> str:
    stem = Path(filename).stem
    cleaned = _DISPLAY_VERSION_PATTERN.sub(" ", stem)
    cleaned = _DATE_TOKEN_PATTERN.sub(" ", cleaned)
    cleaned = re.sub(r"[\(\[]\s*[\)\]]", " ", cleaned)
    while True:
        trimmed = cleaned.strip(" \t._-")
        lowered = trimmed.lower()
        stripped = False
        for suffix in _FILENAME_NOISE_SUFFIXES:
            if lowered.endswith(suffix.lower()):
                trimmed = trimmed[: -len(suffix)]
                cleaned = trimmed
                stripped = True
                break
        if not stripped:
            cleaned = trimmed
            break
    cleaned = _SEPARATOR_RE.sub(_squeeze_separators, cleaned).strip(" \t._-")
    return cleaned or stem


def preferred_display_name(product_name: str, filename: str) -> str:
    name = (product_name or "").strip()
    if name:
        return name
    return display_name_from_filename(filename)


def detect_installer_type(path: Path) -> tuple[str, str, str]:
    suffix = path.suffix.lower()
    if suffix == ".msi":
        return "msi", "/qn /norestart", "file extension"
    if suffix != ".exe":
        return "", "", ""

    with path.open("rb") as stream:
        head = stream.read(8 * 1024 * 1024)
        try:
            stream.seek(max(0, path.stat().st_size - 2 * 1024 * 1024))
            tail = stream.read(2 * 1024 * 1024)
        except OSError:
            tail = b""
    sample = head + tail
    for installer_type, signatures, args in _INSTALLER_SIGNATURES:
        if any(signature.lower() in sample.lower() for signature in signatures):
            return installer_type, args, "binary signature"
    return "unknown-exe", "", "file extension"


def _windows_version_info(path: Path) -> dict[str, str]:
    if sys.platform != "win32" or path.suffix.lower() != ".exe":
        return {}

    version = ctypes.windll.version
    size = version.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return {}

    buffer = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, buffer):
        return {}

    translation_ptr = ctypes.c_void_p()
    translation_len = wintypes.UINT()
    if not version.VerQueryValueW(
        buffer,
        r"\VarFileInfo\Translation",
        ctypes.byref(translation_ptr),
        ctypes.byref(translation_len),
    ):
        translations = [(0x0409, 0x04B0)]
    else:
        count = translation_len.value // 4
        values = ctypes.cast(
            translation_ptr, ctypes.POINTER(ctypes.c_ushort * (count * 2))
        ).contents
        translations = [(values[i], values[i + 1]) for i in range(0, count * 2, 2)]

    output: dict[str, str] = {}
    keys = ("ProductName", "CompanyName", "ProductVersion", "FileVersion")
    for language, codepage in translations:
        for key in keys:
            value_ptr = ctypes.c_void_p()
            value_len = wintypes.UINT()
            query = rf"\StringFileInfo\{language:04x}{codepage:04x}\{key}"
            if version.VerQueryValueW(
                buffer,
                query,
                ctypes.byref(value_ptr),
                ctypes.byref(value_len),
            ):
                value = ctypes.wstring_at(value_ptr, value_len.value).rstrip("\x00").strip()
                if value:
                    output.setdefault(key, value)
        if output:
            break
    return output


def _msi_property(path: Path, property_name: str) -> str:
    if sys.platform != "win32" or path.suffix.lower() != ".msi":
        return ""

    msi = ctypes.windll.msi
    database = wintypes.HANDLE()
    view = wintypes.HANDLE()
    record = wintypes.HANDLE()
    query = (
        "SELECT `Value` FROM `Property` "
        f"WHERE `Property`='{property_name.replace(chr(39), chr(39) * 2)}'"
    )
    if msi.MsiOpenDatabaseW(str(path), ctypes.c_void_p(0), ctypes.byref(database)) != 0:
        return ""
    try:
        if msi.MsiDatabaseOpenViewW(database, query, ctypes.byref(view)) != 0:
            return ""
        try:
            if msi.MsiViewExecute(view, 0) != 0:
                return ""
            if msi.MsiViewFetch(view, ctypes.byref(record)) != 0:
                return ""
            try:
                length = wintypes.DWORD(0)
                msi.MsiRecordGetStringW(record, 1, None, ctypes.byref(length))
                buffer = ctypes.create_unicode_buffer(length.value + 1)
                if msi.MsiRecordGetStringW(
                    record, 1, buffer, ctypes.byref(length)
                ) == 0:
                    return buffer.value.strip()
            finally:
                msi.MsiCloseHandle(record)
        finally:
            msi.MsiViewClose(view)
            msi.MsiCloseHandle(view)
    finally:
        msi.MsiCloseHandle(database)
    return ""


def inspect_installer(path: Path) -> InstallerMetadata:
    path = path.resolve()
    product_name = ""
    vendor = ""
    version = ""
    source = ""
    installer_type, suggested_args, installer_type_source = detect_installer_type(path)

    if path.suffix.lower() == ".msi":
        product_name = _msi_property(path, "ProductName")
        vendor = _msi_property(path, "Manufacturer")
        version = _msi_property(path, "ProductVersion")
        if product_name or vendor or version:
            source = "MSI properties"
    elif path.suffix.lower() == ".exe":
        info = _windows_version_info(path)
        product_name = info.get("ProductName", "")
        vendor = info.get("CompanyName", "")
        version = info.get("ProductVersion", "") or info.get("FileVersion", "")
        if product_name or vendor or version:
            source = "Windows version resource"

    if not version:
        version = version_from_filename(path.name)
        if version:
            source = "filename"

    return InstallerMetadata(
        path=path,
        filename=path.name,
        product_name=product_name,
        vendor=vendor,
        version=version,
        sha256=calculate_sha256(path),
        metadata_source=source,
        installer_type=installer_type,
        suggested_silent_args=suggested_args,
        installer_type_source=installer_type_source,
    )
