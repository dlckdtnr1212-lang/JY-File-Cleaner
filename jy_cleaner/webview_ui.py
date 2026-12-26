"""JY File Cleaner — Modern Web UI Integration (pywebview).

Developer: JYrun
Connects modern HTML5/CSS3/JS Fluent UI with all 11 backend engine modules:
Disk Scanner, Downloads Manager, Duplicates, Similar Photos (dHash),
Batch Renamer, Image Converter, EXIF Viewer, Folder Diff, and Export Utils.
"""

from __future__ import annotations

import base64
from bisect import bisect_right
import ctypes
from ctypes import wintypes
from datetime import date, datetime, timedelta
import errno
import hashlib
import functools
import io
import logging
import msvcrt
import ntpath
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import unicodedata
import uuid
import winreg
import zipfile
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from itertools import accumulate

from main import (
    _UI_LANGUAGES,
    _language_state,
    _read_ui_language,
    _web_index_path,
    _write_ui_language,
    log_startup,
)
from .updater import UpdateError, UpdateSession

try:
    import webview
    WEBVIEW_AVAILABLE = True
except ImportError:
    WEBVIEW_AVAILABLE = False

from . import __version__
from .core import (
    scan, human_size, SAFE, REVIEW, PROTECTED, POLICY,
    BROWSER_RUNTIME_DIRS, PROTECTED_DIRS, RUNTIME_PROJECT_DIRS, SYSTEM_NAMES, SafetyError,
    is_link, is_system_or_runtime_protected, is_windows_registry_file,
    protected_folders, update_protected_folder, user_protection_reason,
    AuditLog, CleanupHistory, RECYCLE_DESTINATION, cleanup_size,
    _create_protected_folders_table, _protection_db, _protection_path, activity_log_path, key, within,
    FileFact, FileSearch, Policy, ScanCancelled, check_search_location, check_user_protection, classify, fingerprint, hash_file,
    search_files, windows_convert_time,
)
from .cloud_sync import (
    get_cloud_sync_roots, is_cloud_sync_path, is_cloud_file_online_only, get_cloud_protection_reason
)
from .policies import PolicyStore, SystemContext
from .recycle import recycle

# 11 Modules
from .disk_analyzer import analyze_disk
from .empty_folders import find_empty_folders, delete_empty_folders
from .zero_byte_files import (
    INSPECTION_SUFFIXES, MAX_INSPECTION_INPUTS, find_zero_byte_files, inspect_file_health, is_protected_zero_byte,
)
from .downloads_manager import (
    get_downloads_folder, scan_downloads, build_organization_plan,
    execute_organization_plan, CollectionScope, DownloadItem, DownloadsScanResult, MovePlanItem,
    DOCUMENT_TYPES, PHOTO_DATE_PERIODS, build_collection_plan, collection_hashes, download_destinations,
    download_rules, get_category_for_ext, move_file_evidence, selected_extensions, update_download_rules,
    require_same_move_volume, validate_download_destination, is_in_progress_download, _smart_file_stat,
)
from .duplicate_finder import find_duplicates
from .similar_photos import find_similar_photos, PILLOW_AVAILABLE
from .batch_renamer import RenameOptions, build_rename_plan, execute_rename_plan
from .image_converter import ImageConvertOptions, batch_convert_images, get_image_metadata, convert_single_image
from . import image_converter, pdf_tools
from .exif_viewer import read_photo_exif
from .folder_diff import DETAILS as DIFF_DETAILS, compare_folders, relative_diff_path
from .export_utils import TEXT_ENCODING_SUFFIXES, export_result_rows, plan_text_encoding, save_text_encoding

if PILLOW_AVAILABLE:
    from PIL import Image


_PDF_INPUT = {".pdf": "PDF"}
_SEARCH_TOOL_INPUTS = {
    "pdf": (_PDF_INPUT, 2, pdf_tools.MAX_FILES),
    "pdf-rotate": (_PDF_INPUT, 1, 1),
    "pdf-split": (_PDF_INPUT, 1, 1),
    "pdf-edit": (_PDF_INPUT, 1, 1),
    "pdf-reorder": (_PDF_INPUT, 1, 1),
    "pdf-compress": (_PDF_INPUT, 1, 1),
    "pdf-render": (_PDF_INPUT, 1, 1),
    "pdf-password": (_PDF_INPUT, 1, 1),
    "pdf-text": (_PDF_INPUT, 1, 1),
    "text-encoding": (dict.fromkeys(TEXT_ENCODING_SUFFIXES, "text"), 1, 1),
    "file-health": (dict.fromkeys(INSPECTION_SUFFIXES, "inspection"), 1, MAX_INSPECTION_INPUTS),
    "pdf-photo": (pdf_tools._PHOTO_FORMATS, 1, pdf_tools.MAX_FILES),
    "stitch": (image_converter._STITCH_FORMATS, 2, image_converter.MAX_STITCH_PHOTOS),
    "target": (image_converter._TARGET_INPUT_FORMATS, 1, 1),
    "privacy": (image_converter._TARGET_FORMATS, 1, image_converter.MAX_PRIVACY_PHOTOS),
    "photo-rotate": (image_converter._TARGET_INPUT_FORMATS, 1, image_converter.MAX_ROTATE_PHOTOS),
    "photo-crop": (image_converter._TARGET_INPUT_FORMATS, 1, image_converter.MAX_ROTATE_PHOTOS),
    "photo-watermark": (image_converter._TARGET_INPUT_FORMATS, 1, image_converter.MAX_ROTATE_PHOTOS),
}
_SEARCH_TOOL_SUFFIXES = (_PDF_INPUT.keys() | image_converter._TARGET_INPUT_FORMATS.keys()
                         | TEXT_ENCODING_SUFFIXES | INSPECTION_SUFFIXES)


def _search_tool_input(value, formats, expected=None):
    """Validate an input without running the destination tool or decoding its contents."""
    path = pdf_tools._absolute_path(value)
    suffix = path.suffix.lower()
    if suffix not in formats:
        raise pdf_tools.PdfMergeError("format")
    info = pdf_tools._path_info(path)
    snapshot = fingerprint(info)
    if expected is not None and (not expected.st_ino or snapshot != fingerprint(expected)):
        raise pdf_tools.PdfMergeError("changed")
    if not info.st_ino or is_cloud_file_online_only(str(path)):
        raise pdf_tools.PdfMergeError("protected")
    with path.open("rb") as stream:
        opened = fingerprint(os.fstat(stream.fileno()))
        if opened[:5] != snapshot[:5]:
            raise pdf_tools.PdfMergeError("changed")
        file_format = formats[suffix]
        if file_format == "PDF":
            if stream.read(5) != b"%PDF-":
                raise pdf_tools.PdfMergeError("format")
        elif file_format not in ("text", "inspection"):
            if not PILLOW_AVAILABLE:
                raise pdf_tools.PdfMergeError("dependency")
            try:
                with Image.open(stream, formats=tuple(dict.fromkeys(formats.values()))) as image:
                    if image.format != file_format:
                        raise pdf_tools.PdfMergeError("format")
                    if getattr(image, "n_frames", 1) != 1:
                        raise pdf_tools.PdfMergeError("frames")
            except (Image.DecompressionBombError, MemoryError) as exc:
                raise pdf_tools.PdfMergeError("resource") from exc
            except (OSError, ValueError, SyntaxError, OverflowError) as exc:
                raise pdf_tools.PdfMergeError("format") from exc
        if fingerprint(os.fstat(stream.fileno())) != opened:
            raise pdf_tools.PdfMergeError("changed")
    if fingerprint(path.lstat()) != snapshot:
        raise pdf_tools.PdfMergeError("changed")
    return (info.st_dev, info.st_ino), snapshot


def _raw_sha256_no_cache(filepath: str, chunk_size: int = 65536) -> str:
    """Compute exact SHA-256 directly from disk bytes without reading any cache."""
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


@functools.lru_cache(maxsize=32)
def _is_fixed_local_drive(anchor: str) -> bool:
    """Check if drive anchor is a local fixed disk (DRIVE_FIXED == 3) on Windows."""
    if sys.platform != "win32" or not anchor:
        return True
    try:
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        kernel.GetDriveTypeW.restype = wintypes.UINT
        return kernel.GetDriveTypeW(anchor) == 3
    except Exception:
        return False


def revalidate_target_file(
    path_str: str,
    expected_size: Optional[int] = None,
    expected_mtime_ns: Optional[int] = None,
    parent_link_cache: Optional[Dict[str, bool]] = None,
    out_stat: Optional[List[Any]] = None,
    out_outcome: list[str] | None = None,
) -> Tuple[bool, str]:
    """Strictly revalidate a candidate file immediately before deletion/recycling.

    Checks:
    1. Valid path string, non-UNC/device path, non-drive-root, fixed local drive
    2. Existence via lstat (without resolving links prematurely)
    3. Ancestor and self link / junction / NTFS reparse point check
    4. Hardlink check (st_nlink > 1)
    5. OneDrive & Cloud sync boundary protection
    6. Online-only cloud stub prevention
    7. Windows system, browser session, runtime and protected directory boundaries
    8. Optional size & mtime_ns snapshot consistency check
    """
    def reject(reason, outcome="보호"):
        if out_outcome is not None:
            out_outcome.append(outcome)
        return False, reason

    if not path_str or not isinstance(path_str, str):
        return reject("잘못되거나 비어있는 파일 경로", "건너뜀")

    raw_abs = os.path.abspath(path_str)
    if raw_abs.startswith(("\\\\", "\\\\?\\")):
        return reject("네트워크(UNC) 또는 장치 경로는 정리 대상에서 차단됩니다")

    # Fast cached drive check
    drive_anchor = os.path.splitdrive(raw_abs)[0] + os.sep
    if raw_abs.rstrip("\\/") == drive_anchor.rstrip("\\/"):
        return reject("드라이브 루트 자체는 정리할 수 없습니다")

    if not _is_fixed_local_drive(drive_anchor):
        return reject("이동식 저장장치 또는 네트워크 드라이브는 안전을 위해 차단됩니다")

    # Fast existence check
    if not os.path.lexists(raw_abs):
        return reject("파일이 존재하지 않음 (이미 삭제되었거나 이동됨)", "건너뜀")

    try:
        st = os.lstat(raw_abs)
        if out_stat is not None:
            out_stat.append(st)
        if is_link(st):
            return reject("심볼릭 링크 또는 정션(Junction) 대상 삭제 차단")

        # Check ancestors for symlinks/junctions (accelerated with cache)
        cur = os.path.dirname(raw_abs)
        while cur and len(cur) > 3:
            if parent_link_cache is not None and cur in parent_link_cache:
                if parent_link_cache[cur]:
                    return reject(f"상위 경로에 심볼릭 링크/정션이 포함되어 차단됨: {os.path.basename(cur)}")
                nxt = os.path.dirname(cur)
                if nxt == cur:
                    break
                cur = nxt
                continue

            if os.path.lexists(cur):
                p_st = os.lstat(cur)
                is_p_link = is_link(p_st)
                if parent_link_cache is not None:
                    parent_link_cache[cur] = is_p_link
                if is_p_link:
                    return reject(f"상위 경로에 심볼릭 링크/정션이 포함되어 차단됨: {os.path.basename(cur)}")
            else:
                if parent_link_cache is not None:
                    parent_link_cache[cur] = False

            nxt = os.path.dirname(cur)
            if nxt == cur:
                break
            cur = nxt

        if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
            return reject(f"하드링크 파일({st.st_nlink}개 연결)은 다른 경로에 영향을 줄 수 있어 차단됨")
        if not stat.S_ISREG(st.st_mode) and not stat.S_ISDIR(st.st_mode):
            return reject("일반 파일 또는 폴더가 아님 (특수 디바이스/소켓)")
    except OSError as e:
        return reject(f"파일 상태 확인 불가: {e}", "실패")

    # Check 2: Snapshot change verification (if Dry Run or scan snapshot provided)
    if expected_size is not None and st.st_size != expected_size:
        return reject(f"검사 이후 파일 크기가 변경되어 차단됨 ({expected_size:,} B -> {st.st_size:,} B)", "건너뜀")
    if expected_mtime_ns is not None and st.st_mtime_ns != expected_mtime_ns:
        return reject("검사 이후 파일 수정 시각이 변경되어 차단됨", "건너뜀")

    # Check 3: System, Browser Session, Developer Runtime & Protected Directories
    is_prot, prot_reason = is_system_or_runtime_protected(raw_abs)
    if is_prot:
        return reject(prot_reason)

    # Check 4: OneDrive & Cloud Sync Protection
    if is_cloud_sync_path(raw_abs):
        return reject(get_cloud_protection_reason(raw_abs))
    if is_cloud_file_online_only(raw_abs):
        return reject("온라인 전용 클라우드 파일 (다운로드 방지 · 삭제 차단)")

    user_reason = user_protection_reason(raw_abs, recursive=True)
    if user_reason:
        return reject(user_reason)

    return True, "안전 검증 통과"


BLOCKED_EXEC_EXTENSIONS = {
    ".exe", ".msi", ".bat", ".cmd", ".ps1", ".psm1", ".psd1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msc",
    ".scr", ".com", ".pif", ".hta", ".cpl", ".jar", ".py",
    ".pyw", ".reg", ".dll", ".sys", ".drv", ".appx", ".msix",
    ".deb", ".rpm", ".apk", ".sh", ".bash",
}


def _move_restore_block(row: dict) -> str:
    if row["outcome"] != "성공":
        return "성공한 이동만 복원할 수 있습니다."
    move = row.get("move", {})
    digest = move.get("sha256")
    identity = move.get("identity")
    if (not row.get("destination") or type(row["bytes"]) is not int
            or not isinstance(digest, str) or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest)
            or not isinstance(identity, list) or len(identity) != 5
            or any(type(value) is not int for value in identity)
            or identity[-1] != row["bytes"] or not identity[1]):
        return "SHA-256 또는 파일 식별 정보가 없는 이동 이력입니다."
    return ""


def _restore_path(value: str) -> Path:
    path = _protection_path(value)
    if (not _is_fixed_local_drive(path.anchor)
            or any(within(path, folder) for folder in (activity_log_path().parent.parent, _protection_db().parent))):
        raise SafetyError("로컬 고정 드라이브의 일반 파일 경로만 복원할 수 있습니다.")
    protected, reason = is_system_or_runtime_protected(path)
    reason = reason or user_protection_reason(path, recursive=True)
    if protected or reason:
        raise SafetyError(reason)
    if is_cloud_sync_path(path):
        raise SafetyError("클라우드 동기화 보호 경로입니다.")
    parent, exists = validate_download_destination(str(path.parent))
    if not exists:
        raise SafetyError(f"상위 폴더가 없습니다: {path.parent}")
    if parent != path.parent:
        raise SafetyError("경로가 다른 위치를 가리킵니다.")
    return path


def _restore_exists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _restore_pair(row: dict) -> tuple[Path, Path]:
    current = _restore_path(row["destination"])
    original = _restore_path(row["path"])
    if current == original:
        raise SafetyError("원본과 이동 경로가 같습니다.")
    return current, original


def _verify_restore_file(path: Path, evidence: dict) -> None:
    observed = move_file_evidence(str(path))
    if observed["identity"] != evidence["identity"] or observed["sha256"] != evidence["sha256"]:
        raise SafetyError("파일 크기·SHA-256 또는 파일 식별 정보가 이동 이력과 다릅니다.")


def _record_move_restore(log: AuditLog, row: dict, status: str, detail: str, published: dict | None) -> dict:
    move = row["move"]
    fields = {"job_id": move["job_id"], "item_id": move["item_id"], "status": status,
              "detail": detail, "published": published}
    log.write("이동 복원", Path(row["path"]), status, detail, restore=fields)
    return fields


def _restore_status(row: dict, state: dict, superseded: bool) -> tuple[str, str]:
    if state.get("status") == "복원 완료":
        return "복원 완료", "이 이력으로 이미 복원했습니다."
    if superseded:
        return "차단", "같은 이동 경로를 사용한 더 최근의 이동 이력이 있습니다."
    reason = _move_restore_block(row)
    if reason:
        return "차단", reason
    try:
        current, original = _restore_pair(row)
        if _restore_exists(original):
            published = state.get("published")
            if isinstance(published, dict) and not _restore_exists(current):
                _verify_restore_file(original, published)
                return "복원 완료", "중단된 실행에서 복원된 파일을 확인했습니다."
            return "차단", "원래 위치에 파일 또는 폴더가 이미 있습니다."
        if not _restore_exists(current):
            return "차단", "이동된 파일이 없습니다."
        require_same_move_volume(current, original)
        _verify_restore_file(current, row["move"])
    except (OSError, SafetyError, ValueError, KeyError) as exc:
        return "차단", str(exc)
    if state:
        detail = ("이전 복원의 완료 기록이 없습니다." if state.get("status") == "복원 중"
                  else state.get("detail") or "이전 복원이 중단되었습니다.")
        return "재시도 가능", detail
    return "복원 가능", ""


_SEARCH_EPOCH = datetime(1970, 1, 1)


def _search_midnight_ns(day: date) -> int:
    midnight = datetime(day.year, day.month, day.day)
    if sys.platform != "win32":
        return int(midnight.timestamp()) * 1_000_000_000
    elapsed = windows_convert_time(midnight, to_utc=True) - _SEARCH_EPOCH
    return (elapsed.days * 86400 + elapsed.seconds) * 1_000_000_000


def _search_display_time(value: int) -> str:
    seconds = value // 1_000_000_000
    try:
        if sys.platform == "win32":
            local = windows_convert_time(_SEARCH_EPOCH + timedelta(seconds=seconds), to_utc=False)
        else:
            local = datetime.fromtimestamp(seconds)
        return local.isoformat(sep=" ", timespec="seconds")
    except (OSError, ValueError, OverflowError):
        return "표시 범위 초과"


def _search_range(options: dict, prefix: str, label: str) -> tuple[int | None, int | None]:
    days = []
    try:
        for suffix in ("from", "through"):
            raw = options.get(f"{prefix}_{suffix}", "")
            day = date.fromisoformat(raw) if raw != "" else None
            if day is not None and day.isoformat() != raw:
                raise ValueError(raw)
            days.append(day)
    except (TypeError, ValueError) as exc:
        raise SafetyError(f"{label} 범위를 올바른 날짜로 입력하세요.") from exc
    start, end = days
    if start is not None and end is not None and start > end:
        raise SafetyError(f"{label} 시작일이 종료일보다 늦습니다.")
    try:
        return (_search_midnight_ns(start) if start is not None else None,
                _search_midnight_ns(end + timedelta(days=1)) if end is not None else None)
    except (OSError, ValueError, OverflowError) as exc:
        raise SafetyError(f"{label} 범위를 Windows 현지 날짜로 변환할 수 없습니다.") from exc


def _search_size(value: str | int) -> int | None:
    if value == "":
        return None
    digits = str(value)
    if len(digits) > 19 or not digits.isascii() or not digits.isdecimal() or int(digits) > (1 << 63) - 1:
        raise SafetyError("용량은 0 이상의 정수 바이트로 입력하세요.")
    return int(digits)


def _file_search_match(options: dict):
    if not isinstance(options, dict):
        raise SafetyError("검색 조건을 확인하세요.")
    name = options.get("name", "")
    name_mode = options.get("name_mode", "partial")
    extensions = options.get("extensions", "")
    recursive = options.get("recursive", False)
    if (not isinstance(name, str) or any(ch in name for ch in '\0\\/:*?"<>|')
            or name_mode not in ("partial", "exact") or type(recursive) is not bool):
        raise SafetyError("파일명, 일치 방식 또는 하위 폴더 옵션을 확인하세요.")
    name = name.strip().casefold()
    selected = selected_extensions(extensions) if extensions != "" else frozenset()
    minimum, maximum = (_search_size(options.get(field, "")) for field in ("size_min", "size_max"))
    if minimum is not None and maximum is not None and minimum > maximum:
        raise SafetyError("최소 용량이 최대 용량보다 큽니다.")
    created = _search_range(options, "created", "생성일")
    modified = _search_range(options, "modified", "수정일")

    def within_dates(value, bounds):
        lower, upper = bounds
        return (lower is None or value >= lower) and (upper is None or value < upper)

    def matches(path: Path, info: os.stat_result) -> bool:
        candidate = path.name.casefold()
        name_matches = not name or (name == candidate if name_mode == "exact" else name in candidate)
        return (name_matches and (not selected or path.suffix.casefold() in selected)
                and (minimum is None or info.st_size >= minimum)
                and (maximum is None or info.st_size <= maximum)
                and within_dates(getattr(info, "st_birthtime_ns", info.st_ctime_ns), created)
                and within_dates(info.st_mtime_ns, modified))

    return matches, recursive


_VERSION_SUFFIX = re.compile(
    r"(?:[ _.-]+(?:최종|수정|백업|복사본|v[0-9]{1,6})|[ _.-]*\([1-9][0-9]{0,2}\))$", re.IGNORECASE,
)


def _version_stem(path: Path) -> str:
    stem = unicodedata.normalize("NFC", path.stem)
    while match := _VERSION_SUFFIX.search(stem):
        if not match.start():
            break
        stem = stem[:match.start()]
    return stem


_RELATED_DOCUMENT_LIMIT = 10_000
_DOCUMENT_TYPES = frozenset({
    ".pdf", ".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".csv", ".rtf", ".odt", ".ods", ".odp",
})
_DOCUMENT_GENERIC = frozenset({
    "최종", "최종본", "수정", "수정본", "수정안", "보완", "백업", "사본", "복사",
    "복사본", "원본", "초안", "초고", "작성", "검토", "제출", "결재", "이전",
    "최신", "신규", "변경", "완료", "결과", "처리", "작업", "업무", "내용",
    "문서", "파일", "자료", "보고", "보고서", "내역", "내역서", "목록", "표",
    "현황", "양식", "서식", "템플릿", "샘플", "첨부", "첨부자료", "견적", "견적서",
    "계약", "계약서", "제안", "제안서", "거래", "거래처", "고객", "업체", "회사",
    "청구", "청구서", "발주", "발주서", "명세", "명세서", "거래명세서", "납품", "정산",
    "결산", "회계", "세금", "계산", "계산서", "영수증", "결제", "구매", "매출",
    "매입", "입금", "출금", "지출", "이체", "비용", "증빙", "회의", "회의록",
    "안건", "공통", "일반", "상세", "요약", "정리", "관리", "기획", "계획",
    "계획서", "공지", "안내", "공문", "공사", "현장", "품질", "검사", "신청",
    "신청서", "현황표", "요청", "요청서", "프로젝트", "사업", "그룹", "고객사", "공급사",
    "담당", "실적", "참고", "설명", "설명서", "기록", "기준", "비교", "통계",
    "통합", "원장", "장부", "전표", "적요", "세무", "월별", "월간", "일별",
    "일일", "일간", "주별", "주간", "연별", "연간", "반기", "분기", "정기",
    "년", "연", "월", "일", "주", "차", "회", "기", "시",
    "분", "초", "날짜", "기간", "이번", "지난", "v", "ver", "version",
    "rev", "revision", "copy", "backup", "final", "draft", "edited", "modified", "report",
    "data", "document", "docs", "file", "files", "invoice", "contract", "quotation", "quote",
    "estimate", "order", "receipt", "summary", "list", "sheet", "template", "sample", "attachment",
    "project", "proj", "annual", "yearly", "monthly", "weekly", "daily", "quarter", "q",
    "fy", "jan", "january", "feb", "february", "mar", "march", "apr", "april",
    "may", "jun", "june", "jul", "july", "aug", "august", "sep", "sept",
    "september", "oct", "october", "nov", "november", "dec", "december", "am", "pm",
    "일자", "기준일", "기준월", "연말", "상반기", "하반기", "금일", "전일", "st",
    "nd", "rd", "th", "연도", "년도", "별", "집계", "단가", "단가표", "기타", "재고", "참조", "개정",
}) | frozenset(suffix[1:] for suffix in _DOCUMENT_TYPES)
_DOCUMENT_WORD_LENGTHS = tuple(sorted({len(word) for word in _DOCUMENT_GENERIC}))
_DOCUMENT_WORD = re.compile(r"[^\W_]+")
_DOCUMENT_DIGITS = re.compile(r"\d+")
_DOCUMENT_WEEK_NS = 7 * 24 * 60 * 60 * 10**9
_FILE_JOBS = {
    "search": ("_file_search_job", "파일 검색"),
    "versions": ("_file_version_job", "파일 버전 계보 분석"),
    "documents": ("_related_document_job", "관련 문서 추천"),
}


def _generic_document_word(word: str) -> bool:
    # Compact labels such as 월별보고서 or 2025년01월 are also generic.
    letters = _DOCUMENT_DIGITS.sub("", word)
    if not letters or letters in _DOCUMENT_GENERIC:
        return True
    ends = {0}
    for start in range(len(letters)):
        if start in ends:
            ends.update(
                start + length for length in _DOCUMENT_WORD_LENGTHS
                if start + length <= len(letters) and letters[start:start + length] in _DOCUMENT_GENERIC
            )
    return len(letters) in ends


@dataclass(frozen=True)
class _RelatedDocumentGroup:
    identifiers: tuple[str, ...]
    members: tuple[int, ...]
    folders: Counter


class _DocumentSearchStop:
    def __init__(self, cancel: threading.Event):
        self.cancel = cancel
        self.exceeded = False

    def is_set(self) -> bool:
        return self.exceeded or self.cancel.is_set()


def _find_document_candidates(root: Path, recursive: bool, cancel: threading.Event, progress) -> FileSearch:
    stop = _DocumentSearchStop(cancel)
    count = 0
    last_report = 0.0

    def match(path, _):
        nonlocal count, last_report
        if path.suffix.casefold() not in _DOCUMENT_TYPES:
            return False
        count += 1
        stop.exceeded = count > _RELATED_DOCUMENT_LIMIT
        now = time.monotonic()
        if stop.exceeded or now - last_report >= 0.15:
            progress({"phase": "searching", "candidate_count": count})
            last_report = now
        return not stop.exceeded

    result = search_files(root, match, recursive, stop)
    if stop.exceeded and not cancel.is_set():
        result.status = "limit"
    return result


def _group_related_documents(search: FileSearch, cancel: threading.Event, progress) -> dict:
    documents = sorted(search.matches, key=lambda item: (-item[1].st_mtime_ns, str(item[0]).casefold(), str(item[0])))
    titles = []
    by_identifier = defaultdict(list)
    total = len(documents)
    last_report = 0.0
    for index, (path, _) in enumerate(documents):
        if cancel.is_set():
            raise ScanCancelled()
        title = unicodedata.normalize("NFC", _version_stem(path).casefold())
        titles.append(" ".join(_DOCUMENT_WORD.findall(title)))
        for word in set(_DOCUMENT_WORD.findall(title)):
            if len(word) >= 2 and not _generic_document_word(word):
                by_identifier[word].append(index)
        now = time.monotonic()
        if now - last_report >= 0.15:
            progress({"phase": "indexing", "candidate_count": total, "processed": index + 1})
            last_report = now

    progress({"phase": "grouping", "candidate_count": total})
    identifiers_by_members = defaultdict(list)
    for identifier, indices in by_identifier.items():
        if cancel.is_set():
            raise ScanCancelled()
        if len(indices) >= 2 and any(titles[i] != titles[indices[0]] for i in indices[1:]):
            identifiers_by_members[tuple(indices)].append(identifier)

    groups = []
    recommended = set()
    for members, identifiers in identifiers_by_members.items():
        if cancel.is_set():
            raise ScanCancelled()
        folders = Counter(documents[i][0].parent for i in members)
        groups.append(_RelatedDocumentGroup(tuple(sorted(identifiers)), members, folders))
        recommended.update(members)
    groups.sort(key=lambda group: (-len(group.members), group.identifiers))
    return {
        "documents": documents, "groups": groups, "ends": list(accumulate(len(group.members) for group in groups)),
        "candidate_count": total, "document_count": len(recommended),
    }


def _related_document_page(data: dict, offset: int, count: int) -> list[dict]:
    documents, groups, ends = data["documents"], data["groups"], data["ends"]
    rows = []
    for index in range(offset, min(offset + 100, count)):
        group_index = bisect_right(ends, index)
        group = groups[group_index]
        position = index - (ends[group_index - 1] if group_index else 0)
        path, info = documents[group.members[position]]
        identifiers = list(group.identifiers)
        reasons = ["공통 핵심 식별어 " + ", ".join(identifiers)]
        if group.folders[path.parent] > 1:
            reasons.append("같은 폴더")
        if any(
            abs(documents[group.members[neighbour]][1].st_mtime_ns - info.st_mtime_ns) <= _DOCUMENT_WEEK_NS
            for neighbour in (position - 1, position + 1) if 0 <= neighbour < len(group.members)
        ):
            reasons.append("다른 문서와 수정일 간격 7일 이내")
        rows.append({
            "group": group_index + 1, "group_size": len(group.members), "identifiers": identifiers,
            "name": path.name, "path": str(path), "kind": path.suffix[1:].upper(),
            "modified": _search_display_time(info.st_mtime_ns), "size_bytes": str(info.st_size),
            "reason": " · ".join(reasons),
        })
    return rows


def _analyse_file_versions(root: Path, search: FileSearch, cancel: threading.Event, progress) -> dict:
    families = defaultdict(list)
    for path, info in search.matches:
        if cancel.is_set():
            raise ScanCancelled()
        key_name = (_version_stem(path).casefold(), unicodedata.normalize("NFC", path.suffix).casefold())
        families[key_name].append((path, info))

    groups = [items for items in families.values() if len(items) > 1]
    hash_total = hash_bytes_total = 0
    for items in groups:
        if cancel.is_set():
            raise ScanCancelled()
        sizes = Counter(info.st_size for _, info in items)
        for size, count in sizes.items():
            if count > 1:
                hash_total += count
                hash_bytes_total += size * count
    hash_done = hashed_bytes = 0

    def report(amount=0):
        nonlocal hashed_bytes
        hashed_bytes += amount
        progress({
            "phase": "hashing", "hashed_files": hash_done, "hash_total": hash_total,
            "hashed_bytes": str(hashed_bytes), "hash_bytes_total": str(hash_bytes_total),
        })

    policy = Policy(root)  # Use fresh reads without the discovery hash cache.
    counts = dict.fromkeys(("duplicate", "related", "unverified"), 0)
    rows = []
    duplicate_sets = 0
    report()
    for group_number, items in enumerate(groups, 1):
        if cancel.is_set():
            raise ScanCancelled()
        items.sort(key=lambda item: (-item[1].st_mtime_ns, str(item[0]).casefold(), str(item[0])))
        sizes = Counter(info.st_size for _, info in items)
        times = Counter(info.st_mtime_ns for _, info in items)
        digests = {}
        failures = {}
        for path, info in items:
            if cancel.is_set():
                raise ScanCancelled()
            if sizes[info.st_size] == 1:
                continue
            try:
                current = path.lstat()
                check_search_location(policy, path, current)
                if (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                    current.st_size, current.st_mtime_ns, current.st_ctime_ns,
                ) or (info.st_ino and (info.st_dev, info.st_ino) != (
                    current.st_dev, current.st_ino,
                )):
                    raise SafetyError("검색 이후 해시 대상이 변경됨")
                fact = FileFact(path, current.st_size, current.st_mtime, current.st_mtime_ns, current.st_ctime_ns)
                digest, hashed = hash_file(fact, policy, cancel, report)
                current = path.lstat()
                check_search_location(policy, path, current)
                if fingerprint(current) != hashed.snapshot:
                    raise SafetyError("해시 계산 후 파일 변경")
                digests[str(path)] = (info.st_size, digest)
            except (OSError, SafetyError) as exc:
                failures[str(path)] = str(exc)
                search.record_error(path, exc)
            hash_done += 1
            report()

        duplicates = {digest: number for number, digest in enumerate(
            (digest for digest, count in Counter(digests.values()).items() if count > 1), 1
        )}
        duplicate_sets += len(duplicates)
        compared_sizes = Counter(size for size, _ in digests.values())
        group_title = _version_stem(items[0][0]) + unicodedata.normalize("NFC", items[0][0].suffix)
        for path, info in items:
            if cancel.is_set():
                raise ScanCancelled()
            path_text = str(path)
            duplicate_set = duplicates.get(digests.get(path_text))
            if path_text in failures:
                kind, evidence = "unverified", f"내용 미확인: {failures[path_text]}"
            elif duplicate_set is not None:
                kind, evidence = "duplicate", "동일 용량 및 SHA-256 일치"
            elif compared_sizes[info.st_size] > 1:
                kind, evidence = "related", "동일 용량 후보와 SHA-256 불일치"
            elif sizes[info.st_size] > 1:
                kind, evidence = "related", "동일 용량 후보의 내용 비교 미확인"
            else:
                kind, evidence = "related", "그룹 내 동일 용량 후보 없음"
            time_evidence = "동일 수정시각의 후보 있음" if times[info.st_mtime_ns] > 1 else "그룹 내 수정시각이 다름"
            counts[kind] += 1
            rows.append({
                "group": group_number, "title": group_title, "group_size": len(items),
                "name": path.name, "path": path_text, "modified_ns": info.st_mtime_ns,
                "size_bytes": str(info.st_size), "kind": kind, "duplicate_set": duplicate_set,
                "reason": f"NFC 기준 이름·확장자 일치 · {time_evidence} · {evidence}",
            })
    if search.error_count and search.status == "completed":
        search.status = "partial"
    return {"rows": rows, "group_count": len(groups), "counts": counts, "duplicate_sets": duplicate_sets}


@dataclass(frozen=True)
class _SnapshotEntry:
    kind: str
    size: int
    modified: int
    identity: tuple


@dataclass
class _SnapshotTree:
    entries: dict[str, _SnapshotEntry] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    protected: set[str] = field(default_factory=set)
    root_id: tuple = ()


@dataclass(frozen=True)
class _FolderSnapshot:
    root: Path
    recursive: bool
    extensions: frozenset[str]
    protection: tuple
    recorded: datetime
    tree: _SnapshotTree
    totals: dict


class _FolderSnapshotInvalid(SafetyError):
    pass


def _snapshot_identity(info: os.stat_result) -> tuple:
    return info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", info.st_ctime_ns)


def _record_folder_tree(root: Path, recursive: bool, extensions: frozenset[str],
                        cancel: threading.Event, progress) -> _SnapshotTree:
    """Walk directory metadata with the existing protected-search policy."""
    tree = _SnapshotTree()
    policy = Policy(root, scanning=True)
    pending = [(root, "")]
    last_report = 0.0

    def checkpoint(path):
        nonlocal last_report
        if cancel.is_set():
            raise ScanCancelled()
        now = time.monotonic()
        if now - last_report >= 0.15:
            progress(len(tree.entries), path)
            last_report = now

    while pending:
        directory, relative = pending.pop()
        checkpoint(relative)
        try:
            before = directory.lstat()
            check_search_location(policy, directory, before)
            if not stat.S_ISDIR(before.st_mode):
                raise SafetyError("기록할 일반 폴더가 아닙니다.")
            if not relative:
                tree.root_id = _snapshot_identity(before)
            elif tree.entries[relative].identity != _snapshot_identity(before):
                tree.errors[relative] = "탐색 중 하위 폴더가 교체됐습니다."
                continue
            with os.scandir(directory) as entries:
                for child in entries:
                    rel = f"{relative}/{child.name}" if relative else child.name
                    checkpoint(rel)
                    path = Path(child.path)
                    try:
                        info = path.lstat()
                        check_search_location(policy, path, info)
                        if stat.S_ISDIR(info.st_mode):
                            tree.entries[rel] = _SnapshotEntry("folder", 0, info.st_mtime_ns, _snapshot_identity(info))
                            if recursive:
                                pending.append((path, rel))
                        elif (not is_in_progress_download(path.name)
                              and (not extensions or path.suffix.lower() in extensions)):
                            tree.entries[rel] = _SnapshotEntry("file", info.st_size, info.st_mtime_ns,
                                                               _snapshot_identity(info))
                    except SafetyError:
                        tree.protected.add(rel)
                    except OSError as exc:
                        tree.errors[rel] = str(exc)
            if fingerprint(directory.lstat()) != fingerprint(before):
                tree.errors[relative] = "탐색 중 폴더의 내용 또는 식별자가 변경됐습니다."
        except SafetyError:
            tree.protected.add(relative)
            tree.entries.pop(relative, None)
        except OSError as exc:
            tree.errors[relative] = str(exc)
    return tree


def _snapshot_path_key(path: str) -> str:
    return os.path.normcase(path).replace("\\", "/")


def _snapshot_under(path: str, prefixes) -> bool:
    path = _snapshot_path_key(path)
    while path:
        if path in prefixes:
            return True
        path = path.rpartition("/")[0]
    return "" in prefixes


def _snapshot_totals(entries, errors) -> dict:
    files = folders = size = 0
    for path, item in entries.items():
        if errors and _snapshot_under(path, errors):
            continue
        if item.kind == "file":
            files += 1
            size += item.size
        else:
            folders += 1
    return {"files": files, "folders": folders, "bytes": str(size)}


def _snapshot_move_evidence(snapshot: _FolderSnapshot, ended: datetime, removed, added, cancel) -> tuple[dict, str]:
    """Correlate direct, successful moves with both recorded file identities."""
    before = None
    pairs = {}
    damaged = False
    while removed and added:
        if cancel.is_set():
            raise ScanCancelled()
        try:
            page = AuditLog.read_cleanup(before)
        except (OSError, ValueError) as exc:
            return pairs, f"이동 이력 확인 불가: {exc}"
        damaged |= bool(page["damaged_records"])
        older = True
        for row in page["entries"]:
            try:
                changed = datetime.fromisoformat(row["time"])
            except ValueError:
                damaged = True
                continue
            if changed.tzinfo is None:
                damaged = True
                continue
            if changed <= snapshot.recorded:
                continue
            older = False
            if (changed > ended or row["effect"] != "move" or row["outcome"] != "성공"
                    or not row["destination"] or row.get("restore_state", {}).get("status") == "복원 완료"):
                continue
            proof = row.get("move", {})
            digest, identity = proof.get("sha256"), proof.get("identity")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                continue
            try:
                source = Path(row["path"]).relative_to(snapshot.root).as_posix()
                target = Path(row["destination"]).relative_to(snapshot.root).as_posix()
            except ValueError:
                continue
            source_item, target_item = removed.get(source), added.get(target)
            if source_item is None or target_item is None:
                continue
            expected = (*source_item.identity, source_item.modified, source_item.size)
            if (source_item.identity[1] and list(expected) == identity
                    and expected == (*target_item.identity, target_item.modified, target_item.size)):
                pairs[source] = (target, "confirmed")
                removed.pop(source)
                added.pop(target)
        before = page["next_before"]
        if older or before is None:
            break
    return pairs, "손상된 이력은 이동 확인에서 제외했습니다." if damaged else ""


def _compare_folder_tree(snapshot: _FolderSnapshot, current: _SnapshotTree, ended: datetime,
                         cancel: threading.Event) -> dict:
    baseline = snapshot.tree
    if current.root_id and current.root_id != baseline.root_id:
        raise _FolderSnapshotInvalid("기준 경로의 폴더가 바뀌었습니다. 새 기준을 기록하세요.")
    before, after = baseline.entries, current.entries
    current_protection = {_snapshot_path_key(path) for path in current.protected}
    baseline_protection = {_snapshot_path_key(path) for path in baseline.protected}
    errors = {_snapshot_path_key(path) for path in current.errors}
    if ((current_protection and any(_snapshot_under(path, current_protection) for path in before))
            or (baseline_protection and any(_snapshot_under(path, baseline_protection) for path in after))
            or "" in current_protection):
        raise _FolderSnapshotInvalid("탐색 범위의 보호 조건이 바뀌었습니다. 새 기준을 기록하세요.")

    rows = []
    counts = dict.fromkeys(("added", "removed", "modified", "kept", "unknown"), 0)
    removed, added = {}, {}
    for path in sorted((before.keys() | after.keys() | current.errors.keys()) - {""}):
        if cancel.is_set():
            raise ScanCancelled()
        previous, latest = before.get(path), after.get(path)
        if errors and _snapshot_under(path, errors):
            state = "unknown"
        elif previous is None:
            state = "added"
            if latest.kind == "file":
                added[path] = latest
        elif latest is None:
            state = "removed"
            if previous.kind == "file":
                removed[path] = previous
        elif ((previous.kind, previous.size) != (latest.kind, latest.size)
              or (previous.kind == "file" and previous.modified != latest.modified)
              or (previous.identity[1] and latest.identity[1] and previous.identity != latest.identity)):
            state = "modified"
        else:
            state = "kept"
        counts[state] += 1
        rows.append((path, state, previous, latest))

    pairs, note = _snapshot_move_evidence(snapshot, ended, removed, added, cancel)
    if not current.errors:
        def group_by_metadata(items):
            grouped = defaultdict(list)
            for name, item in items.items():
                if cancel.is_set():
                    raise ScanCancelled()
                grouped[(item.size, item.modified)].append(name)
            return grouped

        from_groups, to_groups = group_by_metadata(removed), group_by_metadata(added)
        for signature, sources in from_groups.items():
            targets = to_groups.get(signature, ())
            if len(sources) == len(targets) == 1:
                source, target = sources[0], targets[0]
                origin, arrival = removed[source].identity, added[target].identity
                if (origin[1] and origin == arrival) or source.rsplit("/", 1)[-1] == target.rsplit("/", 1)[-1]:
                    pairs[source] = (target, "inferred")

    moves = {}
    move_counts = dict.fromkeys(("confirmed", "inferred"), 0)
    for source, (target, kind) in pairs.items():
        moves[source] = {"kind": kind, "other": target}
        moves[target] = {"kind": kind, "other": source}
        move_counts[kind] += 1
    previous = snapshot.totals
    latest = _snapshot_totals(after, errors)
    return {
        "rows": rows, "counts": counts, "after": latest, "move_rows": moves, "moves": move_counts,
        "history_note": note,
        "delta": None if current.errors else {
            "files": latest["files"] - previous["files"], "folders": latest["folders"] - previous["folders"],
            "bytes": str(int(latest["bytes"]) - int(previous["bytes"])),
        },
    }


_EXTERNAL_STAGE_SUFFIX = ".jy_collecting"
_EXTERNAL_TRANSFER_ERRORS = (OSError, SafetyError, ValueError)


@dataclass(frozen=True)
class _ExternalVolume:
    guid: str
    serial: int
    filesystem: str
    label: str
    component_limit: int
    cluster: int
    free: int
    directory_id: tuple[int, int]


class _ExternalCopyStopped(SafetyError):
    pass


@functools.lru_cache(maxsize=1)
def _external_winapi():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.POINTER(wintypes.DWORD)
    size_pointer = ctypes.POINTER(ctypes.c_ulonglong)
    signatures = (
        (api.GetDriveTypeW, [wintypes.LPCWSTR], wintypes.UINT),
        (api.GetVolumeNameForVolumeMountPointW, [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD], wintypes.BOOL),
        (api.GetVolumeInformationW, [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, pointer, pointer, pointer,
            wintypes.LPWSTR, wintypes.DWORD,
        ], wintypes.BOOL),
        (api.GetDiskFreeSpaceW, [wintypes.LPCWSTR, pointer, pointer, pointer, pointer], wintypes.BOOL),
        (api.GetDiskFreeSpaceExW, [wintypes.LPCWSTR, size_pointer, size_pointer, size_pointer], wintypes.BOOL),
    )
    for function, arguments, result in signatures:
        function.argtypes = arguments
        function.restype = result
    return api


def _external_mount_guid(anchor: str) -> str:
    if os.name != "nt":
        raise SafetyError("Windows 로컬 볼륨에서만 사용할 수 있습니다.")
    api = _external_winapi()
    if api.GetDriveTypeW(anchor) not in {2, 3}:
        raise SafetyError("이동식 또는 로컬 고정 대상 장치를 확인할 수 없습니다.")
    guid = ctypes.create_unicode_buffer(64)
    if not api.GetVolumeNameForVolumeMountPointW(anchor, guid, len(guid)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not re.fullmatch(r"\\\\\?\\Volume\{[0-9a-f-]{36}\}\\", guid.value, re.IGNORECASE):
        raise SafetyError("대상 볼륨의 고유 경로를 확인할 수 없습니다.")
    return guid.value


def _external_pinned(path: Path, guid: str) -> Path:
    return Path(guid) / path.relative_to(path.anchor)


def _external_volume(destination: Path) -> _ExternalVolume:
    guid = _external_mount_guid(destination.anchor)
    api = _external_winapi()
    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(64)
    serial, component, flags = (wintypes.DWORD() for _ in range(3))
    if not api.GetVolumeInformationW(guid, label, len(label), ctypes.byref(serial),
                                    ctypes.byref(component), ctypes.byref(flags), fs, len(fs)):
        raise ctypes.WinError(ctypes.get_last_error())
    if fs.value not in {"FAT32", "exFAT", "NTFS"} or not component.value or flags.value & 0x00080000:
        raise SafetyError(f"쓰기 가능한 NTFS·exFAT·FAT32를 확인할 수 없습니다 ({fs.value or '미확인'}).")
    sectors, sector_size = wintypes.DWORD(), wintypes.DWORD()
    if not api.GetDiskFreeSpaceW(guid, ctypes.byref(sectors), ctypes.byref(sector_size), None, None):
        raise ctypes.WinError(ctypes.get_last_error())
    cluster = sectors.value * sector_size.value
    available = ctypes.c_ulonglong()
    if not cluster or not api.GetDiskFreeSpaceExW(str(destination), ctypes.byref(available), None, None):
        raise SafetyError("대상 여유 공간 또는 할당 단위를 확인할 수 없습니다.")
    normal = destination.lstat()
    pinned = _external_pinned(destination, guid).lstat()
    if (not stat.S_ISDIR(normal.st_mode) or is_link(normal) or is_link(pinned) or not normal.st_ino
            or not os.path.samestat(normal, pinned) or _external_mount_guid(destination.anchor) != guid):
        raise SafetyError("대상 폴더와 볼륨의 동일성을 확인할 수 없습니다.")
    return _ExternalVolume(guid, serial.value, fs.value, label.value, component.value, cluster,
                           available.value, (pinned.st_dev, pinned.st_ino))


def _external_path_issue(target: Path, size: int, volume: _ExternalVolume) -> str:
    if volume.filesystem == "FAT32" and size >= 4 * 1024 ** 3:
        return "FAT32는 4 GiB 이상 파일을 저장할 수 없습니다."

    def units(value):
        return len(str(value).encode("utf-16-le", errors="surrogatepass")) // 2

    stage_name = "0" * 32 + _EXTERNAL_STAGE_SUFFIX
    if any(ntpath.isreserved(part) or units(part) > volume.component_limit
           for part in (*target.parts[1:], stage_name)):
        return "대상 파일시스템의 이름 또는 이름 길이 제한에 맞지 않습니다."
    if (units(target) >= 260 or units(target.with_name(stage_name)) >= 260
            or units(target.parent) > 248):
        return "Windows 일반 경로 또는 임시 파일 경로 길이 제한을 초과합니다."
    return ""


def _external_allocation(size: int, volume: _ExternalVolume) -> int:
    return ((size + volume.cluster - 1) // volume.cluster) * volume.cluster


def _external_destination_conflict(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _external_target_issue(target: Path, destination: Path, volume: _ExternalVolume) -> str:
    pinned = _external_pinned(target, volume.guid)
    pinned_root = _external_pinned(destination, volume.guid)
    for parent in reversed(pinned.parents):
        if parent == pinned_root or not parent.is_relative_to(pinned_root):
            continue
        try:
            info = parent.lstat()
        except FileNotFoundError:
            break
        if is_link(info):
            return "대상에 링크·정션 또는 재분석 경로가 있습니다."
        if not stat.S_ISDIR(info.st_mode):
            return "대상 상위 경로를 파일이 사용 중입니다."
    if _external_destination_conflict(pinned):
        return "대상 경로가 이미 사용 중입니다."
    _validate_external_target(target, destination, volume)
    return ""


def _external_is_hidden(path: Path, root: Path, info: os.stat_result, checked: dict[Path, bool]) -> bool:
    if path.name.startswith(".") or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN:
        return True
    for parent in path.parents:
        if parent not in checked:
            attrs = getattr(parent.lstat(), "st_file_attributes", 0)
            checked[parent] = parent.name.startswith(".") or bool(attrs & stat.FILE_ATTRIBUTE_HIDDEN)
        if checked[parent]:
            return True
        if parent == root:
            break
    return False


def _external_preview(scope: CollectionScope, volume: _ExternalVolume, cancel: threading.Event,
                      exclude_hidden: bool, exclude_temporary: bool) -> tuple[list[dict], int, str]:
    rows: list[dict] = []
    protected = 0
    issue = ""
    for root in scope.sources:
        search = search_files(root, lambda p, _: not scope.extensions or p.suffix.lower() in scope.extensions,
                              scope.recursive, cancel)
        protected += search.protected_count
        if search.status in {"partial", "failed"}:
            issue = "원본 목록 전체를 확인할 수 없습니다. " + (
                f"{search.errors[0][0]} · {search.errors[0][1]}" if search.errors else str(root)
            )
        hidden_parents: dict[Path, bool] = {}
        for source, info in search.matches:
            if cancel.is_set():
                raise ScanCancelled()
            target = scope.destination / (source.relative_to(root) if scope.relative else source.name)
            reason = ""
            try:
                source_info = _smart_file_stat(source)
                if fingerprint(info)[2:] != fingerprint(source_info)[2:]:
                    raise OSError("목록 조회 중 원본 정보가 변경되었습니다.")
            except SafetyError:
                protected += 1
                continue
            except OSError as exc:
                source_info = info
                reason = f"원본 상태 확인 불가: {exc}"
                issue = issue or reason

            try:
                suffix = source.suffix.lower()
                if reason:
                    pass
                elif is_in_progress_download(source.name):
                    reason = "진행 중 다운로드 또는 보호 대상 임시 파일"
                elif exclude_hidden and _external_is_hidden(source, root, source_info, hidden_parents):
                    reason = "숨김 파일 또는 숨김 폴더 제외"
                elif exclude_temporary and (suffix in {".tmp", ".temp"} or source.name.startswith("~$")
                                            or getattr(source_info, "st_file_attributes", 0)
                                            & stat.FILE_ATTRIBUTE_TEMPORARY):
                    reason = "임시 파일 제외 옵션"
                else:
                    reason = _external_path_issue(target, source_info.st_size, volume)
                    if not reason:
                        reason = _external_target_issue(target, scope.destination, volume)
            except _ExternalCopyStopped:
                raise
            except SafetyError as exc:
                reason = str(exc)
                if isinstance(exc.__cause__, OSError):
                    issue = issue or reason
            except OSError as exc:
                reason = f"경로 또는 원본 상태 확인 불가: {exc}"
                issue = issue or reason
            rows.append({"source": str(source), "target": str(target), "size_bytes": str(source_info.st_size),
                         "state": "skipped" if reason else "ready", "reason": reason, "staged_copy": "",
                         "snapshot": fingerprint(source_info), "source_root": root})

    by_target: dict[Path, list[dict]] = defaultdict(list)
    for row in rows:
        if row["state"] == "ready":
            by_target[Path(row["target"])].append(row)
    for target, entries in by_target.items():
        conflicts = entries if len(entries) > 1 else []
        for parent in target.parents:
            if parent in by_target:
                conflicts = [*conflicts, *entries, *by_target[parent]]
        for row in conflicts:
            row.update(state="skipped", reason="같은 작업에서 파일 또는 폴더가 대상 경로를 함께 사용합니다.")
    return rows, protected, issue


def _copy_external_payload(source, stage, size: int, checkpoint, progress) -> None:
    remaining = size
    while remaining:
        checkpoint()
        block = source.read(min(1024 * 1024, remaining))
        if not block:
            raise SafetyError("복사 중 원본 파일의 크기가 줄었습니다.")
        checkpoint()
        if stage.write(block) != len(block):
            raise OSError("대상 장치에 기록한 바이트 수가 일치하지 않습니다.")
        remaining -= len(block)
        progress(len(block))
    checkpoint()
    if source.read(1):
        raise SafetyError("복사 중 원본 파일의 크기가 늘었습니다.")


def _external_hash(path: Path, info: os.stat_result, policy: Policy, cancel: threading.Event, checkpoint):
    read = 0

    def check_progress(amount):
        nonlocal read
        read += amount
        if read > info.st_size:
            raise SafetyError("SHA-256 계산 중 파일 크기가 늘었습니다.")
        checkpoint()

    fact = FileFact(path, info.st_size, info.st_mtime, info.st_mtime_ns, info.st_ctime_ns)
    digest, hashed = hash_file(fact, policy, cancel, check_progress)
    if hashed.snapshot != fingerprint(info):
        raise SafetyError("SHA-256 검증 중 파일이 변경되었습니다.")
    return digest


def _validate_external_target(target: Path, destination: Path, volume: _ExternalVolume) -> Path:
    parent, _ = validate_download_destination(str(target.parent), smart_scope=True)
    if parent != target.parent or not target.is_relative_to(destination):
        raise SafetyError("승인된 대상 폴더 밖의 경로입니다.")
    check_user_protection(target, recursive=True)
    root = _external_pinned(destination, volume.guid).lstat()
    if is_link(root) or (root.st_dev, root.st_ino) != volume.directory_id:
        raise _ExternalCopyStopped("승인한 대상 폴더의 식별자가 변경됐습니다.")
    return _external_pinned(target, volume.guid)


def _copy_external_item(row: dict, destination: Path, volume: _ExternalVolume, cancel: threading.Event,
                        policies: dict[Path, Policy], checkpoint, progress, set_stage) -> None:
    source, target = Path(row["source"]), Path(row["target"])
    approved = row["snapshot"]
    root = row["source_root"]
    pinned_root = _external_pinned(destination, volume.guid)

    def check_source() -> os.stat_result:
        validate_download_destination(str(source.parent), smart_scope=True)
        current = _smart_file_stat(source)
        if fingerprint(current) != approved:
            raise SafetyError("미리보기 이후 원본 파일이 변경되었습니다.")
        return current

    checkpoint()
    pinned_target = _validate_external_target(target, destination, volume)
    if _external_destination_conflict(pinned_target):
        raise FileExistsError("미리보기 이후 대상 경로가 사용 중입니다.")
    source_info = check_source()
    progress("source", 0)
    digest = _external_hash(source, source_info, policies[root], cancel, checkpoint)
    checkpoint()
    pinned_target = _validate_external_target(target, destination, volume)
    for parent in reversed(pinned_target.parents):
        if parent == pinned_root or not parent.is_relative_to(pinned_root):
            continue
        checkpoint()
        try:
            parent.mkdir()
        except FileExistsError:
            pass
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or is_link(info) or info.st_dev != volume.directory_id[0]:
            raise SafetyError("대상 폴더에 파일 또는 재분석 지점이 생겼습니다.")

    stage_name = uuid.uuid4().hex + _EXTERNAL_STAGE_SUFFIX
    stage_path = pinned_target.with_name(stage_name)
    display_stage = target.with_name(stage_name)
    _validate_external_target(target, destination, volume)
    check_user_protection(display_stage, recursive=True)
    checkpoint()
    if _external_destination_conflict(pinned_target):
        raise FileExistsError("미리보기 이후 대상 경로가 사용 중입니다.")
    with source.open("rb", buffering=0) as source_stream:
        opened_source = fingerprint(os.fstat(source_stream.fileno()))
        if opened_source[:5] != approved[:5]:
            raise SafetyError("복사 직전에 원본 파일이 변경되었습니다.")
        with stage_path.open("xb", buffering=0) as stage:
            set_stage(str(display_stage))
            progress("copy", 0)
            _copy_external_payload(source_stream, stage, source_info.st_size,
                                   checkpoint, lambda size: progress("copy", size))
            checkpoint()
            stage.flush()
            os.fsync(stage.fileno())
            stage_id = fingerprint(os.fstat(stage.fileno()))[:2]
        if fingerprint(os.fstat(source_stream.fileno())) != opened_source:
            raise SafetyError("복사 중 원본 파일이 변경되었습니다.")

    progress("verify", 0)
    staged_info = stage_path.lstat()
    checkpoint()
    if (fingerprint(staged_info)[:2] != stage_id or staged_info.st_size != source_info.st_size
            or _external_hash(stage_path, staged_info, policies[pinned_root], cancel, checkpoint) != digest):
        raise SafetyError("SHA-256 또는 용량 검증 실패. 미완료 임시 복사본을 보존합니다.")
    check_source()
    _validate_external_target(target, destination, volume)
    check_user_protection(display_stage, recursive=True)
    if fingerprint(stage_path.lstat()) != fingerprint(staged_info):
        raise SafetyError("확정 직전에 임시 복사본이 변경됐습니다.")
    checkpoint()
    os.rename(stage_path, pinned_target)


@dataclass(frozen=True)
class _BackupPlan:
    source: Path
    source_guid: str
    destination: Path
    target: Path
    volume: _ExternalVolume
    exclusions: tuple[str, ...]
    entries: dict[str, tuple]
    total: int
    required: int


def _backup_directory(path: Path) -> Path:
    for ancestor in reversed((path, *path.parents)):
        info = ancestor.lstat()
        if is_link(info) or not stat.S_ISDIR(info.st_mode) or not info.st_ino:
            raise SafetyError("unsafe_path")
    return _protection_path(path.resolve(strict=True))


_BACKUP_BLOCKED_DIRS = SYSTEM_NAMES | BROWSER_RUNTIME_DIRS | (PROTECTED_DIRS - RUNTIME_PROJECT_DIRS)


def _backup_source_protected(path: Path, protected: tuple[Path, ...]) -> bool:
    # Project files protected from cleanup are read-only backup inputs.
    return (any(part.lower() in _BACKUP_BLOCKED_DIRS for part in path.parts[1:])
            or is_windows_registry_file(path) or any(within(path, root) for root in protected)
            or is_cloud_sync_path(path))


def _backup_snapshot(source, guid, exclusions, checkpoint):
    protected = (*protected_folders(), _protection_db().parent, activity_log_path().parent.parent)
    skipped = set(exclusions)
    found = set()
    entries = {}
    pending = [(source, "")]
    checkpoint()
    if _backup_directory(source) != source or _external_mount_guid(source.anchor) != guid:
        raise SafetyError("changed")
    pinned = _external_pinned(source, guid)
    while pending:
        path, name = pending.pop()
        checkpoint()
        if name in skipped:
            found.add(name)
            continue
        physical = pinned / name
        parent_name = name.rpartition("/")[0]
        if name and fingerprint((pinned / parent_name).lstat()) != entries[parent_name + "/" if parent_name else ""]:
            raise SafetyError("changed")
        info = physical.lstat()
        directory = stat.S_ISDIR(info.st_mode)
        if (is_link(info) or not info.st_ino or (not directory and (
                not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
                or _backup_source_protected(path, protected)):
            raise SafetyError("unsafe_path")
        if name and (ntpath.isreserved(path.name) or len(name.encode("utf-8")) >= 65535):
            raise SafetyError("unsafe_path")
        entry = name + "/" if directory and name else name
        entries[entry] = fingerprint(info)
        if directory:
            with os.scandir(physical) as children:
                for child in children:
                    checkpoint()
                    pending.append((path / child.name, f"{entry}{child.name}"))
            if fingerprint(physical.lstat()) != entries[entry]:
                raise SafetyError("changed")
    if found != skipped:
        raise SafetyError("exclusions")
    return entries


def _backup_space(volume, required):
    if volume.filesystem == "FAT32" and required >= 4 * 1024 ** 3:
        raise SafetyError("fat32")
    if volume.free < required:
        raise SafetyError("space")


def _backup_check_destination(plan, required, checkpoint):
    checkpoint()
    try:
        destination, exists = validate_download_destination(str(plan.destination), smart_scope=True)
        volume = _external_volume(plan.destination)
        check_user_protection(plan.target)
    except _EXTERNAL_TRANSFER_ERRORS as exc:
        raise SafetyError("destination") from exc
    def identity(v):
        return v.guid, v.serial, v.filesystem, v.directory_id

    if not exists or destination != plan.destination or identity(volume) != identity(plan.volume):
        raise SafetyError("destination")
    target = _external_pinned(plan.target, volume.guid)
    if _external_destination_conflict(target):
        raise SafetyError("collision")
    _backup_space(volume, required)
    return target


def _plan_backup(source_value, destination_value, exclusions, checkpoint):
    source = _backup_directory(_protection_path(source_value))
    if source == source.parent:
        raise SafetyError("unsafe_path")
    try:
        destination = _backup_directory(_protection_path(destination_value))
    except _EXTERNAL_TRANSFER_ERRORS as exc:
        raise SafetyError("destination") from exc
    source_id = fingerprint(source.lstat())[:2]
    if (within(destination, source) or any(fingerprint(parent.lstat())[:2] == source_id
                                          for parent in (destination, *destination.parents))):
        raise SafetyError("self_include")
    try:
        canonical, exists = validate_download_destination(str(destination), smart_scope=True)
        if not exists or canonical != destination:
            raise SafetyError("destination")
    except _EXTERNAL_TRANSFER_ERRORS as exc:
        raise SafetyError("destination") from exc
    guid = _external_mount_guid(source.anchor)
    volume = _external_volume(destination)
    entries = _backup_snapshot(source, guid, exclusions, checkpoint)
    total = sum(info[3] for name, info in entries.items() if name and not name.endswith("/"))
    # Stored data plus a conservative bound for both headers, names and ZIP64 records.
    archive_names = [name for name in entries if name] or [source.name + "/"]
    overhead = 128 + sum(512 + 2 * len(name.encode("utf-8")) for name in archive_names)
    required = _external_allocation(total + overhead, volume)
    target = destination / f"Project_Backup_{datetime.now():%Y-%m-%d_%H-%M-%S_%f}.zip"
    plan = _BackupPlan(source, guid, destination, target, volume, exclusions, entries, total, required)
    _backup_check_destination(plan, required, checkpoint)
    return plan


@functools.lru_cache(maxsize=1)
def _backup_create_file():
    create = _external_winapi().CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    return create


def _backup_open_source(path):
    # Share reads only. OPEN_REPARSE_POINT keeps the final component from being followed.
    handle = _backup_create_file()(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        if error in {32, 33}:
            raise SafetyError("locked")
        raise ctypes.WinError(error)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        close = _external_winapi().CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close(handle)
        raise
    return os.fdopen(fd, "rb", buffering=0)


def _backup_file(plan, name, checkpoint, progress, writer=None):
    path = _external_pinned(plan.source, plan.source_guid) / name
    approved = plan.entries[name]

    def check_path():
        info = path.lstat()
        if fingerprint(info) != approved or info.st_nlink != 1:
            raise SafetyError("changed")
        for parent in path.parents:
            relative = parent.relative_to(_external_pinned(plan.source, plan.source_guid)).as_posix()
            entry = "" if relative == "." else relative + "/"
            if fingerprint(parent.lstat()) != plan.entries[entry]:
                raise SafetyError("changed")
            if not entry:
                break

    class HashWriter:
        def write(self, block):
            digest.update(block)
            return writer.write(block) if writer else len(block)

    checkpoint()
    check_path()
    digest = hashlib.sha256()
    with _backup_open_source(path) as source:
        opened = fingerprint(os.fstat(source.fileno()))
        if opened[:5] != approved[:5]:
            raise SafetyError("changed")
        check_path()
        _copy_external_payload(source, HashWriter(), approved[3], checkpoint, progress)
        if fingerprint(os.fstat(source.fileno())) != opened:
            raise SafetyError("changed")
    check_path()
    return digest.digest()


def _write_backup(plan, checkpoint, progress, publish):
    def check_source():
        if _backup_snapshot(plan.source, plan.source_guid, plan.exclusions, checkpoint) != plan.entries:
            raise SafetyError("changed")

    progress("checking", 0)
    check_source()
    target = _backup_check_destination(plan, plan.required, checkpoint)
    stage = target.with_name(uuid.uuid4().hex + ".jy_backup")
    display_stage = plan.destination / stage.name
    check_user_protection(display_stage)
    stage_id = None
    published = False
    members = [name for name in plan.entries if name] or [plan.source.name + "/"]
    try:
        with stage.open("xb") as stream:
            stage_id = fingerprint(os.fstat(stream.fileno()))[:2]
            progress("writing", 0)
            with zipfile.ZipFile(stream, "w", allowZip64=True, compression=zipfile.ZIP_STORED) as archive:
                digests = {}
                for name in members:
                    checkpoint()
                    if name.endswith("/"):
                        archive.mkdir(name)
                        continue
                    entry = zipfile.ZipInfo(name)
                    entry.file_size = plan.entries[name][3]
                    with archive.open(entry, "w", force_zip64=entry.file_size >= zipfile.ZIP64_LIMIT) as member:
                        digests[name] = _backup_file(plan, name, checkpoint, lambda n: progress("writing", n), member)
            checkpoint()
            stream.flush()
            os.fsync(stream.fileno())
        staged = fingerprint(stage.lstat())
        if staged[:2] != stage_id or staged[3] > plan.required:
            raise SafetyError("verify")
        progress("verifying", 0)
        with stage.open("rb") as stream, zipfile.ZipFile(stream) as archive:
            if fingerprint(os.fstat(stream.fileno()))[:5] != staged[:5]:
                raise SafetyError("verify")
            if archive.namelist() != members:
                raise SafetyError("verify")
            for entry in archive.infolist():
                checkpoint()
                name = entry.filename
                if entry.is_dir():
                    if entry.file_size or entry.CRC:
                        raise SafetyError("verify")
                    with archive.open(entry) as member:
                        if member.read(1):
                            raise SafetyError("verify")
                    continue
                if entry.file_size != plan.entries[name][3]:
                    raise SafetyError("verify")
                digest = hashlib.sha256()
                with archive.open(entry) as member:
                    while block := member.read(1024 * 1024):
                        checkpoint()
                        digest.update(block)
                # Reading through EOF checks CRC in zipfile. Re-read current source independently.
                if (digest.digest() != digests[name] or _backup_file(
                        plan, name, checkpoint, lambda n: progress("verifying", n)) != digests[name]):
                    raise SafetyError("verify")
        progress("checking", 0)
        check_source()
        _backup_check_destination(plan, 0, checkpoint)
        check_user_protection(display_stage)
        if fingerprint(stage.lstat()) != staged:
            raise SafetyError("verify")
        publish(stage, target, staged[3])
        published = True
        return staged[3]
    finally:
        if stage_id is not None and not published:
            try:
                if (_backup_directory(plan.destination) != plan.destination
                        or fingerprint(stage.parent.lstat())[:2] != plan.volume.directory_id):
                    raise SafetyError("stage_cleanup")
                info = stage.lstat()
                if is_link(info) or fingerprint(info)[:2] != stage_id:
                    raise SafetyError("stage_cleanup")
                check_user_protection(display_stage)
                stage.unlink()
            except FileNotFoundError:
                pass
            except (OSError, SafetyError) as exc:
                raise SafetyError("stage_cleanup") from exc


_FOLDER_LIST_LIMIT = 5
_KNOWN_FOLDER_VALUES = (
    ("다운로드", "{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"),
    ("바탕화면", "Desktop", "Desktop"),
    ("문서", "Personal", "Documents"),
)


def _known_folder_paths() -> list[tuple[str, str]]:
    values = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as shell:
            for _, name, _ in _KNOWN_FOLDER_VALUES:
                try:
                    value, _ = winreg.QueryValueEx(shell, name)
                except OSError:
                    continue
                if isinstance(value, str) and value.strip():
                    values[name] = os.path.expandvars(value)
    except OSError:
        # Standard profile paths remain available when a shell value is absent.
        values = {}
    return [(label, values.get(name, str(Path.home() / fallback))) for label, name, fallback in _KNOWN_FOLDER_VALUES]


def _validate_folder_shortcut(value: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise SafetyError("폴더의 전체 경로를 입력하세요.")
    path = _protection_path(value.strip())
    try:
        _folder_shortcut_database()
        for location in reversed((path, *path.parents)):
            info = location.lstat()
            if is_link(info):
                raise SafetyError("심볼릭 링크·정션·재분석 지점이 포함된 폴더입니다.")
            if not stat.S_ISDIR(info.st_mode):
                raise SafetyError("파일이 아닌 폴더 경로를 선택하세요.")
        canonical = _protection_path(path.resolve(strict=True))
        check_search_location(Policy(canonical), canonical, canonical.lstat())
        with os.scandir(canonical) as entries:
            next(entries, None)
        return canonical
    except FileNotFoundError as exc:
        raise SafetyError("폴더가 존재하지 않습니다.") from exc
    except OSError as exc:
        raise SafetyError(f"폴더에 접근할 수 없습니다: {exc}") from exc


def _folder_shortcut_database() -> tuple[Path, bool]:
    database = _protection_db()
    for path in reversed((database, *database.parents)):
        try:
            info = path.lstat()
        except FileNotFoundError:
            return database, False
        if is_link(info):
            raise SafetyError("설정 경로에 심볼릭 링크·정션·재분석 지점이 있습니다.")
        if path == database:
            if not stat.S_ISREG(info.st_mode) or not info.st_size:
                raise SafetyError("기존 설정 파일의 형식을 확인할 수 없습니다.")
        elif not stat.S_ISDIR(info.st_mode):
            raise SafetyError("설정 경로에 폴더가 아닌 항목이 있습니다.")
    return database, True


def _read_folder_shortcuts(connection) -> dict[str, list[str]]:
    lists: dict[str, list[str]] = {"favorites": [], "recent": []}
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='folder_shortcuts'"
    ).fetchone():
        return lists
    for group, path_key, path, position in connection.execute(
        "SELECT group_name, path_key, path, position FROM folder_shortcuts ORDER BY group_name, position"
    ):
        if (group not in lists or not isinstance(path, str) or key(_protection_path(path)) != path_key
                or type(position) is not int or position != len(lists[group]) or position >= _FOLDER_LIST_LIMIT):
            raise SafetyError("저장된 폴더 바로가기 형식이 올바르지 않습니다.")
        lists[group].append(path)
    return lists


def _save_folder_shortcut(group: str, action: str, path: Path) -> bool:
    database, exists = _folder_shortcut_database()
    if action == "remove" and not exists:
        return False
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise SafetyError("기존 설정 파일의 무결성을 확인할 수 없습니다.")
        current = _read_folder_shortcuts(connection)[group]
        remaining = [item for item in current if key(Path(item)) != key(path)]
        if action == "add":
            if remaining != current:
                return False
            if len(current) >= _FOLDER_LIST_LIMIT:
                raise SafetyError("즐겨찾기는 최대 5개입니다. 기존 즐겨찾기를 해제한 뒤 추가하세요.")
            updated = [*current, str(path)]
        elif action == "select":
            updated = [str(path), *remaining][:_FOLDER_LIST_LIMIT]
        else:
            updated = remaining
        if updated == current:
            return False
        _create_protected_folders_table(connection)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS folder_shortcuts ("
            "group_name TEXT NOT NULL, path_key TEXT NOT NULL, path TEXT NOT NULL, position INTEGER NOT NULL, "
            "PRIMARY KEY (group_name, path_key), UNIQUE (group_name, position))"
        )
        connection.execute("DELETE FROM folder_shortcuts WHERE group_name = ?", (group,))
        connection.executemany(
            "INSERT INTO folder_shortcuts VALUES (?, ?, ?, ?)",
            [(group, key(Path(item)), item, position) for position, item in enumerate(updated)],
        )
    return True


def _folder_shortcut_row(label: str, path: str) -> dict:
    try:
        _validate_folder_shortcut(path)
    except (SafetyError, OSError, ValueError) as exc:
        return {"label": label, "path": path, "reason": str(exc)}
    return {"label": label, "path": path, "reason": ""}


def _write_path_clipboard(text: str) -> None:
    """Write CF_UNICODETEXT using a message-only owner on the calling thread."""
    user = ctypes.WinDLL("user32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = wintypes.HANDLE
    declarations = (
        (user, "CreateWindowExW", wintypes.HWND, [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]),
        (user, "DestroyWindow", wintypes.BOOL, [wintypes.HWND]),
        (user, "OpenClipboard", wintypes.BOOL, [wintypes.HWND]),
        (user, "CloseClipboard", wintypes.BOOL, []),
        (user, "EmptyClipboard", wintypes.BOOL, []),
        (user, "SetClipboardData", handle, [wintypes.UINT, handle]),
        (kernel, "GlobalAlloc", handle, [wintypes.UINT, ctypes.c_size_t]),
        (kernel, "GlobalLock", ctypes.c_void_p, [handle]),
        (kernel, "GlobalUnlock", wintypes.BOOL, [handle]),
        (kernel, "GlobalFree", handle, [handle]),
    )
    for library, name, result, arguments in declarations:
        method = getattr(library, name)
        method.restype = result
        method.argtypes = arguments
    owner = user.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)
    if not owner:
        raise ctypes.WinError(ctypes.get_last_error())
    data = None
    try:
        payload = (text + "\0").encode("utf-16-le")
        data = kernel.GlobalAlloc(0x0002, len(payload))  # GMEM_MOVEABLE
        if not data:
            raise ctypes.WinError(ctypes.get_last_error())
        pointer = kernel.GlobalLock(data)
        if not pointer:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            ctypes.memmove(pointer, payload, len(payload))
        finally:
            kernel.GlobalUnlock(data)
        if not user.OpenClipboard(owner):
            detail = ctypes.WinError(ctypes.get_last_error())
            raise OSError(f"클립보드가 다른 프로그램에 잠겨 있거나 접근이 거부되었습니다. {detail}")
        try:
            if not user.EmptyClipboard():
                detail = ctypes.WinError(ctypes.get_last_error())
                raise OSError(f"클립보드를 비울 수 없습니다. {detail}")
            if not user.SetClipboardData(13, data):  # CF_UNICODETEXT
                detail = ctypes.WinError(ctypes.get_last_error())
                raise OSError(f"클립보드에 경로를 기록할 수 없습니다. {detail}")
            data = None  # Windows owns the memory after a successful SetClipboardData.
        finally:
            user.CloseClipboard()
    finally:
        if data:
            kernel.GlobalFree(data)
        user.DestroyWindow(owner)


def _choose_result_export(file_format: str) -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        return filedialog.asksaveasfilename(
            title="결과 목록을 새 파일로 저장",
            defaultextension=f".{file_format}", filetypes=[(f"{file_format.upper()} 파일", f"*.{file_format}")],
            initialfile=f"JY_File_Cleaner_Results.{file_format}", confirmoverwrite=False,
        ) or ""
    except tk.TclError as exc:
        raise OSError(f"저장 대화상자를 열 수 없습니다: {exc}") from exc
    finally:
        if root is not None:
            root.destroy()


class WebviewApi:
    """JS Bridge API for pywebview connecting to all Python engines."""

    def __init__(self):
        self._language_path, self._language, self._language_messages, self._language_issue = _language_state(_web_index_path())
        self._language_lock = threading.Lock()
        self._update_session = UpdateSession()

        # 1. Cleaner state
        self._scan_thread: Optional[threading.Thread] = None
        self._cancel_token = threading.Event()
        self._busy = False
        self._scan_result = None
        self._scan_id = uuid.uuid4().hex
        self._last_progress = {
            "busy": False,
            "stage": "대기",
            "current_path": "",
            "files": 0,
            "dirs": 0,
            "candidates": 0,
            "bytes": "0 B",
            "cancelled": False,
            "error": "",
        }
        self._file_search_lock = threading.Lock()
        self._file_search_job = None
        self._file_version_job = None
        self._related_document_job = None
        self._folder_snapshot_lock = threading.Lock()
        self._folder_snapshot = None
        self._folder_snapshot_job = None
        self._folder_snapshot_issue = ""
        self._snapshot_protection_revision = 0
        self._external_copy_lock = threading.Lock()
        self._external_copy_job = None
        self._backup_job = None
        self._backup_thread = None
        self._pdf_merge_lock = threading.Lock()
        self._pdf_merge_job = None
        self._pdf_merge_thread = None
        self._pdf_plans = {}

        # 2. Duplicates state
        self._dup_thread: Optional[threading.Thread] = None
        self._dup_cancel_token = threading.Event()
        self._dup_busy = False
        self._dup_result = None
        self._dup_progress = {
            "busy": False,
            "stage": "대기",
            "processed": 0,
            "total": 0,
            "cancelled": False,
            "error": "",
        }
        self._cached_duplicate_groups = []

        # 3. Similar Photos state
        self._photo_thread: Optional[threading.Thread] = None
        self._photo_cancel_token = threading.Event()
        self._photo_busy = False
        self._photo_result = None
        self._photo_progress = {
            "busy": False,
            "stage": "대기",
            "processed": 0,
            "total": 0,
            "cancelled": False,
            "error": "",
        }

        # 4. Downloads cache & Dry Run plan registry
        self._cached_downloads_items: Dict[str, DownloadItem] = {}
        self._downloads_scan_scope: tuple[Path | None, bool, str | None] | None = None
        self._downloads_collection: CollectionScope | None = None
        self._downloads_preview = None
        self._downloads_preview_lock = threading.Lock()
        self._restore_preview_lock = threading.Lock()
        self._restore_preview = None
        self._dry_run_plans: Dict[str, Dict[str, Any]] = {}

        # 5. Diff state
        self._diff_src: str = ""
        self._diff_tgt: str = ""
        self._last_diff_result: Any = None
        self._diff_lock = threading.Lock()
        self._diff_cancel: threading.Event | None = None

    # -------------------------------------------------------------
    # Common Safe File Opening & Explorer Reveal
    # -------------------------------------------------------------
    def _open_file_safely(self, abs_path: str) -> Dict[str, Any]:
        """Safely open a file with default Windows handler, blocking executables."""
        if not abs_path:
            return {"success": False, "error": "파일 경로가 지정되지 않았습니다."}
        try:
            norm_p = os.path.normpath(os.path.abspath(abs_path))
            if not os.path.exists(norm_p):
                return {"success": False, "error": f"파일이 존재하지 않습니다: {norm_p}"}
            if os.path.isdir(norm_p):
                return self._reveal_file_location(norm_p)

            ext = os.path.splitext(norm_p)[1].lower()
            if ext in BLOCKED_EXEC_EXTENSIONS:
                return {
                    "success": False,
                    "blocked": True,
                    "error": f"보안 정책에 따라 실행 파일/스크립트({ext})는 직접 열 수 없습니다. [📁 위치] 버튼으로 탐색기에서 안전하게 확인하세요.",
                    "path": norm_p,
                }

            if hasattr(os, "startfile"):
                os.startfile(norm_p)
            else:
                subprocess.Popen(["xdg-open", norm_p])
            return {"success": True, "path": norm_p}
        except OSError as e:
            return {"success": False, "error": f"파일 열기 실패: {e}"}

    def _reveal_file_location(self, abs_path: str, *, allow_parent: bool = True) -> Dict[str, Any]:
        """Reveal file or folder in Windows Explorer with /select flag."""
        if not abs_path:
            return {"success": False, "error": "파일 경로가 지정되지 않았습니다."}
        try:
            norm_p = os.path.normpath(os.path.abspath(abs_path))
            if os.path.exists(norm_p):
                if os.path.isdir(norm_p):
                    subprocess.Popen(["explorer.exe", norm_p])
                else:
                    subprocess.Popen(["explorer.exe", "/select,", norm_p])
                return {"success": True, "path": norm_p}
            else:
                parent = os.path.dirname(norm_p)
                if allow_parent and os.path.exists(parent):
                    subprocess.Popen(["explorer.exe", parent])
                    return {"success": True, "path": parent, "note": "부모 폴더를 열었습니다."}
                return {"success": False, "error": f"대상 경로가 존재하지 않습니다: {norm_p}"}
        except Exception as e:
            return {"success": False, "error": f"탐색기 위치 열기 실패: {e}"}

    # -------------------------------------------------------------
    # System Paths & File Dialogs (Lazy Tkinter load)
    # -------------------------------------------------------------
    def get_ui_language(self) -> dict:
        messages = {key: entry[self._language] for key, entry in self._language_messages.items()}
        return {"language": self._language, "issue": self._language_issue, "messages": messages}

    @staticmethod
    def _update_result(action, *args):
        try:
            return action(*args)
        except UpdateError as exc:
            return {"state": str(exc)}
        except OSError:
            return {"state": "unavailable"}

    def check_update(self) -> dict:
        return self._update_result(self._update_session.check)

    def prepare_update(self, version: str) -> dict:
        return self._update_result(self._update_session.prepare, version)

    def cancel_update(self) -> dict:
        return self._update_result(self._update_session.cancel)

    def queue_update(self) -> dict:
        return self._update_result(self._update_session.handoff)

    def open_update_folder(self) -> dict:
        return self._update_result(self._update_session.open_folder)

    def save_ui_language(self, language: str) -> dict:
        if language not in _UI_LANGUAGES or self._language_issue:
            return {"saved": False}
        with self._language_lock:
            try:
                _read_ui_language(self._language_path)
                _write_ui_language(self._language_path, language)
            except (OSError, ValueError):
                return {"saved": False}
        return {"saved": True}

    def get_init_paths(self) -> Dict[str, str]:
        """Return system default home, downloads, and pictures folders."""
        pics = Path.home() / "Pictures"
        return {
            "home": str(Path.home()),
            "downloads": get_downloads_folder(),
            "pictures": str(pics) if pics.is_dir() else str(Path.home()),
        }

    def get_folder_shortcuts(self) -> dict:
        result: dict[str, Any] = {"favorites": [], "recent": [], "quick": []}
        try:
            database, exists = _folder_shortcut_database()
            if exists:
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
                    lists = _read_folder_shortcuts(connection)
                for group, paths in lists.items():
                    result[group] = [_folder_shortcut_row(Path(path).name or path, path) for path in paths]
        except (OSError, SafetyError, sqlite3.Error, ValueError) as exc:
            result["settings_error"] = f"폴더 바로가기 설정을 읽을 수 없습니다. 기존 설정은 보존됩니다. {exc}"
        result["quick"] = [_folder_shortcut_row(label, path) for label, path in _known_folder_paths()]
        return result

    def change_folder_shortcut(self, action: str, value: str) -> dict:
        if action not in ("add_favorite", "remove_favorite", "remove_recent", "select"):
            return {"error": "폴더 바로가기 요청을 확인하세요."}
        selecting = action == "select"
        try:
            if selecting or action == "add_favorite":
                path = _validate_folder_shortcut(value)
            else:
                # A missing or newly protected entry remains removable by its saved key.
                path = _protection_path(value)
        except (OSError, SafetyError, ValueError, TypeError) as exc:
            return {"error": str(exc)}
        group = "recent" if action in ("select", "remove_recent") else "favorites"
        operation = "add" if action == "add_favorite" else "select" if selecting else "remove"
        result: dict[str, Any] = {"path": str(path)} if selecting else {}
        try:
            result["changed"] = _save_folder_shortcut(group, operation, path)
        except (OSError, SafetyError, sqlite3.Error, ValueError) as exc:
            if selecting:
                result["settings_error"] = f"최근 폴더를 저장할 수 없습니다. 기존 설정은 보존됩니다. {exc}"
            else:
                result["error"] = str(exc)
        return result

    def get_protected_folders(self) -> dict[str, Any]:
        try:
            return {"folders": [str(path) for path in protected_folders()]}
        except SafetyError as exc:
            return {"error": str(exc)}

    def set_protected_folder(self, path: str, register: bool) -> dict[str, Any]:
        if not isinstance(register, bool):
            return {"error": "보호 폴더 변경 요청을 확인할 수 없습니다"}
        try:
            with self._folder_snapshot_lock, self._file_search_lock:
                changed = update_protected_folder(path, register=register)
                if changed:
                    self._snapshot_protection_revision += 1
                    if self._file_search_job:
                        self._invalidate_file_search_filter(self._file_search_job)
        except SafetyError as exc:
            return {"error": str(exc)}
        return {**self.get_protected_folders(), "changed": changed}

    def get_cleanup_history(self, before: int | None = None) -> dict[str, Any]:
        if before is not None and (type(before) is not int or before < 0):
            return {"error": "작업 이력 조회 위치가 올바르지 않습니다."}
        try:
            result = AuditLog.read_cleanup(before)
            for row in result["entries"]:
                if row["effect"] == "move":
                    row["restore_block"] = _move_restore_block(row)
                elif row["effect"] == "copy":
                    row["restore_block"] = "복사 작업은 이동 되돌리기 대상이 아닙니다."
            return result
        except OSError as exc:
            return {"error": f"정리 작업 이력 조회 실패: {exc}"}

    def preview_move_restore(self, job_id: str, item_id: str | None = None) -> dict:
        if not isinstance(job_id, str) or (item_id is not None and not isinstance(item_id, str)):
            return {"error": "복원할 이동 이력 식별자가 올바르지 않습니다."}
        with self._restore_preview_lock:
            self._restore_preview = None
            try:
                history = AuditLog.read_cleanup(move_job=job_id)
            except OSError as exc:
                return {"error": f"정리 작업 이력 조회 실패: {exc}"}
            entries = []
            eligible = {}
            recovered = set()
            for row in history["entries"]:
                identifier = row["move"]["item_id"]
                if item_id is not None and identifier != item_id:
                    continue
                previous = history["restore_states"].get(identifier, {})
                status, detail = _restore_status(row, previous, identifier in history["superseded"])
                entries.append({"item_id": identifier, "current": row["destination"], "original": row["path"],
                                "status": status, "detail": detail})
                if status in {"복원 가능", "재시도 가능"}:
                    eligible[identifier] = row
                elif status == "복원 완료" and previous.get("status") != status:
                    recovered.add(identifier)
            if not entries:
                return {"error": "복원할 이동 이력을 찾을 수 없습니다."}
            token = uuid.uuid4().hex if eligible else None
            if token:
                self._restore_preview = (token, job_id, eligible)
            result = {"plan_id": token, "entries": entries, "eligible_count": len(eligible)}
            if recovered:
                try:
                    self._save_recovered_restores(job_id, recovered)
                except OSError as exc:
                    result["history_error"] = f"복원 완료 확인 결과를 저장할 수 없습니다: {exc}"
            return result

    def _save_recovered_restores(self, job_id: str, recovered: set[str]) -> None:
        log = AuditLog(activity_log_path())
        with log.restoring():
            history = AuditLog.read_cleanup(move_job=job_id)
            for row in history["entries"]:
                identifier = row["move"]["item_id"]
                if identifier not in recovered:
                    continue
                previous = history["restore_states"].get(identifier, {})
                status, detail = _restore_status(row, previous, identifier in history["superseded"])
                if status == "복원 완료" and previous.get("status") != status:
                    _record_move_restore(log, row, status, detail, previous.get("published"))

    def execute_move_restore(self, plan_id: str) -> dict:
        with self._restore_preview_lock:
            pending = self._restore_preview
            if not pending or pending[0] != plan_id:
                return {"error": "복원 미리보기가 만료되었습니다. 다시 미리보기 하세요."}
            self._restore_preview = None
        _, job_id, approved = pending
        result = {"entries": [], "restored": 0}
        try:
            log = AuditLog(activity_log_path())
            with log.restoring():
                history = AuditLog.read_cleanup(move_job=job_id)
                current = {row["move"]["item_id"]: row for row in history["entries"]}
                for identifier, row in approved.items():
                    previous = history["restore_states"].get(identifier, {})
                    if current.get(identifier) == row:
                        status, detail = _restore_status(row, previous, identifier in history["superseded"])
                    else:
                        status, detail = "차단", "승인 이후 이동 이력이 변경되었습니다."
                    try:
                        if status == "복원 완료":
                            if previous.get("status") != status:
                                _record_move_restore(log, row, status, detail, previous.get("published"))
                            result["entries"].append({"item_id": identifier, "status": status, "detail": detail})
                            continue
                        outcome = self._restore_move_item(log, row, previous, status, detail)
                    except OSError as exc:
                        result["history_error"] = f"복원 이력 저장 실패: {exc}"
                        result["entries"].append({"item_id": identifier, "status": "확인 필요",
                                                  "detail": "작업 이력에서 파일 상태를 다시 확인하세요."})
                        break
                    result["entries"].append(outcome)
                    if outcome["status"] == "복원 완료":
                        result["restored"] += 1
        except OSError as exc:
            return {"error": f"복원 이력을 열거나 잠글 수 없습니다: {exc}"}
        processed = {entry["item_id"] for entry in result["entries"]}
        result["entries"].extend({"item_id": identifier, "status": "미처리", "detail": "이력 저장 오류로 중단"}
                                 for identifier in approved if identifier not in processed)
        return result

    def _restore_move_item(self, log: AuditLog, row: dict, previous: dict, status: str, detail: str) -> dict:
        move = row["move"]
        published = previous.get("published")

        def record(state, message):
            return _record_move_restore(log, row, state, message, published)

        if status == "차단":
            return record(status, detail)

        def verify_source():
            current, _ = _restore_pair(row)
            _verify_restore_file(current, move)

        def before_publish(staged_path):
            nonlocal published
            staged = move_file_evidence(staged_path)
            if staged["size"] != row["bytes"] or staged["sha256"] != move["sha256"]:
                raise SafetyError("복원할 파일의 SHA-256 또는 용량이 이동 이력과 다릅니다.")
            published = staged
            record("복원 중", "복원 실행이 시작되었습니다.")
            verify_source()
            if _restore_exists(Path(row["path"])):
                raise SafetyError("승인 이후 원래 위치에 다른 항목이 생겼습니다.")

        item = MovePlanItem(source_path=row["destination"], target_path=row["path"],
                            category="", filename=Path(row["path"]).name, size=row["bytes"],
                            custom_destination=Path(row["destination"]).parent != Path(row["path"]).parent)
        record("복원 중", "복원 실행이 시작되었습니다.")
        moved, _, errors = execute_organization_plan(
            [item], strict_targets=True, restore_before_publish=before_publish,
        )
        if moved:
            try:
                _verify_restore_file(Path(row["path"]), published)
            except (OSError, SafetyError, ValueError) as exc:
                return record("확인 필요", f"복원 후 파일 검증 실패: {exc}")
            return record("복원 완료", "원래 위치로 복원했습니다.")
        return record("실패", errors[0] if errors else "복원 중 오류가 발생했습니다.")

    def choose_folder(self, initial: str = "", title: str = "폴더 선택") -> str:
        """Open native Windows directory picker with lazy Tkinter init."""
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            init_dir = initial if (initial and os.path.isdir(initial)) else str(Path.home())
            chosen = filedialog.askdirectory(initialdir=init_dir, title=title)
        finally:
            root.destroy()
        return chosen or ""

    def choose_file(self, filetypes: Optional[List[Any]] = None) -> str:
        """Open native Windows file picker with lazy Tkinter init."""
        import tkinter as tk
        from tkinter import filedialog

        normalized_types = []
        if filetypes:
            for item in filetypes:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    normalized_types.append((str(item[0]), str(item[1])))
                elif isinstance(item, str):
                    ext = item if item.startswith("*") else f"*{item}"
                    normalized_types.append((f"{item} 파일", ext))
        if not normalized_types:
            normalized_types = [("모든 파일", "*.*")]

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            chosen = filedialog.askopenfilename(
                initialdir=str(Path.home()),
                title="파일 선택",
                filetypes=normalized_types,
            )
        finally:
            root.destroy()
        return chosen or ""

    def choose_pdf_paths(self, save: bool = False, rotate: bool = False, split: bool = False,
                         edit: str = "", photos: bool = False, stitch_format: str = "",
                         target_format: str = "", privacy: bool = False, photo_rotate: bool = False,
                         photo_crop: bool = False) -> dict:
        import tkinter as tk
        from tkinter import filedialog

        english = self.get_ui_language()["language"] == "en"
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            filetypes = [("PDF", "*.pdf")]
            if (split or privacy or photo_rotate or photo_crop or edit in ("render", "watermark")) and save:
                title = "Choose split output folder" if english else "나눈 PDF 저장 폴더"
                if privacy:
                    title = "Choose cleaned photo folder" if english else "메타데이터 제거 사진 저장 폴더"
                if photo_rotate:
                    title = "Choose rotated photo folder" if english else "회전 사진 저장 폴더"
                if photo_crop:
                    title = "Choose cropped photo folder" if english else "자른 사진 저장 폴더"
                if edit == "render":
                    title = "Choose PDF image folder" if english else "PDF 이미지 저장 폴더"
                if edit == "watermark":
                    title = "Choose watermarked photo folder" if english else "워터마크 사진 저장 폴더"
                path = filedialog.askdirectory(
                    parent=root, title=title, mustexist=True,
                )
                return {"path": path}
            if save:
                title = ("Save rotated PDF" if english else "회전한 PDF 저장") if rotate else (
                    "Save merged PDF" if english else "합친 PDF 저장"
                )
                filename = "rotated.pdf" if rotate else "merged.pdf"
                if edit in ("extract", "delete"):
                    title = "Save PDF copy" if english else "PDF 사본 저장"
                    filename = "extracted.pdf" if edit == "extract" else "pages-removed.pdf"
                if edit == "reorder":
                    title = "Save reordered PDF" if english else "순서를 변경한 PDF 저장"
                    filename = "reordered.pdf"
                if edit == "compress":
                    title = "Save compressed PDF" if english else "압축한 PDF 저장"
                    filename = "compressed.pdf"
                if edit in ("password-set", "password-remove"):
                    title = "Save PDF copy" if english else "PDF 사본 저장"
                    filename = "protected.pdf" if edit == "password-set" else "unprotected.pdf"
                if photos:
                    title = "Save photos as PDF" if english else "사진 PDF 저장"
                    filename = "photos.pdf"
                extension = ".pdf"
                if edit == "text":
                    title = "Save extracted text" if english else "추출한 텍스트 저장"
                    extension, filename = ".txt", "pdf-text.txt"
                    filetypes = [("TXT", "*.txt")]
                if stitch_format:
                    title = "Save stitched photo" if english else "이어 붙인 사진 저장"
                    extension = ".jpg" if stitch_format == "JPEG" else ".png"
                    filename = "stitched" + extension
                    filetypes = [("JPEG", "*.jpg *.jpeg")] if stitch_format == "JPEG" else [("PNG", "*.png")]
                if target_format:
                    title = "Save target-size image" if english else "목표 용량 이미지 저장"
                    extension = ".jpg" if target_format == "JPEG" else ".webp"
                    filename = "target-size" + extension
                    filetypes = [("JPEG", "*.jpg *.jpeg")] if target_format == "JPEG" else [("WebP", "*.webp")]
                path = filedialog.asksaveasfilename(
                    parent=root, title=title, filetypes=filetypes, defaultextension=extension,
                    initialfile=filename, confirmoverwrite=False,
                )
                return {"path": path}
            if target_format:
                path = filedialog.askopenfilename(
                    parent=root, title="Select an image" if english else "이미지 선택",
                    filetypes=[("JPG / PNG / WebP", "*.jpg *.jpeg *.png *.webp")],
                )
                return {"path": path}
            if edit == "watermark-logo":
                return {"path": filedialog.askopenfilename(
                    parent=root, title="Select a PNG logo" if english else "PNG 로고 선택",
                    filetypes=[("PNG", "*.png")],
                )}
            if rotate or split or (edit and edit != "watermark"):
                title = "회전할 PDF 선택" if rotate else "나눌 PDF 선택" if split else "편집할 PDF 선택"
                path = filedialog.askopenfilename(
                    parent=root, title="Select a PDF file" if english else title,
                    filetypes=filetypes,
                )
                return {"path": path}
            title = "Select PDF files" if english else "PDF 파일 선택"
            if photos or stitch_format:
                title = "Select JPG or PNG photos" if english else "JPG·PNG 사진 선택"
                filetypes = [("JPG / PNG", "*.jpg *.jpeg *.png")]
            if privacy:
                title = "Select JPEG or WebP photos" if english else "JPEG·WebP 사진 선택"
                filetypes = [("JPEG / WebP", "*.jpg *.jpeg *.webp")]
            if photo_rotate or photo_crop or edit == "watermark":
                title = "Select JPG, PNG or WebP photos" if english else "JPG·PNG·WebP 사진 선택"
                filetypes = [("JPG / PNG / WebP", "*.jpg *.jpeg *.png *.webp")]
            paths = filedialog.askopenfilenames(
                parent=root, title=title,
                filetypes=filetypes,
            )
            return {"paths": list(paths)}
        finally:
            root.destroy()

    def start_pdf_merge(self, paths: list[str], destination: str) -> dict:
        from .pdf_tools import MAX_FILES, merge_pdfs

        if not isinstance(paths, list) or not 2 <= len(paths) <= MAX_FILES:
            return {"error": "count"}
        if not isinstance(destination, str) or not destination or any(
            not isinstance(path, str) or not path for path in paths
        ):
            return {"error": "path"}
        return self._start_pdf_job(functools.partial(merge_pdfs, paths, destination), destination, len(paths))

    def start_photos_to_pdf(self, paths: list[str], destination: str) -> dict:
        from .pdf_tools import MAX_FILES, photos_to_pdf

        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_FILES:
            return {"error": "photo_count"}
        if any(not isinstance(path, str) or not path for path in [destination, *paths]):
            return {"error": "path"}
        task = functools.partial(photos_to_pdf, paths, destination)
        return self._start_pdf_job(task, destination, len(paths))

    def start_pdf_rotation(self, source: str, destination: str, angle: int, selection: str | None = None) -> dict:
        from .pdf_tools import rotate_pdf

        if any(not isinstance(path, str) or not path for path in (source, destination)):
            return {"error": "path"}
        task = functools.partial(rotate_pdf, source, destination, angle, selection)
        return self._start_pdf_job(task, destination, 1)

    def preview_pdf_split(self, source: str, folder: str, selection: str | None = None) -> dict:
        from .pdf_tools import plan_pdf_split

        if any(not isinstance(path, str) or not path for path in (source, folder)):
            return {"error": "path"}
        task = functools.partial(plan_pdf_split, source, folder, selection)
        return self._start_pdf_job(task, folder, 1, kind="split")

    def start_pdf_split(self, preview_id: str) -> dict:
        from .pdf_tools import split_pdf

        with self._pdf_merge_lock:
            current = self._pdf_plans.get("split")
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(split_pdf, plan)
        return self._start_pdf_job(task, str(plan.folder), len(plan.outputs), kind="split", preview_id=preview_id)

    def preview_pdf_images(self, source: str, folder: str, selection: str | None, fmt: str, scale: int) -> dict:
        if any(not isinstance(path, str) or not path for path in (source, folder)):
            return {"error": "path"}
        task = functools.partial(pdf_tools.plan_pdf_images, source, folder, selection, fmt, scale)
        return self._start_pdf_job(task, folder, 1, kind="render")

    def start_pdf_images(self, preview_id: str) -> dict:
        with self._pdf_merge_lock:
            current = self._pdf_plans.get("render")
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(pdf_tools.render_pdf_images, plan)
        return self._start_pdf_job(task, str(plan.folder), len(plan.outputs), kind="render", preview_id=preview_id)

    def preview_pdf_page_edit(self, source: str, destination: str, operation: str, selection: str) -> dict:
        from .pdf_tools import plan_pdf_page_edit

        if any(not isinstance(path, str) or not path for path in (source, destination)):
            return {"error": "path"}
        task = functools.partial(plan_pdf_page_edit, source, destination, operation, selection)
        return self._start_pdf_job(task, destination, 1, kind="edit")

    def start_pdf_page_edit(self, preview_id: str) -> dict:
        return self._start_pdf_page_plan("edit", preview_id)

    def inspect_pdf_page_order(self, source: str) -> dict:
        if not isinstance(source, str) or not source:
            return {"error": "path"}
        return self._start_pdf_job(functools.partial(pdf_tools.inspect_pdf_page_order, source),
                                   "", 1, kind="order-source")

    def preview_pdf_page_order(self, source_id: str, destination: str, order: list[int]) -> dict:
        if not isinstance(destination, str) or not destination:
            return {"error": "path"}

        def task(cancel, progress):
            with self._pdf_merge_lock:
                current = self._pdf_plans.get("order-source")
                if not current or current[0] != source_id:
                    raise pdf_tools.PdfMergeError("missing")
                document = current[1]
            return pdf_tools.plan_pdf_page_order(document, destination, order, cancel, progress)

        return self._start_pdf_job(task, destination, 1, kind="order")

    def start_pdf_page_order(self, preview_id: str) -> dict:
        return self._start_pdf_page_plan("order", preview_id)

    def start_pdf_compression(self, source: str, destination: str) -> dict:
        if any(not isinstance(path, str) or not path for path in (source, destination)):
            return {"error": "path"}
        task = functools.partial(pdf_tools.compress_pdf, source, destination)
        return self._start_pdf_job(task, destination, 1, kind="compress")

    def preview_pdf_text(self, source: str, selection: str | None = None) -> dict:
        if not isinstance(source, str) or not source:
            return {"error": "path"}
        task = functools.partial(pdf_tools.extract_pdf_text, source, selection)
        return self._start_pdf_job(task, "", pdf_tools.MAX_TEXT_PAGES, kind="text")

    def copy_pdf_text(self, preview_id: str) -> dict:
        with self._pdf_merge_lock:
            if self._pdf_merge_thread is not None and self._pdf_merge_thread.is_alive():
                return {"error": "busy"}
            current = self._pdf_plans.get("text")
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            try:
                plan = current[1]
                plan.revalidate_source()
                _write_path_clipboard(plan.output())
            except pdf_tools.PdfMergeError as exc:
                return {"error": exc.code}
            except OSError:
                return {"error": "text_clipboard"}
            return {"characters": plan.characters}

    def start_pdf_text_save(self, preview_id: str, destination: str) -> dict:
        if not isinstance(destination, str) or not destination:
            return {"error": "path"}
        with self._pdf_merge_lock:
            current = self._pdf_plans.get("text")
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(pdf_tools.save_pdf_text, plan, destination)
        return self._start_pdf_job(task, destination, 1, kind="text-save", preview_id=preview_id, plan_kind="text")

    def clear_pdf_text(self, preview_id: str) -> None:
        with self._pdf_merge_lock:
            current = self._pdf_plans.get("text")
            if current and current[0] == preview_id:
                self._pdf_plans.pop("text")
                if self._pdf_merge_job and self._pdf_merge_job[0]["id"] == preview_id:
                    self._pdf_merge_job[0].pop("text_pages", None)

    def choose_text_encoding_path(self, source: str = "") -> dict:
        import tkinter as tk
        from tkinter import filedialog

        if not isinstance(source, str):
            return {"error": "path"}
        english = self.get_ui_language()["language"] == "en"
        path = Path(source) if source else None
        if path and path.suffix.lower() not in TEXT_ENCODING_SUFFIXES:
            return {"error": "encoding_format"}
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if path:
                suffix = path.suffix
                title = "Save converted text copy" if english else "인코딩 변환 사본 저장"
                value = filedialog.asksaveasfilename(
                    parent=root, title=title, defaultextension=suffix,
                    filetypes=[(suffix[1:].upper(), "*" + suffix)],
                    initialfile=path.stem + "_converted" + suffix, confirmoverwrite=False,
                )
            else:
                title = "Select a text file" if english else "텍스트 파일 선택"
                value = filedialog.askopenfilename(
                    parent=root, title=title, filetypes=[("TXT / CSV / TSV / LOG", "*.txt *.csv *.tsv *.log")],
                )
            return {"path": value}
        finally:
            root.destroy()

    def preview_text_encoding(self, source: str, selected: str, target: str) -> dict:
        if not isinstance(source, str) or not source:
            return {"error": "path"}
        task = functools.partial(plan_text_encoding, source, selected, target)
        return self._start_pdf_job(task, "", 1, kind="encoding")

    def start_text_encoding_save(self, preview_id: str, destination: str) -> dict:
        if not isinstance(destination, str) or not destination:
            return {"error": "path"}
        with self._pdf_merge_lock:
            current = self._pdf_plans.get("encoding")
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(save_text_encoding, plan, destination)
        return self._start_pdf_job(task, destination, 1, kind="encoding-save", preview_id=preview_id,
                                   plan_kind="encoding")

    def clear_text_encoding(self, preview_id: str) -> None:
        with self._pdf_merge_lock:
            current = self._pdf_plans.get("encoding")
            if current and current[0] == preview_id:
                self._pdf_plans.pop("encoding")
                if self._pdf_merge_job and self._pdf_merge_job[0]["id"] == preview_id:
                    self._pdf_merge_job[0].pop("preview", None)

    def start_pdf_password(self, source, destination, operation, password, confirmation, authorized) -> dict:
        if any(not isinstance(path, str) or not path for path in (source, destination)):
            return {"error": "path"}
        if operation not in ("set", "remove"):
            return {"error": "password_format"}
        if operation == "remove" and authorized is not True:
            return {"error": "password_authority"}
        if not isinstance(password, str) or not 1 <= len(password) <= 127:
            return {"error": "password_length"}
        if operation == "set" and password != confirmation:
            return {"error": "password_match"}
        try:
            secret = bytearray(password, "utf-8")
        except UnicodeEncodeError:
            return {"error": "password_length"}
        finally:
            password = confirmation = None
        if len(secret) > 127:
            secret.clear()
            return {"error": "password_length"}

        def task(cancel, progress):
            try:
                return pdf_tools.change_pdf_password(source, destination, operation, secret, cancel, progress)
            finally:
                secret.clear()

        started = False
        try:
            result = self._start_pdf_job(task, destination, 1, kind="password")
            started = "id" in result
            return result
        finally:
            if not started:
                secret.clear()

    def _start_pdf_page_plan(self, kind, preview_id):
        from .pdf_tools import edit_pdf_pages

        with self._pdf_merge_lock:
            current = self._pdf_plans.get(kind)
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(edit_pdf_pages, plan)
        return self._start_pdf_job(task, str(plan.destination), 1, kind=kind, preview_id=preview_id)

    def preview_photo_stitch(self, paths: list[str], destination: str, options: dict) -> dict:
        from .image_converter import MAX_STITCH_PHOTOS, plan_photo_stitch

        if not isinstance(paths, list) or not 2 <= len(paths) <= MAX_STITCH_PHOTOS:
            return {"error": "stitch_count"}
        if any(not isinstance(path, str) or not path for path in [destination, *paths]):
            return {"error": "path"}
        task = functools.partial(plan_photo_stitch, paths, destination, options)
        return self._start_pdf_job(task, destination, len(paths), kind="stitch")

    def start_photo_stitch(self, preview_id: str) -> dict:
        from .image_converter import stitch_photos

        with self._pdf_merge_lock:
            current = self._pdf_plans.get("stitch")
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(stitch_photos, plan)
        return self._start_pdf_job(task, str(plan.destination), len(plan.photos), kind="stitch", preview_id=preview_id)

    def start_fit_image_target(self, source: str, destination: str, options: dict) -> dict:
        from .image_converter import MAX_TARGET_ATTEMPTS, fit_image_to_target

        if any(not isinstance(path, str) or not path for path in (source, destination)):
            return {"error": "target_path"}
        task = functools.partial(fit_image_to_target, source, destination, options)
        return self._start_pdf_job(task, destination, MAX_TARGET_ATTEMPTS, kind="target")

    def choose_privacy_paths(self, save: bool = False) -> dict:
        return self.choose_pdf_paths(save, privacy=True)

    def start_photo_privacy(self, paths: list[str], folder: str, keep_icc: bool) -> dict:
        from .image_converter import MAX_PRIVACY_PHOTOS, remove_photo_metadata

        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PRIVACY_PHOTOS:
            return {"error": "privacy_count"}
        if any(not isinstance(path, str) or not path for path in [folder, *paths]):
            return {"error": "privacy_path"}
        task = functools.partial(remove_photo_metadata, paths, folder, keep_icc)
        return self._start_pdf_job(task, folder, len(paths), kind="privacy")

    def choose_photo_rotation_paths(self, save: bool = False) -> dict:
        return self.choose_pdf_paths(save, photo_rotate=True)

    def preview_photo_rotation(self, paths: list[str], folder: str, angle: int, keep_icc: bool) -> dict:
        if not isinstance(paths, list) or not 1 <= len(paths) <= image_converter.MAX_ROTATE_PHOTOS:
            return {"error": "rotate_count"}
        if any(not isinstance(path, str) or not path for path in [folder, *paths]):
            return {"error": "path"}
        task = functools.partial(image_converter.plan_photo_rotation, paths, folder, angle, keep_icc)
        return self._start_pdf_job(task, folder, len(paths), kind="photo-rotate")

    def start_photo_rotation(self, preview_id: str) -> dict:
        return self._start_photo_transform(preview_id, "photo-rotate", image_converter.rotate_photos)

    def choose_photo_crop_paths(self, save: bool = False) -> dict:
        return self.choose_pdf_paths(save, photo_crop=True)

    def preview_photo_crop(self, paths: list[str], folder: str, ratio: list, anchor: str, keep_icc: bool) -> dict:
        if not isinstance(paths, list) or not 1 <= len(paths) <= image_converter.MAX_ROTATE_PHOTOS:
            return {"error": "crop_count"}
        if any(not isinstance(path, str) or not path for path in [folder, *paths]):
            return {"error": "path"}
        task = functools.partial(image_converter.plan_photo_crop, paths, folder, ratio, anchor, keep_icc)
        return self._start_pdf_job(task, folder, len(paths), kind="photo-crop")

    def start_photo_crop(self, preview_id: str) -> dict:
        return self._start_photo_transform(preview_id, "photo-crop", image_converter.crop_photos)

    def choose_photo_watermark_paths(self, save: bool = False) -> dict:
        return self.choose_pdf_paths(save, edit="watermark")

    def choose_photo_watermark_logo(self) -> dict:
        return self.choose_pdf_paths(edit="watermark-logo")

    def preview_photo_watermark(self, paths: list[str], folder: str, options: dict, keep_icc: bool) -> dict:
        if not isinstance(paths, list) or not 1 <= len(paths) <= image_converter.MAX_ROTATE_PHOTOS:
            return {"error": "watermark_count"}
        if any(not isinstance(path, str) or not path for path in [folder, *paths]):
            return {"error": "path"}
        task = functools.partial(image_converter.plan_photo_watermark, paths, folder, options, keep_icc)
        return self._start_pdf_job(task, folder, len(paths), kind="photo-watermark")

    def start_photo_watermark(self, preview_id: str) -> dict:
        return self._start_photo_transform(preview_id, "photo-watermark", image_converter.watermark_photos)

    def _start_photo_transform(self, preview_id, kind, transform):
        with self._pdf_merge_lock:
            current = self._pdf_plans.get(kind)
            if not current or current[0] != preview_id:
                return {"error": "missing"}
            plan = current[1]
        task = functools.partial(transform, plan)
        return self._start_pdf_job(task, str(plan.folder), len(plan.photos), kind=kind, preview_id=preview_id)

    def choose_file_health_paths(self, folder: bool) -> dict:
        import tkinter as tk
        from tkinter import filedialog

        title = self.get_ui_language()["messages"]["health_folder" if folder else "health_files"]
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            if folder:
                return {"folder": filedialog.askdirectory(parent=root, title=title) or ""}
            paths = filedialog.askopenfilenames(parent=root, title=title)
            if len(paths) > MAX_INSPECTION_INPUTS:
                return {"error": "limit"}
            return {"paths": list(paths)}
        finally:
            root.destroy()

    def start_file_health(self, paths, folder) -> dict:
        if (not isinstance(paths, list) or len(paths) > MAX_INSPECTION_INPUTS
                or any(not isinstance(path, str) or not path for path in paths)
                or not isinstance(folder, str) or not (paths or folder)):
            return {"error": "path"}
        return self._start_pdf_job(functools.partial(inspect_file_health, paths, folder), "",
                                   len(paths), kind="health")

    def reveal_file_health_result(self, job_id: str, index: int) -> dict:
        with self._pdf_merge_lock:
            if not self._pdf_merge_job or self._pdf_merge_job[0]["id"] != job_id:
                return {"success": False}
            rows = self._pdf_merge_job[0].get("rows", [])
            if type(index) is not int or not 0 <= index < len(rows) or rows[index]["status"] == "access":
                return {"success": False}
            value = rows[index]["path"]
        try:
            path = pdf_tools._absolute_path(value)
            info = path.lstat()
            if is_link(info):
                return {"success": False}
            pdf_tools._path_info(path, directory=stat.S_ISDIR(info.st_mode))
            return self._reveal_file_location(str(path), allow_parent=False)
        except (OSError, pdf_tools.PdfMergeError):
            return {"success": False}

    def _start_pdf_job(self, task, destination, total, *, kind=None, preview_id=None, plan_kind=None) -> dict:
        from .pdf_tools import PdfMergeError

        cancel = threading.Event()
        state = {
            "id": uuid.uuid4().hex, "status": "running", "phase": "checking",
            "completed": 0, "total": total, "file": "",
        }

        def progress(phase, completed, file):
            with self._pdf_merge_lock:
                state.update(phase=phase, completed=completed, file=file)

        def run():
            try:
                outcome = task(cancel, progress)
            except PdfMergeError as exc:
                result = {"status": "cancelled" if exc.code == "cancelled" else "failed",
                          "error": exc.code, "file": exc.file}
            except MemoryError:
                error = {"stitch": "stitch_limit", "target": "target_limit", "photo-rotate": "rotate_limit",
                         "photo-crop": "crop_limit", "photo-watermark": "watermark_limit"}.get(kind, "limit")
                result = {"status": "failed", "error": error, "file": ""}
            except Exception:  # noqa: BLE001 - Always leave the bridge job in a terminal state.
                result = {"status": "failed", "error": "io", "file": state["file"]}
            else:
                with self._pdf_merge_lock:
                    if (kind in ("split", "edit", "stitch", "order-source", "order", "photo-rotate", "photo-crop",
                                 "photo-watermark", "render", "text", "encoding")
                            and preview_id is None):
                        if cancel.is_set():
                            state.update(status="cancelled", error="cancelled")
                        elif kind == "text" and not outcome.characters:
                            state.update(outcome.review(), status="empty")
                        else:
                            self._pdf_plans[kind] = (state["id"], outcome)
                            state.update(outcome.review(), status="preview")
                    elif kind in ("split", "privacy", "photo-rotate", "photo-crop", "photo-watermark",
                                  "compress", "render", "password", "text-save", "encoding-save", "health"):
                        state.update(outcome)
                    elif kind in ("stitch", "target"):
                        state.update(outcome, status="done", file="")
                    else:
                        state.update(status="done", pages=outcome, path=destination, file="")
                return
            with self._pdf_merge_lock:
                state.update(result)

        with self._pdf_merge_lock:
            if self._pdf_merge_thread is not None and self._pdf_merge_thread.is_alive():
                return {"error": "busy"}
            if preview_id is not None and self._pdf_plans.get(plan_kind or kind, (None,))[0] != preview_id:
                return {"error": "missing"}
            # Let a pending native call or plaintext cleanup finish after window closure.
            thread = threading.Thread(target=run, name="pdf-job",
                                      daemon=False if kind in ("render", "password", "text-save", "encoding-save") else None)
            try:
                thread.start()
            except RuntimeError:
                return {"error": "io"}
            if kind is not None:
                self._pdf_plans.pop(kind, None)
            if kind == "order-source":
                self._pdf_plans.pop("order", None)
            self._pdf_merge_job = (state, cancel)
            self._pdf_merge_thread = thread
        return {"id": state["id"]}

    def get_pdf_merge(self, job_id: str) -> dict:
        with self._pdf_merge_lock:
            if not self._pdf_merge_job or self._pdf_merge_job[0]["id"] != job_id:
                return {"error": "missing"}
            state, cancel = self._pdf_merge_job
            result = state.copy()
            if result["status"] == "running" and cancel.is_set():
                result["status"] = "cancelling"
            return result

    def cancel_pdf_merge(self, job_id: str) -> dict:
        with self._pdf_merge_lock:
            if not self._pdf_merge_job or self._pdf_merge_job[0]["id"] != job_id:
                return {"error": "missing"}
            state, cancel = self._pdf_merge_job
            if state["status"] == "running":
                cancel.set()
            return {"success": True}

    def _stop_pdf_merge(self) -> None:
        with self._pdf_merge_lock:
            self._pdf_plans.pop("text", None)
            self._pdf_plans.pop("encoding", None)
            if self._pdf_merge_job:
                self._pdf_merge_job[1].set()
                self._pdf_merge_job[0].pop("text_pages", None)
                self._pdf_merge_job[0].pop("preview", None)

    def get_dashboard_summary(self) -> Dict[str, Any]:
        """Return dashboard statistics."""
        if not self._scan_result:
            return {
                "safe_size": "0 B", "safe_count": 0,
                "review_size": "0 B", "review_count": 0,
                "large_size": "0 B",
            }
        dash = getattr(self._scan_result, "dashboard_v2", {})
        s = dash.get("safe", {})
        r = dash.get("review", {})
        a = dash.get("analysis", {})
        return {
            "safe_size": human_size(s.get("size", 0)),
            "safe_count": s.get("count", 0),
            "review_size": human_size(r.get("net_saving", 0)),
            "review_count": r.get("count", 0),
            "large_size": human_size(a.get("size", 0)),
        }

    # -------------------------------------------------------------
    # 1. Disk & File Cleaner (core.py)
    # -------------------------------------------------------------
    def start_scan(self, folder_path: str) -> bool:
        """Start real scan in background thread."""
        if self._busy:
            return False

        self._busy = True
        self._cancel_token.clear()
        self._scan_result = None
        self._scan_id = uuid.uuid4().hex
        self._last_progress = {
            "busy": True,
            "stage": "파일 분석 준비 중...",
            "current_path": folder_path,
            "files": 0,
            "dirs": 0,
            "candidates": 0,
            "bytes": "0 B",
            "cancelled": False,
            "error": "",
        }

        def progress_handler(payload):
            is_cancelling = self._cancel_token.is_set()
            self._last_progress = {
                "busy": True,
                "stage": "검사 취소 처리 중..." if is_cancelling else payload.get("phase", "scan"),
                "current_path": str(payload.get("path", ""))[-90:],
                "files": payload.get("files", 0),
                "dirs": payload.get("folders", 0),
                "candidates": payload.get("candidates", 0),
                "bytes": human_size(payload.get("bytes", 0)),
                "cancelled": is_cancelling,
                "error": "",
            }

        def work():
            try:
                if self._cancel_token.is_set():
                    return
                root_p = Path(folder_path)
                context = SystemContext.collect()
                if self._cancel_token.is_set():
                    return
                res = scan(
                    root_p,
                    self._cancel_token,
                    progress_handler,
                    system_context=context,
                )
                self._scan_result = res
                if res:
                    self._last_progress["files"] = getattr(res, "files_seen", 0)
                    self._last_progress["dirs"] = getattr(res, "folders_seen", 0)
                    self._last_progress["candidates"] = len(res.candidates)
                    self._last_progress["bytes"] = human_size(sum(c.size for c in res.candidates))
                    self._last_progress["stage"] = "검사 완료"
            except Exception as e:
                self._scan_result = None
                self._last_progress["error"] = str(e)
            finally:
                self._busy = False
                self._last_progress["busy"] = False
                self._last_progress["cancelled"] = self._cancel_token.is_set()
                if self._cancel_token.is_set():
                    self._last_progress["stage"] = "검사 취소됨"

        self._scan_thread = threading.Thread(target=work, daemon=True)
        self._scan_thread.start()
        return True

    def cancel_scan(self) -> bool:
        """Signal cancel."""
        self._cancel_token.set()
        self._last_progress["cancelled"] = True
        self._last_progress["stage"] = "검사 취소 처리 중..."
        return True

    def get_scan_progress(self) -> Dict[str, Any]:
        """Poll progress."""
        return self._last_progress

    def start_file_search(self, folder_path: str, options: dict) -> dict:
        try:
            root = _protection_path(folder_path)
            match, recursive = _file_search_match(options)
        except (TypeError, ValueError, OSError, SafetyError) as exc:
            return {"error": str(exc)}
        return self._start_file_job(root, match, recursive, kind="search")

    def start_file_versions(self, folder_path: str, recursive: bool = False) -> dict:
        try:
            root = _protection_path(folder_path)
            match, recursive = _file_search_match({"recursive": recursive})
        except (TypeError, ValueError, OSError, SafetyError) as exc:
            return {"error": str(exc)}
        return self._start_file_job(root, match, recursive, kind="versions")

    def start_related_documents(self, folder_path: str, recursive: bool = False) -> dict:
        try:
            root = _protection_path(folder_path)
            _, recursive = _file_search_match({"recursive": recursive})
        except (TypeError, ValueError, OSError, SafetyError) as exc:
            return {"error": str(exc)}
        return self._start_file_job(root, None, recursive, kind="documents")

    def _start_file_job(self, root, match, recursive, *, kind: str) -> dict:
        search_id = uuid.uuid4().hex
        cancel = threading.Event()
        slot, label = _FILE_JOBS[kind]
        job = {"id": search_id, "root": root, "cancel": cancel, "result": None, "progress": {"phase": "searching"}}
        if kind == "search":
            job.update(preview=[], preview_ready=threading.Event(), finished=threading.Event())
        tool_input_stats = {}

        def match_with_preview(path, info):
            if not match(path, info):
                return False
            if path.suffix.lower() in _SEARCH_TOOL_SUFFIXES:
                try:
                    # Windows DirEntry.stat() leaves the file ID unset.
                    current = path.lstat()
                    if fingerprint(current)[2:] == fingerprint(info)[2:]:
                        tool_input_stats[path] = current
                except OSError:
                    pass  # Listing stays intact. Transfers require a verified search-time ID.
            # The search engine checks protection before evaluating the match.
            if len(job["preview"]) < 20:
                with self._file_search_lock:
                    job["preview"].append((path, info))
                    if len(job["preview"]) == 1:
                        job["preview_ready"].set()
            return True

        def update_progress(value):
            with self._file_search_lock:
                job["progress"] = value

        def work():
            result = FileSearch(recursive, status="failed")
            result.record_error(root, RuntimeError("검색 중 예기치 않은 오류가 발생했습니다."))
            analysis = None
            try:
                if kind == "documents":
                    found = _find_document_candidates(root, recursive, cancel, update_progress)
                    analysis = {"candidate_count": len(found.matches) + (found.status == "limit")}
                else:
                    found = search_files(root, match_with_preview if kind == "search" else match, recursive, cancel)
                if tool_input_stats:
                    for index, (path, info) in enumerate(found.matches):
                        if path in tool_input_stats:
                            found.matches[index] = (path, tool_input_stats[path])
                try:
                    if found.status in {"completed", "partial"}:
                        if kind == "versions":
                            update_progress({"phase": "grouping"})
                            analysis = _analyse_file_versions(root, found, cancel, update_progress)
                        elif kind == "documents":
                            analysis = _group_related_documents(found, cancel, update_progress)
                except ScanCancelled:
                    found.status = "cancelled"
                result = found
            finally:
                if kind != "search":
                    result.matches.clear()
                with self._file_search_lock:
                    if cancel.is_set() and result.status != "failed":
                        result.status = "cancelled"
                    if result.status not in {"completed", "partial", "limit"}:
                        analysis = {"candidate_count": analysis["candidate_count"]} if kind == "documents" and analysis else None
                    job["analysis"] = analysis
                    job["result"] = result
                    if kind == "search":
                        job["preview"].clear()
                        job["preview_ready"].set()
                        job["finished"].set()

        with self._file_search_lock:
            current = getattr(self, slot)
            if current and current["result"] is None:
                return {"error": f"{label}이 이미 진행 중입니다."}
            if kind == "search":
                try:
                    job["filter_protection"] = protected_folders()
                except SafetyError:
                    job["filter_protection"] = None
                job["filtered"] = None
            setattr(self, slot, job)
            try:
                threading.Thread(target=work, daemon=True).start()
            except RuntimeError as exc:
                setattr(self, slot, current)
                return {"error": f"{label}을 시작할 수 없습니다: {exc}"}
        return {"search_id": search_id}

    def cancel_file_search(self, search_id: str) -> dict:
        return self._cancel_file_job(search_id, kind="search")

    def cancel_file_versions(self, search_id: str) -> dict:
        return self._cancel_file_job(search_id, kind="versions")

    def cancel_related_documents(self, search_id: str) -> dict:
        return self._cancel_file_job(search_id, kind="documents")

    def _cancel_file_job(self, search_id: str, *, kind: str) -> dict:
        with self._file_search_lock:
            job = getattr(self, _FILE_JOBS[kind][0])
            if not job or job["id"] != search_id:
                return {"error": "현재 검색을 찾을 수 없습니다."}
            if kind == "search":
                self._invalidate_file_search_filter(job)
            if job["result"] is None:
                job["cancel"].set()
        return {"success": True}

    @staticmethod
    def _invalidate_file_search_filter(job) -> None:
        job["filter_protection"] = job["filtered"] = None

    def invalidate_file_search_filter(self, search_id: str) -> None:
        with self._file_search_lock:
            job = self._file_search_job
            if job and job["id"] == search_id:
                self._invalidate_file_search_filter(job)

    def _file_search_filter_is_current(self, job) -> bool:
        if job["filter_protection"] is not None:
            try:
                if protected_folders() == job["filter_protection"]:
                    return True
            except SafetyError:
                pass
            self._invalidate_file_search_filter(job)
        return False

    def filter_file_search(self, search_id: str, folder_path: str, options: dict) -> dict:
        try:
            root = _protection_path(folder_path)
            match, recursive = _file_search_match(options)
        except (TypeError, ValueError, OSError, SafetyError) as exc:
            return {"error": str(exc)}
        with self._file_search_lock:
            job = self._file_search_job
            if job and job["id"] == search_id:
                result = job["result"]
                if root != job["root"] or (result is not None and recursive != result.recursive):
                    self._invalidate_file_search_filter(job)
                if result is not None and result.status == "completed" and self._file_search_filter_is_current(job):
                    matches, source_ids = [], []
                    for source_id, row in enumerate(result.matches):
                        if match(*row):
                            matches.append(row)
                            source_ids.append(source_id)
                    filtered = FileSearch(recursive, matches=matches, total_bytes=sum(info.st_size for _, info in matches),
                                          protected_count=result.protected_count)
                    view_id = uuid.uuid4().hex
                    job["filtered"] = {"id": view_id, "result": filtered, "source_ids": source_ids}
                    return self._file_search_page(filtered, 0, filtered_id=view_id, source_ids=source_ids)
        return {"error": "결과 내 검색을 사용하려면 새 검색을 완료하세요.", "invalidated": True}

    def _file_search_result_for_view(self, job, view_id):
        if job:
            if job["id"] == view_id:
                return job["result"]
            filtered = job["filtered"]
            if filtered and filtered["id"] == view_id and self._file_search_filter_is_current(job):
                return filtered["result"]
        return None

    def get_file_versions(self, search_id: str, page: int = 0) -> dict:
        with self._file_search_lock:
            job = self._file_version_job
            if not job or job["id"] != search_id:
                return {"error": "현재 파일 버전 계보 분석을 찾을 수 없습니다."}
            result = job["result"]
            if result is None:
                status = "cancelling" if job["cancel"].is_set() else "running"
                return {"status": status, **job["progress"]}
            data = job["analysis"]
        rows = data["rows"] if data else []
        page_size = 100
        pages = max(1, (len(rows) + page_size - 1) // page_size)
        if type(page) is not int or not 0 <= page < pages:
            return {"error": "파일 버전 결과 페이지가 올바르지 않습니다."}
        offset = page * page_size
        return {
            "status": result.status, "count": len(rows), "page": page, "pages": pages,
            "protected_count": result.protected_count, "error_count": result.error_count, "errors": result.errors,
            "group_count": data["group_count"] if data else 0,
            "duplicate_sets": data["duplicate_sets"] if data else 0,
            "counts": data["counts"] if data else dict.fromkeys(("duplicate", "related", "unverified"), 0),
            "rows": [
                {**row, "modified": _search_display_time(row["modified_ns"])}
                for row in rows[offset:offset + page_size]
            ],
        }

    def get_related_documents(self, search_id: str, page: int = 0) -> dict:
        with self._file_search_lock:
            job = self._related_document_job
            if not job or job["id"] != search_id:
                return {"error": "현재 관련 문서 추천 작업을 찾을 수 없습니다."}
            result = job["result"]
            if result is None:
                status = "cancelling" if job["cancel"].is_set() else "running"
                return {"status": status, "candidate_count": 0, **job["progress"]}
            data = job["analysis"] or {}
        ends = data.get("ends", ())
        count = ends[-1] if ends else 0
        pages = max(1, (count + 99) // 100)
        if type(page) is not int or not 0 <= page < pages:
            return {"error": "관련 문서 결과 페이지가 올바르지 않습니다."}
        return {
            "status": result.status, "count": count, "page": page, "pages": pages,
            "group_count": len(ends), "candidate_count": data.get("candidate_count", 0),
            "document_count": data.get("document_count", 0), "limit": _RELATED_DOCUMENT_LIMIT,
            "protected_count": result.protected_count, "error_count": result.error_count, "errors": result.errors,
            "rows": _related_document_page(data, page * 100, count) if count else [],
        }

    def get_file_search(self, search_id: str, page: int = 0, wait_for: str = "") -> dict:
        if page == 0 and wait_for in ("preview", "finish"):
            with self._file_search_lock:
                current = self._file_search_job
                if not current or current["id"] != search_id:
                    return {"error": "현재 검색을 찾을 수 없습니다."}
                event = current["preview_ready" if wait_for == "preview" else "finished"]
            event.wait(0.5)
        with self._file_search_lock:
            job = self._file_search_job
            if not job:
                return {"error": "현재 검색을 찾을 수 없습니다."}
            if job["id"] != search_id:
                filtered = self._file_search_result_for_view(job, search_id)
                if filtered is None:
                    return {"error": "이전 완료 목록을 사용할 수 없습니다. 새 검색을 실행하세요.", "invalidated": True}
                return self._file_search_page(filtered, page, filtered_id=search_id,
                                              source_ids=job["filtered"]["source_ids"])
            result = job["result"]
            if result is None:
                if job["cancel"].is_set():
                    return {"status": "cancelling"}
                if page == 0 and wait_for == "preview" and job["preview"]:
                    return {"status": "running", "preview_rows": [
                        {"name": path.name, "path": str(path), "size_bytes": str(info.st_size)}
                        for path, info in job["preview"]
                    ]}
                return {"status": "running"}
            can_filter = result.status == "completed" and job["filter_protection"] is not None
        return self._file_search_page(result, page, can_filter=can_filter)

    @staticmethod
    def _file_search_page(result, page, *, filtered_id=None, can_filter=False, source_ids=None):
        page_size = 100
        count = len(result.matches)
        pages = max(1, (count + page_size - 1) // page_size)
        if type(page) is not int or not 0 <= page < pages:
            return {"error": "검색 결과 페이지가 올바르지 않습니다."}
        offset = page * page_size
        return {
            "status": result.status, "count": count, "total_bytes": str(result.total_bytes),
            "filtered_id": filtered_id, "can_filter": can_filter,
            "protected_count": result.protected_count, "error_count": result.error_count,
            "errors": result.errors, "page": page, "pages": pages,
            "rows": [
                {"id": index, "selection_id": index if source_ids is None else source_ids[index],
                 "name": path.name, "path": str(path), "size_bytes": str(info.st_size),
                 "created": _search_display_time(getattr(info, "st_birthtime_ns", info.st_ctime_ns)),
                 "modified": _search_display_time(info.st_mtime_ns)}
                for index, (path, info) in enumerate(result.matches[offset:offset + page_size], offset)
            ],
        }

    def open_file_search_result(self, search_id: str, index: int, action: str) -> dict:
        with self._file_search_lock:
            job = self._file_search_job
            result = self._file_search_result_for_view(job, search_id)
            if (result is None or type(index) is not int or not 0 <= index < len(result.matches)
                    or action not in ("open", "reveal", "parent")):
                return {"success": False, "error": "유효한 검색 결과를 선택하세요."}
            path, saved = result.matches[index]
            root = job["root"]
        try:
            info = path.lstat()
            check_search_location(Policy(root), path, info)
            if (not stat.S_ISREG(info.st_mode) or info.st_size != saved.st_size or info.st_mtime_ns != saved.st_mtime_ns
                    or getattr(info, "st_birthtime_ns", info.st_ctime_ns) != getattr(saved, "st_birthtime_ns", saved.st_ctime_ns)):
                raise SafetyError("검색 이후 파일 상태가 변경되었습니다. 다시 검색하세요.")
        except FileNotFoundError:
            return {"success": False, "error": f"검색한 파일이 더 이상 존재하지 않습니다: {path}"}
        except (OSError, SafetyError, ValueError) as exc:
            return {"success": False, "error": f"검색 결과에 접근할 수 없습니다: {exc}"}
        if action == "open":
            if path.suffix.casefold() in {".lnk", ".url", ".website", ".scf", ".application", ".appref-ms"}:
                return {"success": False, "blocked": True,
                        "error": "바로가기와 실행 연결 파일은 직접 열 수 없습니다. 위치 확인을 사용하세요."}
            return self._open_file_safely(str(path))
        if action == "parent":
            return self._reveal_file_location(str(path.parent), allow_parent=False)
        return self._reveal_file_location(str(path), allow_parent=False)

    def prepare_search_tool_inputs(self, search_id: str, view_id: str, ids: list[int],
                                   target: str, existing: list[str], action: str) -> dict:
        """Resolve the selected search IDs in click order and prepare a tool input list."""
        if (not isinstance(target, str) or target not in _SEARCH_TOOL_INPUTS
                or action not in ("add", "replace") or not isinstance(existing, list)
                or not all(isinstance(value, str) for value in existing)
                or not isinstance(ids, list) or not ids or any(type(value) is not int for value in ids)):
            return {"error": "selection"}
        formats, minimum, maximum = _SEARCH_TOOL_INPUTS[target]
        with self._file_search_lock:
            job = self._file_search_job
            if not job or job["id"] != search_id or self._file_search_result_for_view(job, view_id) is None:
                return {"error": "expired"}
            result = job["result"]
            if result.status not in ("completed", "partial", "cancelled") or any(
                    not 0 <= value < len(result.matches) for value in ids):
                return {"error": "selection"}
        with self._pdf_merge_lock:
            if self._pdf_merge_thread is not None and self._pdf_merge_thread.is_alive():
                return {"error": "busy"}

        kept, pending, identities = [], [], set()
        excluded = Counter()
        try:
            if action == "add":
                if len(existing) > maximum:
                    return {"error": "existing"}
                for value in existing:
                    identity, evidence = _search_tool_input(value, formats)
                    if identity in identities:
                        return {"error": "existing"}
                    identities.add(identity)
                    kept.append((value, evidence))
        except (OSError, pdf_tools.PdfMergeError):
            return {"error": "existing"}

        for index in ids:
            path, saved = result.matches[index]
            if path.suffix.lower() not in formats:
                excluded["format"] += 1
                continue
            try:
                identity, evidence = _search_tool_input(str(path), formats, saved)
            except pdf_tools.PdfMergeError as exc:
                reason = "missing" if isinstance(exc.__cause__, (FileNotFoundError, NotADirectoryError)) else exc.code
                excluded[reason] += 1
                continue
            except (FileNotFoundError, NotADirectoryError):
                excluded["missing"] += 1
                continue
            except OSError:
                excluded["io"] += 1
                continue
            if identity in identities:
                excluded["duplicate"] += 1
            elif len(kept) + len(pending) >= maximum:
                excluded["limit"] += 1
            else:
                identities.add(identity)
                pending.append((str(path), evidence))

        paths = []
        for value, expected in (*kept, *pending):
            try:
                if fingerprint(pdf_tools._path_info(Path(value))) != expected:
                    raise pdf_tools.PdfMergeError("changed")
            except pdf_tools.PdfMergeError as exc:
                if len(paths) < len(kept):
                    return {"error": "existing"}
                excluded[exc.code] += 1
                continue
            paths.append(value)
        with self._file_search_lock:
            if job is not self._file_search_job or self._file_search_result_for_view(job, view_id) is None:
                return {"error": "expired"}
        with self._pdf_merge_lock:
            if self._pdf_merge_thread is not None and self._pdf_merge_thread.is_alive():
                return {"error": "busy"}
        transferred = len(paths) - len(kept)
        outcome = {"excluded": dict(excluded), "transferred": transferred, "minimum": minimum, "maximum": maximum}
        if not transferred or len(paths) < minimum:
            if transferred:
                outcome["excluded"]["minimum"] = transferred
            return {**outcome, "transferred": 0, "error": "minimum" if transferred else "empty"}
        return {**outcome, "paths": paths}

    def _select_listing_rows(self, source: str, result_id: str, ids: list | None, stable_ids=False):
        if not isinstance(result_id, str) or not result_id:
            raise SafetyError("먼저 검색 또는 검사를 완료하세요.")
        if source == "search":
            with self._file_search_lock:
                job = self._file_search_job
                result = self._file_search_result_for_view(job, result_id)
                if result is None or result.status == "failed":
                    raise SafetyError("현재 검색 결과를 찾을 수 없습니다.")
                filtered_ids = job["filtered"]["source_ids"] if stable_ids and result_id != job["id"] else None
            rows = enumerate(result.matches) if filtered_ids is None else zip(filtered_ids, result.matches, strict=True)
            status = {"completed": "완료", "partial": "부분 완료", "cancelled": "취소"}[result.status]
        elif source == "cleaner":
            result = self._scan_result
            if (self._busy or self._cancel_token.is_set() or result is None or result.cancelled
                    or result_id != self._scan_id):
                raise SafetyError("현재 정리 검사 결과를 찾을 수 없습니다.")
            rows = ((str(item.path), (item.path, item)) for items in (result.candidates, result.protected) for item in items)
            status = "부분 완료" if result.skipped else "완료"
        else:
            raise SafetyError("결과 목록 유형을 확인하세요.")
        requested = None
        if ids is not None:
            token_type = int if source == "search" else str
            if not isinstance(ids, list) or not ids or any(type(token) is not token_type for token in ids):
                raise SafetyError("결과에서 파일을 선택하세요.")
            requested = set(ids)
        selected = {}
        for token, row in rows:
            if requested is None or token in requested:
                selected.setdefault(token, row)
        if (requested is not None and requested != selected.keys()
                and not (source == "search" and filtered_ids is not None)):
            raise SafetyError("현재 목록에 없는 선택 항목이 있습니다.")
        if not selected:
            raise SafetyError("처리할 결과가 없습니다.")
        return tuple(selected.values()), status

    def copy_listing_paths(self, source: str, result_id: str, ids: list | None, stable_ids=False) -> dict:
        try:
            rows, _ = self._select_listing_rows(source, result_id, ids, stable_ids)
            _write_path_clipboard("\r\n".join(str(path) for path, _ in rows))
            return {"success": True, "count": len(rows)}
        except (SafetyError, OSError, UnicodeError) as exc:
            return {"success": False, "error": f"경로 복사 실패: {exc}"}

    def open_listing_parent(self, source: str, result_id: str, item_id) -> dict:
        try:
            rows, _ = self._select_listing_rows(source, result_id, [item_id])
            parent = _validate_folder_shortcut(str(rows[0][0].parent))
            return self._reveal_file_location(str(parent), allow_parent=False)
        except (SafetyError, OSError, ValueError) as exc:
            return {"success": False, "error": f"상위 폴더 열기 실패: {exc}"}

    def export_listing(self, source: str, result_id: str, ids: list | None, file_format: str, stable_ids=False) -> dict:
        if file_format not in ("csv", "txt"):
            return {"saved": False, "error": "TXT 또는 CSV를 선택하세요."}
        try:
            rows, status = self._select_listing_rows(source, result_id, ids, stable_ids)
            destination = _choose_result_export(file_format)
            if not destination:
                return {"saved": False, "cancelled": True}
            self._select_listing_rows(source, result_id, ids, stable_ids)
            path = _protection_path(destination)
            if path.suffix.lower() != f".{file_format}":
                raise SafetyError(f"저장 파일의 확장자는 .{file_format}여야 합니다.")
            path = _validate_folder_shortcut(str(path.parent)) / path.name
            headers = ["파일명", "전체 경로", "크기 (B)", "생성일", "수정일", "검색 상태", "정리 상태"]

            def values():
                for file_path, info in rows:
                    if source == "search":
                        created = _search_display_time(getattr(info, "st_birthtime_ns", info.st_ctime_ns))
                        modified = _search_display_time(info.st_mtime_ns)
                        yield [file_path.name, str(file_path), info.st_size, created, modified, status, ""]
                    else:
                        modified = _search_display_time(int(info.modified * 1_000_000_000)) if info.modified else ""
                        yield [file_path.name, str(file_path), info.size, "", modified, status, info.status_v2 or info.safety]

            converted = export_result_rows(path, headers, values(), file_format)
            return {"saved": True, "path": str(path), "count": len(rows), "converted": converted, "status": status}
        except FileExistsError:
            return {"saved": False, "error": "기존 파일을 덮어쓰지 않습니다. 새로운 파일명을 선택하세요."}
        except (SafetyError, OSError, ValueError, RuntimeError) as exc:
            return {"saved": False, "error": f"목록 저장 실패: {exc}"}

    def get_extension_usage(self) -> dict:
        result = self._scan_result
        if self._busy or self._cancel_token.is_set() or result is None or result.cancelled:
            return {"available": False}

        usage = result.extension_usage
        ranked = sorted(
            ((ext, size, count) for ext, (size, count) in usage.items() if ext),
            key=lambda item: (-item[1], -item[2], item[0]),
        )
        rows = ranked[:8]
        if ranked[8:]:
            rows.append(("기타 확장자", sum(row[1] for row in ranked[8:]), sum(row[2] for row in ranked[8:])))
        if "" in usage:
            rows.append(("확장자 없음", *usage[""]))
        types: dict[str, tuple[int, int]] = {}
        for extension, (size, count) in usage.items():
            label = get_category_for_ext(extension) if extension else "확장자 없음"
            subtotal, files = types.get(label, (0, 0))
            types[label] = subtotal + size, files + count
        return {
            "available": True,
            "root": str(result.root),
            "total_bytes": sum(size for size, _ in usage.values()),
            "total_files": result.files_seen,
            "types": [
                {"label": label, "bytes": size, "files": count}
                for label, (size, count) in sorted(types.items(), key=lambda item: (-item[1][0], item[0]))
            ],
            "rows": [
                {"label": label, "bytes": size, "files": count} for label, size, count in rows
            ],
        }

    def get_folder_treemap(self, folder_path: str = "", scan_id: str = "") -> dict:
        result = self._scan_result
        current_id = self._scan_id
        if (self._busy or self._cancel_token.is_set() or result is None or result.cancelled
                or (scan_id and scan_id != current_id)):
            return {"available": False}

        folder = Path(folder_path) if folder_path else result.root
        usage = None
        children = []
        for entry in result.folders:
            if entry.path == folder:
                usage = entry
            elif entry.path.parent == folder:
                children.append(entry)
        if usage is None or result is not self._scan_result or current_id != self._scan_id:
            return {"available": False}

        def describe(entry):
            return {
                "path": str(entry.path),
                "label": entry.path.name or str(entry.path),
                "bytes": entry.size,
                "incomplete": entry.incomplete,
                "protection_reason": entry.protection_reason or usage.protection_reason,
            }

        # FolderUsage already includes its descendants. Partition only immediate children.
        measured = [entry for entry in children if entry.size]
        other = measured[12:]
        blocks = [describe(entry) for entry in measured[:12]]
        if other:
            blocks.append({"kind": "other", "label": "기타 하위 폴더",
                           "bytes": sum(entry.size for entry in other),
                           "incomplete": any(entry.incomplete for entry in other)})
        blocks.append({"kind": "direct", "label": "직접 포함 파일",
                       "bytes": usage.size - sum(entry.size for entry in children),
                       "incomplete": usage.direct_incomplete})
        return {
            "available": True, "scan_id": current_id, "folder": describe(usage),
            "parent": str(folder.parent) if folder != result.root else None,
            "blocks": blocks, "other": [describe(entry) for entry in other],
            "unmapped": [describe(entry) for entry in children if not entry.size],
        }

    def reveal_treemap_folder(self, folder_path: str, scan_id: str) -> dict:
        if not scan_id or not folder_path:
            return {"success": False, "error": "분석한 폴더를 선택하세요."}
        data = self.get_folder_treemap(folder_path, scan_id)
        if not data["available"]:
            return {"success": False, "error": "현재 분석 범위의 폴더를 선택하세요."}
        path = Path(data["folder"]["path"])
        try:
            for ancestor in (path, *path.parents):
                st = ancestor.lstat()
                if is_link(st) or not stat.S_ISDIR(st.st_mode):
                    return {"success": False, "error": "폴더 위치가 변경되었습니다. 다시 검사하세요."}
        except OSError as exc:
            return {"success": False, "error": f"폴더 위치를 확인할 수 없습니다. {exc}"}
        return self._reveal_file_location(str(path))

    def get_scan_results(self) -> Dict[str, Any]:
        """Return formatted scan results."""
        result_id = self._scan_id
        res = self._scan_result
        if not res:
            return {
                "candidates": [],
                "error": self._last_progress.get("error", ""),
                "files_seen": self._last_progress.get("files", 0),
                "folders_seen": self._last_progress.get("dirs", 0),
                "safe_count": 0, "safe_size": "0 B",
                "review_count": 0, "review_size": "0 B",
                "analysis_count": 0, "analysis_size": "0 B",
                "protected_count": 0, "protected_size": "0 B",
            }

        dash = getattr(res, "dashboard_v2", {})
        s = dash.get("safe", {})
        r = dash.get("review", {})
        a = dash.get("analysis", {})
        p = dash.get("protected", {})
        temporary_categories = {"캐시", "임시파일", "로그 (검토)", "백업 (검토)"}

        items = []
        for c in res.candidates:
            is_cloud = is_cloud_sync_path(c.path)
            safety_code = (
                "SAFE" if c.safety in (SAFE, "SAFE")
                else "POLICY" if c.safety in (POLICY, "POLICY")
                else "PROTECTED" if c.safety in (PROTECTED, "PROTECTED")
                else "REVIEW"
            )
            is_directory = False
            try:
                is_directory = c.path.is_dir()
            except Exception:
                pass
            items.append({
                "name": c.path.name,
                "path": str(c.path),
                "size": c.size,
                "size_str": human_size(c.size),
                "status_v2": c.status_v2,
                "safety": safety_code,
                "is_temporary_or_remnant": c.category in temporary_categories,
                "is_dir": is_directory,
                "recommendation": c.recommendation,
                "role_desc": c.role_desc or "일반 파일",
                "app_hint": c.app_hint or "시스템 및 공용 데이터",
                "impact_desc": c.impact_desc or "정리 시 영향 없음 (휴지통 복원 가능)",
                "recommendation_reason": c.recommendation_reason or c.evidence or "안전 분석 규칙에 따른 권장",
                "is_cloud_sync": is_cloud,
                "protection_reason": get_cloud_protection_reason(c.path) if is_cloud else "",
            })

        # Include protected items so users can inspect protected files and policies
        prot_list = getattr(res, "protected", [])
        for c in prot_list[:2000]:
            is_cloud = is_cloud_sync_path(c.path)
            is_directory = False
            try:
                is_directory = c.path.is_dir()
            except Exception:
                pass
            classification = classify(c.path, is_directory)
            items.append({
                "name": c.path.name,
                "path": str(c.path),
                "size": c.size,
                "size_str": human_size(c.size),
                "status_v2": c.status_v2 or "보호 파일",
                "safety": "PROTECTED",
                "is_temporary_or_remnant": c.category in temporary_categories or (
                    classification is not None and classification[0] in temporary_categories
                ),
                "is_dir": is_directory,
                "recommendation": c.recommendation or "보호 (정리 불가)",
                "role_desc": c.role_desc or "시스템 및 소스코드 보호 파일",
                "app_hint": c.app_hint or "시스템 / 개발 / 클라우드",
                "impact_desc": c.impact_desc or "데이터 안전을 위해 영구 보호됩니다.",
                "recommendation_reason": c.recommendation_reason or c.reason or "보호 규칙 적용",
                "is_cloud_sync": is_cloud,
                "protection_reason": get_cloud_protection_reason(c.path) if is_cloud else "",
            })

        cleanable_count = s.get("count", 0) + r.get("count", 0)
        cleanable_size = human_size(s.get("size", 0) + r.get("net_saving", 0))

        return {
            "result_id": result_id if not (self._busy or self._cancel_token.is_set() or res.cancelled
                                           or res is not self._scan_result or result_id != self._scan_id) else None,
            "files_seen": getattr(res, "files_seen", len(items)),
            "folders_seen": getattr(res, "folders_seen", 0),
            "safe_size": human_size(s.get("size", 0)),
            "safe_count": s.get("count", 0),
            "review_size": human_size(r.get("net_saving", 0)),
            "review_count": r.get("count", 0),
            "analysis_size": human_size(a.get("size", 0)),
            "analysis_count": a.get("count", 0),
            "protected_size": human_size(p.get("size", 0)),
            "protected_count": p.get("count", 0),
            "cleanable_count": cleanable_count,
            "cleanable_size": cleanable_size,
            "candidates": items,
        }

    def simulate_recycle_plan(self, paths: List[str]) -> Dict[str, Any]:
        """Dry-run simulation of recycling candidates without touching any files.

        Registers an immutable server-side plan snapshot (plan_id) with (size, mtime_ns)
        so actual execution can enforce exact approval scope and detect post-scan edits.
        """
        reclaimable = []
        blocked_items = []
        snapshots: Dict[str, Tuple[int, int]] = {}
        total_bytes = 0

        for p_str in paths:
            is_safe, reason = revalidate_target_file(p_str)
            try:
                st = os.lstat(os.path.abspath(p_str))
                sz = st.st_size
                mtime_ns = st.st_mtime_ns
            except OSError:
                sz = 0
                mtime_ns = 0

            if is_safe:
                reclaimable.append({
                    "path": p_str,
                    "name": os.path.basename(p_str),
                    "size": sz,
                    "size_str": human_size(sz),
                })
                snapshots[os.path.abspath(p_str)] = (sz, mtime_ns)
                total_bytes += sz
            else:
                blocked_items.append({
                    "path": p_str,
                    "name": os.path.basename(p_str),
                    "size": sz,
                    "size_str": human_size(sz),
                    "reason": reason,
                })

        plan_id = f"PLAN-{uuid.uuid4().hex[:12]}"
        self._dry_run_plans[plan_id] = {
            "kind": "recycle",
            "created_at": time.monotonic(),
            "snapshots": snapshots,
        }

        return {
            "plan_id": plan_id,
            "total_requested": len(paths),
            "reclaimable_count": len(reclaimable),
            "reclaimable_bytes": total_bytes,
            "reclaimable_size": human_size(total_bytes),
            "blocked_count": len(blocked_items),
            "reclaimable_files": reclaimable,
            "blocked_files": blocked_items,
        }

    def recycle_files(self, paths: List[str], plan_id: Optional[str] = None) -> Dict[str, Any]:
        """Safely move files to Windows Recycle Bin with strict 3-stage revalidation.

        If plan_id is supplied, enforces that all paths belong to the approved Dry Run plan
        and verifies file (size, mtime_ns) has not changed since planning.
        """
        return self._recycle_file_plan(paths, plan_id, zero_byte=False)

    def _recycle_file_plan(self, paths, plan_id, *, zero_byte):
        history = CleanupHistory("0바이트 파일 정리" if zero_byte else "디스크·임시 파일 정리")
        paths = list(dict.fromkeys(paths))
        recycled_count = 0
        failed_count = 0
        blocked_count = 0
        blocked_reasons: List[str] = []

        plan_snapshots: Optional[Dict[str, Tuple[int, int]]] = None
        if plan_id is not None:
            plan = self._dry_run_plans.get(plan_id)
            if plan and plan.get("kind") == ("zero_recycle" if zero_byte else "recycle"):
                plan = self._dry_run_plans.pop(plan_id, None)
            plan_error = ""
            if not plan or plan.get("kind") != ("zero_recycle" if zero_byte else "recycle"):
                plan_error = "유효하지 않거나 만료된 시뮬레이션 실행 계획(plan_id)입니다. 다시 검사하세요."
            # Invalidate plan if older than 15 minutes
            elif time.monotonic() - plan.get("created_at", 0) > 900:
                self._dry_run_plans.pop(plan_id, None)
                plan_error = "실행 계획이 오래되어 만료되었습니다. 최신 상태로 다시 시뮬레이션하세요."
            if plan_error:
                for p in paths:
                    history.add(p, "건너뜀", plan_error, destination=RECYCLE_DESTINATION)
                return history.finish({"recycled": 0, "failed": 0, "blocked": len(paths), "errors": [plan_error]})
            plan_snapshots = plan.get("snapshots")

        for p in paths:
            abs_p = os.path.abspath(p)
            exp_sz, exp_mt = (None, None)
            if plan_snapshots is not None:
                if abs_p not in plan_snapshots:
                    blocked_count += 1
                    reason = "승인된 실행 계획 범위를 벗어난 경로 차단"
                    blocked_reasons.append(f"{os.path.basename(p)}: {reason}")
                    history.add(p, "건너뜀", reason, destination=RECYCLE_DESTINATION)
                    continue
                exp_sz, exp_mt = plan_snapshots[abs_p]

            if zero_byte:
                protected, reason = is_protected_zero_byte(abs_p)
                if protected:
                    blocked_count += 1
                    blocked_reasons.append(f"{os.path.basename(p)}: {reason}")
                    history.add(p, "보호", reason, destination=RECYCLE_DESTINATION)
                    continue

            # Stage 3: Immediate pre-execution revalidation
            outcome = []
            checked_stat = []
            is_safe, reason = revalidate_target_file(
                p, expected_size=0 if zero_byte else exp_sz, expected_mtime_ns=exp_mt,
                out_outcome=outcome, out_stat=checked_stat,
            )
            if zero_byte and is_safe and not stat.S_ISREG(checked_stat[0].st_mode):
                is_safe, reason = False, "일반 0바이트 파일만 정리할 수 있습니다."
                outcome.append("건너뜀")
            if not is_safe:
                blocked_count += 1
                blocked_reasons.append(f"{os.path.basename(p)}: {reason}")
                history.add(p, outcome[0] if outcome else "보호", reason, destination=RECYCLE_DESTINATION)
                continue

            size = cleanup_size(Path(abs_p))
            try:
                recycle(Path(p))
                recycled_count += 1
            except Exception as e:
                failed_count += 1
                blocked_reasons.append(f"{os.path.basename(p)} 이동 실패: {e}")
                history.add(p, "보호" if isinstance(e, SafetyError) else "실패", str(e), destination=RECYCLE_DESTINATION)
            else:
                history.add(p, "성공", "휴지통 이동 완료", destination=RECYCLE_DESTINATION, size=size)

        return history.finish({
            "recycled": recycled_count,
            "failed": failed_count,
            "blocked": blocked_count,
            "errors": blocked_reasons[:20],
        })

    def get_top_large(self, folder_path: str) -> Dict[str, Any]:
        """Analyze TOP 20 large files and folders."""
        res = analyze_disk(folder_path, max_items=20)
        files = [
            {"path": f.path, "size": f.size, "size_str": human_size(f.size), "ext": f.ext}
            for f in res.top_files
        ]
        folders = [
            {
                "path": f.path,
                "size": f.size,
                "size_str": human_size(f.size),
                "file_count": f.file_count,
            }
            for f in res.top_folders
        ]
        return {
            "top_files": files,
            "top_folders": folders,
            "total_size": res.total_size,
            "total_files": res.total_files,
            "total_size_str": human_size(res.total_size),
            "error_count": res.error_count,
        }

    def find_empty_folders(self, folder_path: str) -> Dict[str, Any]:
        """Find empty folders."""
        res = find_empty_folders(folder_path)
        return {
            "folders": res.empty_folders,
            "total_scanned": res.total_scanned,
            "protected_skipped": res.protected_skipped,
            "error_count": res.error_count,
        }

    def delete_empty_folders(self, folder_paths: List[str]) -> Dict[str, Any]:
        """Delete empty folders safely."""
        history = CleanupHistory("빈 폴더 정리")
        deleted, failed, errs = delete_empty_folders(list(dict.fromkeys(folder_paths)), to_recycle=True, history=history)
        return history.finish({"deleted": deleted, "failed": failed, "errors": errs})

    def find_zero_byte(self, folder_path: str) -> Dict[str, Any]:
        """Find 0-byte files with protection flags and categorization."""
        res = find_zero_byte_files(folder_path)
        files = [
            {
                "path": f.path,
                "filename": f.filename,
                "hint": f.hint,
                "is_protected": f.is_protected,
                "protection_reason": f.protection_reason,
            }
            for f in res.files
        ]
        return {
            "files": files,
            "total_scanned": res.total_scanned,
            "error_count": res.error_count,
            "protected_count": sum(1 for f in res.files if f.is_protected),
            "cleanable_count": sum(1 for f in res.files if not f.is_protected),
        }

    def simulate_zero_byte_plan(self, paths: List[str]) -> Dict[str, Any]:
        """Dry-run simulation for selected 0-byte files."""
        plan_id = f"ZEROPLAN-{uuid.uuid4().hex[:12]}"
        reclaimable: List[str] = []
        blocked_items: List[Dict[str, str]] = []
        snapshots: Dict[str, Tuple[int, int]] = {}

        for p in paths:
            abs_p = os.path.abspath(p)
            prot, reason = is_protected_zero_byte(abs_p)
            if prot:
                blocked_items.append({"path": p, "reason": reason})
                continue

            checked_stat = []
            is_safe, chk_reason = revalidate_target_file(abs_p, expected_size=0, out_stat=checked_stat)
            if not is_safe:
                blocked_items.append({"path": p, "reason": chk_reason})
                continue
            st = checked_stat[0]
            if not stat.S_ISREG(st.st_mode):
                blocked_items.append({"path": p, "reason": "일반 0바이트 파일만 정리할 수 있습니다."})
                continue
            snapshots[abs_p] = (st.st_size, st.st_mtime_ns)
            reclaimable.append(abs_p)

        self._dry_run_plans[plan_id] = {
            "created_at": time.monotonic(),
            "paths": reclaimable,
            "snapshots": snapshots,
            "kind": "zero_recycle",
        }

        return {
            "plan_id": plan_id,
            "reclaimable_count": len(reclaimable),
            "blocked_count": len(blocked_items),
            "reclaimable_files": reclaimable,
            "blocked_files": blocked_items,
        }

    def recycle_zero_byte_files(self, paths: List[str], plan_id: Optional[str] = None) -> Dict[str, Any]:
        """Safely move selected 0-byte files to Windows Recycle Bin."""
        return self._recycle_file_plan(paths, plan_id, zero_byte=True)

    # -------------------------------------------------------------
    # 2. Downloads Manager (downloads_manager.py) - Priority
    # -------------------------------------------------------------
    def get_download_rules(self) -> dict:
        try:
            rows = download_rules()
            for row in rows:
                try:
                    _, exists = validate_download_destination(row["destination"])
                    row["notice"] = "" if exists else "이동 승인 후 폴더를 생성합니다"
                except SafetyError as exc:
                    row["notice"] = str(exc)
            return {"rules": rows}
        except SafetyError as exc:
            return {"error": str(exc)}

    def save_download_rule(self, extensions: str, destination: str, rule_id: str = "") -> dict:
        try:
            update_download_rules("save", rule_id, extensions, destination)
        except SafetyError as exc:
            return {"error": str(exc)}
        return self.get_download_rules()

    def delete_download_rule(self, rule_id: str) -> dict:
        try:
            update_download_rules("delete", rule_id)
        except SafetyError as exc:
            return {"error": str(exc)}
        return self.get_download_rules()

    def reset_download_rules(self, confirmed: bool = False) -> dict:
        if confirmed is not True:
            return {"error": "사용자 규칙 초기화를 확인하세요"}
        try:
            update_download_rules("reset")
        except SafetyError as exc:
            return {"error": str(exc)}
        return self.get_download_rules()

    def scan_downloads(
        self, folder_path: str, recursive: bool | None = None, detailed_documents: bool = False,
        photo_period: str | None = None, use_mtime: bool = False,
    ) -> Dict[str, Any]:
        """Scan the selected folder using the existing file classifier."""
        if not isinstance(folder_path, str) or (recursive is not None and type(recursive) is not bool):
            return {"error": "폴더 경로와 하위 폴더 옵션을 확인하세요."}
        if type(detailed_documents) is not bool:
            return {"error": "분류 옵션을 확인하세요."}
        if (type(use_mtime) is not bool
                or (photo_period is not None and (not isinstance(photo_period, str) or photo_period not in PHOTO_DATE_PERIODS))
                or (use_mtime and photo_period is None) or (detailed_documents and photo_period is not None)):
            return {"error": "사진 날짜 분류 옵션을 확인하세요."}
        smart_scope = recursive is not None or detailed_documents or photo_period is not None
        p = folder_path or get_downloads_folder()
        is_cloud = is_cloud_sync_path(p)
        cloud_reason = get_cloud_protection_reason(p) if is_cloud else ""
        with self._downloads_preview_lock:
            self._downloads_preview = None
            self._cached_downloads_items = {}
            self._downloads_collection = None
            self._downloads_scan_scope = (None, detailed_documents, photo_period) if smart_scope else None
            try:
                rules = download_destinations()
                if smart_scope and not _is_fixed_local_drive(_protection_path(p).anchor):
                    raise SafetyError("로컬 고정 드라이브의 폴더를 선택하세요.")
                res = scan_downloads(p, recursive=bool(recursive), destinations=rules, smart_scope=smart_scope,
                                     detailed_documents=detailed_documents, photo_period=photo_period, use_mtime=use_mtime)
            except (OSError, SafetyError, ValueError) as exc:
                return {"error": str(exc)}
            self._cached_downloads_items = {it.path: it for it in res.items}
            if smart_scope:
                self._downloads_scan_scope = (Path(res.downloads_path), detailed_documents, photo_period)

        return self._downloads_scan_result(res, detailed_documents, rules if photo_period is None else {},
                                           is_cloud=is_cloud, cloud_reason=cloud_reason)

    def scan_collection(
        self, sources: list[str], destination: str, extensions: str, recursive: bool = False,
        keep_relative: bool = False, operation: str = "COPY",
    ) -> dict:
        with self._downloads_preview_lock:
            self._downloads_preview = None
            self._cached_downloads_items = {}
            self._downloads_collection = None
            self._downloads_scan_scope = (None, False, None)
            if (not isinstance(sources, list) or not sources or any(not isinstance(path, str) for path in sources)
                    or type(recursive) is not bool or type(keep_relative) is not bool or operation not in ("COPY", "MOVE")):
                return {"error": "원본 폴더와 모으기 옵션을 확인하세요."}
            try:
                chosen = selected_extensions(extensions)
                target, _ = validate_download_destination(destination, smart_scope=True)
                roots: list[Path] = []
                for source in sources:
                    root, exists = validate_download_destination(source, smart_scope=True)
                    if not exists:
                        raise SafetyError(f"원본 폴더가 없습니다: {source}")
                    if not _is_fixed_local_drive(root.anchor) or not _is_fixed_local_drive(target.anchor):
                        raise SafetyError("로컬 고정 드라이브의 폴더를 선택하세요.")
                    if root.is_relative_to(target):
                        raise SafetyError("목적지를 원본과 같거나 원본의 상위 폴더로 지정할 수 없습니다.")
                    if any(root.is_relative_to(previous) or previous.is_relative_to(root) for previous in roots):
                        raise SafetyError("원본 목록에 같은 폴더 또는 서로 포함하는 폴더가 있습니다.")
                    roots.append(root)
                scope = CollectionScope(tuple(roots), target, chosen, recursive, keep_relative, operation == "COPY")
                res = DownloadsScanResult(downloads_path=str(roots[0]))
                for root in roots:
                    scan_result = scan_downloads(root, recursive=scope.recursive, collection_extensions=scope.extensions,
                                                 excluded_tree=target)
                    res.items.extend(scan_result.items)
                    res.total_files += scan_result.total_files
                    res.total_bytes += scan_result.total_bytes
                    for category in scan_result.category_counts:
                        res.category_counts[category] += scan_result.category_counts[category]
                        res.category_sizes[category] += scan_result.category_sizes[category]
            except (OSError, SafetyError, ValueError) as exc:
                return {"error": str(exc)}
            self._cached_downloads_items = {it.path: it for it in res.items}
            self._downloads_collection = scope
            self._downloads_scan_scope = (roots[0], False, None)
        return self._downloads_scan_result(res, False, {}, collecting=True)

    def _downloads_scan_result(
        self, res: DownloadsScanResult, detailed_documents: bool, rules: dict[str, str],
        *, is_cloud: bool = False, cloud_reason: str = "", collecting: bool = False,
    ) -> dict:
        cats = {}
        for cat, cnt in res.category_counts.items():
            cats[cat] = {
                "count": cnt,
                "size": human_size(res.category_sizes.get(cat, 0)),
            }
        if detailed_documents:
            document_categories = ("문서", *DOCUMENT_TYPES)
            cats["문서"] = {
                "count": sum(res.category_counts.get(cat, 0) for cat in document_categories),
                "size": human_size(sum(res.category_sizes.get(cat, 0) for cat in document_categories)),
            }

        items_list = []
        for it in res.items:
            try:
                mtime_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(it.mtime))
            except (OSError, OverflowError, ValueError):
                mtime_str = "—"
            items_list.append({
                "path": it.path,
                "relative_path": it.path if collecting else os.path.relpath(it.path, res.downloads_path),
                "filename": it.filename,
                "category": it.category,
                "major_category": "문서" if it.category in DOCUMENT_TYPES else it.category,
                "custom_destination": rules.get(it.ext, ""),
                "size": it.size,
                "size_str": human_size(it.size),
                "mtime": it.mtime,
                "mtime_str": mtime_str,
                **(it.sort_date.as_dict() if it.sort_date is not None else {}),
            })

        return {
            "total_files": res.total_files,
            "total_size": human_size(res.total_bytes),
            "categories": cats,
            "items": items_list,
            "folder": res.downloads_path,
            "is_cloud_sync": is_cloud,
            "cloud_protection_reason": cloud_reason,
        }

    def preview_organization(self, folder_path: str, selected_paths: list[str]) -> list[dict] | dict:
        """Generate dry-run move plan with collision detection."""
        with self._downloads_preview_lock:
            self._downloads_preview = None
            scope = self._downloads_scan_scope
            cached = self._cached_downloads_items
            collection = self._downloads_collection
        root, detailed, photo_period = scope or (None, False, None)
        if scope is not None:
            try:
                if root is None or _protection_path(folder_path) != root:
                    return {"error": "선택한 폴더를 다시 분석한 뒤 미리보기 하세요."}
            except (TypeError, ValueError, SafetyError) as exc:
                return {"error": str(exc)}
        try:
            rules = download_destinations()
        except SafetyError as exc:
            return {"error": str(exc)}
        items = [cached[p] for p in dict.fromkeys(selected_paths) if p in cached]
        if root is not None and any(path not in cached for path in selected_paths):
            return {"error": "현재 분석에 없는 파일이 선택되었습니다. 다시 분석하세요."}
        try:
            plan = (build_collection_plan(items, collection) if collection else
                    build_organization_plan(items, target_base_dir=root or folder_path, destinations=rules,
                                            source_root=root, detailed_documents=detailed, photo_period=photo_period))
        except (OSError, SafetyError, ValueError) as exc:
            return {"error": str(exc)}

        preview = []
        preview_id = uuid.uuid4().hex
        for p in plan:
            is_cloud = is_cloud_sync_path(p.source_path) or (not p.preflight_error and is_cloud_sync_path(p.target_path))
            cloud_reason = get_cloud_protection_reason(p.source_path) if is_cloud else ""
            reason = (p.preflight_error or user_protection_reason(p.source_path, recursive=True)
                      or user_protection_reason(p.target_path))
            if root is not None and not _is_fixed_local_drive(Path(p.target_path).anchor):
                reason = reason or "로컬 고정 드라이브의 목적지만 사용할 수 있습니다."
            p.preflight_error = reason
            if is_cloud:
                p.preflight_error = cloud_reason or "클라우드 동기화 보호"
            preview.append({
                "source_path": p.source_path,
                "target_path": p.target_path,
                "category": p.category,
                "filename": p.filename,
                "size": p.size,
                "is_conflict": p.is_conflict,
                "is_cloud_sync": is_cloud,
                "protection_reason": cloud_reason,
                "user_protection_reason": reason,
                "destination_missing": p.destination_missing and not reason and not is_cloud,
                "preview_id": preview_id,
                **(p.sort_date.as_dict() if p.sort_date is not None else {}),
            })
            if collection is not None:
                preview[-1].update(operation="COPY" if collection.copy else "MOVE", duplicate=p.duplicate)
        with self._downloads_preview_lock:
            if cached is not self._cached_downloads_items:
                return {"error": "분석 결과가 바뀌었습니다. 다시 미리보기 하세요."}
            self._downloads_preview = ([row.copy() for row in preview], plan, rules, root is not None, collection)
        return preview

    def execute_organization(self, plan_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Execute move plan safely."""
        def reject(message):
            return {"moved": 0, "failed": len(plan_data), "errors": [message], "error": message}

        if not isinstance(plan_data, list) or any(not isinstance(row, dict) for row in plan_data):
            return {"moved": 0, "failed": 0, "error": "이동 미리보기가 올바르지 않습니다."}
        try:
            rules = download_destinations()
        except SafetyError as exc:
            return reject(str(exc))
        strict = any(row.get("preview_id") for row in plan_data)
        smart_scope = False
        collection = None
        if strict:
            with self._downloads_preview_lock:
                pending = self._downloads_preview
                self._downloads_preview = None
            if not pending or pending[0] != plan_data or pending[2] != rules:
                return reject("미리보기 또는 사용자 규칙이 변경되었습니다. 다시 미리보기 하세요.")
            plan = pending[1]
            smart_scope = pending[3]
            collection = pending[4]
        else:
            with self._downloads_preview_lock:
                if self._downloads_scan_scope is not None or self._downloads_preview is not None:
                    return reject("현재 작업의 미리보기 승인 정보가 필요합니다.")
            if any(os.path.splitext(row["source_path"])[1].lower() in rules for row in plan_data):
                return reject("사용자 규칙이 적용된 파일은 미리보기 후 이동하세요.")
            plan = [
                MovePlanItem(
                    source_path=d["source_path"],
                    target_path=d["target_path"],
                    category=d["category"],
                    filename=d["filename"],
                    size=d["size"],
                    is_conflict=d.get("is_conflict", False),
                )
                for d in plan_data
            ]
        if collection is not None:
            return self._execute_collection(plan, collection)
        history = CleanupHistory("스마트 파일 정리" if smart_scope else "다운로드 정리", "move")
        moved, failed, errs = execute_organization_plan(plan, history=history, strict_targets=strict)
        job_id = uuid.uuid4().hex
        photo_dates = {os.path.abspath(item.source_path): item.sort_date for item in plan if item.sort_date is not None}
        for row in history.records:
            move = row["cleanup"].setdefault("move", {})
            move.update(job_id=job_id, item_id=uuid.uuid4().hex)
            sort_date = photo_dates.get(row["path"])
            if sort_date is not None:
                move.update(sort_date.as_dict())
                row["detail"] += f" · 날짜 근거 {sort_date.basis} ({move['photo_date'] or '미확인'})"
        return history.finish({"moved": moved, "failed": failed, "errors": errs})

    def _execute_collection(self, plan: list[MovePlanItem], scope: CollectionScope) -> dict:
        operation = "COPY" if scope.copy else "MOVE"
        history = CleanupHistory("파일 모으기", "copy" if scope.copy else "move")
        try:
            log = AuditLog(activity_log_path())
            with log.restoring():
                ready_sizes = {item.size for item in plan if not item.preflight_error}
                try:
                    hashes = collection_hashes(scope.destination, ready_sizes)
                except (OSError, SafetyError, ValueError) as exc:
                    hashes = {}
                    for item in plan:
                        if not item.preflight_error:
                            item.preflight_error = str(exc)
                by_path = {item.source_path: item for item in plan}
                for item in plan:
                    existing = hashes.get((item.size, item.collection_sha256))
                    if existing and not item.preflight_error:
                        item.duplicate = True
                        item.preflight_error = f"SHA-256 동일 파일 · {existing}"
                completed, failed, errors = execute_organization_plan(
                    plan, history=history, strict_targets=True, copy_only=scope.copy,
                )
                job_id = uuid.uuid4().hex
                for row in history.records:
                    item = by_path[row["path"]]
                    fields = row["cleanup"]
                    move = fields.get("move", {})
                    if not scope.copy:
                        move.update(job_id=job_id, item_id=uuid.uuid4().hex)
                        fields["move"] = move
                    restorable = not scope.copy and row["status"] == "성공" and bool(move.get("sha256"))
                    fields["transfer"] = {
                        "operation": operation, "approved_sha256": item.collection_sha256,
                        "integrity": item.integrity, "restorable": restorable, "staged_copy": item.staged_copy,
                    }
                    integrity = {"VERIFIED": "검증 완료", "MISMATCH": "불일치", "UNVERIFIED": "검증 미완료"}.get(item.integrity)
                    if integrity:
                        row["detail"] += f" · SHA-256 {integrity}"
                skipped = sum(item.duplicate for item in plan)
                return history.finish({
                    "operation": operation, "copied": completed if scope.copy else 0,
                    "moved": 0 if scope.copy else completed, "failed": failed - skipped, "skipped": skipped,
                    "errors": errors,
                })
        except (OSError, SafetyError, ValueError) as exc:
            return {"moved": 0, "copied": 0, "failed": len(plan), "error": str(exc)}

    def start_external_copy_preview(self, sources: list[str], destination: str, extensions: str = "",
                                    recursive: bool = False, keep_relative: bool = False,
                                    exclude_hidden: bool = True, exclude_temporary: bool = True) -> dict:
        if (not isinstance(sources, list) or not sources or any(not isinstance(path, str) for path in sources)
                or not isinstance(destination, str) or not isinstance(extensions, str)
                or any(type(flag) is not bool for flag in (recursive, keep_relative, exclude_hidden, exclude_temporary))):
            return {"error": "원본 폴더, 대상 폴더 및 복사 옵션을 확인하세요."}
        try:
            roots = tuple(_protection_path(path) for path in sources)
            target = _protection_path(destination)
            chosen = selected_extensions(extensions) if extensions.strip() else frozenset()
        except (TypeError, *_EXTERNAL_TRANSFER_ERRORS) as exc:
            return {"error": str(exc)}

        def preview():
            status, reason = "failed", "대상 또는 원본 정보를 확인할 수 없습니다."
            values = {}
            try:
                canonical, exists = validate_download_destination(str(target), smart_scope=True)
                if not exists:
                    raise SafetyError("외장 장치에서 이미 만들어진 대상 폴더를 선택하세요.")
                check_user_protection(canonical)
                canonical_roots: list[Path] = []
                for root in roots:
                    original, found = validate_download_destination(str(root), smart_scope=True)
                    if not found:
                        raise SafetyError(f"원본 폴더가 없습니다: {root}")
                    if original.is_relative_to(canonical) or canonical.is_relative_to(original):
                        raise SafetyError("원본과 대상 폴더는 서로 포함할 수 없습니다.")
                    if any(original.is_relative_to(other) or other.is_relative_to(original)
                           for other in canonical_roots):
                        raise SafetyError("같거나 포함 관계인 원본 폴더를 한 번만 지정하세요.")
                    canonical_roots.append(original)
                scope = CollectionScope(tuple(canonical_roots), canonical, chosen, recursive, keep_relative, True)
                volume = _external_volume(canonical)
                rows, protected, issue = _external_preview(scope, volume, job["cancel"], exclude_hidden, exclude_temporary)
                if job["cancel"].is_set():
                    raise ScanCancelled()
                latest = _external_volume(canonical)
                if (latest.guid, latest.serial, latest.filesystem, latest.directory_id) != (
                    volume.guid, volume.serial, volume.filesystem, volume.directory_id,
                ):
                    raise SafetyError("대상 장치 또는 폴더가 미리보기 중 변경됐습니다.")
                ready_sizes = [int(row["size_bytes"]) for row in rows if row["state"] == "ready"]
                required = sum(_external_allocation(size, latest) for size in ready_sizes)
                reason = issue
                if not reason and required > latest.free:
                    reason = "대상 장치 여유 공간이 부족합니다."
                if not reason and not ready_sizes:
                    reason = "복사 가능한 파일이 없습니다."
                values = {"rows": rows, "protected_count": protected, "required": required, "total": sum(ready_sizes),
                          "listed": sum(int(row["size_bytes"]) for row in rows), "volume": latest, "scope": scope}
                status = "ready"
            except ScanCancelled:
                status, reason = "cancelled", "사전 점검을 취소했습니다."
            except _EXTERNAL_TRANSFER_ERRORS as exc:
                reason = str(exc)
            finally:
                with self._external_copy_lock:
                    if job["cancel"].is_set() and status == "ready":
                        status, reason, values = "cancelled", "사전 점검을 취소했습니다.", {}
                    job.update(status=status, reason=reason, **values)

        with self._external_copy_lock:
            old = self._external_copy_job
            if old and old["status"] in {"checking", "copying"}:
                return {"error": "외장 장치 복사 작업이 이미 진행 중입니다."}
            job = {"id": uuid.uuid4().hex, "status": "checking", "reason": "", "rows": [], "volume": None,
                   "cancel": threading.Event(), "phase": "", "current": "", "copied": 0, "total": 0,
                   "required": 0, "listed": 0, "protected_count": 0}
            self._external_copy_job = job
            try:
                threading.Thread(target=preview, daemon=True).start()
            except RuntimeError as exc:
                self._external_copy_job = old
                return {"error": f"사전 점검을 시작할 수 없습니다: {exc}"}
        return {"job_id": job["id"]}

    def approve_external_copy(self, job_id: str) -> dict:
        with self._external_copy_lock:
            job = self._external_copy_job
            if not job or job["id"] != job_id or job["status"] != "ready" or job["reason"]:
                return {"error": "복사 가능한 최신 미리보기의 승인이 필요합니다."}
            job["status"] = "copying"
            try:
                threading.Thread(target=self._run_external_copy, args=(job,), daemon=True).start()
            except RuntimeError as exc:
                job["status"] = "ready"
                return {"error": f"복사를 시작할 수 없습니다: {exc}"}
        return {"success": True}

    def cancel_external_copy(self, job_id: str) -> dict:
        with self._external_copy_lock:
            job = self._external_copy_job
            if not job or job["id"] != job_id or job["status"] not in {"checking", "copying"}:
                return {"error": "취소할 외장 복사 작업을 찾을 수 없습니다."}
            job["cancel"].set()
        return {"success": True}

    def get_external_copy(self, job_id: str, page: int = 0) -> dict:
        with self._external_copy_lock:
            job = self._external_copy_job
            if not job or job["id"] != job_id:
                return {"error": "현재 외장 복사 작업을 찾을 수 없습니다."}
            rows = job["rows"]
            pages = max(1, (len(rows) + 99) // 100)
            if type(page) is not int or not 0 <= page < pages:
                return {"error": "복사 결과 페이지가 올바르지 않습니다."}
            counts = dict.fromkeys(("ready", "success", "failed", "skipped", "incomplete"), 0)
            for row in rows:
                counts[row["state"]] += 1
            status = job["status"]
            volume = job["volume"]
            target = job["scope"].destination if volume else None
            return {
                "status": "cancelling" if status in {"checking", "copying"} and job["cancel"].is_set() else status,
                "can_approve": status == "ready" and not job["reason"], "reason": job["reason"],
                "protected_count": job["protected_count"], "phase": job["phase"], "current": job["current"],
                "copied_bytes": str(job["copied"]), "total_bytes": str(job["total"]),
                "required_bytes": str(job["required"]), "listed_bytes": str(job["listed"]),
                "page": page, "pages": pages, "counts": counts,
                "volume": {"mount": target.anchor, "label": volume.label, "filesystem": volume.filesystem,
                           "serial": f"{volume.serial:08X}",
                           "free_bytes": str(volume.free), "destination": str(target),
                           "component_limit": volume.component_limit} if volume else None,
                "rows": [{key: row[key] for key in ("source", "target", "size_bytes", "state", "reason", "staged_copy")}
                         for row in rows[page * 100:(page + 1) * 100]],
            }

    def _run_external_copy(self, job: dict) -> None:
        scope, volume, cancel = job["scope"], job["volume"], job["cancel"]
        destination = scope.destination
        identity = (volume.guid, volume.serial, volume.filesystem, volume.directory_id)
        status, reason = "stopped", "복사 중 상태를 확인할 수 없습니다."

        def checkpoint():
            if cancel.is_set():
                raise ScanCancelled()
            try:
                if _external_mount_guid(destination.anchor) == volume.guid:
                    return
            except _EXTERNAL_TRANSFER_ERRORS as exc:
                raise _ExternalCopyStopped(f"대상 장치가 분리됐거나 볼륨 확인 불가: {exc}") from exc
            raise _ExternalCopyStopped("대상 장치가 승인한 볼륨에서 변경됐습니다.")

        def check_destination(required):
            checkpoint()
            try:
                canonical, exists = validate_download_destination(str(destination), smart_scope=True)
                if not exists or canonical != destination:
                    raise SafetyError("승인한 대상 폴더가 변경됐습니다.")
                latest = _external_volume(destination)
            except _EXTERNAL_TRANSFER_ERRORS as exc:
                raise _ExternalCopyStopped(f"대상 장치 또는 보호 조건 재확인 실패: {exc}") from exc
            if (latest.guid, latest.serial, latest.filesystem, latest.directory_id) != identity:
                raise _ExternalCopyStopped("대상 장치 또는 대상 폴더가 변경됐습니다.")
            if latest.free < required:
                raise _ExternalCopyStopped("대상 장치 여유 공간이 부족합니다.")

        def update(row, **fields):
            with self._external_copy_lock:
                row.update(fields)

        try:
            check_destination(job["required"])
            policies = {root: Policy(root) for root in (*scope.sources, _external_pinned(destination, volume.guid))}
            for row in job["rows"]:
                if row["state"] != "ready":
                    continue
                check_destination(_external_allocation(int(row["size_bytes"]), volume))

                def progress(phase, amount, entry=row):
                    with self._external_copy_lock:
                        job.update(phase=phase, current=entry["source"], copied=job["copied"] + amount)

                try:
                    _copy_external_item(row, destination, volume, cancel, policies, checkpoint, progress,
                                        lambda path, entry=row: update(entry, staged_copy=path))
                except FileExistsError as exc:
                    update(row, state="skipped", reason=f"대상 충돌 · {exc}")
                except (ScanCancelled, _ExternalCopyStopped):
                    raise
                except _EXTERNAL_TRANSFER_ERRORS as exc:
                    if getattr(exc, "winerror", None) in {21, 55, 1167, 1617}:
                        raise _ExternalCopyStopped(f"대상 장치 연결이 끊겼습니다: {exc}") from exc
                    checkpoint()
                    update(row, state="failed", reason=f"읽기·쓰기 또는 검증 실패 · {exc}")
                    if getattr(exc, "winerror", None) in {39, 112} or getattr(exc, "errno", None) == errno.ENOSPC:
                        raise _ExternalCopyStopped("복사 중 대상 장치 여유 공간이 부족해 중단했습니다.") from exc
                else:
                    update(row, state="success", staged_copy="", reason="SHA-256 검증 완료")
            status, reason = "completed", ""
        except ScanCancelled:
            status, reason = "cancelled", "사용자 요청으로 복사를 취소했습니다."
        except _ExternalCopyStopped as exc:
            reason = str(exc)
        finally:
            with self._external_copy_lock:
                for row in job["rows"]:
                    if row["state"] == "ready":
                        row.update(state="incomplete", reason=reason)
                job.update(status=status, reason=reason, current="", phase="")

    def start_backup_preview(self, source: str, destination: str, exclusions: list[str]) -> dict:
        if (not isinstance(source, str) or not isinstance(destination, str) or not source or not destination
                or not isinstance(exclusions, list) or any(not isinstance(name, str) for name in exclusions)):
            return {"error": "exclusions"}
        names = tuple(name.replace("\\", "/") for name in exclusions)
        if (len(set(names)) != len(names)
                or any(any(part in {"", ".", ".."} or ntpath.isreserved(part)
                           for part in name.split("/")) for name in names)):
            return {"error": "exclusions"}
        with self._external_copy_lock:
            old = self._backup_job
            if old and old["status"] in {"previewing", "running"}:
                return {"error": "busy"}
            job = {"id": uuid.uuid4().hex, "cancel": threading.Event(), "status": "previewing",
                   "plan": None, "error": "", "phase": "checking", "bytes": 0, "zip_bytes": 0}
            self._backup_job = job
            try:
                self._backup_thread = threading.Thread(target=self._run_backup,
                                                       args=(job, (source, destination, names)), daemon=True)
                self._backup_thread.start()
            except RuntimeError:
                self._backup_job = old
                self._backup_thread = None
                return {"error": "failed"}
        return {"job_id": job["id"]}

    def approve_backup(self, job_id: str) -> dict:
        with self._external_copy_lock:
            job = self._backup_job
            if not job or job["id"] != job_id or job["status"] != "ready":
                return {"error": "approval"}
            job["status"] = "running"
            try:
                self._backup_thread = threading.Thread(target=self._run_backup, args=(job,), daemon=True)
                self._backup_thread.start()
            except RuntimeError:
                job["status"] = "ready"
                self._backup_thread = None
                return {"error": "failed"}
        return {"success": True}

    def cancel_backup(self, job_id: str) -> dict:
        with self._external_copy_lock:
            job = self._backup_job
            if not job or job["id"] != job_id or job["status"] not in {"previewing", "running"}:
                return {"error": "approval"}
            job["cancel"].set()
        return {"success": True}

    def get_backup(self, job_id: str) -> dict:
        with self._external_copy_lock:
            job = self._backup_job
            if not job or job["id"] != job_id:
                return {"error": "approval"}
            plan = job["plan"]
            status = job["status"]
            if status in {"previewing", "running"} and job["cancel"].is_set():
                status = "cancelling"
            return {"status": status, "error": job["error"], "phase": job["phase"],
                    "bytes": str(job["bytes"]), "zip_bytes": str(job["zip_bytes"]),
                    "plan": {"source": str(plan.source), "target": str(plan.target),
                             "total": str(plan.total), "free": str(plan.volume.free),
                             "filesystem": plan.volume.filesystem, "required": str(plan.required),
                             "files": job["files"], "exclusions": list(plan.exclusions)} if plan else None}

    def _stop_backup(self):
        with self._external_copy_lock:
            worker = self._backup_thread
            if self._backup_job:
                self._backup_job["cancel"].set()
        if worker:
            worker.join()

    def _run_backup(self, job, preview=None):
        def checkpoint():
            if job["cancel"].is_set():
                raise ScanCancelled()

        def progress(phase, amount):
            with self._external_copy_lock:
                job["bytes"] = (job["bytes"] if job["phase"] == phase else 0) + amount
                job["phase"] = phase

        def publish(stage, target, size):
            with self._external_copy_lock:
                checkpoint()
                os.rename(stage, target)  # Windows rename fails if the destination exists.
                job["status"] = "completed"
                job["zip_bytes"] = size

        status, error, values = "failed", "failed", {}
        try:
            if preview is not None:
                plan = _plan_backup(*preview, checkpoint)
                values = {"plan": plan, "files": sum(bool(name) and not name.endswith("/") for name in plan.entries)}
                status = "ready"
            else:
                stage_size = _write_backup(job["plan"], checkpoint, progress, publish)
                values = {"zip_bytes": stage_size}
                status = "completed"
            error = ""
        except ScanCancelled:
            status, error = "cancelled", ""
        except SafetyError as exc:
            error = str(exc)
            if error not in {"unsafe_path", "destination", "self_include", "changed", "exclusions",
                             "space", "fat32", "locked", "collision", "verify", "stage_cleanup"}:
                error = "unsafe_path"
        except FileExistsError:
            error = "collision"
        except FileNotFoundError:
            error = "changed"
        except zipfile.BadZipFile:
            error = "verify"
        except OSError as exc:
            error = "space" if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in {39, 112} else "io"
        except (ValueError, zipfile.LargeZipFile):
            error = "verify"
        finally:
            with self._external_copy_lock:
                if status == "ready" and job["cancel"].is_set():
                    status, error, values = "cancelled", "", {}
                job.update(status=status, error=error, **values)

    def open_download_file(self, filepath: str) -> Dict[str, Any]:
        """Open a downloaded file safely."""
        return self._open_file_safely(filepath)

    def reveal_download_location(self, filepath: str) -> Dict[str, Any]:
        """Reveal downloaded file in Windows Explorer."""
        return self._reveal_file_location(filepath)

    # -------------------------------------------------------------
    # 3. Complete Duplicate Finder (duplicate_finder.py)
    # -------------------------------------------------------------
    def start_duplicates_scan(self, folder_path: str, mode: str = "all") -> bool:
        """Start duplicate finder in background thread."""
        if self._dup_busy:
            return False
        self._dup_busy = True
        self._dup_cancel_token.clear()
        self._dup_result = None
        self._cached_duplicate_groups = []
        self._dup_progress = {
            "busy": True,
            "stage": "파일 목록 및 크기 분석 준비 중...",
            "processed": 0,
            "total": 0,
            "cancelled": False,
            "error": "",
        }

        def cb(stage_str, proc, tot):
            self._dup_progress["stage"] = stage_str
            self._dup_progress["processed"] = proc
            self._dup_progress["total"] = tot
            return self._dup_cancel_token.is_set()

        def work():
            try:
                res = find_duplicates([folder_path], mode=mode, callback=cb)
                if not self._dup_cancel_token.is_set():
                    self._dup_result = res
                    self._cached_duplicate_groups = res.groups
            except Exception as e:
                self._dup_progress["error"] = str(e)
            finally:
                self._dup_busy = False
                self._dup_progress["busy"] = False
                self._dup_progress["cancelled"] = self._dup_cancel_token.is_set()

        self._dup_thread = threading.Thread(target=work, daemon=True)
        self._dup_thread.start()
        return True

    def cancel_duplicates_scan(self) -> bool:
        """Cancel running duplicate scan."""
        self._dup_cancel_token.set()
        self._dup_progress["cancelled"] = True
        self._dup_progress["stage"] = "검사 취소 처리 중..."
        return True

    def get_duplicates_progress(self) -> Dict[str, Any]:
        """Poll duplicate scan progress."""
        return self._dup_progress

    def get_duplicates_results(self) -> Dict[str, Any]:
        """Get formatted duplicate scan results with cloud protection flags."""
        if not self._dup_result:
            return {"group_count": 0, "dup_count": 0, "cleanable_count": 0, "protected_count": 0, "reclaimable": "0 B", "items": []}
        res = self._dup_result
        items = []
        cleanable_count = 0
        protected_count = 0
        for grp in res.groups:
            for it in grp.items:
                is_cloud = getattr(it, "is_cloud_sync", False)
                is_prot = getattr(it, "is_protected", False)
                is_keep = getattr(it, "is_keep_candidate", False)
                if is_cloud or is_prot:
                    protected_count += 1
                elif not is_keep:
                    cleanable_count += 1
                items.append({
                    "group": grp.group_id,
                    "name": os.path.basename(it.path),
                    "path": it.path,
                    "size": human_size(it.size),
                    "is_keep": is_keep,
                    "recommendation": it.keep_reason,
                    "is_cloud_sync": is_cloud,
                    "is_protected": is_prot,
                    "protection_reason": getattr(it, "protection_reason", ""),
                })
        return {
            "group_count": len(res.groups),
            "dup_count": res.total_duplicate_files,
            "cleanable_count": cleanable_count,
            "protected_count": protected_count,
            "reclaimable": human_size(res.total_reclaimable_bytes),
            "items": items,
        }

    def scan_duplicates_full(self, folder_path: str, mode: str = "all") -> Dict[str, Any]:
        """Find exact SHA-256 duplicates synchronously (for test compatibility)."""
        res = find_duplicates([folder_path], mode=mode)
        self._cached_duplicate_groups = res.groups

        items = []
        cleanable_count = 0
        protected_count = 0
        for grp in res.groups:
            for it in grp.items:
                is_cloud = getattr(it, "is_cloud_sync", False)
                is_prot = getattr(it, "is_protected", False)
                is_keep = getattr(it, "is_keep_candidate", False)
                if is_cloud or is_prot:
                    protected_count += 1
                elif not is_keep:
                    cleanable_count += 1
                items.append({
                    "group": grp.group_id,
                    "name": os.path.basename(it.path),
                    "path": it.path,
                    "size": human_size(it.size),
                    "is_keep": is_keep,
                    "recommendation": it.keep_reason,
                    "is_cloud_sync": is_cloud,
                    "is_protected": is_prot,
                    "protection_reason": getattr(it, "protection_reason", ""),
                })

        return {
            "group_count": len(res.groups),
            "dup_count": res.total_duplicate_files,
            "cleanable_count": cleanable_count,
            "protected_count": protected_count,
            "reclaimable": human_size(res.total_reclaimable_bytes),
            "items": items,
        }

    def _verify_duplicate_candidate(
        self,
        p: str,
        sel_set: set,
        expected_size: Optional[int] = None,
        expected_mtime_ns: Optional[int] = None,
        norm_sel: set[str] | None = None,
        path_to_grp: Optional[Dict[str, Any]] = None,
        check_sha: bool = True,
        parent_link_cache: Optional[Dict[str, bool]] = None,
        out_stat: Optional[List[Any]] = None,
        survivor_cache: Optional[Dict[str, bool]] = None,
        out_outcome: list[str] | None = None,
    ) -> Tuple[bool, str]:
        """Verify a duplicate copy right before simulation/deletion without trusting cache.

        Checks:
        1. Target revalidation (cloud, links, hardlinks, system dirs, snapshot changes)
        2. At least one verified LOCAL survivor remains in the group (not just cloud copies)
        3. Fresh raw SHA-256 recalculation (no cache) proves byte-for-byte identity with survivor (when check_sha=True)
        """
        is_safe, reason = revalidate_target_file(
            p,
            expected_size=expected_size,
            expected_mtime_ns=expected_mtime_ns,
            parent_link_cache=parent_link_cache,
            out_stat=out_stat,
            out_outcome=out_outcome,
        )
        if not is_safe:
            return False, reason

        abs_p = os.path.abspath(p)
        # Find owning duplicate group (O(1) if map provided, else O(M))
        owner_grp = None
        if path_to_grp is not None:
            owner_grp = path_to_grp.get(abs_p)
        else:
            for grp in self._cached_duplicate_groups:
                if any(os.path.abspath(it.path) == abs_p for it in grp.items):
                    owner_grp = grp
                    break

        if owner_grp is None:
            return False, "현재 검사 결과에서 중복 그룹을 확인할 수 없습니다."
        if norm_sel is None:
            norm_sel = {os.path.abspath(sp) for sp in sel_set}
        remaining = [it for it in owner_grp.items if os.path.abspath(it.path) not in norm_sel]

        def _check_survivor_file(surv_path: str) -> bool:
            if survivor_cache is not None:
                cached_val = survivor_cache.get(surv_path)
                if cached_val is None:
                    cached_val = os.path.isfile(surv_path)
                    survivor_cache[surv_path] = cached_val
                return cached_val
            return os.path.isfile(surv_path)

        local_survivors = [
            it for it in remaining
            if _check_survivor_file(it.path) and not is_cloud_sync_path(it.path) and not getattr(it, "is_protected", False)
        ]
        if not local_survivors:
            return False, "정리 후 검증된 로컬 보존본이 1개도 남지 않아 차단됨 (클라우드/보호 사본만 남거나 원본 유실 위험)"

        # Fresh uncached SHA-256 comparison against a verified local survivor (for live deletion)
        if check_sha:
            try:
                target_sha = _raw_sha256_no_cache(p)
                survivor_matched = False
                for surv in local_survivors:
                    if os.path.samefile(p, surv.path):
                        continue
                    if _raw_sha256_no_cache(surv.path) == target_sha:
                        survivor_matched = True
                        break
                if not survivor_matched:
                    if out_outcome is not None:
                        out_outcome.append("건너뜀")
                    return False, "최종 SHA-256 재계산 결과 보존본과 파일 내용이 일치하지 않아 차단됨"
            except OSError as e:
                if out_outcome is not None:
                    out_outcome.append("실패")
                return False, f"최종 내용 대조를 위한 파일 읽기 실패: {e}"

        return True, "안전 검증 통과"

    def simulate_duplicates_cleanup(self, selected_paths: List[str]) -> Dict[str, Any]:
        """Simulate duplicate cleanup without deleting files (Dry Run) and register plan_id."""
        sel_set = set(selected_paths)
        norm_sel = {os.path.abspath(sp) for sp in selected_paths}

        # Build O(1) path to group mapping
        path_to_grp = {}
        for grp in self._cached_duplicate_groups:
            for it in grp.items:
                path_to_grp[os.path.abspath(it.path)] = grp

        # Invariant 1: Ensure no group has ALL items selected
        for grp in self._cached_duplicate_groups:
            grp_paths = {os.path.abspath(it.path) for it in grp.items}
            if grp_paths.issubset(norm_sel):
                return {
                    "safe": False,
                    "error": f"그룹 {grp.group_id}의 모든 파일이 선택되어 있습니다! 원본 보존을 위해 최소 1개는 남겨야 합니다.",
                }

        reclaimable_bytes = 0
        blocked_items = []
        cleanable_items = []
        snapshots: Dict[str, Tuple[int, int]] = {}

        parent_link_cache: Dict[str, bool] = {}
        survivor_cache: Dict[str, bool] = {}
        for p in selected_paths:
            abs_p = os.path.abspath(p)
            stat_holder: List[Any] = []
            is_safe, reason = self._verify_duplicate_candidate(
                p, sel_set, norm_sel=norm_sel, path_to_grp=path_to_grp, check_sha=False,
                parent_link_cache=parent_link_cache, out_stat=stat_holder, survivor_cache=survivor_cache
            )

            if is_safe:
                st = stat_holder[0] if stat_holder else None
                sz = st.st_size if st else 0
                mt_ns = st.st_mtime_ns if st else 0
                cleanable_items.append({"path": p, "name": os.path.basename(p), "size_str": human_size(sz)})
                snapshots[abs_p] = (sz, mt_ns)
                reclaimable_bytes += sz
            else:
                blocked_items.append({"path": p, "name": os.path.basename(p), "reason": reason})

        plan_id = f"DUPPLAN-{uuid.uuid4().hex[:12]}"
        self._dry_run_plans[plan_id] = {
            "kind": "duplicates",
            "created_at": time.monotonic(),
            "snapshots": snapshots,
        }

        preview_limit = 100
        return {
            "safe": True,
            "plan_id": plan_id,
            "total_requested": len(selected_paths),
            "reclaimable_count": len(cleanable_items),
            "reclaimable_size": human_size(reclaimable_bytes),
            "blocked_count": len(blocked_items),
            "cleanable_files": cleanable_items[:preview_limit],
            "blocked_files": blocked_items[:preview_limit],
            "has_more": len(cleanable_items) > preview_limit,
        }

    def delete_duplicates_safe(self, selected_paths: List[str], plan_id: Optional[str] = None) -> Dict[str, Any]:
        """Delete duplicate copies with strict last-copy, local-survivor, uncached SHA-256 and cloud protection."""
        history = CleanupHistory("중복 파일 정리")
        selected_paths = list(dict.fromkeys(selected_paths))
        sel_set = set(selected_paths)
        norm_sel = {os.path.abspath(sp) for sp in selected_paths}

        def blocked_batch(reason, protected_paths=None):
            for path in selected_paths:
                protection = protected_paths.get(os.path.abspath(path)) if protected_paths else None
                history.add(path, "보호" if protection else "건너뜀", protection or reason,
                            destination=RECYCLE_DESTINATION)
            return history.finish({"success": False, "error": reason})

        # Build O(1) path to group mapping
        path_to_grp = {}
        for grp in self._cached_duplicate_groups:
            for it in grp.items:
                path_to_grp[os.path.abspath(it.path)] = grp

        # Invariant 1: Ensure no group has ALL items selected
        for grp in self._cached_duplicate_groups:
            grp_paths = {os.path.abspath(it.path) for it in grp.items}
            if grp_paths.issubset(norm_sel):
                reason = f"그룹 {grp.group_id}의 모든 파일이 선택되어 있습니다! 원본 보존을 위해 최소 1개는 남겨야 합니다."
                return blocked_batch(reason, dict.fromkeys(grp_paths, reason))

        # Invariant 2: Check for any cloud-synced or system/runtime protected files in selection -> Strictly block!
        protected_paths = {}
        for p in selected_paths:
            if is_cloud_sync_path(p):
                protected_paths[os.path.abspath(p)] = (
                    f"클라우드 동기화 보호: '{os.path.basename(p)}' 파일은 클라우드 동기화 영역에 있어 정리가 차단되었습니다."
                )
            else:
                is_prot, prot_reason = is_system_or_runtime_protected(p)
                if is_prot:
                    protected_paths[os.path.abspath(p)] = (
                        f"시스템/런타임 보호: '{os.path.basename(p)}' 파일은 '{prot_reason}' 사유로 정리가 차단되었습니다."
                    )
        if protected_paths:
            return blocked_batch(next(iter(protected_paths.values())), protected_paths)

        plan_snapshots: Optional[Dict[str, Tuple[int, int]]] = None
        if plan_id is not None:
            plan = self._dry_run_plans.get(plan_id)
            if plan and plan.get("kind") == "duplicates":
                plan = self._dry_run_plans.pop(plan_id, None)
            if not plan or plan.get("kind") != "duplicates":
                return blocked_batch("유효하지 않거나 만료된 중복 정리 계획(plan_id)입니다. 다시 검사하세요.")
            if time.monotonic() - plan.get("created_at", 0) > 900:
                self._dry_run_plans.pop(plan_id, None)
                return blocked_batch("실행 계획이 오래되어 만료되었습니다. 최신 상태로 다시 시뮬레이션하세요.")
            plan_snapshots = plan["snapshots"]

        deleted = 0
        failed = 0
        blocked = 0
        blocked_reasons: List[str] = []

        parent_link_cache: Dict[str, bool] = {}
        for p in selected_paths:
            abs_p = os.path.abspath(p)
            exp_sz, exp_mt = (None, None)
            if plan_snapshots is not None:
                if abs_p not in plan_snapshots:
                    blocked += 1
                    reason = "승인된 계획 범위를 벗어난 경로 차단"
                    blocked_reasons.append(f"{os.path.basename(p)}: {reason}")
                    history.add(p, "건너뜀", reason, destination=RECYCLE_DESTINATION)
                    continue
                exp_sz, exp_mt = plan_snapshots[abs_p]

            outcome = []
            is_safe, reason = self._verify_duplicate_candidate(
                p, sel_set, expected_size=exp_sz, expected_mtime_ns=exp_mt,
                norm_sel=norm_sel, path_to_grp=path_to_grp, check_sha=True,
                parent_link_cache=parent_link_cache, out_outcome=outcome
            )
            if not is_safe:
                blocked += 1
                blocked_reasons.append(f"{os.path.basename(p)}: {reason}")
                history.add(p, outcome[0] if outcome else "보호", reason, destination=RECYCLE_DESTINATION)
                continue

            size = cleanup_size(Path(abs_p))
            try:
                recycle(Path(p))
                deleted += 1
            except Exception as e:
                failed += 1
                blocked_reasons.append(f"{os.path.basename(p)} 이동 실패: {e}")
                history.add(p, "보호" if isinstance(e, SafetyError) else "실패", str(e), destination=RECYCLE_DESTINATION)
            else:
                history.add(p, "성공", "중복 사본 휴지통 이동 완료", destination=RECYCLE_DESTINATION, size=size)

        return history.finish({
            "success": True,
            "deleted": deleted,
            "failed": failed,
            "blocked": blocked,
            "errors": blocked_reasons[:20],
        })

    # -------------------------------------------------------------
    # 4. Similar Photos (similar_photos.py)
    # -------------------------------------------------------------
    def start_similar_photos_scan(self, folder_path: str, threshold: int = 5, compare_rotations: bool = False) -> bool:
        """Start similar photos scan in background thread."""
        if self._photo_busy or type(compare_rotations) is not bool:
            return False
        self._photo_busy = True
        self._photo_cancel_token.clear()
        self._photo_result = None
        self._photo_progress = {
            "busy": True,
            "stage": "사진 파일 탐색 준비 중...",
            "processed": 0,
            "total": 0,
            "cancelled": False,
            "error": "",
        }

        def cb(stage_str, proc, tot):
            self._photo_progress["stage"] = stage_str
            self._photo_progress["processed"] = proc
            self._photo_progress["total"] = tot
            return self._photo_cancel_token.is_set()

        def work():
            try:
                res = find_similar_photos([folder_path], max_hamming_distance=threshold, callback=cb,
                                          compare_rotations=compare_rotations)
                self._photo_result = res
            except Exception as e:
                self._photo_progress["error"] = str(e)
            finally:
                self._photo_busy = False
                self._photo_progress["busy"] = False
                self._photo_progress["cancelled"] = self._photo_cancel_token.is_set()

        self._photo_thread = threading.Thread(target=work, daemon=True)
        self._photo_thread.start()
        return True

    def cancel_similar_photos_scan(self) -> bool:
        """Cancel running similar photos scan."""
        self._photo_cancel_token.set()
        self._photo_progress["cancelled"] = True
        self._photo_progress["stage"] = "검사 취소 처리 중..."
        return True

    def get_similar_photos_progress(self) -> Dict[str, Any]:
        """Poll similar photos scan progress."""
        return self._photo_progress

    def get_similar_photos_results(self) -> Dict[str, Any]:
        """Get formatted similar photos scan results."""
        if not self._photo_result:
            return {"group_count": 0, "total_images": 0, "groups": []}
        return self._similar_photos_payload(self._photo_result)

    @staticmethod
    def _similar_photos_payload(res) -> dict:
        groups_out = []
        for grp in res.groups:
            items_out = []
            for it in grp.items:
                items_out.append({
                    "name": os.path.basename(it.path),
                    "path": it.path,
                    "resolution": f"{it.width} x {it.height}",
                    "size": human_size(it.size),
                    "is_keep": it.is_keep_candidate,
                    "recommendation": it.keep_reason,
                    "is_cloud_sync": getattr(it, "is_cloud_sync", False),
                    "is_protected": getattr(it, "is_protected", False),
                    "protection_reason": getattr(it, "protection_reason", ""),
                })
                if res.compare_rotations and grp.rotation_reference:
                    items_out[-1]["alignment_degrees"] = it.alignment_degrees
            groups_out.append({
                "group_id": grp.group_id,
                "similarity_pct": grp.similarity_pct,
                "items": items_out,
            })
            if res.compare_rotations:
                groups_out[-1]["rotation_reference"] = grp.rotation_reference
        return {
            "group_count": len(res.groups),
            "total_images": res.total_images_processed,
            "groups": groups_out,
            "compare_rotations": res.compare_rotations,
        }

    def scan_similar_photos(self, folder_path: str, threshold: int = 5, compare_rotations: bool = False) -> Dict[str, Any]:
        """Scan visually similar photos synchronously (for test compatibility)."""
        res = find_similar_photos([folder_path], max_hamming_distance=threshold, compare_rotations=compare_rotations)
        return self._similar_photos_payload(res)

    def get_photo_thumbnail(self, image_path: str, correct_orientation: bool = False) -> str:
        """Return base64 data URI for photo thumbnail."""
        if not PILLOW_AVAILABLE or (not correct_orientation and not os.path.isfile(image_path)):
            return ""

        try:
            if correct_orientation:
                path = pdf_tools._absolute_path(image_path)
                if pdf_tools._path_info(path).st_size > 48 * 1024 * 1024:
                    return ""
            with Image.open(image_path) as img:
                if correct_orientation:
                    from PIL import ImageOps

                    if max(img.size) > 16_000 or img.width * img.height > 40_000_000:
                        return ""
                    ImageOps.exif_transpose(img, in_place=True)
                img.thumbnail((320, 240))
                buf = io.BytesIO()
                fmt = "JPEG" if img.format in ("JPEG", "JPG") else "PNG"
                if fmt == "JPEG" and img.mode in ("RGBA", "LA", "P"):
                    img = img.convert("RGB")
                img.save(buf, format=fmt)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                mime = "image/jpeg" if fmt == "JPEG" else "image/png"
                return f"data:{mime};base64,{b64}"
        except Exception:
            return ""

    def simulate_similar_photo_cleanup(self, target_path: str, survivor_path: str) -> Dict[str, Any]:
        """Simulate single similar photo cleanup with survivor preservation check."""
        if not target_path or not survivor_path:
            return {"safe": False, "outcome": "건너뜀",
                    "error": "정리 대상 사진 또는 보존 원본 사진 경로가 지정되지 않았습니다."}

        abs_target = os.path.abspath(target_path)
        abs_survivor = os.path.abspath(survivor_path)
        if os.path.normcase(abs_target) == os.path.normcase(abs_survivor):
            return {"safe": False, "outcome": "보호",
                    "error": "정리 대상 사진과 보존 원본 사진이 동일합니다. 원본 1개는 반드시 보존되어야 합니다."}

        if not os.path.isfile(abs_survivor):
            return {"safe": False, "outcome": "보호",
                    "error": "보존 원본 사진 파일이 디스크에 존재하지 않아 정리가 차단되었습니다."}

        outcome = []
        is_safe, reason = revalidate_target_file(target_path, out_outcome=outcome)
        if not is_safe:
            return {"safe": False, "outcome": outcome[0] if outcome else "보호",
                    "error": f"정리 대상 사진 안전 검증 실패: {reason}"}

        try:
            if os.path.samefile(abs_target, abs_survivor):
                return {"safe": False, "outcome": "보호",
                        "error": "다른 경로로 같은 사진을 가리키고 있어 정리가 차단되었습니다."}
            st = os.lstat(abs_target)
            sz = st.st_size
        except OSError as e:
            return {"safe": False, "outcome": "실패", "error": f"파일 상태 확인 불가: {e}"}

        return {
            "safe": True,
            "target_path": target_path,
            "target_name": os.path.basename(target_path),
            "target_size": human_size(sz),
            "survivor_path": survivor_path,
            "survivor_name": os.path.basename(survivor_path),
        }

    def recycle_similar_photo(self, target_path: str, survivor_path: str) -> Dict[str, Any]:
        """Recycle a confirmed similar photo candidate to Windows Recycle Bin while keeping the survivor."""
        history = CleanupHistory("유사 사진 정리")
        sim_res = self.simulate_similar_photo_cleanup(target_path, survivor_path)
        if not sim_res.get("safe"):
            reason = sim_res.get("error", "안전 검증 차단")
            history.add(target_path, sim_res.get("outcome", "보호"), reason, destination=RECYCLE_DESTINATION)
            return history.finish({"success": False, "error": reason})

        abs_target = os.path.abspath(target_path)
        size = cleanup_size(Path(abs_target))
        try:
            recycle(Path(abs_target))
        except Exception as e:
            history.add(target_path, "보호" if isinstance(e, SafetyError) else "실패", str(e),
                        destination=RECYCLE_DESTINATION)
            return history.finish({"success": False, "error": f"휴지통 이동 실패: {e}"})

        # Update in-memory scan result to remove deleted photo
        if self._photo_result:
            for grp in list(self._photo_result.groups):
                grp.items = [it for it in grp.items if os.path.abspath(it.path) != abs_target]
                if grp.rotation_reference == abs_target:
                    grp.rotation_reference = ""
                if len(grp.items) < 2:
                    self._photo_result.groups.remove(grp)

        history.add(target_path, "성공", "유사 사진 휴지통 이동 완료", destination=RECYCLE_DESTINATION, size=size)
        return history.finish({
            "success": True,
            "recycled_path": target_path,
            "recycled_name": os.path.basename(target_path),
            "message": f"'{os.path.basename(target_path)}' 사진이 안전하게 Windows 휴지통으로 이동되었습니다.",
        })

    # -------------------------------------------------------------
    # 5. File Convenience Tools
    # -------------------------------------------------------------
    def preview_rename(self, folder_path: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Preview batch renaming."""
        if not os.path.isdir(folder_path):
            return {"plan": []}

        files = [os.path.join(folder_path, f) for f in os.listdir(folder_path) if os.path.isfile(os.path.join(folder_path, f))]
        opts = RenameOptions(
            find_str=options.get("find_str", ""),
            replace_str=options.get("replace_str", ""),
            prefix=options.get("prefix", ""),
            suffix=options.get("suffix", ""),
            add_numbering=options.get("add_numbering", False),
        )
        plan = build_rename_plan(files, opts)
        plan_out = [
            {
                "original_path": it.original_path,
                "original_name": it.original_name,
                "new_name": it.new_name,
                "target_path": it.target_path,
                "is_changed": it.is_changed,
                "is_conflict": it.is_conflict,
                "conflict_reason": it.conflict_reason,
            }
            for it in plan
        ]
        return {"plan": plan_out}

    def execute_rename(self, plan_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Execute rename plan."""
        from .batch_renamer import RenamePlanItem
        plan = [
            RenamePlanItem(
                original_path=d["original_path"],
                original_name=d["original_name"],
                new_name=d["new_name"],
                target_path=d["target_path"],
                is_changed=d["is_changed"],
                is_conflict=d["is_conflict"],
            )
            for d in plan_data
        ]
        succ, fail, errs = execute_rename_plan(plan)
        return {"success": succ, "failed": fail, "errors": errs}

    def convert_images(self, folder_path: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Batch convert images."""
        if not os.path.isdir(folder_path):
            return {"success": 0, "failed": 0}

        imgs = []
        for name in os.listdir(folder_path):
            ext = os.path.splitext(name)[1].lower()
            if ext in (".jpg", ".jpeg", ".png", ".webp", ".bmp"):
                imgs.append(os.path.join(folder_path, name))

        out_dir = os.path.join(folder_path, "converted_output")
        opts = ImageConvertOptions(
            target_format=options.get("target_format", "WEBP"),
            resize_mode=options.get("resize_mode", "none"),
            scale_percent=options.get("scale_value", 50),
            max_dimension=options.get("scale_value", 1920),
            output_dir=out_dir,
        )
        succ, fail, errs = batch_convert_images(imgs, opts)
        return {"success": succ, "failed": fail, "errors": errs, "out_dir": out_dir}

    def get_single_image_info(self, file_path: str) -> Dict[str, Any]:
        """Return image metadata for single image conversion preview."""
        meta = get_image_metadata(file_path)
        if not meta:
            return {"success": False, "error": "이미지 파일을 읽을 수 없거나 지원하지 않는 형식입니다."}
        meta["success"] = True
        return meta

    def convert_single_image_api(self, file_path: str, options: Dict[str, Any]) -> Dict[str, Any]:
        """Convert a single image with resolution/format/quality options without overwriting original."""
        if not os.path.isfile(file_path):
            return {"success": False, "message": "파일이 존재하지 않습니다."}

        opts = ImageConvertOptions(
            target_format=options.get("target_format", "WEBP"),
            resize_mode=options.get("resize_mode", "none"),
            scale_percent=int(options.get("scale_percent", 100)),
            exact_width=int(options.get("exact_width", 0)),
            exact_height=int(options.get("exact_height", 0)),
            quality=int(options.get("quality", 85)),
            output_dir=options.get("output_dir") or None,
            suffix=options.get("suffix", "_converted"),
        )
        ok, dest_path, msg = convert_single_image(file_path, opts)
        orig_sz = os.path.getsize(file_path) if os.path.exists(file_path) else 0
        new_sz = os.path.getsize(dest_path) if ok and os.path.exists(dest_path) else 0

        saved_bytes = orig_sz - new_sz if ok and orig_sz > new_sz else 0
        saved_pct = round((saved_bytes / orig_sz * 100), 1) if orig_sz > 0 and ok else 0

        return {
            "success": ok,
            "dest_path": dest_path,
            "message": msg,
            "original_size": human_size(orig_sz),
            "new_size": human_size(new_sz) if ok else "-",
            "saved_pct": saved_pct,
        }

    def get_image_exif(self, file_path: str) -> Optional[Dict[str, Any]]:
        """Extract photo EXIF."""
        meta = read_photo_exif(file_path)
        if not meta:
            return None
        return {
            "filename": meta.filename,
            "size": human_size(meta.file_size),
            "resolution": meta.resolution,
            "format": meta.format,
            "camera_make": meta.camera_make,
            "camera_model": meta.camera_model,
            "date_taken": meta.date_taken,
            "exposure_time": meta.exposure_time,
            "f_number": meta.f_number,
            "iso": meta.iso,
            "focal_length": meta.focal_length,
            "has_gps": meta.has_gps,
        }

    # -------------------------------------------------------------
    # 6. Folder Diff & Export
    # -------------------------------------------------------------
    def _folder_snapshot_protection(self) -> tuple:
        return (
            self._snapshot_protection_revision,
            tuple(sorted(key(path) for path in protected_folders())),
            tuple(sorted(key(path) for path in get_cloud_sync_roots(force_refresh=True))),
            tuple(os.environ.get(name) for name in (
                "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "LOCALAPPDATA",
            )),
        )

    def _check_folder_snapshot_protection(self) -> str:
        if self._folder_snapshot and not self._folder_snapshot_issue:
            try:
                if self._folder_snapshot_protection() != self._folder_snapshot.protection:
                    self._folder_snapshot_issue = "보호 정책이 변경됐습니다. 새 기준을 기록하세요."
            except (OSError, SafetyError, ValueError):
                self._folder_snapshot_issue = "보호 정책을 확인할 수 없습니다. 새 기준을 기록하세요."
        return self._folder_snapshot_issue

    def start_folder_snapshot(self, folder: str, options: dict) -> dict:
        try:
            if (not isinstance(folder, str) or not isinstance(options, dict)
                    or options.keys() - {"recursive", "extensions"}):
                raise SafetyError("기준 폴더와 탐색 옵션을 확인하세요.")
            root = _protection_path(folder)
            recursive = options.get("recursive", True)
            extension_input = options.get("extensions", "")
            if type(recursive) is not bool or not isinstance(extension_input, str):
                raise SafetyError("하위 폴더 및 확장자 옵션을 확인하세요.")
            extensions = selected_extensions(extension_input) if extension_input.strip() else frozenset()
        except (OSError, SafetyError, ValueError) as exc:
            return {"error": str(exc)}
        with self._folder_snapshot_lock:
            return self._start_folder_snapshot_job(root, recursive, extensions)

    def compare_folder_snapshot(self) -> dict:
        with self._folder_snapshot_lock:
            snapshot = self._folder_snapshot
            if snapshot is None:
                return {"error": "먼저 비교할 기준 폴더를 기록하세요."}
            if issue := self._check_folder_snapshot_protection():
                return {"error": issue}
            return self._start_folder_snapshot_job(snapshot.root, snapshot.recursive, snapshot.extensions, snapshot)

    def _start_folder_snapshot_job(self, root, recursive, extensions, snapshot=None) -> dict:
        previous = self._folder_snapshot_job
        if previous and previous["busy"]:
            return {"error": "폴더 기준 기록 또는 비교가 이미 진행 중입니다."}
        try:
            protection = self._folder_snapshot_protection()
            if snapshot and protection != snapshot.protection:
                self._folder_snapshot_issue = "보호 정책이 변경됐습니다. 새 기준을 기록하세요."
                return {"error": self._folder_snapshot_issue}
        except (OSError, SafetyError, ValueError) as exc:
            return {"error": f"보호 정책을 확인할 수 없습니다: {exc}"}

        cancel = threading.Event()
        job = {"id": uuid.uuid4().hex, "busy": True, "cancel": cancel,
               "status": "comparing" if snapshot else "recording", "phase": "scan",
               "root": str(root), "path": "", "processed": 0, "reason": "", "result": None, "errors": {}}
        self._folder_snapshot_job = job

        def report(processed, path):
            with self._folder_snapshot_lock:
                job.update(processed=processed, path=path)

        def work():
            status, reason = "failed", "폴더 정보를 확인할 수 없습니다."
            result = replacement = None
            errors = {}
            try:
                tree = _record_folder_tree(root, recursive, extensions, cancel, report)
                if cancel.is_set():
                    raise ScanCancelled()
                recorded = datetime.now().astimezone()
                errors = tree.errors
                if snapshot:
                    with self._folder_snapshot_lock:
                        job["phase"] = "compare"
                    result = _compare_folder_tree(snapshot, tree, recorded, cancel)
                    result["protected_count"] = len(tree.protected)
                    status, reason = ("partial", "탐색하지 못한 범위는 미확인입니다.") if errors else ("completed", "")
                elif errors or not tree.root_id:
                    reason = "기준 폴더를 끝까지 확인할 수 없습니다. 이전 기준 기록을 유지합니다."
                else:
                    replacement = _FolderSnapshot(root, recursive, extensions, protection, recorded, tree,
                                                  _snapshot_totals(tree.entries, {}))
                    status, reason = "recorded", ""
            except ScanCancelled:
                status, reason = "cancelled", "탐색을 취소했습니다. 이전 기준 기록을 유지합니다."
            except _FolderSnapshotInvalid as exc:
                status, reason = "invalidated", str(exc)
            except (OSError, SafetyError, ValueError) as exc:
                reason = f"폴더 정보를 확인할 수 없습니다: {exc}"
            finally:
                with self._folder_snapshot_lock:
                    if cancel.is_set():
                        status, reason = "cancelled", "탐색을 취소했습니다. 이전 기준 기록을 유지합니다."
                    elif status in {"recorded", "completed", "partial"}:
                        try:
                            unchanged = protection == self._folder_snapshot_protection()
                        except (OSError, SafetyError, ValueError):
                            unchanged = False
                        if not unchanged:
                            status, reason = "invalidated", "작업 중 보호 정책이 변경됐거나 확인할 수 없습니다. 새 기준을 기록하세요."
                    if status == "recorded":
                        self._folder_snapshot = replacement
                        self._folder_snapshot_issue = ""
                    if status == "invalidated" and snapshot:
                        self._folder_snapshot_issue = reason
                    job.update(status=status, busy=False, reason=reason, errors=errors,
                               result=result if status in {"completed", "partial"} else None)

        try:
            threading.Thread(target=work, daemon=True).start()
        except RuntimeError as exc:
            self._folder_snapshot_job = previous
            return {"error": f"폴더 작업을 시작할 수 없습니다: {exc}"}
        return {"job_id": job["id"]}

    def cancel_folder_snapshot(self, job_id: str) -> dict:
        with self._folder_snapshot_lock:
            job = self._folder_snapshot_job
            if not job or job["id"] != job_id or not job["busy"]:
                return {"error": "취소할 폴더 작업을 찾을 수 없습니다."}
            job["cancel"].set()
        return {"success": True}

    def get_folder_snapshot(self, page: int = 0) -> dict:
        with self._folder_snapshot_lock:
            job = self._folder_snapshot_job or {}
            snapshot = self._folder_snapshot
            issue = self._folder_snapshot_issue if job.get("busy") else self._check_folder_snapshot_protection()
            status = "cancelling" if job.get("busy") and job["cancel"].is_set() else job.get("status", "idle")
            if issue and not job.get("busy"):
                status = "invalidated"
            result = job.get("result") if status in {"completed", "partial"} else None
            rows = result["rows"] if result else []
            pages = max(1, (len(rows) + 99) // 100)
            if type(page) is not int or page < 0 or (page >= pages and result is not None):
                return {"error": "폴더 비교 결과 페이지가 올바르지 않습니다."}
            page = min(page, pages - 1)
            errors = {} if status == "invalidated" else job.get("errors", {})
            response = {
                "status": status, "reason": issue if status == "invalidated" and issue else job.get("reason", ""),
                "job_id": job.get("id"), "phase": job.get("phase"), "processed": job.get("processed", 0),
                "root": job.get("root", ""), "path": job.get("path", ""),
                "baseline": {"root": str(snapshot.root), "recursive": snapshot.recursive,
                             "extensions": sorted(snapshot.extensions), "recorded": snapshot.recorded.isoformat(timespec="seconds"),
                             "totals": snapshot.totals, "protected_count": len(snapshot.tree.protected)} if snapshot else None,
                "can_compare": snapshot is not None and not issue and not job.get("busy", False),
                "errors": list(errors.items())[:10], "error_count": len(errors),
                "page": page, "pages": pages, "count": len(rows), "delta": result["delta"] if result else None,
            }
            if result:
                response.update({field: result[field] for field in ("after", "counts", "moves", "history_note", "protected_count")})

        def display(item):
            return {"kind": item.kind, "size_bytes": str(item.size),
                    "modified": _search_display_time(item.modified)} if item else None

        response["rows"] = [
            {"path": path, "name": path.rsplit("/", 1)[-1], "state": state,
             "before": display(previous), "after": display(latest), "move": result["move_rows"].get(path)}
            for path, state, previous, latest in rows[page * 100:(page + 1) * 100]
        ]
        return response

    def compare_folders(self, src: str, tgt: str, mode: str = "auto") -> Dict[str, Any]:
        """Compare two folders or ZIP backup."""
        with self._diff_lock:
            if self._diff_cancel is not None:
                return {"error": "busy"}
            cancel = self._diff_cancel = threading.Event()
        try:
            res = compare_folders(src, tgt, mode=mode, cancel=cancel)
            self._diff_src, self._diff_tgt = res.source_path, res.target_path
            self._last_diff_result = res
        finally:
            with self._diff_lock:
                self._diff_cancel = None
        messages = self.get_ui_language()["messages"]
        labels = {
            "IDENTICAL": "전체 내용 일치", "SAMPLE_MATCH": "표본 일치", "SIZE_MATCH": "경로·크기 일치",
            "UNVERIFIED": "판정 불가", "MODIFIED": "변경됨", "MISSING": "대상 누락", "NEW_IN_TARGET": "대상 신규",
        }
        entries_out = [
            {
                "status": e.status,
                "status_label": messages.get(f"diff_status_{e.status.lower()}", labels[e.status]),
                "rel_path": e.rel_path,
                "source_rel_path": e.source_rel_path,
                "target_rel_path": e.target_rel_path,
                "source_size": human_size(e.source_size) if e.source_size is not None else "-",
                "target_size": human_size(e.target_size) if e.target_size is not None else "-",
                "detail": " · ".join(messages.get(f"diff_reason_{reason}", DIFF_DETAILS[reason])
                                     for reason in e.reasons),
                "reasons": e.reasons,
            }
            for e in res.entries
        ]
        return {
            "identical": res.identical_count,
            "sample_match": res.sample_count,
            "size_match": res.size_count,
            "unverified": res.unverified_count,
            "modified": res.modified_count,
            "missing": res.missing_count,
            "new_in_target": res.new_in_target_count,
            "entries": entries_out,
            "source_path": res.source_path,
            "target_path": res.target_path,
            "is_source_zip": res.is_source_zip,
            "is_target_zip": False,
            "mode": res.mode,
            "cancelled": res.cancelled,
            "error_count": res.error_count,
            "issue_counts": res.issue_counts,
            "zip_duplicate_entries": sum(res.is_source_zip and bool(e.source_rel_path)
                                         and "zip_duplicate" in e.reasons for e in res.entries),
            "zip_encrypted_entries": res.issue_counts.get("zip_encrypted", 0),
        }

    def cancel_folder_diff(self) -> dict:
        with self._diff_lock:
            if self._diff_cancel is None:
                return {"cancelled": False}
            self._diff_cancel.set()
            return {"cancelled": True}

    def _resolve_diff_path(self, rel_path: str, target_type: str = "auto") -> Tuple[Optional[str], Optional[str]]:
        """Resolve absolute path for diff item. Returns (resolved_path, error_msg)."""
        src = getattr(self, "_diff_src", None)
        tgt = getattr(self, "_diff_tgt", None)
        if not src or not tgt:
            return None, "비교 세션 정보가 없습니다. 먼저 대조 비교를 실행하세요."
        if not isinstance(rel_path, str) or relative_diff_path(rel_path) is None:
            return None, "대조 결과의 상대 경로가 올바르지 않습니다."

        is_src_zip = self._last_diff_result.is_source_zip
        is_tgt_zip = not os.path.isdir(tgt)

        if target_type == "source":
            if is_src_zip:
                return None, "기준(Source)이 ZIP 압축 파일입니다. ZIP 내부 파일은 직접 열 수 없습니다."
            return os.path.normpath(os.path.join(src, rel_path)), None
        elif target_type == "target":
            if is_tgt_zip:
                return None, "대상(Target)이 ZIP 압축 파일입니다. ZIP 내부 파일은 직접 열 수 없습니다."
            return os.path.normpath(os.path.join(tgt, rel_path)), None
        else:  # "auto"
            if not is_tgt_zip:
                tgt_p = os.path.normpath(os.path.join(tgt, rel_path))
                if os.path.exists(tgt_p):
                    return tgt_p, None
            if not is_src_zip:
                src_p = os.path.normpath(os.path.join(src, rel_path))
                if os.path.exists(src_p):
                    return src_p, None
            if is_src_zip:
                return None, "기준이 ZIP 압축 파일 내부에 있어 직접 열 수 없습니다."
            return os.path.normpath(os.path.join(tgt, rel_path)), None

    def open_diff_file(self, rel_path: str, target_type: str = "auto") -> Dict[str, Any]:
        """Safely open a file from diff results."""
        resolved, err = self._resolve_diff_path(rel_path, target_type)
        if err:
            return {"success": False, "error": err}
        return self._open_file_safely(resolved)

    def reveal_diff_location(self, rel_path: str, target_type: str = "auto") -> Dict[str, Any]:
        """Reveal a file or backup folder/zip from diff results in Explorer."""
        resolved, err = self._resolve_diff_path(rel_path, target_type)
        if err:
            src = getattr(self, "_diff_src", None)
            if src and self._last_diff_result.is_source_zip and target_type == "source":
                return self._reveal_file_location(src)
            return {"success": False, "error": err}
        return self._reveal_file_location(resolved)

    def export_diff_csv(self, diff_data: Dict[str, Any]) -> Dict[str, Any]:
        """Export diff to CSV with lazy Tkinter init."""
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        dest = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV 파일", "*.csv")],
            initialfile="Folder_Diff_Report.csv",
        )
        root.destroy()
        if not dest:
            return {"saved": False}

        english = self._language == "en"
        headers = (["Status", "Relative path", "Baseline size", "Target size", "Details", "Result"]
                   if english else ["상태", "상대 경로", "기준 크기", "대상 크기", "상세 내용", "판정"])
        rows = [
            [e["status"], e["rel_path"], e["source_size"], e["target_size"], e["detail"], e.get("status_label", "")]
            for e in diff_data.get("entries", [])
        ]
        try:
            export_result_rows(Path(dest), headers, rows, "csv")
        except OSError:
            return {"saved": False, "error": "write"}
        return {"saved": True, "path": dest}

    def export_diff_json(self, diff_data: Dict[str, Any]) -> Dict[str, Any]:
        """Export diff to JSON with lazy Tkinter init."""
        import json
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        dest = filedialog.asksaveasfilename(
            defaultextension=".json",
            filetypes=[("JSON 파일", "*.json")],
            initialfile="Folder_Diff_Report.json",
        )
        root.destroy()
        if not dest:
            return {"saved": False}

        try:
            payload = json.dumps(diff_data, ensure_ascii=False, indent=2)
            with open(dest, "x", encoding="utf-8") as stream:
                stream.write(payload)
        except (OSError, ValueError, TypeError):
            return {"saved": False, "error": "write"}
        return {"saved": True, "path": dest}

    def open_external_url(self, url: str) -> bool:
        """Open an external URL in the default browser safely (only HTTP/HTTPS)."""
        import webbrowser
        try:
            if url and (url.startswith("http://") or url.startswith("https://")):
                webbrowser.open(url)
                return True
        except Exception:
            pass
        return False


class _WebviewStartupLogHandler(logging.Handler):
    def __init__(self, on_initialization_failure):
        super().__init__(level=logging.ERROR)
        self.on_initialization_failure = on_initialization_failure

    def emit(self, record: logging.LogRecord) -> None:
        log_startup(f"pywebview {record.levelname}: {self.format(record)}")
        # This pywebview 6.2.1 callback may log failure before before_show runs.
        if (record.module == "edgechromium" and record.funcName == "on_webview_ready"
                and record.getMessage().startswith("WebView2 initialization failed with exception:")):
            self.on_initialization_failure(record.getMessage())


def launch_webview_gui(debug: bool = False):
    """Launch the pywebview modern GUI prototype loading web/index.html."""
    if not WEBVIEW_AVAILABLE:
        raise RuntimeError("pywebview 라이브러리가 필요합니다 (pip install pywebview).")

    api = WebviewApi()
    html_path = _web_index_path()
    title = api.get_ui_language()["messages"].get("window_title", "올인원 Windows 파일 관리자")

    # Cache directory in %LOCALAPPDATA% to prevent temp directory permission issues
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cache_dir = os.path.join(local_app_data, "JY_File_Cleaner", "webview_cache")
    try:
        os.makedirs(cache_dir, exist_ok=True)
    except Exception as exc:
        log_startup(f"WebView2 user data directory creation failed: {cache_dir}: {exc}")
        cache_dir = None

    html_exists = html_path.exists()
    assets = ", ".join(
        f"{name}={'present' if os.path.isfile(html_path.with_name(name)) else 'missing'}"
        for name in ("app.js", "style.css", "languages.json")
    )
    log_startup(
        f"WebView2 startup: html={html_path}, exists={html_exists}, {assets}, "
        f"requested_user_data={cache_dir}"
    )

    window = webview.create_window(
        title=f"JY File Cleaner v{__version__} — {title} (by JYrun)",
        url=str(html_path) if html_exists else None,
        js_api=api,
        width=1280,
        height=850,
        min_size=(980, 640),
    )
    window.events.shown += lambda: log_startup("WebView2 window shown.")
    window.events.loaded += lambda: log_startup("pywebview loaded event received.")
    startup_error = None
    initialized = False
    schedule_close = None

    def on_initialization_failure(message):
        nonlocal startup_error
        if initialized or startup_error is not None:
            return
        startup_error = RuntimeError(message)
        if schedule_close is not None:
            schedule_close()

    def watch_native_startup():
        nonlocal initialized, schedule_close
        from System import Action

        form = window.native

        # Queue the close so it runs outside both the WebView2 callback and WinForms setup.
        def close_after_setup():
            form.BeginInvoke(Action(form.Close))

        schedule_close = close_after_setup
        if startup_error is not None:
            schedule_close()
            return

        def on_process_failed(_sender, args):
            log_startup(f"WebView2 process failure: {args.ProcessFailedKind}")

        def monitor_process(core):
            nonlocal initialized
            if not initialized:
                initialized = True
                core.ProcessFailed += on_process_failed

        def on_initialized(sender, args):
            if args.IsSuccess:
                monitor_process(sender.CoreWebView2)

        form.webview.CoreWebView2InitializationCompleted += on_initialized
        if form.webview.CoreWebView2 is not None:
            monitor_process(form.webview.CoreWebView2)

    window.events.before_show += watch_native_startup
    logger = logging.getLogger("pywebview")
    handler = _WebviewStartupLogHandler(on_initialization_failure)
    original_level = logger.level
    if logger.getEffectiveLevel() > logging.ERROR:
        logger.setLevel(logging.ERROR)
    logger.addHandler(handler)
    try:
        webview.start(gui="edgechromium", debug=debug, storage_path=cache_dir)
    finally:
        api._stop_backup()
        api._stop_pdf_merge()
        logger.removeHandler(handler)
        logger.setLevel(original_level)
        log_startup(
            f"WebView2 loop ended: shown={window.events.shown.is_set()}, "
            f"loaded={window.events.loaded.is_set()}"
        )
    if startup_error is not None:
        raise startup_error
    return api._update_session.launch_after_close
