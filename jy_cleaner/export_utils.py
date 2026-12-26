"""JY File Cleaner - Scan Result Export Utility.

Exports scan results and file lists to CSV and JSON formats with UTF-8 BOM for Excel compatibility.
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

from . import pdf_tools as _file_safety
from .core import fingerprint
from .pdf_tools import PdfMergeError

TEXT_ENCODING_SUFFIXES = frozenset({".txt", ".csv", ".tsv", ".log"})
_ENCODING_INPUT_BYTES = 8 * 1024 * 1024
_ENCODING_OUTPUT_BYTES = 16 * 1024 * 1024
_ENCODING_CHARACTERS = 4_000_000
_ENCODING_PREVIEW = 2_000
_ENCODINGS = {
    "utf-8": ("utf-8", b""),
    "utf-8-sig": ("utf-8", codecs.BOM_UTF8),
    "cp949": ("cp949", b""),
    "euc-kr": ("euc-kr", b""),
    "utf-16-le": ("utf-16-le", codecs.BOM_UTF16_LE),
    "utf-16-be": ("utf-16-be", codecs.BOM_UTF16_BE),
}
_DETECT_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
_BINARY_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"PK\x03\x04", b"PK\x05\x06", b"\xff\xd8\xff", b"\x7fELF", b"%PDF-")
_BINARY_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


@dataclass(frozen=True)
class TextEncodingPlan:
    source: Path
    signature: tuple
    source_digest: bytes
    output_digest: bytes
    source_encoding: str
    target_encoding: str
    source_bom: bool
    output_bytes: int
    characters: int
    newline_counts: tuple[int, int, int]
    preview: str

    def review(self):
        crlf, lf, cr = self.newline_counts
        return {
            "source_encoding": self.source_encoding, "target_encoding": self.target_encoding,
            "source_bom": self.source_bom, "target_bom": bool(_ENCODINGS[self.target_encoding][1]),
            "input_bytes": self.signature[3], "output_bytes": self.output_bytes,
            "characters": self.characters, "crlf": crlf, "lf": lf, "cr": cr,
            "preview": self.preview, "omitted": self.characters - len(self.preview),
        }


def _text_bom(data):
    return next(((prefix, encoding) for prefix, encoding in _DETECT_BOMS if data.startswith(prefix)), (b"", None))


def _decode_encoding(data, selected, path):
    prefix, detected = _text_bom(data)
    if detected == "utf-32":
        raise PdfMergeError("encoding_bom_unsupported", path)
    if selected == "auto":
        if detected is None:
            raise PdfMergeError("encoding_choose", path)
        selected = detected
    if (detected and detected != selected) or (selected == "utf-8-sig" and not prefix):
        raise PdfMergeError("encoding_bom_mismatch", path)
    body = data[len(prefix):]
    if prefix and (body.startswith(prefix) or selected.startswith("utf-16")
                   and body.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))):
        raise PdfMergeError("encoding_bom_duplicate", path)
    try:
        codec = _ENCODINGS[selected][0]
        text = body.decode(codec, errors="strict")
        if text.encode(codec, errors="strict") != body:
            raise PdfMergeError("encoding_roundtrip", path)
    except UnicodeError as exc:
        raise PdfMergeError("encoding_decode", path) from exc
    return text, selected, bool(prefix)


def _read_encoding_source(path, expected, checkpoint):
    checkpoint()
    current = fingerprint(_file_safety._path_info(path))
    if current != expected:
        raise PdfMergeError("changed", path)
    if current[3] > _ENCODING_INPUT_BYTES:
        raise PdfMergeError("encoding_limit", path)
    try:
        with path.open("rb") as stream:
            opened = fingerprint(os.fstat(stream.fileno()))
            if opened[:5] != expected[:5]:
                raise PdfMergeError("changed", path)
            data = stream.read(_ENCODING_INPUT_BYTES + 1)
            if len(data) > _ENCODING_INPUT_BYTES:
                raise PdfMergeError("encoding_limit", path)
            if len(data) != expected[3] or fingerprint(os.fstat(stream.fileno())) != opened:
                raise PdfMergeError("changed", path)
    except OSError as exc:
        raise PdfMergeError("io", path) from exc
    if fingerprint(_file_safety._path_info(path)) != expected:
        raise PdfMergeError("changed", path)
    checkpoint()
    return data


def _convert_encoding(data, selected, target, path, checkpoint):
    if data.startswith(_BINARY_SIGNATURES):
        raise PdfMergeError("encoding_binary", path)
    text, source_encoding, has_bom = _decode_encoding(data, selected, path)
    if len(text) > _ENCODING_CHARACTERS:
        raise PdfMergeError("encoding_limit", path)
    if _BINARY_CONTROLS.search(text):
        raise PdfMergeError("encoding_binary", path)
    checkpoint()
    codec, bom = _ENCODINGS[target]
    try:
        encoded = bom + text.encode(codec, errors="strict")
    except UnicodeEncodeError as exc:
        raise PdfMergeError("encoding_encode", path) from exc
    if len(encoded) > _ENCODING_OUTPUT_BYTES:
        raise PdfMergeError("encoding_limit", path)
    _verify_encoding_bytes(encoded, text, target, path)
    checkpoint()
    return text, encoded, source_encoding, has_bom


def _verify_encoding_bytes(data, text, target, path):
    decoded, _, has_bom = _decode_encoding(data, target, path)
    if has_bom != bool(_ENCODINGS[target][1]) or decoded != text:
        raise PdfMergeError("encoding_roundtrip", path)


def plan_text_encoding(source, selected, target, cancel, progress):
    if (not isinstance(selected, str) or (selected != "auto" and selected not in _ENCODINGS)
            or not isinstance(target, str) or target not in _ENCODINGS):
        raise PdfMergeError("encoding_choice")
    path = _file_safety._absolute_path(source)
    if path.suffix.lower() not in TEXT_ENCODING_SUFFIXES:
        raise PdfMergeError("encoding_format", path)
    signature = fingerprint(_file_safety._path_info(path))

    def checkpoint():
        _file_safety._check_cancel(cancel)

    progress("encoding_reading", 0, path.name)
    data = _read_encoding_source(path, signature, checkpoint)
    text, encoded, effective, has_bom = _convert_encoding(data, selected, target, path, checkpoint)
    crlf = text.count("\r\n")
    return TextEncodingPlan(
        path, signature, hashlib.sha256(data).digest(), hashlib.sha256(encoded).digest(),
        effective, target, has_bom, len(encoded), len(text),
        (crlf, text.count("\n") - crlf, text.count("\r") - crlf), text[:_ENCODING_PREVIEW],
    )


def save_text_encoding(plan, output, cancel, progress):
    destination = _file_safety._absolute_path(output)
    if destination.suffix.lower() != plan.source.suffix.lower():
        raise PdfMergeError("encoding_format", destination)

    def checkpoint():
        _file_safety._check_cancel(cancel)

    progress("encoding_reading", 0, plan.source.name)
    data = _read_encoding_source(plan.source, plan.signature, checkpoint)
    if hashlib.sha256(data).digest() != plan.source_digest:
        raise PdfMergeError("changed", plan.source)
    text, encoded, _, _ = _convert_encoding(data, plan.source_encoding, plan.target_encoding, plan.source, checkpoint)
    if hashlib.sha256(encoded).digest() != plan.output_digest:
        raise PdfMergeError("encoding_roundtrip", plan.source)
    parent = _file_safety._destination(destination, {plan.signature[:2]}, None,
                                       len(encoded) + _file_safety._DISK_RESERVE)
    temporary = {"state": "none", "path": ""}

    def verify(stream, size):
        saved = stream.read(len(encoded) + 1)
        if size != len(encoded) or saved != encoded:
            raise PdfMergeError("encoding_verify", destination)
        _verify_encoding_bytes(saved, text, plan.target_encoding, destination)

    try:
        _file_safety._publish_pdf(
            None, destination, {plan.source: plan.signature}, parent, len(encoded), checkpoint,
            lambda phase: progress("encoding_" + phase, 1, destination.name), verify,
            on_stage_left=temporary.update, text_bytes=encoded,
        )
    except PdfMergeError as exc:
        return {"status": "cancelled" if exc.code == "cancelled" else "failed",
                "error": exc.code, "file": exc.file, "temporary": temporary}
    return {"status": "done", "path": str(destination), "bytes": len(encoded), "temporary": temporary}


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
