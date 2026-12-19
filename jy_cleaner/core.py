"""Read-only candidate discovery and revalidation. No deletion lives here."""
from __future__ import annotations

import ctypes
import functools
import json
import importlib.util
import hashlib
import configparser
import ntpath
import os
from pathlib import Path
import sqlite3
import stat
import re
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from ctypes import wintypes
import zipfile
from contextlib import closing, contextmanager
from collections import deque

from .cloud_sync import _is_cloud_path, is_cloud_file_online_only, is_cloud_sync_path

CACHE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis"}
BACKUP_DIRS = {"backup", "backups", "_backup", "_backups"}
PROTECTED_DIRS = {".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules",
                  "site-packages", "dist-packages", "steamapps", "windowsapps", "games",
                  "gog games", "epic games", "program files", "program files (x86)", "programdata"}
BROWSER_RUNTIME_DIRS = {
    "session storage", "sessions", "local storage", "indexeddb",
    "user data", "webcache", "service worker", "file system",
    "network persistent state", "blob_storage", "code cache",
    "gpucache", "dawncache"
}
RUNTIME_PROJECT_DIRS = {
    "node_modules", ".venv", "venv", "env", ".git", ".hg", ".svn",
    "site-packages", "dist-packages", ".codex", ".vscode", ".cursor",
    ".antigravity", ".gemini", ".idea", ".gradle"
}
PROTECTED_NAMES = {".env", ".gitignore", ".gitattributes", ".gitmodules", "pipfile", "pipfile.lock", "poetry.lock", "uv.lock", "dockerfile", "makefile", "desktop.ini", "thumbs.db"}
PROTECTED_SUFFIXES = {
    ".jy_collecting", ".jy_moving",
    ".py", ".pyw", ".pyi", ".ipynb", ".js", ".jsx", ".ts", ".tsx", ".c", ".h",
    ".cpp", ".hpp", ".cs", ".java", ".go", ".rs", ".rb", ".php", ".sh", ".bat", ".cmd", ".ps1",
    ".sql", ".db", ".sqlite", ".sqlite3", ".mdb", ".accdb", ".db3", ".dbf", ".duckdb",
    ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".config", ".xml", ".env",
    ".exe", ".dll", ".pyd", ".msi", ".sys", ".lnk", ".url", ".pem", ".key", ".pfx",
    ".pt", ".pth", ".onnx", ".safetensors", ".h5", ".hdf5", ".ckpt", ".bin", ".pkl", ".npy", ".npz",
    ".gguf", ".ggml", ".tflite", ".pb", ".model", ".weights", ".faiss",
    ".pak", ".pck", ".vpk", ".wad", ".uasset", ".umap", ".assets", ".bundle", ".rpf", ".unity3d",
    ".html", ".css", ".scss", ".vue", ".svelte", ".kt", ".swift", ".scala", ".r", ".jl", ".lua", ".dart",
    ".wim", ".esd", ".vhd", ".vhdx", ".tib", ".mrimg",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf", ".txt", ".md",
    ".csv", ".jpg", ".jpeg", ".png", ".heic", ".psd", ".svg", ".hwp", ".hwpx",
    ".mpq", ".dc6", ".sprite", ".texture", ".particles", ".ttf", ".otf", ".webm",
    ".reg", ".ffpreset", ".spec", ".blf", ".regtrans-ms",
}
SYSTEM_NAMES = {"$recycle.bin", "system volume information", "$windows.~bt", "$windows.~ws", "recovery", "windows"}
SAFE, REVIEW, PROTECTED = "자동 정리 확정", "판단 불확실", "삭제 보호"
POLICY = "정책 적용 시 일괄 정리"

# v2.0 범용 4대 분류 체계
CAT_SAFE = "안전 정리 가능"
CAT_REVIEW = "사용자 검토 필요"
CAT_ANALYSIS = "추가 분석 필요"
CAT_PROTECTED = "보호 파일"
ALL_CATEGORIES_V2 = (CAT_SAFE, CAT_REVIEW, CAT_ANALYSIS, CAT_PROTECTED)

LARGE_FILE_BYTES = 512 * 1024 * 1024
OLD_FILE_DAYS = 365
PROGRAM_MARKERS = (".exe", ".msi", ".dll", ".pyd", ".dist-info", ".egg-info")
BACKUP_PATTERN = re.compile(r"^(?:backup_before_|backup_|before_|old_version_|previous_version_)", re.I)


def backup_name(path: Path) -> bool:
    name = path.name.lower()
    return name in BACKUP_DIRS or name.endswith(("_backup", "-backup")) or bool(BACKUP_PATTERN.match(name))


def is_windows_registry_file(path: Path) -> bool:
    name = path.name.lower()
    if name.startswith(("ntuser.dat", "usrclass.dat")):
        return True
    if name.endswith((".regtrans-ms", ".blf")):
        return True
    return False


def is_system_or_runtime_protected(path: Path | str) -> tuple[bool, str]:
    """Check if a path is protected by Windows system, registry, browser session/runtime, or dev environment."""
    p_str = str(path)
    base_name = os.path.basename(p_str).lower()
    if base_name.startswith(("ntuser.dat", "usrclass.dat")):
        return True, "Windows 사용자 레지스트리 하이브 및 트랜잭션 로그 보호"
    if base_name.endswith((".regtrans-ms", ".blf")):
        return True, "Windows 사용자 레지스트리 하이브 및 트랜잭션 로그 보호"

    norm_path = p_str.lower().replace("/", "\\")
    parts = [part for part in norm_path.split("\\") if part]
    for part in parts:
        if part in SYSTEM_NAMES:
            return True, f"Windows 시스템 보호 폴더: {part}"
        if part in PROTECTED_DIRS:
            return True, f"프로그램/설치 환경 보호 폴더: {part}"
        if part in BROWSER_RUNTIME_DIRS:
            return True, f"웹 브라우저 세션/스토리지 런타임 데이터 보호: {part}"
        if part in RUNTIME_PROJECT_DIRS:
            return True, f"개발 환경 및 런타임 의존성 모듈 보호: {part}"

    return False, ""


class SafetyError(Exception):
    pass


class ScanCancelled(Exception):
    pass


def key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


def within(path: Path | str, root: Path | str) -> bool:
    p_str = os.path.normcase(os.path.abspath(str(path)))
    r_str = os.path.normcase(os.path.abspath(str(root)))
    if p_str == r_str:
        return True
    sep = os.sep
    if not r_str.endswith(sep):
        r_str += sep
    return p_str.startswith(r_str)


class _SystemTime(ctypes.Structure):
    _fields_ = [(name, wintypes.WORD) for name in (
        "year", "month", "weekday", "day", "hour", "minute", "second", "millisecond",
    )]


@functools.lru_cache(maxsize=2)
def _windows_time_conversion(to_utc: bool):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = kernel.TzSpecificLocalTimeToSystemTimeEx if to_utc else kernel.SystemTimeToTzSpecificLocalTimeEx
    convert.argtypes = [ctypes.c_void_p, ctypes.POINTER(_SystemTime), ctypes.POINTER(_SystemTime)]
    convert.restype = wintypes.BOOL
    return convert


def windows_convert_time(value: datetime, *, to_utc: bool) -> datetime:
    source = _SystemTime(value.year, value.month, 0, value.day, value.hour, value.minute, value.second, 0)
    output = _SystemTime()
    if not _windows_time_conversion(to_utc)(None, ctypes.byref(source), ctypes.byref(output)):
        raise ctypes.WinError(ctypes.get_last_error())
    return datetime(output.year, output.month, output.day, output.hour, output.minute, output.second)


def is_link(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


USER_FOLDER_REASON = "사용자 지정 보호 폴더"


def _protection_db() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JY_File_Cleaner" / "protected_folders.sqlite3"


def _create_protected_folders_table(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS protected_folders (path_key TEXT PRIMARY KEY, path TEXT NOT NULL)"
    )


def _protection_path(value: Path | str) -> Path:
    path = Path(value)
    if not path.is_absolute() or "\0" in str(path):
        raise SafetyError("전체 폴더 경로를 입력하세요")
    if os.name == "nt" and (
        not re.fullmatch(r"[A-Za-z]:", path.drive)
        or any(ntpath.isreserved(part) for part in path.parts[1:] if part != "..")
    ):
        raise SafetyError("Windows 로컬 경로를 확인할 수 없습니다")
    return Path(os.path.abspath(path))


def _resolve_protection_path(path: Path) -> Path:
    # Resolve aliases on the existing prefix even for an output that does not yet exist.
    suffix = []
    while True:
        try:
            return _protection_path(path.resolve(strict=True).joinpath(*reversed(suffix)))
        except FileNotFoundError:
            if path == path.parent or os.path.lexists(path):
                raise
            suffix.append(path.name)
            path = path.parent


def protected_folders() -> tuple[Path, ...]:
    database = _protection_db()
    try:
        database.lstat()
    except FileNotFoundError:
        return ()
    except OSError as exc:
        raise SafetyError("보호 폴더 설정을 확인할 수 없습니다") from exc
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            rows = connection.execute("SELECT path FROM protected_folders ORDER BY path_key")
            return tuple(_protection_path(value) for (value,) in rows)
    except (sqlite3.Error, TypeError, ValueError) as exc:
        raise SafetyError("보호 폴더 설정을 읽을 수 없습니다") from exc


def update_protected_folder(value: str, *, register: bool) -> bool:
    if not isinstance(value, str) or not value:
        raise SafetyError("보호 폴더 경로를 입력하세요")
    path = _protection_path(value)
    if path == path.parent:
        raise SafetyError("드라이브 루트 전체는 등록할 수 없습니다")
    try:
        if register:
            for parent in (path, *path.parents):
                st = parent.lstat()
                if is_link(st):
                    raise SafetyError("심볼릭 링크와 정션을 통과하는 경로는 등록할 수 없습니다")
                if not stat.S_ISDIR(st.st_mode):
                    raise SafetyError("존재하는 폴더만 등록할 수 있습니다")
            path = _resolve_protection_path(path)
        database = _protection_db()
        if not register and not database.exists():
            return False
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            if register:
                _create_protected_folders_table(connection)
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO protected_folders VALUES (?, ?)", (key(path), str(path))
                )
            else:
                # An unavailable folder can still be removed using its saved path.
                cursor = connection.execute("DELETE FROM protected_folders WHERE path_key = ?", (key(path),))
                if not cursor.rowcount:
                    canonical = _resolve_protection_path(path)
                    cursor = connection.execute("DELETE FROM protected_folders WHERE path_key = ?", (key(canonical),))
            return cursor.rowcount > 0
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise SafetyError(f"보호 폴더 설정을 변경할 수 없습니다: {exc}") from exc


def user_protection_reason(path: Path | str, *, recursive=False) -> str:
    """Check both the written path and its Windows-resolved target before mutation."""
    try:
        roots = protected_folders()
        database = _protection_db()

        def matches(candidate):
            return any(within(candidate, root) or (recursive and within(root, candidate)) for root in roots)

        if matches(path) or within(path, database) or (recursive and within(database, path)):
            return USER_FOLDER_REASON
        if roots or database.exists():
            resolved = _resolve_protection_path(_protection_path(os.path.abspath(path)))
            if matches(resolved) or within(resolved, database) or (recursive and within(database, resolved)):
                return USER_FOLDER_REASON
    except (SafetyError, OSError, ValueError):
        return "사용자 지정 보호 폴더 상태를 확인할 수 없어 차단했습니다"
    return ""


def check_user_protection(path: Path | str, *, recursive=False) -> None:
    reason = user_protection_reason(path, recursive=recursive)
    if reason:
        raise SafetyError(reason)


def fingerprint(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
            getattr(st, "st_file_attributes", 0))


@dataclass(frozen=True)
class FileFact:
    path: Path
    size: int
    modified: float
    mtime_ns: int
    ctime_ns: int
    snapshot: tuple = ()
    protected: bool = False


@dataclass(frozen=True)
class DuplicateGroup:
    digest: str
    members: tuple[FileFact, ...]


@dataclass(frozen=True)
class Finding:
    path: Path
    kind: str
    size: int
    modified: float
    reason: str
    safety: str = REVIEW
    group: str = ""


@dataclass(frozen=True)
class Candidate:
    path: Path
    category: str
    reason: str
    size: int
    modified: float
    snapshot: tuple
    safety: str = REVIEW
    details: str = ""
    evidence: str = ""
    duplicate_groups: tuple[DuplicateGroup, ...] = ()
    approval_id: str = ""
    approval_store: str = ""
    context_group: str = ""
    build_proof: tuple = ()
    analysis_steps: tuple = ()
    approval_digest: str = ""
    status_v2: str = ""
    role_desc: str = ""
    app_hint: str = ""
    impact_desc: str = ""
    recommendation: str = ""
    recommendation_reason: str = ""
    net_saving: int = 0


@dataclass
class FolderUsage:
    path: Path
    size: int = 0
    modified: float = 0
    incomplete: bool = False
    direct_incomplete: bool = False
    protection_reason: str = ""


@dataclass
class ScanResult:
    root: Path
    candidates: list[Candidate] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False
    protected: list[Candidate] = field(default_factory=list)
    folders: list[FolderUsage] = field(default_factory=list)
    files_seen: int = 0
    extension_usage: dict[str, tuple[int, int]] = field(default_factory=dict)
    folders_seen: int = 0
    findings: list[Finding] = field(default_factory=list)
    duplicates: list[DuplicateGroup] = field(default_factory=list)
    review_groups: dict = field(default_factory=dict)
    view_items: dict = field(default_factory=dict)
    view_ids: dict = field(default_factory=dict)
    safe_ids: set = field(default_factory=set)
    safe_bytes: int = 0
    analysis_views: dict = field(default_factory=dict)
    decision_base: tuple[Candidate, ...] = ()
    relations: dict = field(default_factory=dict)
    context_notes: list[str] = field(default_factory=list)
    policy_path: str = ""
    approved_ids: set = field(default_factory=set)
    approved_bytes: int = 0
    summary_groups: dict = field(default_factory=dict)
    summary_for_id: dict = field(default_factory=dict)
    summary_sections: dict = field(default_factory=dict)
    content_hashes: dict = field(default_factory=dict)
    policy_status: dict = field(default_factory=dict)
    dashboard_v2: dict = field(default_factory=dict)


@dataclass
class FileSearch:
    recursive: bool
    matches: list[tuple[Path, os.stat_result]] = field(default_factory=list)
    total_bytes: int = 0
    protected_count: int = 0
    error_count: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    status: str = "completed"

    def record_error(self, path: Path, exc: Exception):
        self.error_count += 1
        if len(self.errors) < 10:
            self.errors.append((str(path), str(exc)))


class Policy:
    def __init__(self, root: Path, scanning=False, program_cache=None):
        self.root = Path(os.path.abspath(root))
        self.root_norm = os.path.normcase(str(self.root))
        self.root_prefix = self.root_norm if self.root_norm.endswith(os.sep) else self.root_norm + os.sep
        self.scanning = scanning
        if scanning:
            self.user_folder_error = ""
            self.user_roots = ()
            self.resolved_root = self.root
            try:
                self.user_roots = protected_folders()
                if self.user_roots:
                    self.resolved_root = _resolve_protection_path(self.root)
            except (SafetyError, OSError, ValueError):
                self.user_folder_error = "사용자 지정 보호 폴더 상태를 확인할 수 없습니다"
        self.location_cache = set()
        self.context_cache = {}
        self.program_cache = program_cache if program_cache is not None else {}
        self.running = {key(Path(sys.executable)), key(Path(sys.argv[0]))}
        self.running.update(key(Path(m.__file__)) for m in tuple(sys.modules.values())
                            if getattr(m, "__file__", None))
        self.running.update(key(Path(m.__cached__)) for m in tuple(sys.modules.values())
                            if getattr(m, "__cached__", None))
        self.system_roots = [Path(os.path.abspath(p)) for p in (
            os.environ.get("SystemRoot", r"C:\Windows"),
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("ProgramData", r"C:\ProgramData"))]
        self.relevant_system_roots = [
            p for p in self.system_roots if within(self.root, p) or within(p, self.root)
        ]

    def check_ancestors(self, path: Path, allow_protected=False, st: os.stat_result | None = None, *,
                        normalized: str | None = None):
        if self.scanning:
            p_norm = normalized if normalized is not None else key(path)
            if p_norm != self.root_norm and not p_norm.startswith(self.root_prefix):
                raise SafetyError("선택한 검색 폴더 밖의 경로")
            parent_dir = path.parent
            if parent_dir in self.location_cache:
                parent_st = st if st is not None else path.lstat()
                if is_link(parent_st):
                    raise SafetyError("심볼릭 링크/정션/재분석 지점 제외")
                if path.name.lower() in SYSTEM_NAMES:
                    raise SafetyError("보호 폴더 제외")
                if self.relevant_system_roots and any(within(path, p) for p in self.relevant_system_roots):
                    raise SafetyError("시스템 폴더 제외")
                if not allow_protected:
                    reason = self.context_reason(path)
                    if reason:
                        raise SafetyError(reason)
                return
        elif not within(path, self.root):
            raise SafetyError("선택한 검색 폴더 밖의 경로")

        for parent in (path, *path.parents):
            if parent.name.lower() == ".test-work":
                break
            if self.scanning and parent in self.location_cache:
                break
            parent_st = st if parent == path and st is not None else parent.lstat()
            if is_link(parent_st):
                raise SafetyError("심볼릭 링크/정션/재분석 지점 제외")
            if parent.name.lower() in SYSTEM_NAMES:
                raise SafetyError("보호 폴더 제외")
        if self.relevant_system_roots and any(within(path, p) for p in self.relevant_system_roots):
            raise SafetyError("시스템 폴더 제외")

        if not allow_protected:
            reason = self.context_reason(path)
            if reason:
                raise SafetyError(reason)
        if self.scanning:
            if st is not None and not stat.S_ISDIR(st.st_mode):
                self.location_cache.update(path.parents)
            else:
                self.location_cache.update((path, *path.parents))

    def context_reason(self, path: Path, *, installer_output: Path | None = None, raise_io_errors: bool = False) -> str:
        if self.scanning:
            if self.user_folder_error:
                return self.user_folder_error
            if self.user_roots and within(path, self.root):
                resolved = self.resolved_root / path.relative_to(self.root)
                if any(within(path, root) or within(resolved, root) for root in self.user_roots):
                    return USER_FOLDER_REASON
        # Git and environment markers also apply when the chosen root is a subfolder.
        checked = []
        reason = ""
        for parent in (path, *path.parents):
            if parent.name.lower() == ".test-work":
                break
            if self.scanning and parent in self.context_cache:
                reason = self.context_cache[parent]
                break
            checked.append(parent)
            if parent.name.lower() in PROTECTED_DIRS:
                reason = "Git/가상환경/설치 패키지/프로그램·게임 폴더 보호"
                break
            if parent.suffix.lower() == ".mpq" or parent.name.lower() == "mods":
                reason = "게임 모드 경로 및 리소스 의존성 보호"
                break
            # 범용 소프트웨어 프로젝트 루트 보호 (기존 호환성 및 범용 프로젝트 마커 감지)
            if parent.is_dir():
                is_proj = bool(re.match(r"^(?:RAID(?:_|$)|JYSELECT(?:_|$))", parent.name, re.I))
                if not is_proj and parent.parent != parent:
                    # 프로젝트 루트 마커 확인
                    markers_to_check = (".git", "pyproject.toml", "Cargo.toml", "package.json", "go.mod", "pom.xml")
                    is_proj = any(os.path.lexists(parent / m) for m in markers_to_check)
                if is_proj:
                    reason = f"소프트웨어 프로젝트 전체 보호 ({parent.name})"
                    break
            try:
                markers = (parent / ".git", parent / "pyvenv.cfg", parent / "conda-meta")
                if any(os.path.lexists(marker) for marker in markers):
                    reason = "Git 저장소 또는 Python 환경 전체 보호"
                    break
                if ((parent / "blobs").is_dir() and any((parent / name).is_dir() for name in ("manifests", "manifests-v2"))):
                    reason = "AI 모델 저장소의 blobs·manifest 경로 의존성 보호"
                    break
                if ((parent / "bin" / "ffmpeg.exe").is_file() and (parent / "bin" / "ffprobe.exe").is_file()):
                    reason = "FFmpeg 배포본의 실행 파일·프리셋·라이선스 보호"
                    break
                if (parent / ".build.info").is_file() and (parent / "Data").is_dir():
                    reason = "설치 메타데이터가 있는 게임 데이터 경로 보호"
                    break
                # lexists may hide permission errors, so stat explicitly as well.
                for marker in markers:
                    try:
                        marker.lstat()
                    except FileNotFoundError:
                        pass
                # Cache the directory boundary, not a candidate's extension.
                # This also protects sibling data during policy-only refresh;
                # waiting for the scan iterator's closing frame misses that case.
                if parent.parent != parent and parent.name.lower() not in {"downloads", "다운로드"}:
                    if (parent.is_dir() and within(parent, self.root)
                            and self.program_directory(parent, include_installers=parent != installer_output)):
                        reason = "실행 파일/설치 메타데이터를 포함한 프로그램 폴더 보호"
                        break
            except (PermissionError, OSError) as exc:
                # Not-a-directory is expected for a regular file; ancestors still count.
                if isinstance(exc, NotADirectoryError) or getattr(exc, "winerror", None) == 267:
                    continue
                if raise_io_errors:
                    raise
                reason = "보호 상태 확인 불가: " + str(exc)
                break
        else:
            reason = ""
        if self.scanning:
            for parent in checked:
                self.context_cache[parent] = reason
        return reason

    def program_directory(self, path: Path, *, include_installers: bool = True) -> bool:
        cache_key = ("program", path, include_installers)
        cached = self.program_cache.get(cache_key)
        if cached and time.monotonic() - cached[0] < 1:
            return cached[1]
        entries = os.scandir(path)
        try:
            markers = PROGRAM_MARKERS if include_installers else tuple(
                suffix for suffix in PROGRAM_MARKERS if suffix not in {".exe", ".msi"}
            )
            found = any(e.name.lower().endswith(markers) for e in entries)
        finally:
            close = getattr(entries, "close", None)
            if close:
                close()
        self.program_cache[cache_key] = (time.monotonic(), found)
        return found

    def is_download_installer(self, path: Path) -> bool:
        parts_lower = [p.lower() for p in path.parts]
        if not any(p in {"downloads", "다운로드"} for p in parts_lower):
            return False
        if any(p in PROTECTED_DIRS for p in parts_lower):
            return False
        return path.suffix.lower() in {".exe", ".msi"}

    def check(self, path: Path, st: os.stat_result):
        self.check_ancestors(path, allow_protected=False, st=st)
        is_prot, prot_reason = is_system_or_runtime_protected(path)
        if is_prot:
            raise SafetyError(prot_reason)
        name = path.name.lower()
        if name in PROTECTED_NAMES or name.startswith(".env."):
            raise SafetyError("환경설정/Git 관리 파일 제외")
        if key(path) in self.running:
            raise SafetyError("현재 프로그램/로드된 모듈 제외")
        suffixes = set(s.lower() for s in path.suffixes)
        if suffixes & {".exe", ".msi"} and self.is_download_installer(path):
            suffixes = suffixes - {".exe", ".msi"}
        if suffixes & PROTECTED_SUFFIXES:
            raise SafetyError("소스코드/DB/모델/게임 데이터/복구 이미지/설정/실행 파일 보호")
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            raise SafetyError("일반 파일/폴더가 아님")


def classify(path: Path, directory: bool) -> tuple[str, str] | None:
    name = path.name.lower()
    if directory:
        if name in CACHE_DIRS:
            return "캐시", "알려진 Python 도구 캐시 폴더"
        if backup_name(path):
            return "백업 (검토)", "백업 이름의 폴더 · 내용 직접 검토 필요"
    else:
        if name.endswith((".exe", ".msi")) and any(p in {"downloads", "다운로드"} for p in (part.lower() for part in path.parts)):
            return "다운로드 설치파일 (검토)", "다운로드 폴더의 설치 프로그램 · 설치 완료 확인 후 정리"
        if path.suffix.lower() in {".pyc", ".pyo"}:
            return "캐시", "Python 바이트코드 캐시"
        if name.endswith((".tmp", ".temp")):
            return "임시파일", "임시파일 확장자 (.tmp/.temp)"
        if name.endswith((".bak", ".backup", ".old", "~")):
            return "백업 (검토)", "백업 이름의 파일 · 내용 직접 검토 필요"
        if name.endswith(".zip"):
            return "ZIP (검토)", "ZIP 압축파일 · 이전 버전 여부는 직접 확인 필요"
        if name.endswith((".log", ".log.1", ".log.2", ".log.gz")):
            return "로그 (검토)", "로그 파일 · 사용 여부와 보관 필요성 직접 확인"
    return None


_IN_ONEDRIVE_CACHE: dict[Path, bool] = {}


def in_onedrive(path: Path) -> bool:
    # 1. Real-time environment variable inspection (always dynamic for runtime patch/config changes)
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "OneDriveDefault"):
        val = os.environ.get(name)
        if val:
            try:
                if within(path, Path(os.path.abspath(val))):
                    return True
            except Exception:
                pass

    if path in _IN_ONEDRIVE_CACHE:
        return _IN_ONEDRIVE_CACHE[path]
    # Inherit parent directory classification when parent is known
    parent = path.parent
    if parent in _IN_ONEDRIVE_CACHE:
        res = _IN_ONEDRIVE_CACHE[parent]
        _IN_ONEDRIVE_CACHE[path] = res
        return res

    known_sync_names = {"dropbox", "google drive", "googledrive", "icloud drive", "iclouddrive", "synologydrive", "synology drive"}
    if any(
        part.lower() == "onedrive" or part.lower().startswith("onedrive - ") or part.lower() in known_sync_names for part in path.parts):
        _IN_ONEDRIVE_CACHE[path] = True
        return True
    try:
        from .cloud_sync import is_cloud_sync_path
        res = is_cloud_sync_path(path)
        _IN_ONEDRIVE_CACHE[path] = res
        return res
    except Exception:
        # Do not cache False on transient lookup failures
        return False


def regenerable_pyc(path: Path, policy: Policy) -> bool:
    """Only current-version, source-backed PEP 3147 cache files can be auto-selected."""
    tag = re.escape(sys.implementation.cache_tag)
    match = re.fullmatch(rf"(.+)\.{tag}(?:\.opt-[012])?\.pyc", path.name)
    if path.parent.name != "__pycache__" or not match:
        return False
    # A cache copied into a backup is not evidence of an active Python project.
    if in_onedrive(path) or any(backup_name(p) for p in path.parents):
        return False
    try:
        policy.check_ancestors(path)
        source = path.parent.parent / (match.group(1) + ".py")
        policy.check_ancestors(source)
        source_st = source.lstat()
        if not stat.S_ISREG(source_st.st_mode) or is_link(source_st):
            return False
        with path.open("rb") as stream:
            header = stream.read(16)
        return (len(header) == 16 and header[:4] == importlib.util.MAGIC_NUMBER
                and int.from_bytes(header[4:8], "little") in (0, 1, 3))
    except (OSError, SafetyError):
        return False


PYTEST_FILES = {".gitignore", "CACHEDIR.TAG", "README.md", "v/cache/nodeids", "v/cache/lastfailed", "v/cache/stepwise"}
PYTEST_README = ("# pytest cache directory #\n\n"
    "This directory contains data from the pytest's cache plugin,\n"
    "which provides the `--lf` and `--ff` options, as well as the `cache` fixture.\n\n"
    "**Do not** commit this to version control.\n\n"
    "See [the docs](https://docs.pytest.org/en/stable/how-to/cache.html) for more information.\n")
PYTEST_TAG = ("Signature: 8a477f597d28d172789f06886806bc55\n"
    "# This file is a cache directory tag created by pytest.\n"
    "# For information about cache directory tags, see:\n#\thttps://bford.info/cachedir/spec.html\n")


def verified_pytest_cache(path: Path, policy: Policy) -> bool:
    """Accept only pytest's bounded standard state, never arbitrary cache fixture data."""
    if path.name != ".pytest_cache" or in_onedrive(path) or any(backup_name(p) for p in path.parents):
        return False
    try:
        policy.check_ancestors(path)
        config_path = path.parent / "pytest.ini"
        policy.check_ancestors(config_path)
        if config_path.stat().st_size > 1024 * 1024:
            return False
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(config_path.read_text(encoding="utf-8-sig"))
        if not config.has_section("pytest"):
            return False
        contents = {}
        pending = [path]
        while pending:
            current = pending.pop()
            policy.check_ancestors(current)
            st = current.lstat()
            relative = current.relative_to(path).as_posix()
            if stat.S_ISDIR(st.st_mode):
                if relative not in {".", "v", "v/cache"}:
                    return False
                with os.scandir(current) as entries:
                    pending.extend(Path(e.path) for e in entries)
            elif stat.S_ISREG(st.st_mode) and relative in PYTEST_FILES and st.st_size <= 8 * 1024 * 1024:
                contents[relative] = current.read_text(encoding="utf-8")
            else:
                return False
        if contents.get("CACHEDIR.TAG") != PYTEST_TAG:
            return False
        if contents.get(".gitignore") != "# Created by pytest automatically.\n*\n":
            return False
        if contents.get("README.md") != PYTEST_README:
            return False
        nodeids = json.loads(contents.get("v/cache/nodeids", "null"))
        if not isinstance(nodeids, list) or not nodeids or not all(isinstance(n, str) for n in nodeids):
            return False
        lastfailed = json.loads(contents.get("v/cache/lastfailed", "{}"))
        stepwise = json.loads(contents.get("v/cache/stepwise", "[]"))
        if not isinstance(lastfailed, dict) or not all(isinstance(k, str) and isinstance(v, bool) for k, v in lastfailed.items()):
            return False
        if not isinstance(stepwise, list) or not all(isinstance(n, str) for n in stepwise):
            return False
        for nodeid in (*nodeids, *lastfailed, *stepwise):
            source = Path(os.path.abspath(path.parent / nodeid.split("::")[0]))
            if not within(source, path.parent) or source.suffix != ".py":
                return False
            policy.check_ancestors(source)
            if not stat.S_ISREG(source.lstat().st_mode):
                return False
        return True
    except (OSError, SafetyError, UnicodeError, ValueError, configparser.Error):
        return False


def safe_cache(path: Path, snapshot: tuple, policy: Policy) -> bool:
    if in_onedrive(path):
        return False
    if path.name == ".pytest_cache":
        return verified_pytest_cache(path, policy)
    if path.is_file():
        return regenerable_pyc(path, policy)
    leaves = [path / name for name, fp in snapshot if stat.S_ISREG(fp[2])]
    return (path.name == "__pycache__" and bool(leaves)
            and all(p.parent == path and regenerable_pyc(p, policy) for p in leaves)
            and len(snapshot) == len(leaves) + 1)


def inspect_tree(path: Path, policy: Policy, cancel: threading.Event | None = None, progress=None, tool_metadata=False) -> tuple[int, tuple]:
    """Capture every descendant; one protected/unreadable child rejects the whole folder."""
    records = []
    size = 0
    pending = [path]
    while pending:
        if cancel and cancel.is_set():
            raise ScanCancelled()
        current = pending.pop()
        if progress:
            progress(current)
        st = current.lstat()
        if tool_metadata and current.relative_to(path).as_posix() in PYTEST_FILES:
            policy.check_ancestors(current)
            if not stat.S_ISREG(st.st_mode):
                raise SafetyError("표준 pytest 메타데이터가 일반 파일이 아님")
        else:
            policy.check(current, st)
        records.append((str(current.relative_to(path)), fingerprint(st)))
        if stat.S_ISDIR(st.st_mode):
            with os.scandir(current) as entries:
                pending.extend(Path(e.path) for e in entries)
        else:
            size += st.st_size
    return size, tuple(sorted(records))


def hash_file(fact: FileFact, policy: Policy, cancel=None, progress=None) -> tuple[str, FileFact]:
    """Hash a stable regular file; do not trust a link or a changed/open stream."""
    st = fact.path.lstat()
    policy.check_ancestors(fact.path, allow_protected=True, st=st)
    if not stat.S_ISREG(st.st_mode) or is_link(st):
        raise SafetyError("해시 대상이 일반 파일이 아님")
    if (st.st_size, st.st_mtime_ns, st.st_ctime_ns) != (fact.size, fact.mtime_ns, fact.ctime_ns):
        raise SafetyError("검색 이후 변경되어 해시 분석 제외")
    before = fingerprint(st)

    # Check local persistent cache ONLY during discovery scan, NEVER during pre-deletion revalidation!
    if policy.scanning:
        try:
            from .cache_manager import get_global_hash_cache
            cached_hashes = get_global_hash_cache().get(str(fact.path), fact.size, fact.mtime_ns)
            if cached_hashes and cached_hashes[1]:
                if progress:
                    progress(fact.size)
                return cached_hashes[1], replace(fact, snapshot=before)
        except (OSError, ValueError):
            pass

    digest = hashlib.sha256()
    with fact.path.open("rb") as stream:
        handle_before = fingerprint(os.fstat(stream.fileno()))
        # Windows exposes ctime differently through path and handle APIs. Compare
        # identity/size/mtime across APIs, then each complete snapshot against itself.
        if handle_before[:5] != before[:5]:
            raise SafetyError("해시 파일 핸들/경로 불일치")
        while True:
            if cancel and cancel.is_set():
                raise ScanCancelled()
            data = stream.read(1024 * 1024)
            if not data:
                break
            digest.update(data)
            if progress:
                progress(len(data))
        if fingerprint(os.fstat(stream.fileno())) != handle_before:
            raise SafetyError("해시 계산 중 파일 변경")
    if fingerprint(fact.path.lstat()) != before:
        raise SafetyError("해시 계산 후 경로 변경")

    full_digest = digest.hexdigest()
    if policy.scanning:
        try:
            from .cache_manager import get_global_hash_cache
            get_global_hash_cache().put(str(fact.path), fact.size, fact.mtime_ns, "", full_digest)
        except (OSError, ValueError):
            pass

    return full_digest, replace(fact, snapshot=before)


def human_size(size):
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:,.1f} {unit}"
        value /= 1024


def identify_file_role(c: Candidate, result: ScanResult, is_dup_source=False) -> dict:
    suffix = c.path.suffix.lower()
    path_str = str(c.path).lower()

    role = "일반 파일"
    app = "알 수 없음"
    impact = "내용 확인 후 결정 필요"
    rec = "직접 확인 필요"
    rec_reason = c.reason
    status_v2 = CAT_ANALYSIS
    net_saving = c.size

    # Windows 사용자 레지스트리, 시스템 폴더, 브라우저 런타임 및 개발 의존성 보호
    is_prot, prot_reason = is_system_or_runtime_protected(c.path)
    if is_prot:
        return {
            "role_desc": f"시스템/런타임 보호 파일",
            "app_hint": "운영체제 및 응용프로그램 런타임",
            "impact_desc": "프로그램 동작 또는 시스템 실행에 필수적인 파일로, 정리 시 오류가 발생할 수 있습니다.",
            "recommendation": "보호 (절대 삭제 금지)",
            "recommendation_reason": prot_reason,
            "status_v2": CAT_PROTECTED,
            "net_saving": 0,
        }

    # 클라우드 동기화(OneDrive 등) 경로 감지 시 기본 보호 속성 부여
    if in_onedrive(c.path):
        role = "클라우드 동기화 폴더 파일"
        app = "OneDrive / 클라우드 동기화"
        impact = "정리 시 클라우드 및 다른 PC에서도 함께 삭제될 수 있어 기본 보호됩니다."
        rec = "기본 보호 (클라우드 동기화)"
        rec_reason = "클라우드 동기화 폴더는 원격 데이터 손실 방지를 위해 자동 정리가 금지되며 기본 보호됩니다."
        status_v2 = CAT_PROTECTED if c.safety == PROTECTED else CAT_REVIEW

    # 1. 중복 파일 처리 (진짜 원본 확정 대신 보존 기준 후보 및 사본 제안)
    if c.duplicate_groups or "중복" in c.category:
        app = "파일 사본 / 중복 파일"
        if is_dup_source:
            role = "중복 파일 그룹 — 보존 기준 후보 (제안)"
            impact = "기준 보존 후보입니다. 삭제 시 해당 경로의 원본 데이터가 손실됩니다."
            rec = "보존 제안 (기준 후보)"
            rec_reason = "동일 내용 그룹 중 대표 경로로 제안된 파일입니다. (임의 확정 아님, 사용자가 보존 대상 변경 가능)"
            status_v2 = CAT_PROTECTED if c.safety == PROTECTED else CAT_REVIEW
            net_saving = 0
        else:
            role = "중복 파일 그룹 — 정리 검토 사본 (제안)"
            impact = "동일한 내용의 보존 후보가 별도로 존재합니다. 사용자가 직접 보존할 파일을 결정하세요."
            rec = "정리 검토 제안 (동일 내용 보존 후보 있음)"
            rec_reason = "동일한 SHA-256 해시를 가진 원본/사본 파일이 다른 위치에 존재합니다. 사용자가 확인 후 정리하세요."
            status_v2 = CAT_REVIEW
            net_saving = c.size

    # 2. 안전 자동 정리 (SAFE)
    elif c.safety == SAFE:
        if suffix in {".tmp", ".temp", ".bak", ".backup", ".old"}:
            status_v2 = CAT_REVIEW
            rec = "내용 확인 후 정리 검토"
            rec_reason = "임시/백업 확장자 파일은 단순 확장자만으로 안전 정리로 분류하지 않습니다."
        else:
            status_v2 = CAT_SAFE
            rec = "정리 권장 (안전)"
        if suffix in {".pyc", ".pyo"} or "__pycache__" in path_str:
            role = "Python 바이트코드 컴파일 캐시"
            app = "Python 인터프리터"
            impact = "프로그램 재실행 시 자동으로 다시 생성되므로 안전합니다."
            rec_reason = "소스코드(.py)와 일치하는 표준 재생성 캐시임이 검증되었습니다."
        elif ".pytest_cache" in path_str:
            role = "pytest 테스트 실행 캐시 데이터"
            app = "pytest 테스트 프레임워크"
            impact = "테스트 재실행 시 자동으로 다시 생성됩니다."
            rec_reason = "pytest 표준 메타데이터와 테스트 소스가 검증되었습니다."
        elif suffix == ".pkg" or c.evidence.startswith("pyinstaller-pkg:"):
            role = "PyInstaller 실행 파일 빌드 중간 패키지"
            app = "PyInstaller 빌더"
            impact = "완성된 실행 파일(.exe) 안에 이미 동일 데이터가 내장되어 있어 영향이 없습니다."
            rec_reason = "완성된 EXE 파일과의 일치 및 빌드 기록이 검증되었습니다."
        elif suffix not in {".tmp", ".temp", ".bak", ".backup", ".old"}:
            role = "검증된 재생성 캐시/임시 파일"
            app = "소프트웨어 도구"
            impact = "필요 시 자동으로 다시 생성됩니다."
            rec_reason = "검증된 캐시 파일입니다."

    # 3. 정책 승인 항목 (POLICY)
    elif c.safety == POLICY:
        status_v2 = CAT_SAFE
        rec = "승인 정책에 따라 정리 권장"
        role = "사용자 승인 보존/폐기 정책 대상 파일"
        app = "JY File Cleaner 보존 정책"
        impact = "사용자가 승인한 규칙에 따라 안전하게 정리됩니다."
        rec_reason = c.details or "사용자 승인 보존 정책 조건 충족"

    # 4. 삭제 보호 대상 (PROTECTED)
    elif c.safety == PROTECTED:
        status_v2 = CAT_PROTECTED
        rec = "보호 (정리 불가)"
        net_saving = 0
        if suffix in {".py", ".js", ".ts", ".c", ".cpp", ".java", ".rs", ".go"}:
            role = "소프트웨어 소스코드 파일"
            app = "개발 환경 / 소스코드"
            impact = "개발 작업물 소실 위험이 있어 절대 삭제할 수 없습니다."
            rec_reason = "소스코드 보호 규칙에 따라 보호 대상입니다."
        elif suffix in {".db", ".sqlite", ".sqlite3", ".mdb"}:
            role = "데이터베이스 저장 파일"
            app = "데이터베이스 시스템"
            impact = "저장된 데이터 손실 위험으로 보호됩니다."
            rec_reason = "활성 데이터베이스 보호 규칙 적용"
        elif suffix in {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml"}:
            role = "프로그램 설정 및 환경 구성 파일"
            app = "소프트웨어 환경설정"
            impact = "프로그램 설정이 초기화될 수 있어 보호됩니다."
            rec_reason = "설정 파일 보호 규칙 적용"
        elif suffix in {".exe", ".dll", ".sys"}:
            role = "실행 바이너리 및 시스템 라이브러리"
            app = "Windows / 응용 프로그램"
            impact = "프로그램 오작동을 방지하기 위해 보호됩니다."
            rec_reason = "실행 파일/라이브러리 보호 규칙 적용"
        else:
            role = "중요 사용자 자료 또는 시스템 보호 파일"
            app = "시스템 / 사용자 작업물"
            impact = "데이터 안전을 위해 영구 보호됩니다."
            rec_reason = c.reason or "보호 규칙 적용"

    # 5. 검토 대상 (REVIEW)
    else:
        if "downloads" in path_str or "다운로드" in path_str:
            if suffix in {".exe", ".msi"}:
                role = "다운로드된 프로그램 설치 관리자 (Installer)"
                app = "웹 브라우저 / 다운로드 관리자"
                impact = "설치 완료 후 사본이라면 정리해도 프로그램에 영향이 없습니다."
                rec = "설치 완료 확인 후 정리 권장"
                rec_reason = "다운로드 폴더에 보관된 설치 파일로, 필요 시 재다운로드 가능합니다."
                status_v2 = CAT_REVIEW
            elif suffix == ".zip":
                role = "다운로드된 압축 파일"
                app = "웹 브라우저 / 압축 도구"
                impact = "압축을 이미 풀었거나 불필요한 경우 정리할 수 있습니다."
                rec = "압축 해제 여부 확인 후 정리"
                rec_reason = "다운로드된 아카이브 파일입니다."
                status_v2 = CAT_REVIEW
        elif suffix in {".tmp", ".temp"}:
            sig = ""
            try:
                if c.path.is_file():
                    with c.path.open("rb") as stream:
                        header = stream.read(32)
                    if header.startswith((b"SQLite format 3\0", b"MZ", b"GGUF", b"GGML", b"%PDF-", b"\x89PNG\r\n", b"\xff\xd8\xff", b"PK\x03\x04")):
                        sig = "중요 데이터 시그니처(DB/실행파일/문서/아카이브) 감지"
            except Exception:
                pass
            if sig:
                role = "임시 확장자를 가진 중요 데이터 파일 (보호)"
                app = "데이터 보호 시스템"
                impact = "확장자는 임시 파일이나 내부에 중요 데이터가 포함되어 있어 손실 위험이 있습니다."
                rec = "보호 (중요 시그니처 감지)"
                rec_reason = f"임시 파일 확장자(.tmp)이나 내용이 {sig}입니다. 오탐 방지를 위해 보호합니다."
                status_v2 = CAT_PROTECTED
                net_saving = 0
            else:
                role = "임시 작업 데이터 파일 (.tmp)"
                app = "응용 프로그램 임시 작업"
                impact = "종료된 프로그램의 잔여물인 경우 정리해도 영향이 없습니다."
                rec = "정리 검토 권장"
                rec_reason = "임시파일 확장자이나 단순 확장자만으로 안전 정리하지 않으며, 사용 여부 확인이 필요합니다."
                status_v2 = CAT_REVIEW
        elif suffix in {".bak", ".backup", ".old"} or c.category == "백업 (검토)":
            sig = ""
            try:
                if c.path.is_file():
                    with c.path.open("rb") as stream:
                        header = stream.read(32)
                    if header.startswith((b"SQLite format 3\0", b"MZ", b"GGUF", b"GGML", b"%PDF-", b"\x89PNG\r\n", b"\xff\xd8\xff", b"PK\x03\x04")):
                        sig = "중요 데이터 시그니처(DB/실행파일/문서/아카이브) 감지"
            except Exception:
                pass
            if sig:
                role = "중요 데이터 백업 파일 (보호)"
                app = "데이터 보호 시스템"
                impact = "내부에 중요 원본 데이터(DB/실행/문서)가 보관된 백업입니다."
                rec = "보호 (중요 시그니처 감지)"
                rec_reason = f"백업 확장자 파일이나 내용이 {sig}입니다. 복구 자산 보호를 위해 보호합니다."
                status_v2 = CAT_PROTECTED
                net_saving = 0
            else:
                role = "과거 백업 사본 파일"
                app = "편집기 / 백업 유틸리티"
                impact = "최신 원본이 있다면 구버전 복구 이력만 정리됩니다."
                rec = "최신 원본 확인 후 정리 검토"
                rec_reason = "단순 확장자만으로 안전 정리하지 않으며, 최신 원본과의 대조 및 확인이 필요합니다."
                status_v2 = CAT_REVIEW
        elif suffix == ".zip" or c.category == "ZIP (검토)":
            relation = result.relations.get(c.path) if result else None
            if relation and relation.project:
                role = f"프로젝트 과거 백업 ZIP ({relation.project.name})"
                app = "개발 프로젝트 백업"
                if relation.complete and not relation.changed and not relation.unique:
                    impact = "현재 작업 폴더의 원본과 100% 동일하므로 정리해도 안전합니다."
                    rec = "정리 권장 (원본 100% 일치)"
                    rec_reason = f"현재 원본 폴더({relation.project.name})와 내용이 완전히 일치합니다."
                    status_v2 = CAT_REVIEW
                else:
                    impact = f"현재 원본 대비 차이 {relation.changed}개, 고유 파일 {relation.unique}개가 포함되어 있습니다."
                    rec = "차이 항목 검토 후 정리"
                    rec_reason = f"현재 원본과 대조됨: 동일 {relation.matched}개, 차이 {relation.changed}개, 고유 {relation.unique}개"
                    status_v2 = CAT_REVIEW if not getattr(relation, "sensitive", False) else CAT_ANALYSIS
            else:
                role = "압축 보관 파일 (.zip)"
                app = "압축 도구"
                impact = "보관 목적의 아카이브일 수 있으므로 내용 확인이 필요합니다."
                rec = "내용 직접 확인 필요"
                rec_reason = "독립된 ZIP 파일로 원본과의 연결 관계가 자동 확인되지 않았습니다."
                status_v2 = CAT_ANALYSIS
        elif suffix in {".log", ".log.1", ".log.2"}:
            role = "프로그램 동작 로그 기록"
            app = "소프트웨어 로깅"
            impact = "오래된 로그는 삭제해도 프로그램 동작에 영향이 없습니다."
            rec = "오래된 로그 정리 권장"
            rec_reason = "진단용 텍스트 로그 파일입니다."
            status_v2 = CAT_REVIEW
        elif c.size >= LARGE_FILE_BYTES:
            role = f"대용량 일반 파일 ({human_size(c.size)})"
            app = "알 수 없음"
            impact = "파일의 실제 용도 및 보관 필요성을 확인해야 합니다."
            rec = "보관 필요성 직접 확인"
            rec_reason = f"크기 {human_size(c.size)}의 대용량 파일이나 자동 삭제 근거가 없습니다."
            status_v2 = CAT_ANALYSIS
        else:
            role = "용도 미확정 일반 파일"
            app = "사용자 또는 시스템"
            impact = "불필요함이 확인되지 않은 파일은 보존해야 합니다."
            rec = "보존 권장 (미확정)"
            rec_reason = "자동 정리를 위한 안전 근거가 부족합니다."
            status_v2 = CAT_ANALYSIS

    return {
        "status_v2": status_v2,
        "role_desc": role,
        "app_hint": app,
        "impact_desc": impact,
        "recommendation": rec,
        "recommendation_reason": rec_reason,
        "net_saving": net_saving
    }


def prepare_views(result: ScanResult):
    """Build indexes in the worker so Tk only inserts one bounded page."""
    result.view_items = {}
    result.view_ids = {"전체": [], SAFE: [], POLICY: [], REVIEW: [], PROTECTED: [],
                       CAT_SAFE: [], CAT_REVIEW: [], CAT_ANALYSIS: [], CAT_PROTECTED: []}
    result.safe_ids = set()
    result.safe_bytes = 0
    result.approved_ids = set()
    result.approved_bytes = 0
    result.summary_groups = {}
    result.summary_for_id = {}
    result.summary_sections = {
        "auto": dict(label="① 자동 정리 가능", status=SAFE, ids=[], count=0, size=0),
        "policy": dict(label="② 보존 정책으로 일괄 정리 가능", status=POLICY, ids=[], count=0, size=0),
        "large": dict(label="③ 대용량 정리 후보", status=REVIEW, ids=[], count=0, size=0),
        "other": dict(label="④ 보류 및 보호", status="보호·판단 불가", ids=[], count=0, size=0),
    }
    result.dashboard_v2 = {
        "safe": dict(label="안전 정리 가능", status=CAT_SAFE, count=0, size=0, net_saving=0, ids=[]),
        "review": dict(label="사용자 검토 필요", status=CAT_REVIEW, count=0, size=0, net_saving=0, ids=[]),
        "analysis": dict(label="추가 분석 필요", status=CAT_ANALYSIS, count=0, size=0, net_saving=0, ids=[]),
        "protected": dict(label="보호 파일", status=CAT_PROTECTED, count=0, size=0, net_saving=0, ids=[]),
    }
    result.review_groups = {}
    result.analysis_views = {}
    for finding in result.findings:
        result.analysis_views.setdefault(finding.kind, []).append(finding)

    # 중복 파일 그룹 기준 원본 식별 (각 그룹에서 경로 깊이가 가장 얕고 이름이 정형화된 것을 원본으로 지정)
    dup_sources = set()
    for group in result.duplicates:
        if group.members:
            # 원본 후보: 보호 항목 우선, 그 다음 경로 깊이 얕은 순, 그 다음 최근 수정일
            sorted_m = sorted(group.members, key=lambda m: (not m.protected, len(m.path.parts), -m.modified))
            dup_sources.add(sorted_m[0].path)

    all_raw = result.candidates + result.protected
    enriched = []
    for candidate in all_raw:
        if is_windows_registry_file(candidate.path):
            candidate = replace(candidate, safety=PROTECTED)
        is_source = candidate.path in dup_sources
        meta = identify_file_role(candidate, result, is_dup_source=is_source)
        if meta.get("status_v2") == CAT_PROTECTED:
            candidate = replace(candidate, safety=PROTECTED)
        enriched.append(replace(candidate, **meta))

    # 분류된 enriched 리스트로 candidates / protected 갱신
    result.candidates = [c for c in enriched if c.safety != PROTECTED]
    result.protected = [c for c in enriched if c.safety == PROTECTED]

    for number, candidate in enumerate(enriched):
        iid = str(number)
        result.view_items[iid] = candidate
        section_key = ("auto" if candidate.safety == SAFE else "policy" if candidate.safety == POLICY else
                       "large" if candidate.safety == REVIEW and candidate.size >= LARGE_FILE_BYTES else "other")
        section = result.summary_sections[section_key]
        section["ids"].append(iid)
        section["count"] += 1
        section["size"] += candidate.size

        # v2 대시보드 통계 집계
        dash_key = ("safe" if candidate.status_v2 == CAT_SAFE else
                    "review" if candidate.status_v2 == CAT_REVIEW else
                    "analysis" if candidate.status_v2 == CAT_ANALYSIS else "protected")
        dash_entry = result.dashboard_v2[dash_key]
        dash_entry["ids"].append(iid)
        dash_entry["count"] += 1
        dash_entry["size"] += candidate.size
        dash_entry["net_saving"] += candidate.net_saving

        for name in ("전체", candidate.safety, candidate.category, candidate.status_v2):
            result.view_ids.setdefault(name, []).append(iid)
        if candidate.safety == SAFE:
            result.safe_ids.add(iid)
            result.safe_bytes += candidate.size
        if candidate.safety == POLICY:
            result.approved_ids.add(iid)
            result.approved_bytes += candidate.size
        if candidate.safety == REVIEW:
            group = (candidate.category, str(candidate.path.parent))
            count, size = result.review_groups.get(group, (0, 0))
            result.review_groups[group] = (count + 1, size + candidate.size)
        if candidate.safety == SAFE:
            group_id, label, reason = "auto", "검증된 재생성 캐시·빌드 중간 산출물", "재생성 또는 완성품 내 동일 내용 보존 검증 · 최종 확인 후 휴지통 이동"
        elif candidate.safety == POLICY:
            group_id, label, reason = "policy:" + candidate.approval_id, candidate.context_group or "승인 정책 " + candidate.approval_id[:8], candidate.details
        elif candidate.path in result.relations and result.relations[candidate.path].project:
            project = result.relations[candidate.path].project
            group_id, label, reason = "project:" + str(project), "프로젝트 과거 백업: " + project.name, "현재 원본과 목록·내용·고유 파일 비교 · 중요 차이는 보호, 나머지는 보존 정책 승인 필요"
        elif candidate.safety == PROTECTED:
            group_id, label, reason = "protected", "삭제 보호 요약", "원본·시스템·프로그램·소스·DB·설정·문서 등 정책보다 우선 보호"
        elif candidate.context_group:
            group_id, label, reason = "pc:" + candidate.context_group, candidate.context_group, "설치·실행 연결 및 제거 확인 정책 필요 · 설정·문서 보호"
        elif candidate.duplicate_groups:
            large = any(m.size >= LARGE_FILE_BYTES for g in candidate.duplicate_groups for m in g.members)
            group_id, label, reason = ("duplicates-large" if large else "duplicates"), ("대용량 중복 자료 그룹" if large else "중복 자료 그룹"), "동일 SHA-256 · 원본/경로 의존성·보존 사본 확인 후 정책 승인"
        else:
            group_id, label, reason = "uncertain:" + candidate.category, "일반 잔여/불확실: " + candidate.category, "용도·복구 필요성 미확정 · 미승인 파일은 정리하지 않음"
        group_id = section_key + ":" + group_id
        group = result.summary_groups.setdefault(group_id, dict(label=label, status=candidate.safety, section=section_key,
            count=0, size=0, reason=reason, ids=[]))
        group["ids"].append(iid)
        if group["status"] != candidate.safety:
            group["status"] = "보호·불확실 혼합"
        group["count"] += 1
        group["size"] += candidate.size
        result.summary_for_id[iid] = group_id


def analyse_files(result: ScanResult, rows: list[Candidate], facts: list[FileFact], omit_roots: set,
                  cancel, progress, large_bytes: int, old_days: int, policy: Policy | None = None):
    """Evidence describes content/age, never the user's intent or a deletion probability."""
    if policy is None:
        policy = Policy(result.root, scanning=True)
    facts = [f for f in facts if not any(p in omit_roots for p in (f.path, *f.path.parents))]
    by_size = {}
    for fact in facts:
        by_size.setdefault(fact.size, []).append(fact)
    buckets = [bucket for bucket in by_size.values() if len(bucket) > 1]
    total = sum(f.size for bucket in buckets for f in bucket)
    hashed = 0
    last_update = 0
    identities = set()
    digests = {}

    def report(path, delta=0, force=False, phase="sha256"):
        nonlocal hashed, last_update
        hashed += delta
        now = time.monotonic()
        if progress and (force or now - last_update >= 0.15):
            progress({"phase": phase, "path": str(path), "files": result.files_seen,
                      "folders": result.folders_seen, "bytes": hashed, "total": total,
                      "candidates": len([r for r in rows if r.safety != PROTECTED])})
            last_update = now

    report(result.root, force=True)
    for bucket in buckets:
        same_hash = {}
        for fact in bucket:
            if cancel and cancel.is_set():
                raise ScanCancelled()
            try:
                st = fact.path.lstat()
                identity = (st.st_dev, st.st_ino)
                if st.st_ino and identity in identities:
                    result.skipped.append((str(fact.path), "같은 파일 식별자/하드링크 경로 · 중복 사본 계산 제외"))
                    continue
                identities.add(identity)
                digest, verified = hash_file(fact, policy, cancel, lambda n: report(fact.path, n))
                result.content_hashes[(fact.path, verified.snapshot)] = digest
                digests[fact.path] = digest
                same_hash.setdefault(digest, []).append(verified)
            except (OSError, SafetyError) as exc:
                result.skipped.append((str(fact.path), "해시 분석 제외: " + str(exc)))
        for digest, members in same_hash.items():
            if len(members) >= 2:
                group = DuplicateGroup(digest, tuple(sorted(members, key=lambda f: str(f.path).lower())))
                result.duplicates.append(group)
                for member in group.members:
                    result.findings.append(Finding(member.path, "중복 파일", member.size, member.modified,
                        f"동일 크기·SHA-256 {digest} · {len(members)}개 동일 내용 · 원본/복구용 여부 미확정, 자동 삭제 금지",
                        PROTECTED if member.protected else REVIEW, digest))
    report(result.root, force=True, phase="evidence")
    groups_by_path = {}
    for group in result.duplicates:
        for member in group.members:
            # Include ancestors for grouped cache/backup candidates without another tree walk.
            for path in (member.path, *member.path.parents):
                if within(path, result.root):
                    groups_by_path.setdefault(path, {})[group.digest] = group
    facts_by_path = {f.path: f for f in facts}
    duplicate_by_file = {m.path: g for g in result.duplicates for m in g.members}
    cutoff = time.time() - old_days * 86400
    for fact in facts:
        if cancel and cancel.is_set():
            raise ScanCancelled()
        safety = PROTECTED if fact.protected else REVIEW
        if fact.size >= large_bytes:
            result.findings.append(Finding(fact.path, "대용량 파일", fact.size, fact.modified,
                f"크기 {fact.size:,} B ≥ 기준 {large_bytes:,} B · 사용 여부 미확정, 크기만으로 삭제 금지", safety))
        if fact.modified <= cutoff:
            result.findings.append(Finding(fact.path, "오래된 파일", fact.size, fact.modified,
                f"수정 후 {old_days}일 이상 · 접근/실행 여부 근거 없음, 자동 삭제 금지", safety))
    for i, row in enumerate(rows):
        if cancel and cancel.is_set():
            raise ScanCancelled()
        details = row.details
        fact = facts_by_path.get(row.path)
        duplicate = duplicate_by_file.get(row.path)
        attached = tuple(groups_by_path.get(row.path, {}).values())
        if attached:
            details += f" · 동일 내용 그룹 {len(attached)}개 포함, 원본/복구 목적은 미확정"
        # Only unclassified ordinary files may become manual review candidates.
        # Explicit source/DB/model/config/program protections always take precedence.
        if fact and row.category == "일반 파일" and not fact.protected:
            if duplicate:
                row = replace(row, category="중복 파일 (검토)", safety=REVIEW,
                    reason="동일 크기·SHA-256 일치 · 원본과 복구 필요성 직접 확인", evidence=duplicate.digest,
                    snapshot=((".", next(m.snapshot for m in duplicate.members if m.path == row.path)),))
            elif fact.size >= large_bytes or fact.modified <= cutoff:
                try:
                    st = row.path.lstat()
                    if (st.st_size, st.st_mtime_ns, st.st_ctime_ns) != (fact.size, fact.mtime_ns, fact.ctime_ns):
                        raise SafetyError("분석 중 파일 변경")
                    row = replace(row, category="오래된/대용량 (검토)", safety=REVIEW,
                        reason="오래되거나 큰 일반 파일 · 불필요함 미확정, 직접 검토",
                        evidence=f"age-size:{large_bytes}:{old_days}", snapshot=((".", fingerprint(st)),))
                except (OSError, SafetyError) as exc:
                    result.skipped.append((str(row.path), str(exc)))
        if in_onedrive(row.path):
            if row.safety == SAFE:
                row = replace(row, safety=REVIEW)
            details += " · 동기화 폴더(OneDrive 등) 삭제 동기화 가능: 자동 정리 제외"
        if row.category in {"백업 (검토)", "ZIP (검토)"} or backup_name(row.path):
            references = {m.path for group in attached for m in group.members
                          if within(m.path, row.path.parent) and not within(m.path, row.path)
                          and not any(backup_name(p) for p in m.path.parents if within(p, row.path.parent))}
            relation = f"인접 현재 파일과 SHA-256 동일 {len(references)}개" if references else "인접 현재 파일과 내용 동일성 미확인"
            extra = f"수정 {datetime.fromtimestamp(row.modified):%Y-%m-%d} · {row.size:,} B · {relation} · 복구 필요성 미확정"
            if row.path.suffix.lower() == ".zip":
                extra += zip_relation(row.path, policy, cancel)
            details += " · " + extra
            result.findings.append(Finding(row.path, "백업·과거 버전", row.size, row.modified, extra, row.safety,
                                           str(row.path.parent)))
        rows[i] = replace(row, details=details.strip(" ·"), duplicate_groups=attached)
    # Large folders reuse the existing usage records instead of scanning again.
    for usage in result.folders:
        if usage.size >= large_bytes:
            result.findings.append(Finding(usage.path, "대용량 폴더", usage.size, usage.modified,
                "기존 하위 포함 용량 집계 · 폴더 크기로 삭제 가능 여부를 판단하지 않음", PROTECTED))
    result.findings.sort(key=lambda f: (f.kind, f.group, -f.size, str(f.path).lower()))
    if policy.scanning:
        try:
            from .cache_manager import get_global_hash_cache
            get_global_hash_cache().save()
        except (OSError, ValueError):
            pass


def zip_relation(path: Path, policy: Policy, cancel=None) -> str:
    """Read bounded archive metadata only; never extract or execute archived content."""
    try:
        if path.stat().st_size > 64 * 1024 * 1024:
            return " · ZIP 내용 목록 검토 생략(64 MiB 초과)"
        policy.check_ancestors(path, allow_protected=True)
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 5000:
                return " · ZIP 목록 5,000개 초과: 자동 내용 비교 안 함"
            matches = 0
            content_matches = 0
            checked_bytes = 0
            for entry in entries:
                if cancel and cancel.is_set():
                    raise ScanCancelled()
                relative = Path(entry.filename.replace("/", os.sep))
                current = Path(os.path.abspath(path.parent / relative))
                if relative.is_absolute() or not within(current, path.parent):
                    return " · ZIP 경로 이탈 항목: 추출 금지, 수동 검토"
                if not entry.is_dir():
                    try:
                        policy.check_ancestors(current, allow_protected=True)
                        if current.is_file() and current.stat().st_size == entry.file_size:
                            matches += 1
                            if entry.file_size <= 8 * 1024 * 1024 and checked_bytes + entry.file_size <= 32 * 1024 * 1024:
                                st = current.lstat()
                                fact = FileFact(current, st.st_size, st.st_mtime, st.st_mtime_ns, st.st_ctime_ns)
                                actual, _ = hash_file(fact, policy, cancel)
                                archived = hashlib.sha256()
                                with archive.open(entry) as stream:
                                    read = 0
                                    while data := stream.read(1024 * 1024):
                                        if cancel and cancel.is_set():
                                            raise ScanCancelled()
                                        read += len(data)
                                        if read > 8 * 1024 * 1024:
                                            raise ValueError("ZIP 항목 비교 한도 초과")
                                        archived.update(data)
                                checked_bytes += read
                                content_matches += actual == archived.hexdigest()
                    except (OSError, SafetyError):
                        pass
            return f" · ZIP 목록 {len(entries)}개, 인접 현재 파일과 경로·크기 일치 {matches}개, 한도 내 SHA-256 내용 일치 {content_matches}개 · 복구 필요성 미확정"
    except ScanCancelled:
        raise
    except Exception as exc:
        # Archive codecs, encryption and malformed metadata have different error
        # classes. None may abort the drive scan or turn an archive into safe cleanup.
        return f" · ZIP 목록/내용 확인 불가({type(exc).__name__}): 보호/검토 유지"


def check_search_location(policy: Policy, path: Path, info: os.stat_result) -> None:
    """Apply location protection without treating ordinary documents as cleanup targets."""
    if is_link(info):
        raise SafetyError("심볼릭 링크·정션·재분석 지점 제외")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise SafetyError("일반 파일 또는 폴더가 아닌 항목 제외")
    path_str = str(path)
    raw_abs = os.path.abspath(path_str)
    normalized = os.path.normcase(raw_abs)
    policy.check_ancestors(path, allow_protected=True, st=info, normalized=normalized)
    protected, reason = is_system_or_runtime_protected(path)
    if protected:
        raise SafetyError(reason)
    if (_is_cloud_path(raw_abs, normalized, include_online_only=True) if policy.scanning
            else is_cloud_sync_path(path) or is_cloud_file_online_only(path_str)):
        raise SafetyError("클라우드 동기화 또는 온라인 전용 파일 보호")
    if path.name.lower() in PROTECTED_NAMES or path.name.lower().startswith(".env.") or normalized in policy.running:
        raise SafetyError("설정·시스템 관리 파일 또는 실행 중인 프로그램 보호")
    if stat.S_ISDIR(info.st_mode) or not policy.scanning:
        check_path = path if stat.S_ISDIR(info.st_mode) else path.parent
        if any(within(check_path, root) for root in (activity_log_path().parent.parent, _protection_db().parent)):
            raise SafetyError("JY File Cleaner 설정 및 작업 이력 폴더 보호")
        if not policy.scanning:
            check_user_protection(path)
        reason = policy.context_reason(check_path, raise_io_errors=True)
        if reason:
            raise SafetyError(reason)


def search_files(root: Path, match, recursive: bool, cancel: threading.Event) -> FileSearch:
    search = FileSearch(recursive)
    if cancel.is_set():
        search.status = "cancelled"
        return search
    try:
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) and not is_link(info):
            raise NotADirectoryError(f"검색 대상은 폴더 또는 드라이브여야 합니다: {root}")
        scan(root, cancel, file_search=search, file_match=match)
    except (OSError, ValueError, SafetyError) as exc:
        search.status = "failed"
        if isinstance(exc, SafetyError):
            search.protected_count += 1
            search.errors.append((str(root), str(exc)))
        else:
            search.record_error(root, exc)
    return search


def scan(root: Path, cancel: threading.Event | None = None, progress=None,
         *, large_bytes=LARGE_FILE_BYTES, old_days=OLD_FILE_DAYS, policy_store=None, system_context=None,
         file_search: FileSearch | None = None, file_match=None) -> ScanResult:
    policy = Policy(root, scanning=True)
    policy.check_ancestors(policy.root, allow_protected=True)
    if not policy.root.is_dir():
        raise SafetyError("검색 대상은 존재하는 폴더여야 합니다")
    result = ScanResult(policy.root)
    usages = {}
    rows = []
    facts = []
    omit_roots = set()
    # Iterator stack keeps memory proportional to directory depth, including wide roots.
    stack = []
    last_update = 0.0
    bytes_seen = 0

    def notify(path, force=False):
        nonlocal last_update
        now = time.monotonic()
        if progress and (force or now - last_update >= 0.15):
            progress({"path": str(path), "files": result.files_seen,
                      "folders": result.folders_seen, "bytes": bytes_seen,
                      "candidates": len([r for r in rows if r.safety != PROTECTED]),
                      "phase": "scan"})
            last_update = now

    def protected_row(path, size, modified, reason, category="보호 파일/폴더"):
        rows.append(Candidate(path, category, reason, size, modified, (), PROTECTED))

    def enter(path, inherited=""):
        st = path.lstat()
        if file_search is not None:
            check_search_location(policy, path, st)
            stack.append({"path": path, "iterator": os.scandir(path), "read_entry": False})
            return
        policy.check_ancestors(path, allow_protected=True)
        usage = FolderUsage(path, modified=st.st_mtime)
        usages[path] = usage
        result.folders_seen += 1
        reason = inherited or policy.context_reason(path)
        usage.protection_reason = reason
        if reason:
            omit_roots.add(path)
        # One protected folder row represents its contents, while sizes are still measured.
        frame = {"path": path, "reason": reason, "inherited": inherited,
                 "start": len(rows), "program": False, "iterator": os.scandir(path)}
        stack.append(frame)

    try:
        enter(policy.root)
    except OSError as exc:
        if file_search is not None:
            raise
        result.skipped.append((str(policy.root), str(exc)))
        result.folders = [FolderUsage(policy.root, incomplete=True, direct_incomplete=True)]
        return result
    notify(policy.root, True)
    while stack:
        if cancel and cancel.is_set():
            result.cancelled = True
            break
        frame = stack[-1]
        folder = frame["path"]
        usage = usages.get(folder)
        try:
            entry = next(frame["iterator"])
        except StopIteration:
            close = getattr(frame["iterator"], "close", None)
            if close:
                close()
            stack.pop()
            if file_search is not None:
                continue
            if stack:
                usages[stack[-1]["path"]].size += usage.size
                usages[stack[-1]["path"]].incomplete |= usage.incomplete
            reason = frame["reason"]
            if not reason and frame["program"] and folder.parent != folder and folder.name.lower() not in {"downloads", "다운로드"}:
                del rows[frame["start"]:]
                reason = "실행 파일/설치 메타데이터를 포함한 프로그램 폴더 전체 보호"
                usage.protection_reason = reason
                omit_roots.add(folder)
            classification = classify(folder, True)
            if not frame["inherited"] and reason:
                protected_row(folder, usage.size, usage.modified, reason)
            elif not reason and folder != policy.root and classification:
                descendants = rows[frame["start"]:]
                tool_cache = verified_pytest_cache(folder, policy)
                blocked = usage.incomplete or any(c.safety == PROTECTED and c.category != "일반 파일"
                                                   and not (tool_cache and c.path.relative_to(folder).as_posix() in PYTEST_FILES)
                                                   for c in descendants)
                try:
                    if blocked:
                        raise SafetyError("보호 파일/미확인 하위 항목을 포함한 폴더 전체 보호")
                    size, snapshot = inspect_tree(folder, policy, cancel, notify, tool_metadata=tool_cache)
                    safety = SAFE if safe_cache(folder, snapshot, policy) else REVIEW
                    del rows[frame["start"]:]
                    rows.append(Candidate(folder, *classification, size, usage.modified, snapshot, safety))
                except ScanCancelled:
                    result.cancelled = True
                    break
                except (OSError, SafetyError) as exc:
                    del rows[frame["start"]:]
                    protected_row(folder, usage.size, usage.modified, str(exc))
                    result.skipped.append((str(folder), str(exc)))
            continue
        except OSError as exc:
            if file_search is not None:
                file_search.record_error(folder, exc)
                if folder == policy.root and not frame["read_entry"]:
                    file_search.status = "failed"
            else:
                usage.incomplete = True
                usage.direct_incomplete = True
                result.skipped.append((str(folder), str(exc)))
            frame["iterator"].close()
            frame["iterator"] = iter(())
            continue
        path = Path(entry.path)
        if file_search is not None:
            frame["read_entry"] = True
        if file_search is None and path.name.lower().endswith(PROGRAM_MARKERS) and folder.name.lower() not in {"downloads", "다운로드"}:
            frame["program"] = True
        notify(path)
        try:
            st = entry.stat(follow_symlinks=False)
            if file_search is not None:
                if stat.S_ISDIR(st.st_mode) and not is_link(st):
                    if file_search.recursive:
                        enter(path)
                else:
                    check_search_location(policy, path, st)
                    if file_match(path, st):
                        file_search.matches.append((path, st))
                        file_search.total_bytes += st.st_size
                continue
            policy.check_ancestors(path, allow_protected=True, st=st)
            if stat.S_ISDIR(st.st_mode):
                enter(path, frame["reason"])
                continue
            if not stat.S_ISREG(st.st_mode):
                raise SafetyError("일반 파일이 아닌 항목 제외")
            usage.size += st.st_size
            bytes_seen += st.st_size
            result.files_seen += 1
            extension = path.suffix.lower()
            size, count = result.extension_usage.get(extension, (0, 0))
            result.extension_usage[extension] = (size + st.st_size, count + 1)
            if frame["reason"]:
                continue
            fact = FileFact(path, st.st_size, st.st_mtime, st.st_mtime_ns, st.st_ctime_ns)
            try:
                policy.check(path, st)
            except SafetyError as exc:
                facts.append(replace(fact, protected=True))
                protected_row(path, st.st_size, st.st_mtime, str(exc))
                continue
            facts.append(fact)
            classification = classify(path, False)
            if classification:
                # DirEntry.stat() reports zero file IDs on Windows. Capture lstat IDs
                # for the exact same snapshot format used immediately before recycling.
                st = path.lstat()
                snapshot = ((".", fingerprint(st)),)
                safety = SAFE if regenerable_pyc(path, policy) else REVIEW
                rows.append(Candidate(path, *classification, st.st_size, st.st_mtime, snapshot, safety))
            else:
                protected_row(path, st.st_size, st.st_mtime, "불필요함을 확인할 정리 규칙 없음 · 자동 정리 금지", "일반 파일")
        except (OSError, SafetyError) as exc:
            if file_search is not None:
                if isinstance(exc, SafetyError):
                    file_search.protected_count += 1
                else:
                    file_search.record_error(path, exc)
                continue
            usage.incomplete = True
            usage.direct_incomplete = True
            if path in usages:
                usages[path].incomplete = True
                usages[path].direct_incomplete = True
            result.skipped.append((str(path), str(exc)))
            if not frame["reason"]:
                protected_row(path, 0, 0, str(exc) + " · 용량 미집계")
    for frame in stack:
        close = getattr(frame["iterator"], "close", None)
        if close:
            close()
    if file_search is not None:
        if result.cancelled:
            file_search.status = "cancelled"
        elif file_search.error_count and file_search.status != "failed":
            file_search.status = "partial"
        return result
    if result.cancelled:
        # No actionable partial selection or misleading partial totals after cancellation.
        rows.clear()
        usages.clear()
    result.folders = sorted(usages.values(), key=lambda u: (-u.size, str(u.path).lower()))
    if not result.cancelled:
        try:
            analyse_files(result, rows, facts, omit_roots, cancel, progress, large_bytes, old_days, policy=policy)
        except ScanCancelled:
            result.cancelled = True
            rows.clear()
            result.findings.clear()
            result.duplicates.clear()
            result.folders.clear()
    result.candidates = sorted((c for c in rows if c.safety != PROTECTED),
                               key=lambda c: (c.safety != SAFE, -c.size, str(c.path).lower()))
    result.protected = sorted((c for c in rows if c.safety == PROTECTED),
                              key=lambda c: (-c.size, str(c.path).lower()))
    result.candidates.sort(key=lambda c: (c.safety != SAFE, c.category if c.safety == REVIEW else "",
                                          str(c.path.parent).lower() if c.safety == REVIEW else "", -c.size))
    if policy_store is not None and not result.cancelled:
        from .policies import apply_decisions
        try:
            apply_decisions(result, policy_store, system_context, cancel, progress)
        except ScanCancelled:
            result.cancelled = True
            result.candidates.clear()
            result.protected.clear()
            result.findings.clear()
            result.duplicates.clear()
            result.folders.clear()
            result.decision_base = ()
            result.relations.clear()
    if result.cancelled:
        result.extension_usage.clear()
    prepare_views(result)
    notify(policy.root, True)
    return result


def revalidate(root: Path, candidate: Candidate, selected_paths=None, reference_cache=None, approval_context=None):
    policy = Policy(root, program_cache=reference_cache)  # Path and file identity checks remain fresh.
    if candidate.path == policy.root:
        raise SafetyError("검색 루트 자체는 이동할 수 없습니다")
    if candidate.safety == PROTECTED:
        raise SafetyError("보호 대상은 휴지통으로 이동할 수 없습니다")
    check_user_protection(candidate.path, recursive=True)
    policy.check_ancestors(candidate.path)
    if candidate.safety == POLICY:
        from .policies import validate_approval
        validate_approval(candidate, root, approval_context, policy, selected_paths=selected_paths)
    st = candidate.path.lstat()
    build_package = candidate.safety == SAFE and candidate.evidence.startswith("pyinstaller-pkg:")
    if build_package:
        from .policies import SystemContext, verified_build_package
        evidence, proof = verified_build_package(candidate.path, root, approval_context or SystemContext.collect())
        if evidence != candidate.evidence or proof != candidate.build_proof:
            raise SafetyError("완성 EXE/소스/spec/빌드 기록이 변경됨 · 다시 검색하세요")
    classification = classify(candidate.path, stat.S_ISDIR(st.st_mode))
    if build_package:
        if candidate.category != "검증된 빌드 중간 산출물":
            raise SafetyError("검증된 빌드 분류 불일치")
    elif candidate.evidence.startswith("age-size:"):
        _, large, days = candidate.evidence.split(":")
        if candidate.category != "오래된/대용량 (검토)" or not (st.st_size >= int(large) or st.st_mtime <= time.time() - int(days) * 86400):
            raise SafetyError("오래된/대용량 검토 조건 변경")
    elif candidate.evidence:
        if candidate.category != "중복 파일 (검토)" or not any(g.digest == candidate.evidence for g in candidate.duplicate_groups):
            raise SafetyError("검증된 중복 근거 없음")
    elif not candidate.approval_id and classification != (candidate.category, candidate.reason):
        raise SafetyError("후보 분류가 변경되었습니다. 다시 검색하세요")
    tool_cache = candidate.safety == SAFE and candidate.path.name == ".pytest_cache"
    if tool_cache and not verified_pytest_cache(candidate.path, policy):
        raise SafetyError("검증된 pytest 표준 캐시 조건 변경")
    size, snapshot = inspect_tree(candidate.path, policy, tool_metadata=tool_cache)
    if snapshot != candidate.snapshot or size != candidate.size:
        raise SafetyError("검색 이후 항목/하위 내용이 변경되었습니다. 다시 검색하세요")
    if candidate.safety == SAFE and not build_package and not safe_cache(candidate.path, snapshot, policy):
        raise SafetyError("재생성 가능한 Python 캐시 조건이 변경되었습니다. 다시 검색하세요")
    if candidate.safety != SAFE:
        paths = selected_paths or (candidate.path,)
        for group in candidate.duplicate_groups:
            # 삭제 직전 대상 파일 본인의 SHA-256 해시가 검색 시점과 일치하는지 재검증
            if candidate.path.is_file() and group.digest:
                cand_st = candidate.path.lstat()
                fact = FileFact(candidate.path, cand_st.st_size, cand_st.st_mtime, cand_st.st_mtime_ns, cand_st.st_ctime_ns)
                current_digest, _ = hash_file(fact, policy)
                if current_digest != group.digest:
                    raise SafetyError("정리 대상 중복 파일의 내용이 검색 이후 변경되었습니다. 다시 검색하세요")
            preserved = False
            for reference in group.members:
                if any(within(reference.path, selected) for selected in paths):
                    continue
                try:
                    current = reference.path.lstat()
                    if fingerprint(current) != reference.snapshot:
                        continue
                    cache_key = (reference.path, reference.snapshot)
                    if reference_cache is not None and reference_cache.get(cache_key) == group.digest:
                        digest = group.digest
                    else:
                        digest, _ = hash_file(reference, policy)
                        if reference_cache is not None:
                            reference_cache[cache_key] = digest
                    if digest == group.digest:
                        preserved = True
                        break
                except (OSError, SafetyError):
                    continue
            if not preserved:
                raise SafetyError("중복 그룹의 마지막 사본 보호: 선택 밖에 변경 없는 동일 내용 사본을 남겨야 합니다")


RECYCLE_DESTINATION = "Windows 휴지통"
CLEANUP_STATUSES = ("성공", "보호", "건너뜀", "실패")


def activity_log_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "JY File Cleaner" / "logs" / "activity.jsonl"


def cleanup_size(path: Path) -> int | None:
    """Measure logical file bytes without following reparse points."""
    pending = [path]
    total = 0
    try:
        while pending:
            current = pending.pop()
            st = current.lstat()
            if is_link(st):
                return None
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
            elif stat.S_ISDIR(st.st_mode):
                with os.scandir(current) as entries:
                    pending.extend(Path(entry.path) for entry in entries)
            else:
                return None
    except OSError:
        return None
    return total


def _cleanup_fields(kind, effect, status, destination, size):
    return {"kind": kind, "effect": effect, "outcome": status,
            "destination": destination, "bytes": size if status == "성공" else 0}


class AuditLog:
    lock = threading.Lock()
    restore_lock = threading.Lock()

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8"):
            pass

    def write(self, action: str, path: Path, status: str, detail: str = "", *, cleanup=None, restore=None):
        record = {"time": datetime.now().astimezone().isoformat(), "action": action,
                  "path": str(path), "status": status, "detail": detail}
        if cleanup:
            record["cleanup"] = cleanup
        if restore:
            record["restore"] = restore
        self.append([record])

    def append(self, records):
        data = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records).encode("utf-8")
        with self.lock, self.path.open("a+b") as stream:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                end = stream.seek(0, os.SEEK_END)
                if end:
                    stream.seek(-1, os.SEEK_END)
                    if stream.read(1) != b"\n":
                        stream.write(b"\n")
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            finally:
                if os.name == "nt":
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    @contextmanager
    def restoring(self):
        """Serialize restores and collected-file transfers across app instances."""
        with self.restore_lock, self.path.open("r+b") as stream:
            if os.name == "nt":
                import msvcrt

                # A byte outside the JSONL data range leaves history reads/appends available.
                stream.seek(1 << 62)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                yield
            finally:
                if os.name == "nt":
                    stream.seek(1 << 62)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    @classmethod
    def read_cleanup(cls, before=None, *, move_job=None):
        recent = deque(maxlen=51)
        recent_ids = set()
        job_rows = []
        job_destinations = {}
        superseded = set()
        restore_states = {}
        damaged = 0
        try:
            with cls.lock, activity_log_path().open("rb") as stream:
                while True:
                    position = stream.tell()
                    line = stream.readline()
                    if not line:
                        break
                    on_page = before is None or position < before
                    if not on_page and b'"restore"' not in line:
                        continue
                    try:
                        if not line.endswith(b"\n"):
                            raise ValueError("Incomplete JSONL record")
                        row = json.loads(line)
                        if not isinstance(row, dict):
                            raise TypeError("Invalid JSONL record")
                        if row.get("action") == "이동 복원":
                            state = row.get("restore")
                            if (isinstance(state, dict) and isinstance(state.get("item_id"), str)
                                    and isinstance(state.get("status"), str)
                                    and (state["item_id"] in recent_ids if move_job is None
                                         else state.get("job_id") == move_job)):
                                restore_states[state["item_id"]] = state
                            continue
                        if not on_page:
                            continue
                        fields = row.get("cleanup")
                        if fields is None and row.get("action") == "휴지통 이동" and row.get("status") in {"성공", "실패"}:
                            fields = _cleanup_fields("디스크 정리", "cleanup", row["status"], RECYCLE_DESTINATION, None)
                        if fields is None:
                            continue
                        if (not isinstance(fields, dict) or fields.get("outcome") not in CLEANUP_STATUSES
                                or fields.get("effect") not in {"move", "copy", "cleanup"}
                                or not isinstance(fields.get("kind"), str)
                                or (fields.get("destination") is not None and not isinstance(fields["destination"], str))
                                or (fields.get("bytes") is not None
                                    and (type(fields["bytes"]) is not int or fields["bytes"] < 0))
                                or not all(isinstance(row.get(name), str) for name in ("time", "path", "detail"))):
                            raise ValueError("Invalid cleanup record")
                        entry = {
                            "time": row["time"], "path": row["path"], "detail": row["detail"],
                            "kind": fields["kind"], "effect": fields["effect"], "outcome": fields["outcome"],
                            "destination": fields.get("destination"), "bytes": fields.get("bytes"),
                        }
                        move = fields.get("move")
                        transfer = fields.get("transfer")
                        if isinstance(transfer, dict):
                            entry["transfer"] = transfer
                        if (fields["effect"] == "move" and isinstance(move, dict)
                                and isinstance(move.get("job_id"), str) and isinstance(move.get("item_id"), str)):
                            entry["move"] = move
                        if move_job is None:
                            if len(recent) == recent.maxlen:
                                expired = recent[0][1].get("move", {}).get("item_id")
                                recent_ids.discard(expired)
                                restore_states.pop(expired, None)
                            recent.append((position, entry))
                            if "move" in entry:
                                recent_ids.add(move["item_id"])
                        elif entry.get("move", {}).get("job_id") == move_job:
                            job_rows.append(entry)
                            if entry["outcome"] == "성공" and entry["destination"]:
                                job_destinations.setdefault(key(entry["destination"]), []).append(move["item_id"])
                        elif entry["effect"] == "move" and entry["outcome"] == "성공" and job_destinations:
                            for path in (entry["path"], entry["destination"]):
                                if path:
                                    superseded.update(job_destinations.get(key(path), ()))
                    except (ValueError, TypeError):
                        if on_page:
                            damaged += 1
        except FileNotFoundError:
            pass
        if move_job is not None:
            return {"entries": job_rows, "restore_states": restore_states, "superseded": superseded}
        page = list(recent)[-50:]
        for _, entry in page:
            state = restore_states.get(entry.get("move", {}).get("item_id"))
            if state is not None and state.get("job_id") == entry["move"]["job_id"]:
                entry["restore_state"] = state
        return {
            "entries": [row for _, row in reversed(page)],
            "next_before": page[0][0] if len(recent) > 50 else None,
            "damaged_records": damaged,
        }


class CleanupHistory:
    def __init__(self, kind: str, effect="cleanup"):
        self.kind = kind
        self.effect = effect
        self.records = []

    def add(self, path: str, status: str, detail="", *, destination=None, size=0):
        self.records.append({
            "time": datetime.now().astimezone().isoformat(),
            "action": self.kind,
            "path": os.path.abspath(path) if path else "",
            "status": status,
            "detail": detail,
            "cleanup": _cleanup_fields(self.kind, self.effect, status, destination, size),
        })

    def finish(self, result: dict) -> dict:
        counts = {status: 0 for status in CLEANUP_STATUSES}
        known_bytes = 0
        unknown_sizes = 0
        for record in self.records:
            row = record["cleanup"]
            counts[row["outcome"]] += 1
            if row["bytes"] is None:
                unknown_sizes += 1
            else:
                known_bytes += row["bytes"]
        result["history_summary"] = {
            "counts": counts, "moved_bytes": known_bytes if self.effect == "move" else 0,
            "cleaned_bytes": known_bytes if self.effect == "cleanup" else 0,
            "unknown_sizes": unknown_sizes, "reclaimed_bytes": None,
        }
        if self.effect == "copy":
            result["history_summary"]["copied_bytes"] = known_bytes
        if self.records:
            try:
                AuditLog(activity_log_path()).append(self.records)
            except (OSError, UnicodeError) as exc:
                result["history_error"] = f"정리 작업 이력 저장 실패: {exc}"
        return result


def recycle_selected(root: Path, selected: list[Candidate], log: AuditLog, recycler=None, safe_only=False,
                     require_approval=False, system_context=None):
    if recycler is None:
        from .recycle import recycle
        recycler = recycle
    results = []
    seen = set()
    selected_paths = tuple(c.path for c in selected)
    reference_cache = {}
    if system_context is None and any(c.safety == POLICY or c.evidence.startswith("pyinstaller-pkg:") for c in selected):
        from .policies import SystemContext
        system_context = SystemContext.collect()
    for candidate in selected:
        if key(candidate.path) in seen:
            continue
        seen.add(key(candidate.path))
        history_outcome = "실패"
        try:
            if require_approval and candidate.safety not in {SAFE, POLICY}:
                raise SafetyError("승인 정책 없는 불확실한 파일은 정리할 수 없습니다")
            if safe_only and candidate.safety != SAFE:
                raise SafetyError("안전 항목 전용 처리에서 검토/보호 항목 차단")
            revalidate(root, candidate, selected_paths, reference_cache, system_context)
            # If durable logging fails, do not start the operation.
            log.write("휴지통 이동", candidate.path, "시작",
                      f"검색 루트: {root} / {candidate.safety} / 정책 {candidate.approval_id or '근거 검증'} / {candidate.reason} / 근거 {candidate.evidence or '-'} / {candidate.details} / 판단 단계 {' | '.join(candidate.analysis_steps)}")
            check_user_protection(candidate.path, recursive=True)
            recycler(candidate.path)
        except Exception as exc:
            status, detail = "실패", str(exc)
            if isinstance(exc, SafetyError):
                history_outcome = "보호"
        else:
            status, detail = "성공", f"휴지통 이동 완료 · 논리 용량 {candidate.size:,} B (즉시 확보 용량과 다름)"
            history_outcome = status
        try:
            log.write("휴지통 이동", candidate.path, status, detail,
                      cleanup=_cleanup_fields("디스크 정리", "cleanup", history_outcome,
                                              RECYCLE_DESTINATION, candidate.size))
        except OSError as exc:
            results.append((candidate, status, detail + f" / 로그 기록 실패: {exc}"))
            # Stop the batch if audit storage becomes unavailable.
            results.extend((c, "미처리", "로그 기록 실패로 중단") for c in selected
                           if key(c.path) not in seen)
            break
        results.append((candidate, status, detail))
    return results
