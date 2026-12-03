from __future__ import annotations

import csv
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from .catalog import Catalog, slugify
from .metadata import display_name_from_filename
from .models import NewPackageConfig, ScanResult


def _write_catalog(catalog: Catalog, target: Path) -> None:
    with target.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=catalog.fieldnames,
            extrasaction="ignore",
        )
        writer.writeheader()
        for entry in catalog.entries:
            writer.writerow(entry.values)


def save_enriched_catalog(catalog: Catalog) -> Path:
    backup_dir = catalog.csv_path.parent / "CatalogBackups"
    backup_dir.mkdir(exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = backup_dir / f"packages-{timestamp}.csv"
    shutil.copy2(catalog.csv_path, backup)

    temp = catalog.csv_path.with_suffix(".csv.tmp")
    _write_catalog(catalog, temp)
    temp.replace(catalog.csv_path)
    return backup


def _update_destination(catalog: Catalog, result: ScanResult) -> tuple[Path, Path | None]:
    entry = result.matched_entry
    if entry is None:
        raise ValueError(f"No catalog entry is associated with {result.incoming.filename}")

    if entry.installer_path is not None:
        return entry.installer_path.parent / result.incoming.filename, entry.installer_path

    category = entry.values.get("category", "").strip().lower()
    if not category:
        raise ValueError(
            f"Cannot determine installer category for {result.incoming.filename}"
        )
    destination_dir = catalog.installers_dir / category
    subfolder = entry.values.get("menu_subfolder", "").strip()
    if subfolder:
        destination_dir /= subfolder
    return destination_dir / result.incoming.filename, None


def apply_changes(
    catalog: Catalog,
    updates: list[ScanResult],
    new_packages: list[tuple[ScanResult, NewPackageConfig]],
) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = catalog.csv_path.parent / "CatalogBackups" / timestamp
    backup_dir.mkdir(parents=True, exist_ok=False)
    shutil.copy2(catalog.csv_path, backup_dir / "packages.csv")
    original_values = [dict(entry.values) for entry in catalog.entries]
    original_entry_count = len(catalog.entries)
    installed_destinations: list[Path] = []

    try:
        with tempfile.TemporaryDirectory(
            prefix="catalog-stage-", dir=catalog.csv_path.parent
        ) as staging_name:
            staging = Path(staging_name)
            staged_files: list[tuple[Path, Path]] = []

            for result in updates:
                entry = result.matched_entry
                if entry is None:
                    raise ValueError(
                        f"No catalog entry is associated with {result.incoming.filename}"
                    )
                destination, old_installer = _update_destination(catalog, result)
                relative_destination = destination.relative_to(catalog.installers_dir)
                staged = staging / relative_destination
                staged.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(result.incoming.path, staged)
                staged_files.append((staged, destination))
                if old_installer is not None:
                    relative_old = old_installer.relative_to(catalog.installers_dir)
                    backup_installer = backup_dir / "Installers" / relative_old
                    backup_installer.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(old_installer, backup_installer)
                if entry.name == Path(entry.filename).stem:
                    entry.values["name"] = display_name_from_filename(
                        result.incoming.filename
                    )
                entry.values["filename"] = result.incoming.filename
                entry.values["version"] = result.incoming.version or entry.version
                entry.values["vendor"] = result.incoming.vendor or entry.vendor
                entry.values["sha256"] = result.incoming.sha256

            used_ids = {entry.package_id for entry in catalog.entries}
            for result, config in new_packages:
                package_id = slugify(
                    " ".join(part for part in (config.vendor, config.name) if part)
                )
                base_id = package_id
                counter = 2
                while package_id in used_ids:
                    package_id = f"{base_id}-{counter}"
                    counter += 1
                used_ids.add(package_id)

                destination_dir = catalog.installers_dir / config.category.lower()
                staged = staging / config.category.lower() / result.incoming.filename
                staged.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(result.incoming.path, staged)
                staged_files.append((staged, destination_dir / staged.name))
                values = {field: "" for field in catalog.fieldnames}
                values.update(
                    {
                        "id": package_id,
                        "filename": result.incoming.filename,
                        "name": config.name,
                        "category": config.category,
                        "menu_subfolder": config.menu_subfolder,
                        "win32_args": config.win32_args,
                        "check_absolute_path": config.check_absolute_path,
                        "check_registry_name": config.check_registry_name,
                        "check_vst_file": config.check_vst_file,
                        "vst_format": config.vst_format,
                        "help_text": config.help_text,
                        "vendor": config.vendor or result.incoming.vendor,
                        "version": config.version or result.incoming.version,
                        "sha256": result.incoming.sha256,
                    }
                )
                from .models import CatalogEntry

                catalog.entries.append(
                    CatalogEntry(row_index=len(catalog.entries), values=values)
                )

            staged_csv = staging / "packages.csv"
            _write_catalog(catalog, staged_csv)

            old_paths: list[Path] = []
            for result in updates:
                if result.matched_entry and result.matched_entry.installer_path:
                    old_paths.append(result.matched_entry.installer_path)
            for staged, destination in staged_files:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(staged, destination)
                installed_destinations.append(destination)
            shutil.copy2(staged_csv, catalog.csv_path)
            destination_paths = {destination.resolve() for _, destination in staged_files}
            for old_path in old_paths:
                if old_path.resolve() not in destination_paths:
                    old_path.unlink(missing_ok=True)
    except Exception:
        shutil.copy2(backup_dir / "packages.csv", catalog.csv_path)
        for destination in installed_destinations:
            destination.unlink(missing_ok=True)
        backup_installers = backup_dir / "Installers"
        if backup_installers.is_dir():
            for backup_file in backup_installers.rglob("*"):
                if backup_file.is_file():
                    relative = backup_file.relative_to(backup_installers)
                    target = catalog.installers_dir / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup_file, target)
        for entry, values in zip(catalog.entries, original_values):
            entry.values = values
        del catalog.entries[original_entry_count:]
        raise

    return backup_dir
