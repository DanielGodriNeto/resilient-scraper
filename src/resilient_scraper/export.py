"""Spreadsheet exporters (CSV and XLSX) with formula-injection protection."""

import csv
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from openpyxl import Workbook

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_cell(value: object) -> object:
    """Neutralize string values that spreadsheets interpret as formulas."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def export_csv(
    rows: list[dict[str, object]],
    fieldnames: Sequence[str],
    path: Path,
) -> None:
    """Write rows to a UTF-8 CSV file atomically with formula-injection protection."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                sanitized: dict[str, object] = {}
                for name in fieldnames:
                    value = sanitize_cell(row.get(name))
                    sanitized[name] = "" if value is None else value
                writer.writerow(sanitized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def export_xlsx(
    rows: list[dict[str, object]],
    fieldnames: Sequence[str],
    path: Path,
) -> None:
    """Write rows to an XLSX workbook atomically with native types and formula protection."""
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Data"

    for col_idx, name in enumerate(fieldnames, start=1):
        cell = sheet.cell(row=1, column=col_idx, value=name)
        cell.data_type = "s"

    for row_idx, row in enumerate(rows, start=2):
        for col_idx, name in enumerate(fieldnames, start=1):
            value = sanitize_cell(row.get(name))
            if value is None:
                sheet.cell(row=row_idx, column=col_idx, value=None)
            elif isinstance(value, str):
                cell = sheet.cell(row=row_idx, column=col_idx, value=value)
                cell.data_type = "s"
            else:
                sheet.cell(row=row_idx, column=col_idx, value=value)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            workbook.save(handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
