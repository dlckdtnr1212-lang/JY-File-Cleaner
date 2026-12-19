"""JY File Cleaner - Smart Downloads Manager.

Detects Windows Downloads folder, classifies items into 7 categories,
generates organization plans with conflict resolution, and moves files safely.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
import winreg
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .cloud_sync import is_cloud_file_online_only, is_cloud_sync_path, get_cloud_protection_reason
from .core import (
    CleanupHistory, Policy, SafetyError, _create_protected_folders_table, _protection_db,
    _protection_path, activity_log_path, check_user_protection, fingerprint, is_link, is_system_or_runtime_protected, key,
    PROTECTED_NAMES, within,
)
from .exif_viewer import PHOTO_DATE_EXTENSIONS, PhotoSortDate, read_photo_sort_date

CUSTOM_CATEGORY = "사용자 지정"
INSTALLER_CATEGORY = "설치·실행파일"


def validate_download_destination(value: str, *, smart_scope: bool = False) -> tuple[Path, bool]:
    """Check the existing prefix without creating directories or following reparse points."""
    if not isinstance(value, str) or not value.strip():
        raise SafetyError("목적지의 전체 폴더 경로를 입력하세요")
    path = _protection_path(value)
    if path == path.parent:
        raise SafetyError("드라이브 루트 대신 목적지 폴더를 선택하세요")
    app_folders = (activity_log_path().parent.parent, _protection_db().parent) if smart_scope else ()
    if any(within(path, folder) for folder in app_folders):
        raise SafetyError("JY File Cleaner 설정 및 작업 이력 폴더입니다")
    try:
        nearest = None
        for ancestor in reversed((path, *path.parents)):
            try:
                info = ancestor.lstat()
            except FileNotFoundError:
                break
            if is_link(info) or not stat.S_ISDIR(info.st_mode):
                raise SafetyError("목적지 경로에 일반 폴더가 아닌 항목 또는 링크·정션이 있습니다")
            nearest = ancestor
        if nearest is None:
            raise SafetyError("접근할 수 없는 드라이브입니다")
        canonical = _protection_path(nearest.resolve(strict=True) / path.relative_to(nearest))
        if any(within(canonical, folder) for folder in app_folders):
            raise SafetyError("JY File Cleaner 설정 및 작업 이력 폴더입니다")
        system, reason = is_system_or_runtime_protected(canonical)
        if system:
            raise SafetyError(reason)
        if is_cloud_sync_path(path) or is_cloud_sync_path(canonical):
            raise SafetyError("클라우드 동기화 보호 경로에는 이동할 수 없습니다")
        check_user_protection(path)
        installer_output = canonical if canonical.name == INSTALLER_CATEGORY and nearest == canonical else None
        reason = Policy(nearest).context_reason(nearest, installer_output=installer_output)
        if reason:
            raise SafetyError(reason)
        with os.scandir(nearest):
            pass
        return canonical, nearest == path
    except OSError as exc:
        raise SafetyError(f"목적지에 접근할 수 없습니다: {exc}") from exc


def validate_custom_move(source_path: str, target_path: str, *, smart_scope: bool = False) -> bool:
    source, _ = validate_download_destination(os.path.dirname(source_path), smart_scope=smart_scope)
    destination, exists = validate_download_destination(os.path.dirname(target_path), smart_scope=smart_scope)
    if source == destination:
        raise SafetyError("원본이 이미 목적지 폴더에 있습니다")
    return exists


def require_same_move_volume(source: str | Path, destination: str | Path) -> None:
    """Allow source-removing operations only when rename can keep filesystem metadata."""
    source_info = os.lstat(source)
    for folder in Path(destination).parents:
        try:
            target_info = folder.lstat()
        except FileNotFoundError:
            continue
        if (source_info.st_dev and source_info.st_dev == target_info.st_dev
                and stat.S_ISDIR(target_info.st_mode) and not is_link(target_info)):
            return
        break
    raise SafetyError("다른 볼륨이거나 볼륨을 확인할 수 없어 이동을 차단합니다. NTFS ADS·ACL 보존을 확인할 수 없습니다. 원본을 유지합니다.")


def download_rules() -> list[dict]:
    database = _protection_db()
    try:
        database.lstat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SafetyError(f"다운로드 규칙을 읽을 수 없습니다: {exc}") from exc
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            if not connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='download_rules'"
            ).fetchone():
                return []
            groups = {}
            for rule_id, extension, destination in connection.execute(
                "SELECT rule_id, extension, destination FROM download_rules ORDER BY extension"
            ):
                groups.setdefault(rule_id, {"id": rule_id, "extensions": [], "destination": destination})
                groups[rule_id]["extensions"].append(extension)
            return list(groups.values())
    except (OSError, sqlite3.Error) as exc:
        raise SafetyError(f"다운로드 규칙을 읽을 수 없습니다: {exc}") from exc


def download_destinations() -> dict[str, str]:
    return {ext: row["destination"] for row in download_rules() for ext in row["extensions"]}


def selected_extensions(extensions: str) -> frozenset[str]:
    if not isinstance(extensions, str):
        raise SafetyError("확장자를 입력하세요")
    normalized = ["." + part.strip().lower().removeprefix(".") for part in extensions.split(",")]
    if any(not re.fullmatch(r"\.[\w+\-]{1,64}", ext) for ext in normalized):
        raise SafetyError("쉼표로 구분한 파일 확장자를 입력하세요. 예: jpg, .png")
    if len(set(normalized)) != len(normalized):
        raise SafetyError("입력에 중복 확장자가 있습니다")
    return frozenset(normalized)


def update_download_rules(action: str, rule_id: str = "", extensions: str = "", destination: str = ""):
    if action not in {"save", "delete", "reset"}:
        raise SafetyError("지원하지 않는 규칙 변경입니다")
    if action == "save":
        normalized = sorted(selected_extensions(extensions))
        target, _ = validate_download_destination(destination)
    elif action == "delete" and not rule_id:
        raise SafetyError("삭제할 사용자 규칙을 선택하세요")

    database = _protection_db()
    try:
        if action != "save" and not database.exists():
            return
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            _create_protected_folders_table(connection)
            connection.execute(
                "CREATE TABLE IF NOT EXISTS download_rules "
                "(extension TEXT PRIMARY KEY, rule_id TEXT NOT NULL, destination TEXT NOT NULL)"
            )
            if action == "reset":
                connection.execute("DELETE FROM download_rules")
            else:
                if rule_id:
                    cursor = connection.execute("DELETE FROM download_rules WHERE rule_id = ?", (rule_id,))
                    if not cursor.rowcount:
                        raise SafetyError("이미 변경되거나 삭제된 규칙입니다. 목록을 새로 고치세요")
                if action == "save":
                    rule_id = rule_id or uuid.uuid4().hex
                    connection.executemany("INSERT INTO download_rules VALUES (?, ?, ?)",
                                           [(ext, rule_id, str(target)) for ext in normalized])
    except sqlite3.IntegrityError as exc:
        raise SafetyError("이미 등록된 확장자가 있습니다") from exc
    except (OSError, sqlite3.Error) as exc:
        raise SafetyError(f"다운로드 규칙을 저장할 수 없습니다: {exc}") from exc

# 7 major categories and their common extensions
EXT_CATEGORIES: Dict[str, str] = {
    # Documents
    ".pdf": "문서",
    ".docx": "문서",
    ".doc": "문서",
    ".hwp": "문서",
    ".hwpx": "문서",
    ".txt": "문서",
    ".rtf": "문서",
    ".pptx": "문서",
    ".ppt": "문서",
    ".xlsx": "문서",
    ".xls": "문서",
    ".csv": "문서",
    ".odt": "문서",
    ".ods": "문서",
    ".odp": "문서",
    # Images
    ".jpg": "이미지",
    ".jpeg": "이미지",
    ".png": "이미지",
    ".gif": "이미지",
    ".webp": "이미지",
    ".bmp": "이미지",
    ".svg": "이미지",
    ".ico": "이미지",
    ".psd": "이미지",
    ".ai": "이미지",
    ".tiff": "이미지",
    ".tif": "이미지",
    # Archives
    ".zip": "압축파일",
    ".7z": "압축파일",
    ".rar": "압축파일",
    ".tar": "압축파일",
    ".gz": "압축파일",
    ".xz": "압축파일",
    ".bz2": "압축파일",
    ".tgz": "압축파일",
    # Installers / Executables
    ".exe": "설치·실행파일",
    ".msi": "설치·실행파일",
    ".iso": "설치·실행파일",
    ".bat": "설치·실행파일",
    ".cmd": "설치·실행파일",
    ".apk": "설치·실행파일",
    ".dmg": "설치·실행파일",
    # Media (Video & Audio)
    ".mp4": "미디어(영상·음성)",
    ".mkv": "미디어(영상·음성)",
    ".avi": "미디어(영상·음성)",
    ".mov": "미디어(영상·음성)",
    ".wmv": "미디어(영상·음성)",
    ".flv": "미디어(영상·음성)",
    ".webm": "미디어(영상·음성)",
    ".mp3": "미디어(영상·음성)",
    ".wav": "미디어(영상·음성)",
    ".flac": "미디어(영상·음성)",
    ".m4a": "미디어(영상·음성)",
    ".aac": "미디어(영상·음성)",
    ".ogg": "미디어(영상·음성)",
    # Development / Data
    ".py": "개발·데이터",
    ".js": "개발·데이터",
    ".ts": "개발·데이터",
    ".html": "개발·데이터",
    ".css": "개발·데이터",
    ".json": "개발·데이터",
    ".xml": "개발·데이터",
    ".sql": "개발·데이터",
    ".yaml": "개발·데이터",
    ".yml": "개발·데이터",
    ".java": "개발·데이터",
    ".cpp": "개발·데이터",
    ".c": "개발·데이터",
    ".cs": "개발·데이터",
    ".php": "개발·데이터",
    ".sh": "개발·데이터",
}

DOCUMENT_TYPES = {
    "엑셀": (".xls", ".xlsx", ".xlsm", ".xlsb", ".xlt", ".xltx", ".xltm", ".csv", ".ods"),
    "PDF": (".pdf",),
    "한글": (".hwp", ".hwpx", ".hwt"),
    "워드": (".doc", ".docx", ".docm", ".dot", ".dotx", ".dotm", ".rtf", ".odt"),
    "PPT": (".ppt", ".pptx", ".pptm", ".pps", ".ppsx", ".ppsm", ".pot", ".potx", ".potm", ".odp"),
    "텍스트": (".txt",),
}
DOCUMENT_TYPE_BY_EXT = {ext: label for label, extensions in DOCUMENT_TYPES.items() for ext in extensions}
BASE_CATEGORIES = ("문서", "이미지", "압축파일", INSTALLER_CATEGORY, "미디어(영상·음성)", "개발·데이터", "기타")
DEFAULT_OUTPUT_NAMES = frozenset(name.casefold() for name in BASE_CATEGORIES)
PHOTO_DATE_PERIODS = {"year": 4, "month": 7, "day": 10}


@dataclass
class DownloadItem:
    path: str
    filename: str
    ext: str
    category: str
    size: int
    mtime: float
    source_snapshot: tuple | None = None
    sort_date: PhotoSortDate | None = None


@dataclass
class MovePlanItem:
    source_path: str
    target_path: str
    category: str
    filename: str
    size: int
    is_conflict: bool = False
    custom_destination: bool = False
    preflight_error: str = ""
    destination_missing: bool = False
    source_snapshot: tuple | None = None
    sort_date: PhotoSortDate | None = None
    collection_sha256: str | None = None
    duplicate: bool = False
    integrity: str | None = None
    staged_copy: str | None = None


@dataclass(frozen=True)
class CollectionScope:
    sources: tuple[Path, ...]
    destination: Path
    extensions: frozenset[str]
    recursive: bool
    relative: bool
    copy: bool


@dataclass
class DownloadsScanResult:
    downloads_path: str
    items: List[DownloadItem] = field(default_factory=list)
    category_counts: Dict[str, int] = field(default_factory=lambda: dict.fromkeys(BASE_CATEGORIES, 0))
    category_sizes: Dict[str, int] = field(default_factory=lambda: dict.fromkeys(BASE_CATEGORIES, 0))
    total_files: int = 0
    total_bytes: int = 0


def get_downloads_folder() -> str:
    """Detect Windows Downloads folder path dynamically via registry or fallback."""
    # 1. Try Windows User Shell Folders registry
    try:
        reg_key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        )
        val, _ = winreg.QueryValueEx(reg_key, "{374DE290-123F-4565-9164-39C4925E467B}")
        winreg.CloseKey(reg_key)
        expanded = os.path.expandvars(val)
        if os.path.isdir(expanded):
            return expanded
    except Exception:
        pass

    # 2. Try standard Path.home() / "Downloads"
    home_dl = Path.home() / "Downloads"
    if home_dl.is_dir():
        return str(home_dl)

    # 3. Fallback to USERPROFILE\Downloads
    userprofile = os.environ.get("USERPROFILE")
    if userprofile:
        fallback = os.path.join(userprofile, "Downloads")
        if os.path.isdir(fallback):
            return fallback

    return str(Path.home())


# Extensions indicating ongoing downloads that should NEVER be moved
IN_PROGRESS_EXTS = {".crdownload", ".part", ".download", ".opdownload", ".jy_moving", ".jy_collecting"}


def is_in_progress_download(filename: str) -> bool:
    """Check if the file is currently being downloaded by browsers."""
    fn = filename.lower()
    return any(fn.endswith(ext) for ext in IN_PROGRESS_EXTS)


def get_category_for_ext(ext: str) -> str:
    """Return category name for an extension."""
    extension = ext.lower()
    return EXT_CATEGORIES.get(extension, "문서" if extension in DOCUMENT_TYPE_BY_EXT else "기타")


def _custom_output_folders(root: Path, destinations: dict[str, str]) -> set[Path]:
    return {Path(path) for path in destinations.values() if Path(path) != root and within(path, root)}


def _smart_file_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SafetyError("일반 파일만 이동할 수 있습니다. 링크 또는 재분석 지점이 포함되어 있습니다")
    reason = is_system_or_runtime_protected(path)[1]
    if reason:
        raise SafetyError(reason)
    if path.name.lower() in PROTECTED_NAMES or path.name.lower().startswith(".env."):
        raise SafetyError("환경설정 또는 시스템 관리 파일입니다")
    check_user_protection(path, recursive=True)
    if is_cloud_sync_path(str(path)) or is_cloud_file_online_only(str(path)):
        raise SafetyError("클라우드 동기화 또는 온라인 전용 파일입니다")
    return info


def _read_sort_date(path: Path, info: os.stat_result, now: datetime, *, use_mtime: bool) -> PhotoSortDate:
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if (not os.path.samestat(info, opened)
                or (opened.st_size, opened.st_mtime_ns) != (info.st_size, info.st_mtime_ns)):
            raise SafetyError("촬영일을 읽는 중 원본 파일이 교체되었습니다")
        sort_date = read_photo_sort_date(stream, now, mtime=info.st_mtime if use_mtime else None)
    if fingerprint(path.lstat()) != fingerprint(info):
        raise SafetyError("촬영일을 읽는 중 원본 파일이 변경되었습니다")
    return sort_date


def scan_downloads(
    target_dir: Optional[str | Path] = None,
    recursive: bool = False,
    callback: Optional[Callable[[str, int], bool]] = None,
    *,
    destinations: dict[str, str] | None = None,
    smart_scope: bool = False,
    detailed_documents: bool = False,
    photo_period: str | None = None,
    use_mtime: bool = False,
    collection_extensions: frozenset[str] | None = None,
    excluded_tree: Path | None = None,
) -> DownloadsScanResult:
    """Categorize files without entering protected trees or sorting destinations."""
    collecting = collection_extensions is not None
    checked = smart_scope or recursive or photo_period is not None or collecting
    if checked:
        root, exists = validate_download_destination(str(target_dir or get_downloads_folder()), smart_scope=True)
        if not exists:
            raise SafetyError("분석할 폴더가 존재하지 않습니다")
    else:
        root = Path(target_dir or get_downloads_folder()).resolve()
    rules = destinations or {}
    outputs = {key(path) for path in _custom_output_folders(root, rules)} if checked else set()
    if excluded_tree is not None:
        outputs.add(key(excluded_tree))
    result = DownloadsScanResult(downloads_path=str(root))
    now = datetime.now().astimezone() if photo_period is not None else None
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            if checked and directory != root:
                canonical, exists = validate_download_destination(str(directory), smart_scope=True)
                if not exists or canonical != directory:
                    continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if (recursive and (collecting or entry.name.casefold() not in DEFAULT_OUTPUT_NAMES)
                                    and key(entry.path) not in outputs):
                                pending.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=not checked) or is_in_progress_download(entry.name):
                            continue
                        file_path = Path(entry.path)
                        ext = file_path.suffix.lower()
                        if collecting and collection_extensions and ext not in collection_extensions:
                            continue
                        if now is not None and ext not in PHOTO_DATE_EXTENSIONS:
                            continue
                        info = _smart_file_stat(file_path) if checked else entry.stat(follow_symlinks=False)
                        snapshot = fingerprint(info) if checked else None
                        sort_date = _read_sort_date(file_path, info, now, use_mtime=use_mtime) if now is not None else None
                    except (OSError, SafetyError):
                        continue
                    if sort_date is not None:
                        category = "이미지"
                    elif ext in rules:
                        category = CUSTOM_CATEGORY
                    elif detailed_documents and ext in DOCUMENT_TYPE_BY_EXT:
                        category = DOCUMENT_TYPE_BY_EXT[ext]
                    else:
                        category = get_category_for_ext(ext)
                    result.items.append(DownloadItem(str(file_path), entry.name, ext, category,
                                                     info.st_size, info.st_mtime, snapshot, sort_date))
                    result.category_counts[category] = result.category_counts.get(category, 0) + 1
                    result.category_sizes[category] = result.category_sizes.get(category, 0) + info.st_size
                    result.total_files += 1
                    result.total_bytes += info.st_size
                    if callback and callback(str(file_path), result.total_files):
                        return result
        except (OSError, SafetyError):
            if checked and directory == root:
                raise
    return result


def collection_hashes(destination: Path, sizes: set[int]) -> dict[tuple[int, str], str]:
    """Index existing, accessible destination files of relevant sizes."""
    root, exists = validate_download_destination(str(destination), smart_scope=True)
    if not exists or not sizes:
        return {}
    files = scan_downloads(root, recursive=True, collection_extensions=frozenset())
    hashes = {}
    for item in files.items:
        if item.size not in sizes:
            continue
        try:
            validate_download_destination(str(Path(item.path).parent), smart_scope=True)
            evidence = move_file_evidence(item.path)
            if evidence["size"] == item.size:
                hashes.setdefault((item.size, evidence["sha256"]), item.path)
        except (OSError, SafetyError, ValueError):
            continue
    return hashes


def build_collection_plan(items: list[DownloadItem], scope: CollectionScope) -> list[MovePlanItem]:
    """Reserve exact targets and distinguish repeated content from path collisions."""
    hashes = collection_hashes(scope.destination, {item.size for item in items})
    plan = []
    by_target: dict[Path, list[MovePlanItem]] = {}
    mode = "상대경로 충돌" if scope.relative else "평면 모으기 동명 충돌"
    for item in items:
        source = Path(item.path)
        root = next(root for root in scope.sources if source.is_relative_to(root))
        target = scope.destination / (source.relative_to(root) if scope.relative else source.name)
        entry = MovePlanItem(item.path, str(target), item.category, item.filename, item.size,
                             source_snapshot=item.source_snapshot)
        plan.append(entry)
        try:
            entry.destination_missing = not validate_custom_move(item.path, str(target), smart_scope=True)
            if not scope.copy:
                require_same_move_volume(source, target)
            if fingerprint(_smart_file_stat(source)) != item.source_snapshot:
                raise SafetyError("분석 이후 원본 파일이 변경되었습니다. 다시 분석하세요")
            entry.collection_sha256 = move_file_evidence(item.path)["sha256"]
            existing = hashes.get((item.size, entry.collection_sha256))
            if os.path.lexists(target) and (not existing or Path(existing) != target):
                # A different identical file elsewhere cannot make an occupied target safe.
                try:
                    _smart_file_stat(target)
                    target_evidence = move_file_evidence(str(target))
                except (OSError, SafetyError, ValueError):
                    target_evidence = {}
                if target_evidence.get("sha256") != entry.collection_sha256:
                    entry.is_conflict = True
                    entry.preflight_error = f"{mode} · 목적지 경로가 이미 사용 중입니다"
                    continue
                existing = str(target)
            if existing:
                entry.duplicate = True
                entry.preflight_error = f"SHA-256 동일 파일 · {existing}"
                continue
            by_target.setdefault(target, []).append(entry)
        except (OSError, SafetyError, ValueError) as exc:
            reason = str(exc)
            if scope.relative and "목적지 경로에 일반 폴더가 아닌 항목" in reason:
                reason = f"{mode} · {reason}"
            entry.preflight_error = reason

    for target, entries in by_target.items():
        for parent in target.parents:
            if parent in by_target:
                for entry in (*entries, *by_target[parent]):
                    entry.is_conflict = True
                    entry.preflight_error = f"{mode} · 배치에서 파일과 폴더가 같은 경로를 사용합니다"
        if len({entry.collection_sha256 for entry in entries}) > 1:
            for entry in entries:
                entry.is_conflict = True
                entry.preflight_error = f"{mode} · 다른 내용의 파일이 같은 경로를 사용합니다"

    approved_hashes: dict[str, str] = {}
    for entry in plan:
        if entry.preflight_error or entry.collection_sha256 is None:
            continue
        previous = approved_hashes.setdefault(entry.collection_sha256, entry.source_path)
        if previous != entry.source_path:
            entry.duplicate = True
            entry.preflight_error = f"SHA-256 동일 파일 · 같은 작업의 {previous}"
    return plan


def resolve_collision(target_dir: str, filename: str) -> Tuple[str, bool]:
    """Resolve file collision by appending (1), (2), etc.

    Returns:
        (unique_target_path, was_renamed)
    """
    base, ext = os.path.splitext(filename)
    dest_path = os.path.join(target_dir, filename)
    if not os.path.exists(dest_path):
        return dest_path, False

    counter = 1
    while True:
        new_name = f"{base} ({counter}){ext}"
        new_path = os.path.join(target_dir, new_name)
        if not os.path.exists(new_path):
            return new_path, True
        counter += 1


def build_organization_plan(
    items: List[DownloadItem],
    target_base_dir: Optional[str | Path] = None,
    category_subfolder_map: Optional[Dict[str, str]] = None,
    *,
    destinations: dict[str, str] | None = None,
    source_root: Path | None = None,
    detailed_documents: bool = False,
    photo_period: str | None = None,
) -> List[MovePlanItem]:
    """Create preview move plan for downloads organization with collision handling."""
    if not items:
        return []

    plan: List[MovePlanItem] = []
    # Track planned target paths in memory to avoid internal collisions
    allocated_paths: set[str] = set()
    rules = destinations or {}
    outputs = _custom_output_folders(source_root, rules) if source_root is not None else set()
    seen_sources: set[str] = set()

    for item in items:
        if key(item.path) in seen_sources:
            continue
        seen_sources.add(key(item.path))
        base_dir = str(target_base_dir) if target_base_dir else os.path.dirname(item.path)
        if photo_period is not None:
            if item.sort_date is None:
                continue
            custom = None
            category = "이미지"
            captured = item.sort_date.value
            date_folder = captured.isoformat()[:PHOTO_DATE_PERIODS[photo_period]] if captured else "미확인"
            subfolder = os.path.join(category, date_folder)
        else:
            custom = rules.get(item.ext)
            detail = DOCUMENT_TYPE_BY_EXT.get(item.ext) if detailed_documents else None
            category = CUSTOM_CATEGORY if custom else detail or (
                get_category_for_ext(item.ext) if destinations is not None else item.category
            )
            subfolder = (category_subfolder_map or {}).get(category, category)
            if detail and not custom:
                subfolder = os.path.join("문서", subfolder)
        target_dir = custom or os.path.join(base_dir, subfolder)

        # Collision avoidance against disk and current batch
        base_name, ext = os.path.splitext(item.filename)
        candidate_path = os.path.join(target_dir, item.filename)
        is_conflict = False
        destination_missing = False
        preflight_error = ""
        if custom or source_root is not None:
            try:
                if source_root is not None:
                    if not within(item.path, source_root):
                        raise SafetyError("스마트 정리의 검사 범위를 벗어난 파일입니다")
                    relative_parent = Path(item.path).parent.relative_to(source_root)
                    if (any(part.casefold() in DEFAULT_OUTPUT_NAMES for part in relative_parent.parts)
                            or any(within(item.path, output) for output in outputs)):
                        raise SafetyError("이미 분류 목적지에 있는 파일입니다")
                    if custom and within(source_root, custom):
                        raise SafetyError("정리할 폴더와 같거나 그 상위에 있는 사용자 목적지는 사용할 수 없습니다")
                destination_missing = not validate_custom_move(item.path, candidate_path, smart_scope=source_root is not None)
                if source_root is not None and fingerprint(_smart_file_stat(Path(item.path))) != item.source_snapshot:
                    raise SafetyError("분석 이후 원본 파일이 변경되었습니다. 다시 분석하세요")
            except (OSError, SafetyError) as exc:
                preflight_error = str(exc)

        if not preflight_error:
            try:
                require_same_move_volume(item.path, candidate_path)
            except (OSError, SafetyError) as exc:
                preflight_error = str(exc)

        if not preflight_error and (os.path.lexists(candidate_path) or key(candidate_path) in allocated_paths):
            is_conflict = True
            counter = 1
            while True:
                new_candidate = os.path.join(target_dir, f"{base_name} ({counter}){ext}")
                if not os.path.lexists(new_candidate) and key(new_candidate) not in allocated_paths:
                    candidate_path = new_candidate
                    break
                counter += 1

        if not preflight_error:
            allocated_paths.add(key(candidate_path))
        plan.append(
            MovePlanItem(
                source_path=item.path,
                target_path=candidate_path,
                category=category,
                filename=item.filename,
                size=item.size,
                is_conflict=is_conflict,
                custom_destination=bool(custom),
                preflight_error=preflight_error,
                destination_missing=destination_missing,
                source_snapshot=item.source_snapshot,
                sort_date=item.sort_date,
            )
        )

    return plan


def execute_organization_plan(
    plan: List[MovePlanItem],
    callback: Optional[Callable[[MovePlanItem, bool, str], None]] = None,
    *,
    history: CleanupHistory | None = None,
    strict_targets: bool = False,
    restore_before_publish: Callable[[str], None] | None = None,
    copy_only: bool = False,
) -> Tuple[int, int, List[str]]:
    """Execute organization plan by moving files safely into category subfolders.

    Returns:
        (moved_count, failed_count, error_messages)
    """
    moved_count = 0
    failed_count = 0
    errors: List[str] = []

    for item in plan:
        # Pre-execution Safety Checks
        if item.preflight_error or is_cloud_sync_path(item.source_path) or is_cloud_sync_path(os.path.dirname(item.target_path)):
            failed_count += 1
            msg = item.preflight_error or (
                f"클라우드 동기화 보호로 이동 차단: {item.source_path} ({get_cloud_protection_reason(item.source_path)})"
            )
            errors.append(msg)
            if history is not None:
                history.add(item.source_path, "건너뜀" if item.duplicate else "보호",
                            msg, destination=os.path.abspath(item.target_path))
            if callback:
                callback(item, False, msg)
            continue

        if not os.path.lexists(item.source_path):
            failed_count += 1
            msg = f"원본 파일이 존재하지 않아 건너뜀 (다른 프로세스에 의해 이동/삭제됨): {item.source_path}"
            errors.append(msg)
            if history is not None:
                history.add(item.source_path, "건너뜀", msg, destination=os.path.abspath(item.target_path))
            if callback:
                callback(item, False, msg)
            continue

        try:
            st = os.lstat(item.source_path)
            if is_link(st):
                failed_count += 1
                msg = f"심볼릭 링크/정션 파일은 안전을 위해 이동 차단: {item.source_path}"
                errors.append(msg)
                if history is not None:
                    history.add(item.source_path, "보호", msg, destination=os.path.abspath(item.target_path))
                if callback:
                    callback(item, False, msg)
                continue
            cur_sz = st.st_size
            if (strict_targets or item.size > 0) and cur_sz != item.size:
                failed_count += 1
                msg = f"검사 이후 파일 크기가 변경되어 안전을 위해 건너뜀 ({item.size:,} B -> {cur_sz:,} B): {item.source_path}"
                errors.append(msg)
                if history is not None:
                    history.add(item.source_path, "건너뜀", msg, destination=os.path.abspath(item.target_path))
                if callback:
                    callback(item, False, msg)
                continue
        except OSError as e:
            failed_count += 1
            msg = f"파일 접근 상태 확인 실패: {item.source_path} ({e})"
            errors.append(msg)
            if history is not None:
                history.add(item.source_path, "실패", msg, destination=os.path.abspath(item.target_path))
            if callback:
                callback(item, False, msg)
            continue

        target_dir = os.path.dirname(item.target_path)
        dest_path = item.target_path
        destination_created = False
        source_evidence = None
        collecting = item.collection_sha256 is not None
        operation = "복사" if copy_only else "이동"
        # Re-verify collision at execution time
        try:
            _verify_move_destination(item, dest_path, strict_targets)
            while not strict_targets and os.path.exists(dest_path):
                dest_path, _ = resolve_collision(target_dir, os.path.basename(dest_path))
            check_user_protection(item.source_path, recursive=True)
            check_user_protection(dest_path, recursive=True)
            if not copy_only:
                require_same_move_volume(item.source_path, dest_path)
            if collecting:
                source_evidence = _verify_collection_content(item, item.source_path)
            elif history is not None:
                try:
                    validate_download_destination(os.path.dirname(item.source_path))
                    validate_download_destination(target_dir)
                    source_evidence = move_file_evidence(item.source_path)
                except (OSError, SafetyError, ValueError):
                    # Evidence availability must not change the established forward move.
                    source_evidence = None
            if restore_before_publish is None:
                if item.source_snapshot is not None:
                    _verify_move_destination(item, dest_path, strict_targets)
                os.makedirs(target_dir, exist_ok=True)
            if not copy_only:
                # Never overwrite: ensure dest_path is unique right before rename
                while not strict_targets and os.path.exists(dest_path):
                    dest_path, _ = resolve_collision(target_dir, os.path.basename(dest_path))
                try:
                    _verify_move_destination(item, dest_path, strict_targets)
                    check_user_protection(item.source_path, recursive=True)
                    check_user_protection(dest_path, recursive=True)
                    if restore_before_publish is not None:
                        restore_before_publish(item.source_path)
                    if collecting:
                        _verify_collection_content(item, item.source_path)
                    require_same_move_volume(item.source_path, dest_path)
                    os.rename(item.source_path, dest_path)
                except FileExistsError:
                    if strict_targets:
                        raise
                    dest_path, _ = resolve_collision(target_dir, os.path.basename(dest_path))
                    check_user_protection(item.source_path, recursive=True)
                    check_user_protection(dest_path, recursive=True)
                    require_same_move_volume(item.source_path, dest_path)
                    os.rename(item.source_path, dest_path)
                destination_created = True
            else:
                # Copy to a staging file, verify the data, then publish without overwriting.
                while not strict_targets and os.path.exists(dest_path):
                    dest_path, _ = resolve_collision(target_dir, os.path.basename(dest_path))
                check_user_protection(dest_path)
                if item.source_snapshot is not None:
                    _verify_move_destination(item, dest_path, strict_targets)
                suffix = ".jy_collecting" if collecting else ".jy_moving"
                with tempfile.NamedTemporaryFile(suffix=suffix, dir=target_dir, delete=False) as temporary:
                    tmp_dest = temporary.name
                if collecting:
                    item.staged_copy = tmp_dest
                    item.integrity = "UNVERIFIED"
                try:
                    check_user_protection(tmp_dest)
                    shutil.copy2(item.source_path, tmp_dest)
                    if collecting:
                        _verify_collection_content(item, tmp_dest)
                        item.integrity = "VERIFIED"
                    else:
                        with open(item.source_path, "rb") as source, open(tmp_dest, "rb") as staged:
                            if (os.path.getsize(tmp_dest) != cur_sz
                                    or hashlib.file_digest(source, "sha256").digest()
                                    != hashlib.file_digest(staged, "sha256").digest()):
                                raise OSError("복사 무결성 검증 실패")
                    while not strict_targets and os.path.exists(dest_path):
                        dest_path, _ = resolve_collision(target_dir, os.path.basename(dest_path))
                    check_user_protection(item.source_path, recursive=True)
                    try:
                        _verify_move_destination(item, dest_path, strict_targets)
                        check_user_protection(tmp_dest)
                        check_user_protection(dest_path)
                        os.rename(tmp_dest, dest_path)
                    except FileExistsError:
                        if strict_targets:
                            raise
                        dest_path, _ = resolve_collision(target_dir, os.path.basename(dest_path))
                        check_user_protection(item.source_path, recursive=True)
                        check_user_protection(tmp_dest)
                        check_user_protection(dest_path)
                        os.rename(tmp_dest, dest_path)
                    destination_created = True
                    if collecting:
                        item.staged_copy = None
                        item.integrity = "UNVERIFIED"
                        validate_custom_move(item.source_path, dest_path, smart_scope=True)
                        _verify_collection_content(item, dest_path)
                        item.integrity = "VERIFIED"
                except Exception:
                    if not collecting and os.path.exists(tmp_dest):
                        try:
                            check_user_protection(tmp_dest)
                            os.unlink(tmp_dest)
                        except (OSError, SafetyError):
                            pass
                    raise

            # Post-move verification
            if collecting and not copy_only:
                item.integrity = "UNVERIFIED"
                _verify_collection_content(item, dest_path)
                item.integrity = "VERIFIED"
            if os.path.exists(dest_path) and os.path.getsize(dest_path) == cur_sz:
                moved_count += 1
                if history is not None:
                    history.add(item.source_path, "성공", f"{operation} 완료", destination=os.path.abspath(dest_path), size=cur_sz)
                    if source_evidence is not None and not copy_only:
                        try:
                            check_user_protection(dest_path, recursive=True)
                            validate_download_destination(target_dir)
                            dest_evidence = move_file_evidence(dest_path)
                            if (source_evidence["sha256"] == dest_evidence["sha256"]
                                    and cur_sz == dest_evidence["size"]
                                    and source_evidence["identity"] == dest_evidence["identity"]):
                                history.records[-1]["cleanup"]["move"] = dest_evidence
                        except (OSError, SafetyError, ValueError):
                            history.records[-1]["detail"] += " · 복원 증거 확인 불가"
                if callback:
                    callback(item, True, "이동 완료")
            else:
                failed_count += 1
                err_msg = f"{operation} 후 파일 무결성 검증 실패: {item.source_path} -> {dest_path}"
                errors.append(err_msg)
                if history is not None:
                    history.add(item.source_path, "실패", err_msg, destination=os.path.abspath(dest_path))
                if callback:
                    callback(item, False, err_msg)
        except Exception as e:
            failed_count += 1
            err_msg = f"{operation} 실패: {item.source_path} -> {dest_path} ({e})"
            if item.staged_copy:
                err_msg += f" · 임시 복사 경로 {item.staged_copy}"
            errors.append(err_msg)
            if history is not None:
                outcome = "보호" if isinstance(e, SafetyError) else "실패"
                if destination_created:
                    err_msg += " · 목적지 생성 이후 작업 중단"
                history.add(item.source_path, outcome, err_msg, destination=os.path.abspath(dest_path))
            if callback:
                callback(item, False, err_msg)

    return moved_count, failed_count, errors


def _verify_move_destination(item: MovePlanItem, destination: str, strict: bool) -> None:
    if item.custom_destination or item.source_snapshot is not None:
        validate_custom_move(item.source_path, destination, smart_scope=item.source_snapshot is not None)
    if item.source_snapshot is not None:
        source = Path(item.source_path)
        info = _smart_file_stat(source)
        if fingerprint(info) != item.source_snapshot:
            raise SafetyError("분석 이후 원본 파일이 변경되었습니다. 다시 분석하세요")
        if item.sort_date is not None:
            current = _read_sort_date(source, info, datetime.now().astimezone(), use_mtime=item.sort_date.basis == "MTIME")
            if current != item.sort_date:
                raise SafetyError("분석 이후 사진의 날짜 분류 근거가 변경되었습니다. 다시 분석하세요")
    if strict and os.path.lexists(destination):
        raise OSError("미리보기 이후 목적지가 사용 중입니다. 다시 미리보기 하세요")


def _verify_collection_content(item: MovePlanItem, path: str) -> dict:
    evidence = move_file_evidence(path)
    if evidence["size"] != item.size or evidence["sha256"] != item.collection_sha256:
        if path != item.source_path:
            item.integrity = "MISMATCH"
        raise SafetyError("승인된 SHA-256 또는 파일 크기와 일치하지 않습니다")
    return evidence


def move_file_evidence(path: str) -> dict:
    """Hash a stable ordinary file and retain its filesystem identity."""
    def signature(info):
        if is_link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
            raise SafetyError("일반 파일의 단일 파일 식별자를 확인할 수 없습니다")
        return [info.st_dev, info.st_ino, getattr(info, "st_birthtime_ns", info.st_ctime_ns),
                info.st_mtime_ns, info.st_size]

    if is_cloud_file_online_only(path):
        raise SafetyError("온라인 전용 클라우드 파일입니다")
    initial = signature(os.lstat(path))
    with open(path, "rb") as stream:
        if signature(os.fstat(stream.fileno())) != initial:
            raise SafetyError("파일이 확인 중에 교체되었습니다")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if signature(os.fstat(stream.fileno())) != initial or signature(os.lstat(path)) != initial:
            raise SafetyError("파일이 확인 중에 변경되었습니다")
    return {"size": initial[-1], "sha256": digest, "identity": initial}
