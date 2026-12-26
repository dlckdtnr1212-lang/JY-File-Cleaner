"""JY File Cleaner - Zero-Byte File Scanner.

Detects 0-byte files and provides contextual hints (lock files, keep files, temporary leftovers)
along with robust protection policies for Python/VCS/System metadata.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

PROTECTED_ZERO_NAMES = {
    ".gitkeep", ".keep", "__init__.py", "desktop.ini", "thumbs.db",
    "requested", "installer", "record", "entry_points.txt", "metadata",
    "pyvenv.cfg", ".gitignore", ".gitattributes", ".gitmodules",
    ".env", ".npmignore"
}


@dataclass
class ZeroByteEntry:
    path: str
    filename: str
    ext: str
    mtime: float
    hint: str
    is_protected: bool = False
    protection_reason: str = ""


@dataclass
class ZeroByteResult:
    files: List[ZeroByteEntry] = field(default_factory=list)
    total_scanned: int = 0
    error_count: int = 0
    cancelled: bool = False


def categorize_zero_byte(filename: str, ext: str) -> str:
    """Classify the intended role of a 0-byte file."""
    fn = filename.lower()
    if fn in (".gitkeep", ".keep"):
        return "Git 디렉터리 유지 파일 (보존 권장)"
    if fn == "__init__.py":
        return "Python 패키지 선언 파일 (보존 권장)"
    if fn == "requested":
        return "Python 패키지 설치 플래그 (보존 권장)"
    if ext in (".lock", ".pid"):
        return "프로세스 잠금/식별 파일 (사용 중일 수 있음)"
    if ext in (".tmp", ".temp", ".bak"):
        return "임시 생성 잔여 파일 (정리 검토)"
    if ext in (".log",):
        return "빈 로그 파일 (정리 검토)"
    return "일반 0바이트 파일 (정리 가능)"


def is_protected_zero_byte(path: str) -> Tuple[bool, str]:
    """Determine if a 0-byte file must be strictly protected from deletion."""
    from .cloud_sync import is_cloud_sync_path, get_cloud_protection_reason
    p = Path(path)
    fn = p.name.lower()

    # 1. Cloud sync
    if is_cloud_sync_path(path):
        return True, get_cloud_protection_reason(path) or "클라우드 동기화 보호 파일"

    # 2. Known protected names
    if fn in PROTECTED_ZERO_NAMES:
        return True, f"시스템/패키지 필수 메타데이터 파일 ({p.name}) 보호"

    # 3. Path parts check (dist-info, egg-info, .git, .venv, site-packages, node_modules)
    parts_lower = [part.lower() for part in p.parts]
    for part in parts_lower:
        if part.endswith(".dist-info") or part.endswith(".egg-info"):
            return True, "Python 패키지 배포 메타데이터(dist-info) 보호"
        if part in (".git", ".svn", ".hg"):
            return True, "Git/형상 관리 디렉터리 내부 파일 보호"
        if part in (".venv", "venv", "site-packages", "node_modules", "target", "build", "dist"):
            return True, "개발 환경 및 라이브러리 디렉터리 보호"

    # 4. Lock / pid files
    if p.suffix.lower() in (".lock", ".pid"):
        return True, "실행 중인 프로세스 잠금 파일 보호"

    return False, ""


def find_zero_byte_files(
    root_path: str | Path,
    callback: Optional[Callable[[str, int], bool]] = None,
) -> ZeroByteResult:
    """Find all 0-byte files under root_path.

    Args:
        root_path: Directory to scan.
        callback: Optional callback(current_path, found_count) -> bool. If True, cancel.

    Returns:
        ZeroByteResult
    """
    root = str(Path(root_path).resolve())
    result = ZeroByteResult()

    if not os.path.isdir(root):
        return result

    for dirpath, _, filenames in os.walk(root):
        if result.cancelled:
            break

        for fname in filenames:
            result.total_scanned += 1
            fpath = os.path.join(dirpath, fname)
            try:
                stat = os.stat(fpath, follow_symlinks=False)
                if stat.st_size == 0:
                    ext = os.path.splitext(fname)[1].lower()
                    hint = categorize_zero_byte(fname, ext)
                    prot, prot_reason = is_protected_zero_byte(fpath)
                    entry = ZeroByteEntry(
                        path=fpath,
                        filename=fname,
                        ext=ext,
                        mtime=stat.st_mtime,
                        hint=hint,
                        is_protected=prot,
                        protection_reason=prot_reason,
                    )
                    result.files.append(entry)

                    if callback and callback(fpath, len(result.files)):
                        result.cancelled = True
                        break
            except (PermissionError, FileNotFoundError, OSError):
                result.error_count += 1
                continue

    return result


# Read-only format inspection.
MAX_INSPECTION_INPUTS = 100
_MAX_INSPECTION_ENTRIES = 1000
_FILE_BYTES = 64 << 20
_TOTAL_BYTES = 512 << 20
_ZIP_BYTES = 128 << 20
_CHUNK = 64 << 10
_IMAGES = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP",
           ".bmp": "BMP", ".gif": "GIF", ".tif": "TIFF", ".tiff": "TIFF"}
_OFFICE = {
    ".docx": ("wordprocessingml.document", "wordprocessingml", "document"),
    ".xlsx": ("spreadsheetml.sheet", "spreadsheetml", "workbook"),
    ".pptx": ("presentationml.presentation", "presentationml", "presentation"),
}
INSPECTION_SUFFIXES = _IMAGES.keys() | _OFFICE.keys() | {".zip", ".pdf"}


class _InspectionResult(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _inspect_image(stream, kind, checkpoint):
    import warnings

    from PIL import Image, ImageFile

    if ImageFile.LOAD_TRUNCATED_IMAGES:
        raise _InspectionResult("unsupported", "technique")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(stream, formats=(kind,)) as image:
                if max(image.size) > 16_000 or image.width * image.height > 40_000_000:
                    raise _InspectionResult("limit", "image_limit")
                image.verify()
            stream.seek(0)
            pixels = 0
            with Image.open(stream, formats=(kind,)) as image:
                for frame in range(101):
                    checkpoint()
                    try:
                        image.seek(frame)
                    except EOFError:
                        break
                    pixels += image.width * image.height
                    if (frame == 100 or max(image.size) > 16_000 or image.width * image.height > 40_000_000
                            or pixels > 80_000_000):
                        raise _InspectionResult("limit", "image_limit")
                    image.load()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise _InspectionResult("limit", "image_limit") from exc
    except OSError as exc:
        if exc.errno is not None or getattr(exc, "winerror", None) is not None:
            raise
        raise _InspectionResult("suspect", "image_invalid") from exc
    except ValueError as exc:
        if kind == "PNG" and ("MAX_TEXT_MEMORY" in str(exc) or "Decompressed data too large" in str(exc)):
            raise _InspectionResult("limit", "image_limit") from exc
        raise _InspectionResult("suspect", "image_invalid") from exc
    except (SyntaxError, EOFError, IndexError, OverflowError) as exc:
        raise _InspectionResult("suspect", "image_invalid") from exc
    return "image_checked"


def _inspect_pdf(stream, checkpoint):
    from pypdf import PdfReader, apply_configuration
    from pypdf.errors import DependencyError, LimitReachedError, PyPdfError

    class InspectionReader(PdfReader):
        def _handle_encryption(self, password):
            # pypdf normally tries an empty password when no password was supplied.
            raise _InspectionResult("encrypted", "pdf_encrypted")

    if stream.read(5) != b"%PDF-":
        raise _InspectionResult("suspect", "pdf_invalid")
    stream.seek(0)
    limit = 8 << 20
    try:
        with apply_configuration(
            maximum_declared_stream_length=limit, zlib_maximum_output_length=limit,
            lzw_maximum_output_length=limit, run_length_maximum_output_length=limit,
            ascii85_maximum_output_length=limit, brotli_maximum_output_length=limit,
            array_based_stream_maximum_output_length=limit, jbig2_maximum_output_length=limit,
            stream_decoding_work_maximum_length=24 << 20, jbig2dec_binary=None,
            page_tree_maximum_entries=5000, page_tree_maximum_page_entries=5000,
        ):
            reader = InspectionReader(stream, strict=True, root_object_recovery_limit=0,
                                      xref_stream_maximum_entries=25_000, xref_rebuild_maximum_entries=25_000)
            if sum(map(len, reader.xref.values())) + len(reader.xref_objStm) > 25_000:
                raise _InspectionResult("limit", "pdf_limit")
            if reader.root_object.get("/Type") != "/Catalog":
                raise _InspectionResult("suspect", "pdf_invalid")
            pages = reader.root_object["/Pages"]
            if pages.get("/Type") != "/Pages":
                raise _InspectionResult("suspect", "pdf_invalid")
            if pages["/Count"] > 1000:
                raise _InspectionResult("limit", "pdf_limit")
            for count, page in enumerate(reader.pages, 1):
                checkpoint()
                if count > 1000:
                    raise _InspectionResult("limit", "pdf_limit")
                if page.get("/Type") != "/Page":
                    raise _InspectionResult("suspect", "pdf_invalid")
    except (LimitReachedError, RecursionError) as exc:
        raise _InspectionResult("limit", "pdf_limit") from exc
    except (DependencyError, NotImplementedError) as exc:
        raise _InspectionResult("unsupported", "technique") from exc
    except (PyPdfError, ValueError, EOFError, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise _InspectionResult("suspect", "pdf_invalid") from exc
    return "pdf_checked"


def _compound_encrypted(stream, size, checkpoint):
    """Look for both Office encryption streams in a bounded CFB directory chain."""
    import struct

    header = stream.read(512)
    if len(header) != 512 or header[28:30] != b"\xfe\xff":
        return False
    version, shift = struct.unpack_from("<H2xH", header, 26)
    if (version, shift) not in ((3, 9), (4, 12)):
        return False
    block = 1 << shift
    sectors = size // block - 1
    fat_count, sector = struct.unpack_from("<II", header, 44)
    if not 1 <= fat_count <= 109 or sector >= sectors:
        return False
    fat = struct.unpack_from("<109I", header, 76)[:fat_count]
    if len(set(fat)) != fat_count or any(index >= sectors for index in fat):
        return False
    expected = {(name + "\0").encode("utf-16-le") for name in ("EncryptionInfo", "EncryptedPackage")}
    names = set()
    seen = set()
    while sector != 0xFFFFFFFE:
        checkpoint()
        if sector >= sectors or sector in seen or len(seen) >= 64:
            return False
        seen.add(sector)
        stream.seek((sector + 1) * block)
        data = stream.read(block)
        if len(data) != block:
            return False
        for offset in range(0, block, 128):
            entry = data[offset:offset + 128]
            length, object_type = struct.unpack_from("<HB", entry, 64)
            if object_type == 2 and entry[:length] in expected and struct.unpack_from("<Q", entry, 120)[0]:
                names.add(entry[:length])
        table_index, offset = divmod(sector, block // 4)
        if table_index >= len(fat):
            return False
        stream.seek((fat[table_index] + 1) * block + offset * 4)
        next_sector = stream.read(4)
        if len(next_sector) != 4:
            return False
        sector, = struct.unpack("<I", next_sector)
    return names == expected


_CT = "http://schemas.openxmlformats.org/package/2006/content-types "
_REL = "http://schemas.openxmlformats.org/package/2006/relationships "
_OFFICE_ROLES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/officeDocument",
}


def _parse_office_xml(member, name, evidence, checkpoint):
    from xml.parsers import expat

    parser = expat.ParserCreate(namespace_separator=" ")
    depth = nodes = 0
    root = None

    def start(tag, attrs):
        nonlocal depth, nodes, root
        depth += 1
        nodes += 1
        if depth > 64 or nodes > 100_000:
            raise _InspectionResult("limit", "xml_limit")
        if depth == 1:
            root = tag
        elif depth == 2 and name == "[Content_Types].xml" and tag == _CT + "Override":
            evidence["types"][attrs.get("PartName")] = attrs.get("ContentType")
        elif (depth == 2 and name == "_rels/.rels" and tag == _REL + "Relationship"
              and attrs.get("Type") in _OFFICE_ROLES and attrs.get("TargetMode", "Internal") == "Internal"):
            evidence["main"].append(attrs.get("Target", "").removeprefix("/"))

    def finish(_tag):
        nonlocal depth
        depth -= 1

    def reject_dtd(*_args):
        raise _InspectionResult("unsupported", "xml_dtd")

    parser.StartElementHandler = start
    parser.EndElementHandler = finish
    parser.StartDoctypeDeclHandler = reject_dtd
    try:
        while True:
            checkpoint()
            data = member.read(_CHUNK)
            parser.Parse(data, not data)
            if not data:
                return root
    except (expat.ExpatError, LookupError) as exc:
        raise _InspectionResult("suspect", "xml_invalid") from exc


def _check_office_parts(suffix, roots, evidence):
    content_type, schema, main_tag = _OFFICE[suffix]
    expected_roots = {
        f"http://schemas.openxmlformats.org/{schema}/2006/main {main_tag}",
        f"http://purl.oclc.org/ooxml/{schema}/main {main_tag}",
    }
    if (roots.get("[Content_Types].xml") != _CT + "Types"
            or roots.get("_rels/.rels") != _REL + "Relationships" or len(evidence["main"]) != 1):
        raise _InspectionResult("suspect", "office_parts")
    main, = evidence["main"]
    mime = f"application/vnd.openxmlformats-officedocument.{content_type}.main+xml"
    if roots.get(main) not in expected_roots or evidence["types"].get("/" + main) != mime:
        raise _InspectionResult("suspect", "office_parts")


def _inspect_zip(stream, size, suffix, checkpoint, charge_expansion):
    import struct
    import zipfile
    import zlib

    office = suffix in _OFFICE
    if office and stream.read(8) == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        stream.seek(0)
        if _compound_encrypted(stream, size, checkpoint):
            raise _InspectionResult("encrypted", "office_encrypted")
        raise _InspectionResult("unsupported", "office_compound")
    stream.seek(0)
    roots = {}
    evidence = {"types": {}, "main": []}
    try:
        # ZipFile eagerly reads the central directory. Check its declared size first.
        end = zipfile._EndRecData(stream)
        if end is None:
            raise _InspectionResult("suspect", "zip_structure")
        if end[zipfile._ECD_DISK_NUMBER] or end[zipfile._ECD_DISK_START]:
            raise _InspectionResult("unsupported", "zip_method")
        count = end[zipfile._ECD_ENTRIES_TOTAL]
        if count > 4096 or end[zipfile._ECD_SIZE] > 2 << 20:
            raise _InspectionResult("limit", "zip_limit")
        if end[zipfile._ECD_ENTRIES_THIS_DISK] != count:
            raise _InspectionResult("suspect", "zip_structure")
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            if len(entries) != count or len({entry.filename for entry in entries}) != count:
                raise _InspectionResult("suspect", "zip_structure")
            if any(entry.flag_bits & 0x41 for entry in entries):
                raise _InspectionResult("encrypted", "zip_encrypted")
            expanded = sum(entry.file_size for entry in entries)
            if expanded > _ZIP_BYTES:
                raise _InspectionResult("limit", "zip_limit")
            charge_expansion(expanded)
            xml_bytes = 0
            for entry in entries:
                checkpoint()
                parse_xml = office and entry.filename.lower().endswith((".xml", ".rels"))
                if parse_xml:
                    xml_bytes += entry.file_size
                    if entry.file_size > 4 << 20 or xml_bytes > 32 << 20:
                        raise _InspectionResult("limit", "xml_limit")
                if entry.file_size > 48 << 20:
                    raise _InspectionResult("limit", "zip_limit")
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise _InspectionResult("unsupported", "zip_method")
                if entry.compress_type == zipfile.ZIP_STORED and entry.compress_size != entry.file_size:
                    raise _InspectionResult("suspect", "zip_structure")
                with archive.open(entry) as member:
                    if parse_xml:
                        roots[entry.filename] = _parse_office_xml(member, entry.filename, evidence, checkpoint)
                    else:
                        while member.read(_CHUNK):
                            checkpoint()
                    if member.tell() != entry.file_size:
                        raise _InspectionResult("suspect", "zip_structure")
    except zipfile.BadZipFile as exc:
        reason = "zip_crc" if str(exc).startswith("Bad CRC-32") else "zip_structure"
        raise _InspectionResult("suspect", reason) from exc
    except (EOFError, struct.error, UnicodeError, ValueError, zlib.error) as exc:
        raise _InspectionResult("suspect", "zip_structure") from exc
    except NotImplementedError as exc:
        raise _InspectionResult("unsupported", "zip_method") from exc
    if office:
        _check_office_parts(suffix, roots, evidence)
    return "office_checked" if office else "zip_checked"


def _inspect_file(path, info, remaining, checkpoint, charge_expansion):
    from . import pdf_tools
    from .core import fingerprint

    suffix = path.suffix.lower()
    if not info.st_size:
        return "zero", "empty_file", 0
    if suffix not in INSPECTION_SUFFIXES:
        return "unsupported", "extension", 0
    if info.st_size > min(_FILE_BYTES, remaining):
        return "limit", "file_limit" if info.st_size > _FILE_BYTES else "total_limit", 0
    snapshot = fingerprint(info)
    spent = 0
    try:
        with path.open("rb") as stream:
            opened = fingerprint(os.fstat(stream.fileno()))
            if opened[:5] != snapshot[:5]:
                return "access", "changed", spent
            spent = info.st_size
            try:
                if suffix in _IMAGES:
                    reason = _inspect_image(stream, _IMAGES[suffix], checkpoint)
                elif suffix == ".pdf":
                    reason = _inspect_pdf(stream, checkpoint)
                else:
                    reason = _inspect_zip(stream, info.st_size, suffix, checkpoint, charge_expansion)
                status = "passed"
            except _InspectionResult as exc:
                status, reason = exc.status, exc.reason
            if (fingerprint(os.fstat(stream.fileno())) != opened
                    or fingerprint(pdf_tools._path_info(path)) != snapshot):
                return "access", "changed", spent
    except ImportError:
        return "unsupported", "dependency", spent
    except (MemoryError, RecursionError):
        return "limit", "resources", spent
    except (OSError, pdf_tools.PdfMergeError):
        return "access", "read_error", spent
    return status, reason, spent


def inspect_file_health(values, folder, cancel, progress):
    """Walk without following reparse points and keep only bounded in-memory results."""
    import stat

    from . import pdf_tools
    from .core import is_link

    rows = []
    seen_paths = set()
    pending = []
    visited = used = expanded = 0
    walk_limited = False

    def checkpoint():
        pdf_tools._check_cancel(cancel)

    def charge_expansion(size):
        nonlocal expanded
        if expanded + size > _TOTAL_BYTES:
            raise _InspectionResult("limit", "expansion_limit")
        expanded += size

    def add(path, status, reason):
        rows.append({"path": str(path), "status": status, "reason": reason})
        progress("health", len(rows), str(path))

    def visit(value, *, directory=False, discovered=False):
        nonlocal used
        checkpoint()
        try:
            path = pdf_tools._absolute_path(value)
            if discovered or directory:
                found = path.lstat()
                if is_link(found):
                    add(path, "access", "protected")
                    return
                if discovered:
                    directory = stat.S_ISDIR(found.st_mode)
            token = os.path.normcase(str(path))
            if token in seen_paths:
                return
            seen_paths.add(token)
            info = pdf_tools._path_info(path, directory=directory)
            if directory:
                pending.append(path)
                return
            progress("health", len(rows), str(path))
            status, reason, spent = _inspect_file(path, info, _TOTAL_BYTES - used, checkpoint, charge_expansion)
            used += spent
            add(path, status, reason)
        except pdf_tools.PdfMergeError as exc:
            if exc.code == "cancelled":
                raise
            add(value, "access", "protected" if exc.code in ("link", "protected", "path") else "read_error")
        except OSError:
            add(value, "access", "read_error")

    try:
        for value in values:
            visit(value)
        if folder:
            visit(folder, directory=True)
        while pending and not walk_limited:
            directory = pending.pop()
            checkpoint()
            try:
                if is_link(directory.lstat()):
                    add(directory, "access", "protected")
                    continue
                pdf_tools._path_info(directory, directory=True)
                with os.scandir(directory) as children:
                    for child in children:
                        checkpoint()
                        if visited >= _MAX_INSPECTION_ENTRIES:
                            walk_limited = True
                            add(directory, "limit", "walk_limit")
                            break
                        visited += 1
                        visit(child.path, discovered=True)
            except pdf_tools.PdfMergeError as exc:
                if exc.code == "cancelled":
                    raise
                add(directory, "access", "protected" if exc.code in ("link", "protected") else "read_error")
            except OSError:
                add(directory, "access", "read_error")
        checkpoint()
    except pdf_tools.PdfMergeError as exc:
        if exc.code != "cancelled":
            raise
        return {"status": "cancelled", "rows": rows, "partial": True, "file": ""}
    return {"status": "done", "rows": rows, "partial": walk_limited, "file": ""}
