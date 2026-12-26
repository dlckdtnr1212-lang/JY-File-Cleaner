"""Edit ordinary PDFs and save new files without modifying the inputs."""

from __future__ import annotations

import errno
import functools
import hashlib
import io
import logging
import math
import os
import re
import shutil
import stat
import tempfile
import uuid
import zlib
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .cloud_sync import is_cloud_sync_path
from .core import (
    Policy,
    SafetyError,
    activity_log_path,
    check_user_protection,
    fingerprint,
    is_link,
    is_system_or_runtime_protected,
    within,
)

MAX_FILES = 32
MAX_INPUT_BYTES = 128 * 1024 * 1024
MAX_PAGES = 1000
MAX_SPLIT_FILES = 200
MAX_SPLIT_BYTES = 256 * 1024 * 1024
_RENDER_MAX_SIDE = 6_000
_RENDER_MAX_PIXELS = 16_000_000
_RENDER_IMAGE_BYTES = 48 * 1024 * 1024
_RENDER_TOTAL_BYTES = 128 * 1024 * 1024
_RENDER_FORMATS = {"PNG": ".png", "JPEG": ".jpg"}
MAX_TEXT_PAGES = 200
_TEXT_PAGE_STREAM_BYTES = 1024 * 1024
_TEXT_TOTAL_STREAM_BYTES = 16 * 1024 * 1024
_TEXT_FONT_STREAM_BYTES = 512 * 1024
_TEXT_PAGE_CHARS = 100_000
_TEXT_TOTAL_CHARS = 1_000_000
_TEXT_OUTPUT_BYTES = 2 * 1024 * 1024
_TEXT_PREVIEW_PAGE = 1_500
_TEXT_PREVIEW_TOTAL = 48_000
_TEXT_SHOW = {b"Tj", b"TJ", b"'", b'"'}
_TEXT_CONTROLS = dict.fromkeys([*range(9), 11, 12, *range(14, 32), *range(127, 160), 0xfeff])
_MAX_REFERENCES = 200_000
_COMPRESS_PAGE_BYTES = 16 * 1024 * 1024
_COMPRESS_TOTAL_BYTES = 64 * 1024 * 1024
_OUTPUT_HEADROOM = 16 * 1024 * 1024
_DISK_RESERVE = 1024 * 1024
_PHOTO_DPI = 150
_PHOTO_QUALITY = 90
_MAX_PHOTO_SIDE = 16_000
_MAX_PHOTO_PIXELS = 40_000_000
_MAX_TOTAL_PHOTO_PIXELS = 120_000_000
_MAX_PHOTO_PDF_BYTES = 96 * 1024 * 1024
_PHOTO_FORMATS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}


class PdfMergeError(Exception):
    def __init__(self, code: str, path: Path | None = None):
        super().__init__(code)
        self.code = code
        self.file = path.name if path else ""


class _BoundedPdf(io.BufferedWriter):
    def __init__(self, raw, limit):
        super().__init__(raw)
        self.limit = limit

    def write(self, data):
        if self.tell() + len(data) > self.limit:
            raise PdfMergeError("limit")
        return super().write(data)


def _absolute_path(value: str) -> Path:
    try:
        path = Path(value)
    except (TypeError, ValueError) as exc:
        raise PdfMergeError("path") from exc
    if (not path.is_absolute() or path.drive.startswith(("\\\\.\\", "\\\\?\\"))
            or ".." in path.parts
            or any(os.path.isreserved(part) for part in path.parts[1:])):
        raise PdfMergeError("path", path)
    return path


def _pdf_path(value: str) -> Path:
    path = _absolute_path(value)
    if path.suffix.lower() != ".pdf":
        raise PdfMergeError("path", path)
    return path


def _path_info(path: Path, *, directory=False, missing=False):
    try:
        if is_system_or_runtime_protected(path)[0]:
            raise PdfMergeError("protected", path)
        for parent in reversed(path.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or is_link(info):
                raise PdfMergeError("link", path)
        folder = (path if directory else path.parent).resolve(strict=True)
        if (within(folder, activity_log_path().parent.parent)
                or is_system_or_runtime_protected(folder)[0]
                or Policy(folder).context_reason(folder, raise_io_errors=True)):
            raise PdfMergeError("protected", path)
        check_user_protection(path)
        try:
            info = path.lstat()
        except FileNotFoundError:
            if missing:
                return None
            raise
        expected_type = stat.S_ISDIR if directory else stat.S_ISREG
        if is_link(info) or not expected_type(info.st_mode):
            raise PdfMergeError("link", path)
        if is_cloud_sync_path(path):
            raise PdfMergeError("protected", path)
        return info
    except SafetyError as exc:
        raise PdfMergeError("protected", path) from exc
    except OSError as exc:
        raise PdfMergeError("io", path) from exc


def _destination(path, source_ids, expected_parent, space):
    parent = fingerprint(_path_info(path.parent, directory=True))[:2]
    if expected_parent is not None and parent != expected_parent:
        raise PdfMergeError("changed", path)
    current = _path_info(path, missing=True)
    if current is not None:
        code = "same" if fingerprint(current)[:2] in source_ids else "exists"
        raise PdfMergeError(code, path)
    if space and shutil.disk_usage(path.parent).free < space:
        raise PdfMergeError("space", path)
    return parent


def _check_document(reader, utility, path, checkpoint, remaining, *, compression=False, authenticated=False):
    """Bound the reachable graph and reject document features outside the supported scope."""
    if reader.is_encrypted and not authenticated:
        raise PdfMergeError("encrypted", path)
    pending = [reader.root_object]
    seen = set()
    references = 1
    pages = 0
    while pending:
        node = pending.pop()
        if isinstance(node, utility.IndirectObject):
            key = (node.idnum, node.generation)
            if key in seen:
                continue
            seen.add(key)
            node = node.get_object()
        if isinstance(node, utility.DictionaryObject):
            if compression and any(field in node for field in (
                "/Annots", "/Outlines", "/Dests", "/Names", "/AA", "/OpenAction",
                "/StructTreeRoot", "/OCProperties", "/Collection",
            )):
                raise PdfMergeError("compress_features", path)
            kind = node.get("/Type")
            if (any(field in node for field in (
                "/AcroForm", "/XFA", "/ByteRange", "/Perms", "/DSS",
                "/EmbeddedFiles", "/EF", "/AF", "/JavaScript", "/RichMediaContent",
            )) or kind in ("/Sig", "/DocTimeStamp", "/EmbeddedFile")
                    or node.get("/FT") == "/Sig"
                    or node.get("/Subtype") in ("/Widget", "/FileAttachment", "/RichMedia")
                    or node.get("/S") in ("/JavaScript", "/Launch")):
                raise PdfMergeError("unsupported", path)
            if kind == "/Page":
                pages += 1
                if pages > MAX_PAGES:
                    raise PdfMergeError("limit", path)
            children = node.values()
        elif isinstance(node, utility.ArrayObject):
            children = node
        else:
            continue
        references += len(children)
        if references > remaining:
            raise PdfMergeError("limit", path)
        checkpoint()
        pending.extend(children)
    return references


def _page_ranges(selection, count, path):
    if not isinstance(selection, str) or len(selection) > MAX_PAGES * 12:
        raise PdfMergeError("page_range", path)
    for item in selection.split(","):
        match = re.fullmatch(r"[ \t]*([0-9]{1,4})(?:[ \t]*-[ \t]*([0-9]{1,4}))?[ \t]*", item)
        if not match:
            raise PdfMergeError("page_range", path)
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if not 1 <= first <= last <= count:
            raise PdfMergeError("page_range", path)
        yield first, last


def _ordered_ranges(selection, count, path):
    previous = (0, 0)
    for first, last in _page_ranges(selection, count, path):
        if first <= previous[1]:
            code = "split_overlap" if last >= previous[0] else "split_order"
            raise PdfMergeError(code, path)
        yield first, last
        previous = first, last


def _selected_pages(selection, count, path):
    if selection is None:
        return range(1, count + 1)
    return {page for first, last in _page_ranges(selection, count, path) for page in range(first, last + 1)}



def _page_layout(page):
    # Read the original entries without materializing a default CropBox.
    media = tuple(page["/MediaBox"])
    crop = tuple(page["/CropBox"]) if "/CropBox" in page else None
    rotation = page.rotation
    if not isinstance(rotation, int) or rotation % 90:
        raise ValueError("Invalid PDF page rotation")
    return media, crop, rotation


def merge_pdfs(values, output, cancel, progress):
    """Merge ordinary PDFs in the selected order."""
    if not isinstance(values, (list, tuple)) or not 2 <= len(values) <= MAX_FILES:
        raise PdfMergeError("count")
    return _write_pdf(values, output, cancel, progress)


def rotate_pdf(source, output, angle, selection, cancel, progress):
    """Rotate all pages, or the specified one-based pages and ranges, clockwise."""
    if type(angle) is not int or angle not in (90, 180, 270):
        raise PdfMergeError("angle")
    if selection is not None and (not isinstance(selection, str) or len(selection) > MAX_PAGES * 12):
        raise PdfMergeError("page_range")
    return _write_pdf((source,), output, cancel, progress, angle=angle, selection=selection)


def _write_pdf(values, output, cancel, progress, *, angle=None, selection=None):
    paths = [_pdf_path(value) for value in values]
    destination = _pdf_path(output)

    def checkpoint():
        if cancel.is_set():
            raise PdfMergeError("cancelled")

    try:
        from pypdf import PdfReader, PdfWriter, generic
        from pypdf.errors import PyPdfError
    except ImportError as exc:
        raise PdfMergeError("dependency") from exc

    source_stats = []
    source_ids = set()
    total = 0
    for path in paths:
        checkpoint()
        signature = fingerprint(_path_info(path))
        if signature[:2] in source_ids or path == destination:
            raise PdfMergeError("same", path)
        source_ids.add(signature[:2])
        total += signature[3]
        source_stats.append(signature)
    if total > MAX_INPUT_BYTES:
        raise PdfMergeError("limit")
    limit = total + _OUTPUT_HEADROOM
    parent = _destination(destination, source_ids, None, limit + _DISK_RESERVE)
    writer = PdfWriter(strict=True)
    pages = 0
    remaining = _MAX_REFERENCES
    expected_layout = []
    for index, (path, expected) in enumerate(zip(paths, source_stats, strict=True)):
        checkpoint()
        progress("reading", index, path.name)
        if fingerprint(_path_info(path)) != expected:
            raise PdfMergeError("changed", path)
        try:
            with path.open("rb") as source:
                opened = fingerprint(os.fstat(source.fileno()))
                # Windows can report different change times for path and handle stats.
                if opened[:5] != expected[:5]:
                    raise PdfMergeError("changed", path)
                reader = PdfReader(source, strict=True)
                remaining -= _check_document(reader, generic, path, checkpoint, remaining)
                count = len(reader.pages)
                if not count:
                    raise PdfMergeError("invalid", path)
                pages += count
                if pages > MAX_PAGES:
                    raise PdfMergeError("limit", path)
                selected = _selected_pages(selection, count, path) if angle is not None else ()
                for number, page in enumerate(reader.pages, 1):
                    checkpoint()
                    result_page = writer.add_page(page, excluded_keys=("/Annots", "/AA", "/B", "/PresSteps"))
                    if angle is not None:
                        media, crop, rotation = _page_layout(page)
                        if number in selected:
                            rotation = (rotation + angle) % 360
                            result_page.rotation = rotation
                        expected_layout.append((media, crop, rotation))
                if fingerprint(os.fstat(source.fileno())) != opened:
                    raise PdfMergeError("changed", path)
        except (PyPdfError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as exc:
            raise PdfMergeError("invalid", path) from exc
        except OSError as exc:
            raise PdfMergeError("io", path) from exc

    def verify(saved_pages):
        if len(saved_pages) != pages:
            raise PdfMergeError("invalid", destination)
        for page, expected in zip(saved_pages, expected_layout, strict=True) if angle is not None else ():
            checkpoint()
            if _page_layout(page) != expected:
                raise PdfMergeError("invalid", destination)

    _publish_pdf(
        writer, destination, dict(zip(paths, source_stats, strict=True)), parent, limit, checkpoint,
        lambda phase: progress(phase, len(paths), ""), verify,
    )
    return pages


def _publish_pdf(writer, destination, sources, parent, limit, checkpoint, progress, verify, *,
                 check_open_source=None, on_stage_left=None, verify_document=False, smaller_than=None,
                 verified_plaintext=None, text_bytes=None):
    pdf_errors = ()
    if text_bytes is None:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        pdf_errors = (PyPdfError,)

    source_ids = {signature[:2] for signature in sources.values()}
    stage = None
    stage_id = None
    stage_folder = None
    stage_parent = parent
    try:
        checkpoint()
        _destination(destination, source_ids, parent, limit + _DISK_RESERVE)
        progress("writing")
        folder = destination.parent
        if verified_plaintext is not None:
            _require_private_pdf_volume(destination)
            folder = destination.parent / f".jy-pdf-private-{uuid.uuid4().hex}"
            # Windows CPython 3.13+ applies a restricted ACL at creation with mode 0o700.
            folder.mkdir(mode=0o700)
            stage_folder = folder
            stage_parent = fingerprint(_path_info(folder, directory=True))[:2]
        fd, name = tempfile.mkstemp(prefix=".jy-pdf-", suffix=".tmp", dir=folder)
        stage = Path(name)
        with os.fdopen(fd, "wb", buffering=0) as raw:
            stage_id = fingerprint(os.fstat(raw.fileno()))[:2]
            if ((stage_folder is not None and fingerprint(_path_info(folder, directory=True))[:2] != stage_parent)
                    or fingerprint(_path_info(stage))[:2] != stage_id):
                raise PdfMergeError("changed", destination)
            with _BoundedPdf(raw, limit) as stream:
                if text_bytes is not None:
                    for offset in range(0, len(text_bytes), 256 * 1024):
                        checkpoint()
                        stream.write(text_bytes[offset:offset + 256 * 1024])
                elif verified_plaintext is None:
                    writer.write(stream)
                else:
                    for offset in range(0, len(verified_plaintext), 1024 * 1024):
                        checkpoint()
                        stream.write(verified_plaintext[offset:offset + 1024 * 1024])
                stream.flush()
                os.fsync(stream.fileno())
        checkpoint()
        progress("verifying")
        staged_signature = fingerprint(_path_info(stage))
        with stage.open("rb") as result:
            opened = fingerprint(os.fstat(result.fileno()))
            if opened[:5] != staged_signature[:5] or opened[:2] != stage_id:
                raise PdfMergeError("changed", destination)
            if text_bytes is not None:
                verify(result, staged_signature[3])
            else:
                with PdfReader(result, strict=True) as reader:
                    if verify_document:
                        verify(reader, staged_signature[3])
                    else:
                        verify(reader.pages)
        for path, expected in sources.items():
            checkpoint()
            if fingerprint(_path_info(path)) != expected:
                raise PdfMergeError("changed", path)
        if check_open_source is not None:
            check_open_source()
        _destination(destination, source_ids, parent, _DISK_RESERVE)
        if ((stage_folder is not None and fingerprint(_path_info(folder, directory=True))[:2] != stage_parent)
                or fingerprint(_path_info(stage)) != staged_signature):
            raise PdfMergeError("changed", destination)
        checkpoint()
        if smaller_than is not None and staged_signature[3] >= smaller_than:
            raise PdfMergeError("compress_no_gain", destination)
        # On Windows rename fails if another process created the destination.
        if os.name != "nt":
            raise PdfMergeError("io", destination)
        stage.rename(destination)
        stage = None
        return staged_signature[3]
    except FileExistsError as exc:
        raise PdfMergeError("exists", destination) from exc
    except (*pdf_errors, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as exc:
        raise PdfMergeError("invalid", destination) from exc
    except OSError as exc:
        raise PdfMergeError("space" if exc.errno == errno.ENOSPC else "io", destination) from exc
    finally:
        status = "none"
        if stage is not None:
            status = _clean_stage(stage, stage_id, stage_parent)
        leftover = stage
        if stage_folder is not None and status == "none":
            try:
                if fingerprint(_path_info(stage_folder, directory=True))[:2] != stage_parent:
                    raise PdfMergeError("changed")
                stage_folder.rmdir()
            except (OSError, PdfMergeError):
                status, leftover = "unknown", stage_folder
        if status != "none" and on_stage_left is not None:
            on_stage_left({"state": status, "path": str(leftover)})


def _require_private_pdf_volume(destination):
    import sys

    if os.name != "nt" or sys.version_info < (3, 13):
        raise PdfMergeError("password_storage", destination)

    from ctypes import WinDLL, byref
    from ctypes.wintypes import DWORD, LPCWSTR, LPDWORD, LPWSTR

    kernel = WinDLL("kernel32")
    drive_type = kernel.GetDriveTypeW
    drive_type.argtypes = [LPCWSTR]
    drive_type.restype = DWORD
    volume_info = kernel.GetVolumeInformationW
    volume_info.argtypes = [LPCWSTR, LPWSTR, DWORD, LPDWORD, LPDWORD, LPDWORD, LPWSTR, DWORD]
    flags = DWORD()
    root = destination.anchor
    if (drive_type(root) not in (2, 3)
            or not volume_info(root, None, 0, None, None, byref(flags), None, 0)
            or not flags.value & 0x00000008):  # FILE_PERSISTENT_ACLS
        raise PdfMergeError("password_storage", destination)


def _clean_stage(stage, stage_id, parent):
    try:
        if stage_id is None or fingerprint(_path_info(stage.parent, directory=True))[:2] != parent:
            return "unknown"
        info = _path_info(stage, missing=True)
        if info is None:
            return "none"
        if fingerprint(info)[:2] != stage_id:
            return "unknown"
        try:
            stage.unlink()
        except FileNotFoundError:
            return "none"
        except OSError:
            return "retained" if fingerprint(stage.lstat())[:2] == stage_id else "unknown"
        return "none"
    except (OSError, PdfMergeError):
        return "unknown"


@dataclass(frozen=True)
class SplitOutput:
    path: Path
    first: int
    last: int

    def row(self):
        return {"name": self.path.name, "first": self.first, "last": self.last}


@dataclass(frozen=True)
class PdfSplitPlan:
    source: Path
    signature: tuple
    folder: Path
    parent: tuple
    page_count: int
    outputs: tuple[SplitOutput, ...]

    def review(self):
        return {"path": str(self.folder), "total": len(self.outputs),
                "outputs": [item.row() for item in self.outputs]}


@dataclass(frozen=True)
class PdfPageEditPlan:
    source: Path
    signature: tuple
    destination: Path
    parent: tuple
    page_count: int
    operation: str
    selected: tuple[int, ...]
    saved: tuple[int, ...]

    def review(self):
        return {"operation": self.operation, "name": self.destination.name, "path": str(self.destination),
                "selected": list(self.selected), "saved": list(self.saved), "pages": len(self.saved)}


@dataclass(frozen=True)
class PdfPageOrderSource:
    source: Path
    signature: tuple
    page_count: int

    def review(self):
        return {"pages": self.page_count}


@contextmanager
def _open_validated_pdf(path, expected, checkpoint, *, compression=False, document=False):
    try:
        from pypdf import PdfReader, generic
        from pypdf.errors import PyPdfError
    except ImportError as exc:
        raise PdfMergeError("dependency") from exc

    try:
        if fingerprint(_path_info(path)) != expected:
            raise PdfMergeError("changed", path)
        with path.open("rb") as source:
            opened = fingerprint(os.fstat(source.fileno()))
            if opened[:5] != expected[:5]:
                raise PdfMergeError("changed", path)

            def check_open():
                if fingerprint(os.fstat(source.fileno())) != opened:
                    raise PdfMergeError("changed", path)

            with PdfReader(source, strict=True) as reader:
                _check_document(reader, generic, path, checkpoint, _MAX_REFERENCES, compression=compression)
                pages = reader.pages
                if not len(pages):
                    raise PdfMergeError("invalid", path)
                if len(pages) > MAX_PAGES:
                    raise PdfMergeError("limit", path)
                yield reader if compression or document else pages, check_open
    except (PyPdfError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as exc:
        raise PdfMergeError("invalid", path) from exc
    except OSError as exc:
        raise PdfMergeError("io", path) from exc


def _check_cancel(cancel):
    if cancel.is_set():
        raise PdfMergeError("cancelled")


def plan_pdf_split(source, folder, selection, cancel, progress):
    """Validate the input and freeze an ordered, collision-free preview."""
    source = _pdf_path(source)
    folder = _absolute_path(folder)
    def checkpoint():
        _check_cancel(cancel)

    checkpoint()
    progress("reading", 0, source.name)
    signature = fingerprint(_path_info(source))
    if signature[3] > MAX_INPUT_BYTES:
        raise PdfMergeError("limit", source)
    parent = fingerprint(_path_info(folder, directory=True))[:2]
    with _open_validated_pdf(source, signature, checkpoint) as (pages, check_open):
        count = len(pages)
        if selection is None and count > MAX_SPLIT_FILES:
            raise PdfMergeError("split_count", source)
        ranges = (
            ((n, n) for n in range(1, count + 1))
            if selection is None else _ordered_ranges(selection, count, source)
        )
        outputs = []
        for first, last in ranges:
            checkpoint()
            if len(outputs) == MAX_SPLIT_FILES:
                raise PdfMergeError("split_count", source)
            label = f"{first:04d}" if first == last else f"{first:04d}-{last:04d}"
            output = _pdf_path(str(folder / f"{source.stem}_p{label}.pdf"))
            _destination(output, {signature[:2]}, parent, 0)
            outputs.append(SplitOutput(output, first, last))
        check_open()
    minimum = min(MAX_SPLIT_BYTES, signature[3] + _OUTPUT_HEADROOM) + _DISK_RESERVE
    if shutil.disk_usage(folder).free < minimum:
        raise PdfMergeError("space", folder)
    return PdfSplitPlan(source, signature, folder, parent, count, tuple(outputs))


def _resource_digests(utility, checkpoint, *, separate_page_contents=False):
    """Hash PDF resources by value. Indirect IDs can change in the new file."""
    references = {}
    remaining = _MAX_REFERENCES

    def digest(value):
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise PdfMergeError("limit")
        checkpoint()
        if isinstance(value, utility.IndirectObject):
            identity = value.idnum, value.generation
            if identity not in references:
                references[identity] = bytes(32)  # Break resource cycles during traversal.
                references[identity] = digest(value.get_object())
            return references[identity]
        if isinstance(value, utility.DictionaryObject):
            stream = isinstance(value, utility.StreamObject)
            page = separate_page_contents and value.get("/Type") == "/Page"
            result = hashlib.sha256(b"stream" if stream else b"dictionary")
            if stream:
                result.update(hashlib.sha256(value._data).digest())
            for key in sorted(value):
                if (stream and key == "/Length") or (page and key == "/Contents"):
                    continue
                result.update(hashlib.sha256(key.encode("utf-8")).digest())
                result.update(digest(value.raw_get(key)))
        elif isinstance(value, utility.ArrayObject):
            result = hashlib.sha256(b"array")
            for item in value:
                result.update(digest(item))
        else:
            buffer = io.BytesIO()
            value.write_to_stream(buffer)
            result = hashlib.sha256(b"value")
            result.update(buffer.getbuffer())
        return result.digest()

    return digest


def _page_signature(page, utility, resource_digest=None):
    """Compare ordered raw content streams without decoding compressed page content."""
    contents = page.get("/Contents")
    contents = contents.get_object() if contents is not None else None
    if contents is None or isinstance(contents, utility.NullObject):
        streams = ()
    elif isinstance(contents, utility.ArrayObject):
        streams = contents
    else:
        streams = (contents,)
    digests = []
    for item in streams:
        stream = item.get_object()
        if not isinstance(stream, utility.StreamObject):
            raise TypeError("Invalid PDF page content")
        # pypdf stores the on-disk stream bytes in _data, including any encoding.
        digests.append(hashlib.sha256(stream._data).digest())
    resources = page.get("/Resources")
    return _page_layout(page), tuple(digests), (
        resource_digest(resources if resources is not None else utility.DictionaryObject()) if resource_digest else None
    )


def _publish_pages(pages, numbers, destination, sources, parent, limit, checkpoint, progress,
                   check_open_source, *, on_stage_left=None, verify_resources=False):
    from pypdf import PdfWriter, generic

    writer = PdfWriter(strict=True)
    expected = []
    source_resources = _resource_digests(generic, checkpoint) if verify_resources else None
    for number in numbers:
        checkpoint()
        page = pages[number - 1]
        expected.append(_page_signature(page, generic, source_resources))
        writer.add_page(page, excluded_keys=("/Annots", "/AA", "/B", "/PresSteps"))

    def verify(saved):
        if len(saved) != len(expected):
            raise PdfMergeError("invalid", destination)
        saved_resources = _resource_digests(generic, checkpoint) if verify_resources else None
        for page, signature in zip(saved, expected, strict=True):
            checkpoint()
            if _page_signature(page, generic, saved_resources) != signature:
                raise PdfMergeError("invalid", destination)

    return _publish_pdf(
        writer, destination, sources, parent, limit, checkpoint, progress, verify,
        check_open_source=check_open_source, on_stage_left=on_stage_left,
    )


def split_pdf(plan, cancel, progress):
    """Save each previewed range independently and report any partial completion."""

    def checkpoint():
        _check_cancel(cancel)

    completed = 0
    bytes_written = 0
    temporary = {"state": "none", "path": ""}

    def stage_left(status):
        temporary.update(status)

    result = {"status": "done"}
    sources = {plan.source: plan.signature}
    try:
        checkpoint()
        progress("reading", 0, plan.source.name)
        with _open_validated_pdf(plan.source, plan.signature, checkpoint) as (pages, check_open):
            if len(pages) != plan.page_count:
                raise PdfMergeError("changed", plan.source)
            for item in plan.outputs:
                checkpoint()
                _destination(item.path, {plan.signature[:2]}, plan.parent, 0)
            for item in plan.outputs:
                checkpoint()
                progress("reading", completed, item.path.name)
                limit = min(MAX_SPLIT_BYTES - bytes_written, plan.signature[3] + _OUTPUT_HEADROOM)
                if limit <= 0:
                    raise PdfMergeError("limit", item.path)
                bytes_written += _publish_pages(
                    pages, range(item.first, item.last + 1), item.path, sources, plan.parent, limit, checkpoint,
                    lambda phase, saved=completed, name=item.path.name: progress(phase, saved, name),
                    check_open, on_stage_left=stage_left,
                )
                completed += 1
                progress("writing", completed, item.path.name)
    except PdfMergeError as exc:
        result = {"status": "cancelled" if exc.code == "cancelled" else "failed",
                  "error": exc.code, "file": exc.file}
    except MemoryError:
        result = {"status": "failed", "error": "limit"}
    except Exception:  # noqa: BLE001 - Preserve the list of already published files on any failure.
        result = {"status": "failed", "error": "io"}
    return result | {
        "completed": completed, "total": len(plan.outputs), "path": str(plan.folder),
        "pending": [item.row() for item in plan.outputs[completed:]], "temporary": temporary,
    }

def plan_pdf_page_edit(source, destination, operation, selection, cancel, progress):
    """Freeze the user-selected and actually saved page lists for review."""
    if operation not in ("extract", "delete"):
        raise PdfMergeError("page_operation")
    source = _pdf_path(source)
    destination = _pdf_path(destination)

    def checkpoint():
        _check_cancel(cancel)

    checkpoint()
    progress("reading", 0, source.name)
    signature = fingerprint(_path_info(source))
    if signature[3] > MAX_INPUT_BYTES:
        raise PdfMergeError("limit", source)

    with _open_validated_pdf(source, signature, checkpoint) as (pages, check_open):
        count = len(pages)
        selected = tuple(page for first, last in _ordered_ranges(selection, count, source)
                         for page in range(first, last + 1))
        if operation == "delete":
            excluded = set(selected)
            saved = tuple(page for page in range(1, count + 1) if page not in excluded)
        else:
            saved = selected
        if not saved:
            raise PdfMergeError("empty_pdf", source)
        check_open()

    space = signature[3] + _OUTPUT_HEADROOM + _DISK_RESERVE
    parent = _destination(destination, {signature[:2]}, None, space)
    checkpoint()
    return PdfPageEditPlan(source, signature, destination, parent, count, operation, selected, saved)


def inspect_pdf_page_order(source, cancel, progress):
    source = _pdf_path(source)
    checkpoint = functools.partial(_check_cancel, cancel)
    checkpoint()
    progress("reading", 0, source.name)
    signature = fingerprint(_path_info(source))
    if signature[3] > MAX_INPUT_BYTES:
        raise PdfMergeError("limit", source)
    with _open_validated_pdf(source, signature, checkpoint) as (pages, check_open):
        count = len(pages)
        check_open()
    if fingerprint(_path_info(source)) != signature:
        raise PdfMergeError("changed", source)
    checkpoint()
    return PdfPageOrderSource(source, signature, count)


def _page_permutation(order, count, source):
    if (not 1 <= count <= MAX_PAGES or not isinstance(order, (list, tuple)) or len(order) != count
            or any(type(number) is not int or not 1 <= number <= count for number in order)
            or len(set(order)) != count):
        raise PdfMergeError("page_order", source)
    return tuple(order)


def plan_pdf_page_order(document, destination, order, cancel, progress):
    """Validate the complete order against the document inspected for the list."""
    _check_cancel(cancel)
    source, signature, count = document.source, document.signature, document.page_count
    saved = _page_permutation(order, count, source)
    destination = _pdf_path(destination)
    if fingerprint(_path_info(source)) != signature:
        raise PdfMergeError("changed", source)
    progress("checking", 0, destination.name)
    parent = _destination(destination, {signature[:2]}, None, signature[3] + _OUTPUT_HEADROOM + _DISK_RESERVE)
    _check_cancel(cancel)
    return PdfPageEditPlan(source, signature, destination, parent, count, "reorder", (), saved)


def edit_pdf_pages(plan, cancel, progress):
    """Publish exactly the pages approved in the preview to a new PDF."""
    def checkpoint():
        _check_cancel(cancel)

    checkpoint()
    progress("reading", 0, plan.source.name)
    sources = {plan.source: plan.signature}
    limit = plan.signature[3] + _OUTPUT_HEADROOM
    with _open_validated_pdf(plan.source, plan.signature, checkpoint) as (pages, check_open):
        if len(pages) != plan.page_count:
            raise PdfMergeError("changed", plan.source)
        if plan.operation == "reorder":
            _page_permutation(plan.saved, len(pages), plan.source)
        _publish_pages(
            pages, plan.saved, plan.destination, sources, plan.parent, limit, checkpoint,
            lambda phase: progress(phase, 1, plan.destination.name), check_open,
            verify_resources=plan.operation == "reorder",
        )
    return len(plan.saved)


def _compression_content(page, utility, path, budget, checkpoint):
    """Hash the decoded instructions with the same array separators as pypdf."""
    raw = page.get("/Contents")
    raw = raw.get_object() if raw is not None else None
    is_array = isinstance(raw, utility.ArrayObject)
    streams = raw if is_array else () if raw is None or isinstance(raw, utility.NullObject) else (raw,)
    digest = hashlib.sha256()
    remaining = min(budget, _COMPRESS_PAGE_BYTES)
    plain = False
    ends_with_line = False
    for stream in streams:
        checkpoint()
        stream = stream.get_object()
        if not isinstance(stream, utility.StreamObject) or set(stream) - {"/Length", "/Filter"}:
            raise PdfMergeError("compress_features", path)
        method = stream.get("/Filter")
        if method is None:
            data = stream._data
            plain = True
        elif method == "/FlateDecode":
            try:
                decoder = zlib.decompressobj()
                data = decoder.decompress(stream._data, remaining + 1)
                if len(data) <= remaining and (not decoder.eof or decoder.unused_data):
                    raise PdfMergeError("invalid", path)
            except zlib.error as exc:
                raise PdfMergeError("invalid", path) from exc
        else:
            raise PdfMergeError("compress_features", path)
        digest.update(data)
        remaining -= len(data)
        if data:
            ends_with_line = data.endswith(b"\n")
        if is_array and not ends_with_line:
            digest.update(b"\n")
            remaining -= 1
            ends_with_line = True
        if remaining < 0:
            raise PdfMergeError("limit", path)
    return digest.digest(), plain, budget - (min(budget, _COMPRESS_PAGE_BYTES) - remaining)


def _compression_snapshot(reader, utility, path, checkpoint):
    """Verify the flat page tree, ordered content and all other reachable values."""
    tree = reader.root_object["/Pages"]
    kids = tree["/Kids"]
    if (not isinstance(kids, utility.ArrayObject) or not kids or len(kids) != len(reader.pages)
            or tree.get("/Count") != len(kids)
            or any(not isinstance(kid, utility.IndirectObject) or kid.get_object().get("/Type") != "/Page" for kid in kids)
            or len({(kid.idnum, kid.generation) for kid in kids}) != len(kids)):
        raise PdfMergeError("compress_features", path)
    budget = _COMPRESS_TOTAL_BYTES
    pages = []
    eligible = []
    for index, page in enumerate(reader.pages):
        content, plain, budget = _compression_content(page, utility, path, budget, checkpoint)
        pages.append((_page_layout(page), content))
        if plain:
            eligible.append(index)
    digest = _resource_digests(utility, checkpoint, separate_page_contents=True)
    metadata = tuple(digest(reader.trailer.raw_get(key)) if key in reader.trailer else None
                     for key in ("/Info", "/ID"))
    return (digest(reader.root_object), metadata, tuple(pages)), eligible


def compress_pdf(source, output, cancel, progress):
    """Publish a lossless copy only when the verified serialization is smaller."""
    try:
        from pypdf import PdfWriter, generic
    except ImportError as exc:
        raise PdfMergeError("dependency") from exc

    source, destination = _pdf_path(source), _pdf_path(output)
    checkpoint = functools.partial(_check_cancel, cancel)
    checkpoint()
    progress("reading", 0, source.name)
    signature = fingerprint(_path_info(source))
    original = signature[3]
    if original > MAX_INPUT_BYTES:
        raise PdfMergeError("limit", source)
    limit = original + _OUTPUT_HEADROOM
    parent = _destination(destination, {signature[:2]}, None, limit + _DISK_RESERVE)
    temporary = {"state": "none", "path": ""}
    actual = None

    def verify(saved, size):
        nonlocal actual
        _check_document(saved, generic, destination, checkpoint, _MAX_REFERENCES, compression=True)
        snapshot, _ = _compression_snapshot(saved, generic, destination, checkpoint)
        if snapshot != expected:
            raise PdfMergeError("compress_verify", destination)
        actual = size

    try:
        with _open_validated_pdf(source, signature, checkpoint, compression=True) as (reader, check_open):
            expected, pages = _compression_snapshot(reader, generic, source, checkpoint)
            writer = PdfWriter(clone_from=reader, strict=True, keep_initial_header=True)
            for index in pages:
                checkpoint()
                progress("compressing", 0, source.name)
                writer.pages[index].compress_content_streams(level=6)
            checkpoint()
            writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
            checkpoint()
            _publish_pdf(writer, destination, {source: signature}, parent, limit, checkpoint,
                         lambda phase: progress(phase, 1, destination.name), verify,
                         check_open_source=check_open, on_stage_left=temporary.update,
                         verify_document=True, smaller_than=original)
        status = "done"
    except PdfMergeError as exc:
        status = {"compress_no_gain": "no_gain", "cancelled": "cancelled"}.get(exc.code, "failed")
        return _compression_result(status, original, actual, temporary, error=exc.code, file=exc.file)
    except MemoryError:
        return _compression_result("failed", original, actual, temporary, error="limit", file=source.name)
    return _compression_result(status, original, actual, temporary, path=str(destination))


def _compression_result(status, original, actual, temporary, **details):
    result = {"status": status, "original": original, "temporary": temporary, **details}
    if actual is not None:
        reduction = original - actual
        result.update(result_bytes=actual, reduction=reduction, percent=round(reduction * 100 / original, 2))
    return result


def _password_document(reader, utility, path, checkpoint, *, authenticated=False):
    _check_document(reader, utility, path, checkpoint, _MAX_REFERENCES,
                    compression=True, authenticated=authenticated)
    if not 1 <= len(reader.pages) <= MAX_PAGES:
        raise PdfMergeError("limit", path)
    digest = _resource_digests(utility, checkpoint)
    pages = tuple(_page_signature(page, utility, digest) for page in reader.pages)
    info = digest(reader.trailer.raw_get("/Info")) if "/Info" in reader.trailer else None
    return digest(reader.root_object), info, pages


def _aes_pdf_revision(reader, path):
    entry = reader.trailer["/Encrypt"]
    revision = entry.get("/R")
    if (entry.get("/Filter") != "/Standard" or "/SubFilter" in entry
            or entry.get("/V") != 5 or entry.get("/Length") != 256 or revision not in (5, 6)):
        raise PdfMergeError("password_format", path)
    for key in ("/StmF", "/StrF", "/EFF"):
        name = entry.get(key, entry.get("/StmF") if key == "/EFF" else None)
        if name is None or entry["/CF"][name].get("/CFM") != "/AESV3":
            raise PdfMergeError("password_format", path)
    return revision


def change_pdf_password(source, output, operation, secret, cancel, progress):
    """Save and verify a new PDF. Keep decrypted serialization in bounded memory until publication."""
    try:
        from pypdf import PasswordType, PdfReader, PdfWriter, generic
        from pypdf._crypt_providers import crypt_provider
        from pypdf._encryption import _saslprep
        from pypdf.constants import UserAccessPermissions
        from pypdf.errors import FileNotDecryptedError, PyPdfError
    except ImportError:
        raise PdfMergeError("dependency") from None
    if crypt_provider != ("cryptography", "51.0.1"):
        raise PdfMergeError("password_dependency")
    if operation not in ("set", "remove"):
        raise PdfMergeError("password_format")
    if not 1 <= len(secret) <= 127:
        raise PdfMergeError("password_length")
    # pypdf applies SASLprep to str passwords. Check the processed UTF-8 length
    # before its AES code can truncate it or create a password that opens empty.
    try:
        secret[:] = _saslprep(secret.decode("utf-8")).encode("utf-8")
    except (ValueError, IndexError):
        raise PdfMergeError("password_length") from None
    if not 1 <= len(secret) <= 127:
        raise PdfMergeError("password_length")

    source, destination = _pdf_path(source), _pdf_path(output)
    checkpoint = functools.partial(_check_cancel, cancel)
    checkpoint()
    signature = fingerprint(_path_info(source))
    if signature[3] > MAX_INPUT_BYTES:
        raise PdfMergeError("limit", source)
    limit = signature[3] + _OUTPUT_HEADROOM
    parent = _destination(destination, {signature[:2]}, None, limit + _DISK_RESERVE)
    removing = operation == "remove"
    if removing:
        _require_private_pdf_volume(destination)
    temporary = {"state": "none", "path": ""}

    def verify(saved, _size):
        if saved.is_encrypted != (not removing):
            raise PdfMergeError("password_verify", destination)
        if not removing:
            if (_aes_pdf_revision(saved, destination) != 6 or saved.pdf_header != "%PDF-2.0"
                    or not saved.trailer["/Encrypt"].get("/EncryptMetadata", generic.BooleanObject(True)).value):
                raise PdfMergeError("password_verify", destination)
            try:
                _ = saved.root_object
            except FileNotDecryptedError:
                pass
            else:
                raise PdfMergeError("password_verify", destination)
            if saved.decrypt(bytes(secret)) == PasswordType.NOT_DECRYPTED or saved.are_permissions_valid is not True:
                raise PdfMergeError("password_verify", destination)
        if _password_document(saved, generic, destination, checkpoint, authenticated=not removing) != expected:
            raise PdfMergeError("password_verify", destination)

    try:
        progress("reading", 0, source.name)
        with source.open("rb") as raw:
            def check_open():
                if (fingerprint(os.fstat(raw.fileno()))[:5] != signature[:5]
                        or fingerprint(_path_info(source)) != signature):
                    raise PdfMergeError("changed", source)

            check_open()
            reader = PdfReader(raw, strict=True)
            try:
                if removing:
                    if not reader.is_encrypted:
                        raise PdfMergeError("password_format", source)
                    _aes_pdf_revision(reader, source)
                    role = reader.decrypt(bytes(secret))
                    if role == PasswordType.NOT_DECRYPTED:
                        raise PdfMergeError("password_wrong", source)
                    if reader.are_permissions_valid is not True:
                        raise PdfMergeError("invalid", source)
                    edits = (UserAccessPermissions.MODIFY | UserAccessPermissions.ADD_OR_MODIFY
                             | UserAccessPermissions.FILL_FORM_FIELDS | UserAccessPermissions.ASSEMBLE_DOC)
                    if role != PasswordType.OWNER_PASSWORD and reader.user_access_permissions & edits != edits:
                        raise PdfMergeError("password_owner", source)
                expected = _password_document(reader, generic, source, checkpoint, authenticated=removing)
                checkpoint()
                with closing(PdfWriter(clone_from=reader, strict=True, keep_initial_header=True)) as writer:
                    publish = functools.partial(
                        _publish_pdf, writer, destination, {source: signature}, parent, limit, checkpoint,
                        lambda phase: progress(phase, 1, destination.name), verify,
                        check_open_source=check_open, on_stage_left=temporary.update, verify_document=True)
                    if removing:
                        secret.clear()
                        with io.BytesIO() as plain, _BoundedPdf(plain, limit) as stream:
                            writer.write(stream)
                            stream.flush()
                            checkpoint()
                            plain.seek(0)
                            verified = PdfReader(plain, strict=True)
                            try:
                                verify(verified, stream.tell())
                            finally:
                                verified.close()
                            with plain.getbuffer() as payload:
                                publish(verified_plaintext=payload)
                    else:
                        writer.pdf_header = "%PDF-2.0"
                        writer.encrypt(secret.decode("utf-8"), algorithm="AES-256")
                        publish()
            finally:
                reader.close()
    except PdfMergeError as exc:
        status = "cancelled" if exc.code == "cancelled" else "failed"
        return {"status": status, "error": exc.code, "file": exc.file, "temporary": temporary}
    except NotImplementedError:
        return {"status": "failed", "error": "password_format", "temporary": temporary}
    except (PyPdfError, ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError):
        return {"status": "failed", "error": "invalid", "temporary": temporary}
    except (OSError, MemoryError) as exc:
        error = "limit" if isinstance(exc, MemoryError) else "space" if exc.errno == errno.ENOSPC else "io"
        return {"status": "failed", "error": error, "temporary": temporary}
    return {"status": "done", "pages": len(expected[2]), "path": str(destination), "temporary": temporary}


@dataclass(frozen=True)
class PdfTextPage:
    number: int
    status: str
    text: str = ""


@dataclass(frozen=True)
class PdfTextPlan:
    source: Path
    signature: tuple
    pages: tuple[PdfTextPage, ...]
    characters: int
    output_bytes: int

    def output(self):
        return "\n\n".join(page.text for page in self.pages if page.text).replace("\n", "\r\n")

    def review(self):
        remaining = _TEXT_PREVIEW_TOTAL
        rows = []
        for page in self.pages:
            visible = page.text[:min(remaining, _TEXT_PREVIEW_PAGE)]
            remaining -= len(visible)
            rows.append({"page": page.number, "status": page.status, "characters": len(page.text),
                         "preview": visible, "omitted": len(page.text) - len(visible)})
        return {"text_pages": rows, "characters": self.characters, "output_bytes": self.output_bytes}

    def revalidate_source(self):
        if fingerprint(_path_info(self.source)) != self.signature:
            raise PdfMergeError("changed", self.source)


class _PdfTextDiagnostics(logging.Handler):
    """Record categories only. pypdf warnings can contain raw PDF strings."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.mapping = False
        self.invalid = False

    def emit(self, record):
        if record.name in ("pypdf._cmap", "pypdf.generic._font"):
            self.mapping = True
        else:
            self.invalid = True


@contextmanager
def _pdf_text_diagnostics():
    # All PDF tools use the same worker slot. Restore the logger before releasing it.
    logger = logging.getLogger("pypdf")
    handlers, propagate, level = logger.handlers, logger.propagate, logger.level
    diagnostics = _PdfTextDiagnostics()
    logger.handlers, logger.propagate = [diagnostics], False
    logger.setLevel(logging.WARNING)
    try:
        yield diagnostics
    finally:
        logger.handlers, logger.propagate = handlers, propagate
        logger.setLevel(level)
        diagnostics.close()


def _pdf_text_stream_size(stream, utility, source, limit):
    """Bound a stream before asking pypdf to decode it."""
    stream = stream.get_object()
    if not isinstance(stream, utility.StreamObject):
        raise PdfMergeError("invalid", source)
    filters = stream.get("/Filter")
    params = stream.get("/DecodeParms")
    filters = filters.get_object() if filters is not None else None
    params = params.get_object() if params is not None else None
    if isinstance(filters, utility.ArrayObject) and len(filters) == 1:
        filters = filters[0].get_object()
    if isinstance(params, utility.ArrayObject) and len(params) == 1:
        params = params[0].get_object()
    if params is not None and not isinstance(params, utility.NullObject) and params != {}:
        raise PdfMergeError("text_features", source)
    if filters is None or isinstance(filters, utility.NullObject):
        size = len(stream._data)
    elif filters == "/FlateDecode":
        try:
            decoder = zlib.decompressobj()
            size = len(decoder.decompress(stream._data, limit + 1))
        except zlib.error as exc:
            raise PdfMergeError("invalid", source) from exc
        if size <= limit and (not decoder.eof or decoder.unused_data):
            raise PdfMergeError("invalid", source)
    else:
        raise PdfMergeError("text_features", source)
    if size > limit:
        raise PdfMergeError("text_limit", source)
    return size


def _check_pdf_text_page(page, reader, utility, source, budget, checkpoint):
    """Validate streams, repeated forms and fonts actually reached from this page."""
    from pypdf._cmap import _predefined_cmap, get_encoding

    limit = min(budget, _TEXT_PAGE_STREAM_BYTES)
    consumed = operations = font_count = form_count = predicted = 0
    has_image = has_text = mapping_issue = False

    def charge(stream, cap=_TEXT_PAGE_STREAM_BYTES):
        nonlocal consumed
        checkpoint()
        consumed += _pdf_text_stream_size(stream, utility, source, min(cap, limit - consumed))

    def fonts_for(resources):
        nonlocal font_count
        fonts = resources.get("/Font", utility.DictionaryObject()).get_object()
        if isinstance(fonts, utility.NullObject):
            return {}
        if not isinstance(fonts, utility.DictionaryObject):
            raise PdfMergeError("invalid", source)
        font_count += len(fonts)
        if font_count > 32:
            raise PdfMergeError("text_limit", source)
        checked = {}
        for name in fonts:
            font = fonts[name]
            if not isinstance(font, utility.DictionaryObject):
                continue
            cmap = font.get("/ToUnicode")
            cmap = cmap.get_object() if cmap is not None else None
            if isinstance(cmap, utility.StreamObject):
                charge(cmap, _TEXT_FONT_STREAM_BYTES)
            descriptor = font.get("/FontDescriptor")
            if descriptor is not None and font.get("/Subtype") == "/Type1":
                for key in ("/FontFile", "/FontFile3"):
                    stream = descriptor.get_object().get(key)
                    if stream is not None:
                        charge(stream, _TEXT_FONT_STREAM_BYTES)
            subtype = font.get("/Subtype")
            encoding = font.get("/Encoding")
            if isinstance(cmap, utility.StreamObject):
                _, mapping = get_encoding(font)
                maximum = max((len(value) for value in mapping.values()), default=1)
                checked[name] = (bool(mapping), max(1, maximum), mapping if encoding in ("/Identity-H", "/Identity-V") else None)
            else:
                simple = subtype in ("/Type1", "/MMType1", "/TrueType")
                known_cid = (subtype == "/Type0" and isinstance(encoding, str)
                             and encoding not in ("/Identity-H", "/Identity-V") and encoding in _predefined_cmap)
                reliable = (simple or known_cid) and (cmap is None or isinstance(cmap, utility.NullObject))
                checked[name] = (reliable, 1, None)
        return checked

    def visit(node, contents, ancestors):
        nonlocal consumed, operations, form_count, predicted, has_image, has_text, mapping_issue
        if contents is None or isinstance(contents, utility.NullObject):
            return
        contents = contents.get_object()
        streams = contents if isinstance(contents, utility.ArrayObject) else [contents]
        for stream in streams:
            charge(stream)
            # ContentStream may append a newline to each array member.
            if isinstance(contents, utility.ArrayObject):
                consumed += 1
                if consumed > limit:
                    raise PdfMergeError("text_limit", source)
        resources = node.get_inherited("/Resources", utility.DictionaryObject()).get_object()
        if isinstance(resources, utility.NullObject):
            resources = utility.DictionaryObject()
        if not isinstance(resources, utility.DictionaryObject):
            raise PdfMergeError("invalid", source)
        fonts = fonts_for(resources)
        font, font_stack = None, []
        for operands, operator in utility.ContentStream(contents, reader, "bytes").operations:
            operations += 1
            if operations > 50_000:
                raise PdfMergeError("text_limit", source)
            if operations % 128 == 0:
                checkpoint()
            if operator == b"Tf" and operands:
                font = fonts.get(operands[0])
            elif operator == b"q":
                font_stack.append(font)
            elif operator == b"Q" and font_stack:
                font = font_stack.pop()
            elif operator in _TEXT_SHOW and operands:
                items = operands[-1] if operator == b"TJ" else (operands[-1],)
                strings = [item for item in items if isinstance(item, (bytes, str)) and item]
                if strings:
                    has_text = True
                    valid, maximum, cmap = font or (False, 1, None)
                    mapping_issue |= not valid
                    predicted += sum(map(len, strings)) * maximum
                    if predicted > _TEXT_PAGE_CHARS * 4:
                        raise PdfMergeError("text_limit", source)
                    if cmap is not None:
                        for raw in strings:
                            if (not isinstance(raw, bytes) or len(raw) % 2
                                    or any(raw[index:index + 2].decode("utf-16-be", "surrogatepass") not in cmap
                                           for index in range(0, len(raw), 2))):
                                mapping_issue = True
            elif operator == b"INLINE IMAGE":
                has_image = True
            elif operator == b"Do" and operands:
                objects = resources.get("/XObject", utility.DictionaryObject()).get_object()
                obj = objects[operands[0]]
                if obj.get("/Subtype") == "/Image":
                    has_image = True
                elif obj.get("/Subtype") == "/Form":
                    form_count += 1
                    if form_count > 32 or len(ancestors) >= 8:
                        raise PdfMergeError("text_limit", source)
                    if id(obj) in ancestors:
                        raise PdfMergeError("text_features", source)
                    visit(obj, obj, (*ancestors, id(obj)))
                else:
                    raise PdfMergeError("text_features", source)

    visit(page, page.get("/Contents"), ())
    return consumed, has_text, has_image, mapping_issue


class _PdfTextTooLong(MemoryError):
    """Pass through pypdf's form-extraction recovery so no partial text is returned."""


def _extract_pdf_page_text(page, char_limit, diagnostics):
    seen = 0
    unknown_font = False

    def count_text(fragment, _cm, _tm, font, _size):
        nonlocal seen, unknown_font
        seen += len(fragment)
        unknown_font |= font is None and bool(fragment.strip())
        if seen > char_limit:
            raise _PdfTextTooLong

    extracted = page.extract_text(extraction_mode="plain", visitor_text=count_text)
    if len(extracted) > char_limit:
        raise _PdfTextTooLong
    text = (extracted.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n")
            .replace("\u2029", "\n").translate(_TEXT_CONTROLS).strip("\n"))
    if (unknown_font or diagnostics.mapping or "\ufffd" in text
            or any(0xd800 <= ord(char) <= 0xdfff for char in text)):
        return "mapping", ""
    return ("text", text) if text.strip() else ("empty", "")


def extract_pdf_text(source, selection, cancel, progress):
    try:
        from pypdf import generic
        from pypdf.errors import LimitReachedError
    except ImportError as exc:
        raise PdfMergeError("dependency") from exc
    path = _pdf_path(source)
    signature = fingerprint(_path_info(path))
    if signature[3] > MAX_INPUT_BYTES:
        raise PdfMergeError("text_limit", path)
    checkpoint = functools.partial(_check_cancel, cancel)
    results = []
    budget = _TEXT_TOTAL_STREAM_BYTES
    characters = 0
    checkpoint()
    with _pdf_text_diagnostics() as diagnostics, _open_validated_pdf(
        path, signature, checkpoint, document=True,
    ) as (reader, check_open):
        ranges = ((1, len(reader.pages)),) if selection is None else tuple(
            _ordered_ranges(selection, len(reader.pages), path))
        if sum(last - first + 1 for first, last in ranges) > MAX_TEXT_PAGES:
            raise PdfMergeError("text_limit", path)
        try:
            for first, last in ranges:
                for number in range(first, last + 1):
                    checkpoint()
                    progress("reading", len(results), path.name)
                    page = reader.pages[number - 1]
                    diagnostics.mapping = False
                    used, has_text, has_image, mapping_issue = _check_pdf_text_page(
                        page, reader, generic, path, budget, checkpoint)
                    budget -= used
                    if mapping_issue or diagnostics.mapping:
                        status, text = "mapping", ""
                    elif has_text:
                        status, text = _extract_pdf_page_text(
                            page, min(_TEXT_PAGE_CHARS, _TEXT_TOTAL_CHARS - characters), diagnostics)
                    else:
                        status, text = ("scan" if has_image else "empty"), ""
                    if diagnostics.invalid:
                        raise PdfMergeError("invalid", path)
                    characters += len(text)
                    results.append(PdfTextPage(number, status, text))
            checkpoint()
            check_open()
        except (LimitReachedError, _PdfTextTooLong):
            raise PdfMergeError("text_limit", path) from None
    draft = PdfTextPlan(path, signature, tuple(results), characters, 0)
    size = len(draft.output().encode("utf-8"))
    if size > _TEXT_OUTPUT_BYTES:
        raise PdfMergeError("text_limit", path)
    return PdfTextPlan(path, signature, draft.pages, characters, size)


def save_pdf_text(plan, output, cancel, progress):
    destination = _absolute_path(output)
    if destination.suffix.lower() != ".txt":
        raise PdfMergeError("path", destination)
    if not plan.characters:
        raise PdfMergeError("text_none")
    checkpoint = functools.partial(_check_cancel, cancel)
    checkpoint()
    plan.revalidate_source()
    data = plan.output().encode("utf-8")
    if len(data) != plan.output_bytes or len(data) > _TEXT_OUTPUT_BYTES:
        raise PdfMergeError("text_limit", destination)
    parent = _destination(destination, {plan.signature[:2]}, None, len(data) + _DISK_RESERVE)
    temporary = {"state": "none", "path": ""}

    def verify(stream, size):
        if (size != len(data) or data.startswith(b"\xef\xbb\xbf")
                or stream.read(len(data) + 1) != data):
            raise PdfMergeError("text_verify", destination)

    try:
        _publish_pdf(None, destination, {plan.source: plan.signature}, parent, len(data), checkpoint,
                     lambda phase: progress("text_" + phase, 1, destination.name), verify,
                     on_stage_left=temporary.update, text_bytes=data)
    except PdfMergeError as exc:
        status = "cancelled" if exc.code == "cancelled" else "failed"
        return {"status": status, "error": exc.code, "file": exc.file, "temporary": temporary}
    return {"status": "done", "path": str(destination), "characters": plan.characters,
            "bytes": len(data), "temporary": temporary}


@dataclass(frozen=True)
class PdfImagePage:
    number: int
    path: Path
    estimate: tuple[int, int]

    def row(self, size=None):
        width, height = self.estimate if size is None else size
        return {"name": self.path.name, "page": self.number, "width": width, "height": height,
                "estimated": size is None}


@dataclass(frozen=True)
class PdfImagePlan:
    source: Path
    signature: tuple
    folder: Path
    parent: tuple
    count: int
    format: str
    scale: int
    outputs: tuple[PdfImagePage, ...]

    def review(self):
        return {"path": str(self.folder), "total": len(self.outputs),
                "outputs": [item.row() for item in self.outputs]}


class _WindowsPdfRenderer:
    """Use the already approved .NET Framework runtime and Windows WinRT projection."""

    def __init__(self):
        try:
            from pythonnet import get_runtime_info, load

            info = get_runtime_info()
            if info is None:
                load("netfx")
            elif info.kind != ".NET Framework":
                raise PdfMergeError("render_runtime")
            import clr

            clr.AddReference("System.Runtime.WindowsRuntime")
            import System
            from Microsoft.Win32.SafeHandles import SafeFileHandle
            from System import WindowsRuntimeSystemExtensions
            from System.IO import (
                FileAccess,
                FileStream,
                MemoryStream,
                SeekOrigin,
                WindowsRuntimeStreamExtensions,
            )
        except PdfMergeError:
            raise
        except Exception as exc:
            raise PdfMergeError("render_dependency") from exc

        self.system = System
        self.handle = SafeFileHandle
        self.file_stream = FileStream
        self.file_access = FileAccess.Read
        self.seek_origin = SeekOrigin.Begin
        self.memory_stream = MemoryStream
        self.stream_extensions = WindowsRuntimeStreamExtensions
        try:
            self.document = self._type("Windows.Data.Pdf.PdfDocument")
            self.page_type = self._type("Windows.Data.Pdf.PdfPage")
            self.options = self._type("Windows.Data.Pdf.PdfPageRenderOptions")
            self.random_stream = self._type("Windows.Storage.Streams.InMemoryRandomAccessStream")
            encoder = self._type("Windows.Graphics.Imaging.BitmapEncoder")
            self.png_encoder = encoder.GetProperty("PngEncoderId").GetValue(None)
            self.dispose = clr.GetClrType(System.IDisposable).GetMethod("Dispose")
            methods = [method for method in clr.GetClrType(WindowsRuntimeSystemExtensions).GetMethods()
                       if method.Name == "AsTask" and len(method.GetParameters()) == 1]
            generic = next(method for method in methods if method.IsGenericMethodDefinition
                           and method.GetParameters()[0].ParameterType.Name == "IAsyncOperation`1")
            self.load_task = generic.MakeGenericMethod(System.Array[System.Type]([self.document]))
            self.render_task = next(method for method in methods if not method.IsGenericMethod
                                    and method.GetParameters()[0].ParameterType.Name == "IAsyncAction")
            self.load_stream = next(method for method in self.document.GetMethods()
                                    if method.Name == "LoadFromStreamAsync" and len(method.GetParameters()) == 1)
            self.render_stream = next(method for method in self.page_type.GetMethods()
                                      if method.Name == "RenderToStreamAsync" and len(method.GetParameters()) == 2)
        except (System.Exception, StopIteration, AttributeError) as exc:
            raise PdfMergeError("render_dependency") from exc

    def _type(self, name):
        namespace, _, _ = name.rpartition(".")
        return self.system.Type.GetType(f"{name}, {namespace}, ContentType=WindowsRuntime", True)

    def _invoke(self, method, obj, *args):
        return method.Invoke(obj, self.system.Array[self.system.Object](args) if args else None)

    def _wait(self, operation, converter):
        task = self._invoke(converter, None, operation)
        # Wait for the current native invocation; cancellation is checked at page boundaries.
        task.Wait()
        return task

    @contextmanager
    def open(self, source, path):
        from msvcrt import get_osfhandle

        try:
            source.seek(0)
            handle = self.handle(self.system.IntPtr(get_osfhandle(source.fileno())), False)
            with self.file_stream(handle, self.file_access, self.system.Int32(4096), False) as stream:
                stream.Seek(0, self.seek_origin)
                random = self.stream_extensions.AsRandomAccessStream(stream)
                try:
                    document = self._wait(self._invoke(self.load_stream, None, random), self.load_task).Result
                    if self.document.GetProperty("IsPasswordProtected").GetValue(document):
                        raise PdfMergeError("encrypted", path)
                    yield document
                finally:
                    self._invoke(self.dispose, random)
        except self.system.Exception as exc:
            raise PdfMergeError("render_native", path) from exc

    def page_count(self, document):
        return int(self.document.GetProperty("PageCount").GetValue(document))

    @contextmanager
    def page(self, document, number):
        page = self._invoke(self.document.GetMethod("GetPage"), document, self.system.UInt32(number - 1))
        try:
            yield page
        finally:
            self._invoke(self.dispose, page)

    def geometry(self, page, scale, path):
        size = self.page_type.GetProperty("Size").GetValue(page)
        if any(not math.isfinite(axis) or axis <= 0 for axis in (size.Width, size.Height)):
            raise PdfMergeError("invalid", path)
        width, height = (math.ceil(axis * scale / 100) for axis in (size.Width, size.Height))
        # DEV-06 observed 1.5 output pixels per DIP. Reserve up to 2 per DIP before calling WinRT.
        if max(width, height) * 2 > _RENDER_MAX_SIDE or width * height * 4 > _RENDER_MAX_PIXELS:
            raise PdfMergeError("render_limit", path)
        axes = (size.Width, size.Height) if scale == 100 else (width, height)
        return (width, height), tuple(max(1, math.ceil(axis * 1.5 - 0.0001)) for axis in axes)

    def png(self, page, scale, logical, path):
        options = self.system.Activator.CreateInstance(self.options)
        self.options.GetProperty("BitmapEncoderId").SetValue(options, self.png_encoder)
        if scale != 100:
            for key, value in zip(("DestinationWidth", "DestinationHeight"), logical, strict=True):
                self.options.GetProperty(key).SetValue(options, self.system.UInt32(value))
        memory = self.system.Activator.CreateInstance(self.random_stream)
        try:
            self._wait(self._invoke(self.render_stream, page, memory, options), self.render_task)
            if not 0 < int(self.random_stream.GetProperty("Size").GetValue(memory)) <= _RENDER_IMAGE_BYTES:
                raise PdfMergeError("render_limit", path)
            self._invoke(self.random_stream.GetMethod("Seek"), memory, self.system.UInt64(0))
            with self.stream_extensions.AsStreamForRead(memory) as reader, self.memory_stream() as copied:
                reader.CopyTo(copied)
                return bytes(copied.ToArray())
        finally:
            self._invoke(self.dispose, memory)


def plan_pdf_images(source, folder, selection, fmt, scale, cancel, progress):
    if not isinstance(fmt, str) or fmt not in _RENDER_FORMATS:
        raise PdfMergeError("render_format")
    if type(scale) is not int or scale not in (100, 150, 200):
        raise PdfMergeError("render_scale")
    source, folder = _pdf_path(source), _absolute_path(folder)
    checkpoint = functools.partial(_check_cancel, cancel)
    checkpoint()
    progress("reading", 0, source.name)
    signature = fingerprint(_path_info(source))
    if signature[3] > MAX_INPUT_BYTES:
        raise PdfMergeError("limit", source)
    parent = fingerprint(_path_info(folder, directory=True))[:2]
    outputs = []
    with _open_validated_pdf(source, signature, checkpoint, document=True) as (reader, check_open):
        count = len(reader.pages)
        ranges = ((1, count),) if selection is None else _ordered_ranges(selection, count, source)
        numbers = tuple(number for first, last in ranges for number in range(first, last + 1))
        if len(numbers) > MAX_SPLIT_FILES:
            raise PdfMergeError("render_count", source)
        renderer = _WindowsPdfRenderer()
        with renderer.open(reader.stream, source) as document:
            checkpoint()
            if renderer.page_count(document) != count:
                raise PdfMergeError("render_native", source)
            for number in numbers:
                checkpoint()
                output = _absolute_path(str(folder / f"{source.stem}_p{number:04d}{_RENDER_FORMATS[fmt]}"))
                _destination(output, {signature[:2]}, parent, 0)
                with renderer.page(document, number) as page:
                    _, estimate = renderer.geometry(page, scale, source)
                outputs.append(PdfImagePage(number, output, estimate))
            check_open()
    if fingerprint(_path_info(source)) != signature:
        raise PdfMergeError("changed", source)
    checkpoint()
    return PdfImagePlan(source, signature, folder, parent, count, fmt, scale, tuple(outputs))


def _encode_rendered_page(png, fmt, destination, limit, checkpoint):
    from PIL import Image

    from .image_converter import _target_image

    if not png or len(png) > _RENDER_IMAGE_BYTES:
        raise PdfMergeError("render_limit", destination)
    try:
        with Image.open(io.BytesIO(png), formats=["PNG"]) as bitmap:
            width, height = bitmap.size
            if (max(width, height) > _RENDER_MAX_SIDE or width * height > _RENDER_MAX_PIXELS
                    or (Image.MAX_IMAGE_PIXELS is not None and width * height > Image.MAX_IMAGE_PIXELS)):
                raise PdfMergeError("render_limit", destination)
            if fmt == "JPEG":
                with (
                    _target_image(bitmap, "JPEG") as rgb,
                    io.BytesIO() as encoded,
                    _BoundedPdf(encoded, limit) as stream,
                ):
                    rgb.save(stream, "JPEG", quality=90)
                    stream.flush()
                    png = encoded.getvalue()
            else:
                bitmap.verify()
        checkpoint()
        if len(png) > limit:
            raise PdfMergeError("render_limit", destination)
        return png, (width, height)
    except PdfMergeError as exc:
        if exc.code == "limit":
            raise PdfMergeError("render_limit", destination) from exc
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise PdfMergeError("render_verify", destination) from exc


def render_pdf_images(plan, cancel, progress):
    from PIL import Image

    from .image_converter import _publish_encoded_image

    checkpoint = functools.partial(_check_cancel, cancel)
    sources = {plan.source: plan.signature}
    completed = []
    remaining = _RENDER_TOTAL_BYTES
    temporary = {"state": "none", "path": ""}
    result = {"status": "done"}
    try:
        checkpoint()
        progress("reading", 0, plan.source.name)
        with _open_validated_pdf(plan.source, plan.signature, checkpoint, document=True) as (reader, check_open):
            renderer = _WindowsPdfRenderer()
            with renderer.open(reader.stream, plan.source) as document:
                checkpoint()
                if renderer.page_count(document) != plan.count:
                    raise PdfMergeError("changed", plan.source)
                for item in plan.outputs:
                    checkpoint()
                    _destination(item.path, {plan.signature[:2]}, plan.parent, 0)
                for item in plan.outputs:
                    checkpoint()
                    if remaining <= 0:
                        raise PdfMergeError("render_limit", item.path)
                    progress("rendering", len(completed), item.path.name)
                    with renderer.page(document, item.number) as page:
                        logical, estimate = renderer.geometry(page, plan.scale, plan.source)
                        if estimate != item.estimate:
                            raise PdfMergeError("changed", plan.source)
                        png = renderer.png(page, plan.scale, logical, item.path)
                    checkpoint()
                    limit = min(_RENDER_IMAGE_BYTES, remaining)
                    encoded, size = _encode_rendered_page(png, plan.format, item.path, limit, checkpoint)
                    del png
                    check_open()

                    def verify(saved, expected=size, destination=item.path):
                        try:
                            with Image.open(saved, formats=[plan.format]) as image:
                                if image.format != plan.format or image.size != expected:
                                    raise PdfMergeError("render_verify", destination)
                                image.load()
                        except (OSError, ValueError, Image.DecompressionBombError) as exc:
                            raise PdfMergeError("render_verify", destination) from exc
                        check_open()

                    saved_count = len(completed)
                    progress("writing", saved_count, item.path.name)
                    remaining -= _publish_encoded_image(
                        encoded, item.path, plan.parent, sources, "render", checkpoint,
                        lambda count=saved_count, name=item.path.name: progress("verifying", count, name),
                        verify, on_stage_left=temporary.update,
                    )
                    del encoded
                    completed.append(item.row(size) | {"format": plan.format})
    except PdfMergeError as exc:
        result = {"status": "cancelled" if exc.code == "cancelled" else "failed",
                  "error": exc.code, "file": exc.file}
    except MemoryError:
        result = {"status": "failed", "error": "render_limit"}
    except Exception:  # noqa: BLE001 - Keep the list of approved files already published.
        result = {"status": "failed", "error": "io"}
    return result | {"completed": len(completed), "saved": completed, "path": str(plan.folder),
                     "pending": [item.row() for item in plan.outputs[len(completed):]], "temporary": temporary}


def _encode_pdf_photo(path, expected, remaining_pixels, buffer, checkpoint):
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise PdfMergeError("dependency") from exc

    if fingerprint(_path_info(path)) != expected:
        raise PdfMergeError("changed", path)
    try:
        with path.open("rb") as source:
            opened = fingerprint(os.fstat(source.fileno()))
            if opened[:5] != expected[:5]:
                raise PdfMergeError("changed", path)
            with Image.open(source, formats=["JPEG", "PNG"]) as probe:
                if probe.format != _PHOTO_FORMATS[path.suffix.lower()] or getattr(probe, "n_frames", 1) != 1:
                    raise PdfMergeError("photo_format", path)
                width, height = probe.size
                pixels = width * height
                if (max(width, height) > _MAX_PHOTO_SIDE
                        or pixels > min(_MAX_PHOTO_PIXELS, remaining_pixels)
                        or (Image.MAX_IMAGE_PIXELS is not None and pixels > Image.MAX_IMAGE_PIXELS)):
                    raise PdfMergeError("photo_limit", path)
                if probe.format == "PNG":
                    probe.verify()
            checkpoint()
            source.seek(0)
            with Image.open(source, formats=["JPEG", "PNG"]) as image:
                ImageOps.exif_transpose(image, in_place=True)
                checkpoint()
                size = image.size
                with Image.new("RGB", size, "white") as rgb:
                    if image.has_transparency_data:
                        with image.convert("RGBA") as rgba, rgba.getchannel("A") as alpha:
                            rgb.paste(rgba, mask=alpha)
                    else:
                        rgb.paste(image)
                    checkpoint()
                    rgb.save(buffer, "PDF", dpi=(_PHOTO_DPI, _PHOTO_DPI), quality=_PHOTO_QUALITY)
            if fingerprint(os.fstat(source.fileno())) != opened:
                raise PdfMergeError("changed", path)
    except Image.DecompressionBombError as exc:
        raise PdfMergeError("photo_limit", path) from exc
    except (OSError, SyntaxError, ValueError, TypeError, OverflowError) as exc:
        raise PdfMergeError("photo_invalid", path) from exc
    return size, pixels


def _photo_page_digest(page, size, path):
    width, height = size
    w_pt, h_pt = (dimension * 72 / _PHOTO_DPI for dimension in size)
    media, crop, rotation = _page_layout(page)
    contents = page.get_contents()
    operations = contents.operations if contents is not None else []
    images = page["/Resources"]["/XObject"]
    if (tuple(map(float, media)) != (0, 0, w_pt, h_pt)
            or (crop is not None and crop != media) or rotation != 0
            or page.user_unit != 1 or set(images) != {"/image"}
            or [operator for _, operator in operations] != [b"q", b"cm", b"Do", b"Q"]
            or tuple(map(float, operations[1][0])) != (w_pt, 0, 0, h_pt, 0, 0)
            or operations[2][0] != ["/image"]):
        raise PdfMergeError("invalid", path)
    image = images["/image"]
    if (image["/Subtype"] != "/Image" or image["/Filter"] != "/DCTDecode"
            or image["/ColorSpace"] != "/DeviceRGB" or image["/BitsPerComponent"] != 8
            or (image["/Width"], image["/Height"]) != (width, height)):
        raise PdfMergeError("invalid", path)
    return hashlib.sha256(image.get_data()).digest()


def photos_to_pdf(values, output, cancel, progress):
    """Convert ordered JPEG and PNG photos to full-page RGB images in a new PDF."""
    try:
        from pypdf import PdfReader, PdfWriter, generic
    except ImportError as exc:
        raise PdfMergeError("dependency") from exc

    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= MAX_FILES:
        raise PdfMergeError("photo_count")
    destination = _pdf_path(output)

    def checkpoint():
        _check_cancel(cancel)

    sources = {}
    source_ids = set()
    total = 0
    for value in values:
        checkpoint()
        path = _absolute_path(value)
        if path.suffix.lower() not in _PHOTO_FORMATS:
            raise PdfMergeError("photo_format", path)
        signature = fingerprint(_path_info(path))
        if path in sources or signature[:2] in source_ids:
            raise PdfMergeError("same", path)
        source_ids.add(signature[:2])
        sources[path] = signature
        total += signature[3]
    if total > MAX_INPUT_BYTES:
        raise PdfMergeError("photo_limit")

    limit = _MAX_PHOTO_PDF_BYTES
    parent = _destination(destination, source_ids, None, limit + _DISK_RESERVE)
    writer = PdfWriter(strict=True)
    remaining_bytes = limit
    remaining_pixels = _MAX_TOTAL_PHOTO_PIXELS
    expected_pages = []
    for index, (path, signature) in enumerate(sources.items()):
        checkpoint()
        progress("photo", index, path.name)
        try:
            raw = io.BytesIO()
            with _BoundedPdf(raw, remaining_bytes) as buffer:
                size, pixels = _encode_pdf_photo(path, signature, remaining_pixels, buffer, checkpoint)
                checkpoint()
                buffer.flush()
                remaining_bytes -= raw.tell()
                remaining_pixels -= pixels
                page = PdfReader(raw, strict=True).pages[0]
                expected_pages.append((size, _photo_page_digest(page, size, path)))
                writer.add_page(page)
                writer.reset_translation()
        except PdfMergeError as exc:
            if exc.code == "limit":
                raise PdfMergeError("photo_limit", path) from exc
            raise

    def verify(saved):
        if len(saved) != len(expected_pages):
            raise PdfMergeError("invalid", destination)
        _check_document(saved[0].pdf, generic, destination, checkpoint, _MAX_REFERENCES)
        for page, (size, digest) in zip(saved, expected_pages, strict=True):
            checkpoint()
            if _photo_page_digest(page, size, destination) != digest:
                raise PdfMergeError("invalid", destination)

    try:
        _publish_pdf(writer, destination, sources, parent, limit, checkpoint,
                     lambda phase: progress(phase, len(sources), ""), verify)
    except PdfMergeError as exc:
        if exc.code == "limit":
            raise PdfMergeError("photo_limit", destination) from exc
        raise
    return len(expected_pages)
