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
