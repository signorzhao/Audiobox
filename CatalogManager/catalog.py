from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from .metadata import inspect_installer
from .models import CatalogEntry, InstallerMetadata, ScanResult


MANAGED_FIELDS = ("id", "version", "vendor", "sha256")
INSTALLER_SUFFIXES = {".exe", ".msi", ".bat", ".cmd"}
_NOISE = {
    "setup",
    "install",
    "installer",
    "win",
    "windows",
    "x64",
    "x86",
    "64bit",
    "32bit",
    "release",
}


def normalized_name(value: str) -> str:
    value = Path(value).stem.lower()
    value = re.sub(r"\bv?\d+(?:[._-]\d+)+\b", " ", value)
    tokens = re.findall(r"[a-z0-9]+", value)
    return " ".join(token for token in tokens if token not in _NOISE)


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "package"


def compare_versions(left: str, right: str) -> int | None:
    def parts(value: str) -> tuple[int | str, ...]:
        tokens = re.findall(r"\d+|[a-z]+", value.lower())
        return tuple(int(token) if token.isdigit() else token for token in tokens)

    if not left.strip() or not right.strip():
        return None
    a = parts(left)
    b = parts(right)
    if not a or not b:
        return None
    try:
        return (a > b) - (a < b)
    except TypeError:
        return None


@dataclass
class Catalog:
    csv_path: Path
    installers_dir: Path
    fieldnames: list[str]
    entries: list[CatalogEntry]

    @classmethod
    def load(cls, production_dir: Path) -> "Catalog":
        csv_path = production_dir / "packages.csv"
        installers_dir = production_dir / "Installers"
        if not csv_path.is_file():
            raise FileNotFoundError(f"packages.csv not found: {csv_path}")

        with csv_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fieldnames = list(reader.fieldnames or [])
            entries = [
                CatalogEntry(
                    row_index=index,
                    values={key: (value or "").strip() for key, value in row.items() if key},
                )
                for index, row in enumerate(reader)
                if row.get("filename", "").strip()
            ]
        for field in MANAGED_FIELDS:
            if field not in fieldnames:
                fieldnames.append(field)

        paths_by_name: dict[str, list[Path]] = {}
        if installers_dir.is_dir():
            for path in installers_dir.rglob("*"):
                if path.is_file() and path.suffix.lower() in INSTALLER_SUFFIXES:
                    paths_by_name.setdefault(path.name.lower(), []).append(path)
        for entry in entries:
            candidates = paths_by_name.get(entry.filename.lower(), [])
            if len(candidates) == 1:
                entry.installer_path = candidates[0]
        return cls(csv_path, installers_dir, fieldnames, entries)

    def enrich_existing(self) -> list[str]:
        warnings: list[str] = []
        used_ids = {entry.package_id for entry in self.entries if entry.package_id}
        for entry in self.entries:
            if entry.installer_path is None:
                warnings.append(f"{entry.filename}: installer missing or filename is ambiguous")
                continue
            metadata = inspect_installer(entry.installer_path)
            entry.metadata = metadata
            entry.values["version"] = entry.version or metadata.version
            entry.values["vendor"] = entry.vendor or metadata.vendor
            entry.values["sha256"] = metadata.sha256
            if not entry.package_id:
                base = slugify(
                    " ".join(part for part in (metadata.vendor, entry.name) if part)
                    or entry.name
                    or normalized_name(entry.filename)
                )
                candidate = base
                counter = 2
                while candidate in used_ids:
                    candidate = f"{base}-{counter}"
                    counter += 1
                entry.values["id"] = candidate
                used_ids.add(candidate)
        return warnings

    def scan_incoming(self, incoming_dir: Path) -> list[ScanResult]:
        results: list[ScanResult] = []
        for path in sorted(incoming_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in INSTALLER_SUFFIXES:
                continue
            metadata = inspect_installer(path)
            results.append(self.classify(metadata))
        return results

    def recommend_silent_args(
        self, vendor: str, menu_subfolder: str = ""
    ) -> tuple[str, list[str]]:
        vendor_key = normalized_name(vendor)
        subfolder_key = normalized_name(menu_subfolder)
        candidates: list[CatalogEntry] = []

        if vendor_key:
            for entry in self.entries:
                entry_vendor = normalized_name(entry.vendor)
                if not entry_vendor:
                    continue
                similarity = SequenceMatcher(None, vendor_key, entry_vendor).ratio()
                same_core_name = (
                    vendor_key in entry_vendor or entry_vendor in vendor_key
                )
                if same_core_name or similarity >= 0.82:
                    candidates.append(entry)

        if not candidates:
            fallback_key = subfolder_key or vendor_key
            if fallback_key:
                candidates = [
                    entry
                    for entry in self.entries
                    if normalized_name(entry.values.get("menu_subfolder", ""))
                    == fallback_key
                ]

        args_counts = Counter(
            entry.values.get("win32_args", "").strip()
            for entry in candidates
            if entry.values.get("win32_args", "").strip()
        )
        if not args_counts:
            return "", []

        recommendation = args_counts.most_common(1)[0][0]
        sources = [
            entry.name
            for entry in candidates
            if entry.values.get("win32_args", "").strip() == recommendation
        ]
        return recommendation, sources

    def classify(self, incoming: InstallerMetadata) -> ScanResult:
        for entry in self.entries:
            if entry.sha256 and entry.sha256.lower() == incoming.sha256.lower():
                return ScanResult(
                    incoming=incoming,
                    status="duplicate",
                    matched_entry=entry,
                    confidence=1.0,
                    reasons=["SHA-256 matches the current installer"],
                )

        best_entry: CatalogEntry | None = None
        best_score = 0.0
        best_reasons: list[str] = []
        incoming_names = [
            normalized_name(incoming.product_name),
            normalized_name(incoming.filename),
        ]
        for entry in self.entries:
            existing_names = [
                normalized_name(entry.name),
                normalized_name(entry.filename),
            ]
            similarity = max(
                (
                    SequenceMatcher(None, left, right).ratio()
                    for left in incoming_names
                    for right in existing_names
                    if left and right
                ),
                default=0.0,
            )
            reasons = [f"name similarity {similarity:.0%}"]
            score = similarity * 0.8
            if incoming.vendor and entry.vendor:
                vendor_similarity = SequenceMatcher(
                    None,
                    normalized_name(incoming.vendor),
                    normalized_name(entry.vendor),
                ).ratio()
                score += vendor_similarity * 0.2
                reasons.append(f"vendor similarity {vendor_similarity:.0%}")
            elif incoming.product_name and normalized_name(incoming.product_name) == normalized_name(entry.name):
                score = max(score, 0.9)
                reasons.append("product name matches catalog name")
            if score > best_score:
                best_entry = entry
                best_score = score
                best_reasons = reasons

        if best_entry is None or best_score < 0.62:
            return ScanResult(incoming=incoming, status="new", confidence=best_score)
        if best_score < 0.82:
            return ScanResult(
                incoming=incoming,
                status="uncertain",
                matched_entry=best_entry,
                confidence=best_score,
                reasons=best_reasons,
            )

        version_order = compare_versions(incoming.version, best_entry.version)
        if version_order is None or version_order > 0:
            status = "update"
        elif version_order == 0:
            status = "same_version_repack"
        else:
            status = "downgrade"
        return ScanResult(
            incoming=incoming,
            status=status,
            matched_entry=best_entry,
            confidence=best_score,
            reasons=best_reasons,
        )
