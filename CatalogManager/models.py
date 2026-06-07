from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


PackageStatus = Literal[
    "duplicate",
    "update",
    "same_version_repack",
    "downgrade",
    "uncertain",
    "new",
]


@dataclass(frozen=True)
class InstallerMetadata:
    path: Path
    filename: str
    product_name: str = ""
    vendor: str = ""
    version: str = ""
    sha256: str = ""
    metadata_source: str = ""
    installer_type: str = ""
    suggested_silent_args: str = ""
    installer_type_source: str = ""


@dataclass
class CatalogEntry:
    row_index: int
    values: dict[str, str]
    installer_path: Path | None = None
    metadata: InstallerMetadata | None = None

    @property
    def package_id(self) -> str:
        return self.values.get("id", "").strip()

    @property
    def filename(self) -> str:
        return self.values.get("filename", "").strip()

    @property
    def name(self) -> str:
        return self.values.get("name", "").strip()

    @property
    def vendor(self) -> str:
        return self.values.get("vendor", "").strip()

    @property
    def version(self) -> str:
        return self.values.get("version", "").strip()

    @property
    def sha256(self) -> str:
        return self.values.get("sha256", "").strip()


@dataclass
class ScanResult:
    incoming: InstallerMetadata
    status: PackageStatus
    matched_entry: CatalogEntry | None = None
    confidence: float = 0.0
    reasons: list[str] = field(default_factory=list)


@dataclass
class NewPackageConfig:
    name: str
    category: str
    vendor: str = ""
    version: str = ""
    menu_subfolder: str = ""
    win32_args: str = ""
    check_absolute_path: str = ""
    check_registry_name: str = ""
    check_vst_file: str = ""
    vst_format: str = ""
    help_text: str = ""


@dataclass
class ValidationResult:
    command: list[str]
    return_code: int | None
    timed_out: bool = False
    duration_seconds: float = 0.0
    verdict: str = "inconclusive"
    verdict_reasons: list[str] = field(default_factory=list)
    visible_windows: list[str] = field(default_factory=list)
    observed_new_processes: list[str] = field(default_factory=list)
    new_services: list[str] = field(default_factory=list)
    new_program_paths: list[str] = field(default_factory=list)
    new_vst_files: list[str] = field(default_factory=list)
    new_registry_apps: list[str] = field(default_factory=list)
    registry_details: list[dict[str, str]] = field(default_factory=list)
    stdout: str = ""
    stderr: str = ""
