"""JY File Cleaner - Scan Result Export Utility.

Exports scan results and file lists to CSV and JSON formats with UTF-8 BOM for Excel compatibility.
"""

from __future__ import annotations

import csv
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List


def export_result_rows(destination: Path, headers, rows, file_format: str) -> int:
    """Publish a new result file after all rows have been written and flushed."""
    if file_format not in ("csv", "txt"):
        raise ValueError("CSV 또는 TXT 형식만 지원합니다.")
    if os.path.lexists(destination):
        raise FileExistsError(f"이미 존재하는 파일입니다: {destination}")
    temporary = None
    converted = 0
    is_csv = file_format == "csv"
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", newline="", encoding="utf-8-sig" if is_csv else "utf-8",
            dir=destination.parent, prefix=".jy-export-", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream, delimiter="," if is_csv else "\t",
                                quoting=csv.QUOTE_ALL if is_csv else csv.QUOTE_MINIMAL)
            writer.writerow(headers)
            for row in rows:
                if not is_csv:
                    writer.writerow(row)
                    continue
                escaped = []
                for value in row:
                    if isinstance(value, str) and (
                        value.lstrip(" ").startswith(("\t", "\r", "\n"))
                        or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
                    ):
                        value = "'" + value
                        converted += 1
                    escaped.append(value)
                writer.writerow(escaped)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            os.rename(temporary, destination)
        else:
            os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return converted


def export_to_csv(filepath: str, headers: List[str], rows: List[List[Any]]) -> bool:
    """Export tabular rows to CSV with UTF-8-SIG for Korean Excel compatibility."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            for row in rows:
                writer.writerow(row)
        return True
    except Exception:
        return False


def export_to_json(filepath: str, data: Any) -> bool:
    """Export data structure to formatted JSON."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
