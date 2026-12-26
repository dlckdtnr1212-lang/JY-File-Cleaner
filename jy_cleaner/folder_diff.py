"""Read-only comparison of two folders or a ZIP archive and a folder."""
from __future__ import annotations

import errno
import hashlib
import os
import stat
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .cloud_sync import is_cloud_file_online_only
from .core import Policy, SafetyError, ScanCancelled, fingerprint, is_link
from .policies import check_zip_index

SAMPLE_BYTES = 8 * 1024
CHUNK_BYTES = 1024 * 1024
FULL_FILE_LIMIT = 2 * 1024**3
FULL_TOTAL_LIMIT = ZIP_LIMIT = 8 * 1024**3
MODES = ("auto", "quick", "full")

DETAILS = {
    "full_match": "전체 내용을 확인했습니다.",
    "sample_match": "파일 앞·뒤 표본이 일치합니다.",
    "size_match": "상대 경로와 크기가 일치합니다.",
    "size_differs": "파일 크기가 다릅니다.",
    "content_differs": "확인한 내용이 다릅니다.",
    "missing": "대상 폴더에 없습니다.",
    "new": "대상 폴더에만 있습니다.",
    "collision": "상대 경로를 정규화하면 여러 항목이 겹칩니다.",
    "zip_duplicate": "ZIP 안의 여러 엔트리가 같은 경로로 정규화됩니다.",
    "zip_encrypted": "암호화된 ZIP 엔트리입니다.",
    "zip_invalid": "ZIP 구조 또는 엔트리 내용이 손상되었습니다.",
    "zip_method": "지원하지 않는 ZIP 압축 방식입니다.",
    "path": "비교할 수 없는 경로입니다.",
    "protected": "보호 경로, 링크 또는 내려받지 않은 파일입니다.",
    "limit": "비교 자원 한도를 초과했습니다.",
    "changed": "비교 중 파일 또는 경로가 변경되었습니다.",
    "read_error": "파일 또는 폴더를 읽을 수 없습니다.",
    "cancelled": "이 항목을 확인하는 중 비교가 취소되었습니다.",
}


@dataclass
class DiffEntry:
    rel_path: str
    status: str
    source_size: int | None = None
    source_mtime: float = 0.0
    target_size: int | None = None
    target_mtime: float = 0.0
    detail: str = ""
    reasons: tuple[str, ...] = ()
    source_rel_path: str = ""
    target_rel_path: str = ""


@dataclass
class FolderDiffResult:
    source_path: str
    target_path: str
    entries: list[DiffEntry] = field(default_factory=list)
    identical_count: int = 0
    modified_count: int = 0
    missing_count: int = 0
    new_in_target_count: int = 0
    sample_count: int = 0
    size_count: int = 0
    unverified_count: int = 0
    error_count: int = 0
    cancelled: bool = False
    is_source_zip: bool = False
    mode: str = "auto"
    issue_counts: dict[str, int] = field(default_factory=dict)

    def summarize(self):
        rows = Counter(entry.status for entry in self.entries)
        self.identical_count = rows["IDENTICAL"]
        self.modified_count = rows["MODIFIED"]
        self.missing_count = rows["MISSING"]
        self.new_in_target_count = rows["NEW_IN_TARGET"]
        self.sample_count = rows["SAMPLE_MATCH"]
        self.size_count = rows["SIZE_MATCH"]
        self.unverified_count = rows["UNVERIFIED"]
        self.error_count = sum(entry.status == "UNVERIFIED" and entry.reasons != ("cancelled",)
                               for entry in self.entries)
        self.issue_counts = dict(Counter(code for entry in self.entries if entry.status == "UNVERIFIED"
                                         for code in entry.reasons))


@dataclass
class _Item:
    name: str
    size: int | None = None
    mtime: float = 0.0
    stat: os.stat_result | None = None
    member: zipfile.ZipInfo | None = None
    reasons: tuple[str, ...] = ()


class _DiffError(Exception):
    pass


def relative_diff_path(name: str) -> str | None:
    parts = name.replace("\\", "/").split("/")
    if any(not part or part in (".", "..") or os.path.isreserved(part) for part in parts):
        return None
    return "/".join(parts)


def _entry(status, source=None, target=None, reasons=(), *, name=None):
    return DiffEntry(
        name if name is not None else (source or target).name,
        status,
        source.size if source else None,
        source.mtime if source else 0.0,
        target.size if target else None,
        target.mtime if target else 0.0,
        " · ".join(DETAILS[reason] for reason in reasons),
        reasons,
        source.name if source else "",
        target.name if target else "",
    )


def _index_folder(root, policy, report):
    entries = {}
    blocked = {}
    directories = set()
    pending = [(root, "")]
    count = 0
    while pending:
        directory, directory_name = pending.pop()
        try:
            policy.check_ancestors(directory, allow_protected=True)
            with os.scandir(directory) as stream:
                for record in stream:
                    name = f"{directory_name}/{record.name}" if directory_name else record.name
                    key = name.casefold()
                    count += 1
                    report("scanning", count)
                    try:
                        # On Windows, DirEntry.stat reports zero file IDs.
                        info = os.lstat(record.path)
                    except OSError:
                        blocked[key] = "read_error"
                        entries.setdefault(key, []).append(_Item(name, reasons=("read_error",)))
                        continue
                    # Parent components passed the same check before traversal.
                    if relative_diff_path(record.name) is None:
                        issue = "path"
                    elif is_link(info):
                        issue = "protected"
                    elif stat.S_ISDIR(info.st_mode):
                        if key in directories:
                            blocked[key] = "collision"
                            entries.setdefault(key, []).append(_Item(name, reasons=("collision",)))
                        else:
                            directories.add(key)
                            pending.append((Path(record.path), name))
                        continue
                    elif not stat.S_ISREG(info.st_mode):
                        issue = "protected"
                    else:
                        entries.setdefault(key, []).append(_Item(name, info.st_size, info.st_mtime, info))
                        continue
                    blocked[key] = issue
                    entries.setdefault(key, []).append(_Item(name, reasons=(issue,)))
        except (OSError, SafetyError) as exc:
            issue = "protected" if isinstance(exc, SafetyError) else "read_error"
            if directory == root:
                raise _DiffError(issue) from exc
            key = directory_name.casefold()
            blocked[key] = issue
            entries.setdefault(key, []).append(_Item(directory_name, reasons=(issue,)))
    for key in directories.intersection(entries):
        blocked[key] = "collision"
    return entries, blocked


def _index_zip(archive, report):
    entries = {}
    directory_entries = {}
    total = 0
    for count, member in enumerate(archive.infolist(), 1):
        report("scanning_zip", count)
        if count > 20_000:
            raise _DiffError("limit")
        total += member.file_size
        path = member.orig_filename
        is_directory = path.endswith(("/", "\\"))
        safe = relative_diff_path(path[:-1] if is_directory else path)
        reasons = []
        if safe is None:
            reasons.append("path")
        if member.flag_bits & 1:
            reasons.append("zip_encrypted")
        if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            reasons.append("zip_method")
        if total > ZIP_LIMIT or member.file_size > FULL_FILE_LIMIT:
            reasons.append("limit")
        if stat.S_ISLNK(member.external_attr >> 16) or member.external_attr & 0x400:
            reasons.append("protected")
        key = safe.casefold() if safe is not None else f"\0{count}"
        item = _Item(safe or f"[ZIP #{count}]", member.file_size, member=member, reasons=tuple(reasons))
        index = directory_entries if is_directory and not reasons else entries
        index.setdefault(key, []).append(item)

    blocked = {}
    for key, group in directory_entries.items():
        if len(group) > 1 or key in entries:
            entries.setdefault(key, []).extend(group)
            blocked[key] = "zip_duplicate"
    for key in entries:
        parts = key.split("/")
        for length in range(1, len(parts)):
            parent = "/".join(parts[:length])
            if parent in entries:
                blocked[parent] = "zip_duplicate"
    return entries, blocked


def _ancestor_issue(key, blocked):
    while "/" in key:
        key = key.rsplit("/", 1)[0]
        if issue := blocked.get(key):
            return issue
    return None


def _stable_stat(path, expected):
    try:
        current = path.lstat()
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _DiffError("changed") from exc
    if fingerprint(current) != fingerprint(expected):
        raise _DiffError("changed")
    return current


@contextmanager
def _open_stable(path, expected, policy, *, recheck_path=True):
    current = _stable_stat(path, expected)
    try:
        policy.check_ancestors(path, allow_protected=True, st=current)
    except SafetyError as exc:
        raise _DiffError("protected") from exc
    if is_cloud_file_online_only(str(path)):
        raise _DiffError("protected")
    with path.open("rb") as stream:
        handle_stat = fingerprint(os.fstat(stream.fileno()))
        if handle_stat[:5] != fingerprint(expected)[:5]:
            raise _DiffError("changed")
        yield stream
        if fingerprint(os.fstat(stream.fileno())) != handle_stat:
            raise _DiffError("changed")
    if recheck_path:
        _stable_stat(path, expected)


def _content_hash(stream, size, sample, report):
    digest = hashlib.sha256()
    if sample:
        before = stream.read(SAMPLE_BYTES)
        stream.seek(size - SAMPLE_BYTES)
        after = stream.read(SAMPLE_BYTES)
        if len(before) != SAMPLE_BYTES or len(after) != SAMPLE_BYTES:
            raise _DiffError("changed")
        digest.update(before)
        digest.update(after)
    else:
        counted = 0
        while True:
            report()
            data = stream.read(CHUNK_BYTES)
            if not data:
                break
            counted += len(data)
            if counted > size:
                raise _DiffError("changed")
            digest.update(data)
        if counted != size:
            raise _DiffError("changed")
    return digest.digest()


def _row(source, target, src, tgt, archive, policies, mode, budget, report):
    metadata_only = mode == "size" or (mode == "quick" and archive is not None)
    if not source or not target or source.size != target.size:
        for item, root in ((source, src), (target, tgt)):
            if item and item.stat:
                _stable_stat(root / item.name, item.stat)
    if not source or not target:
        return ("MISSING", "missing") if source else ("NEW_IN_TARGET", "new")
    if source.size != target.size:
        return "MODIFIED", "size_differs"
    if metadata_only:
        # No file is read on this branch. The scan's snapshot is checked before publishing matches.
        return "SIZE_MATCH", "size_match"

    sample = mode == "quick" and source.size > 2 * SAMPLE_BYTES
    if mode == "full":
        if source.size > FULL_FILE_LIMIT or source.size > budget[0]:
            raise _DiffError("limit")
        budget[0] -= source.size

    # Quick content matches already have a final path recheck. Keep the pre-open
    # path/ancestor and before/after handle checks for every file read.
    recheck_path = mode != "quick"
    with ExitStack() as stack:
        left = (stack.enter_context(archive.open(source.member)) if archive else
                stack.enter_context(_open_stable(src / source.name, source.stat, policies[0],
                                                 recheck_path=recheck_path)))
        right = stack.enter_context(_open_stable(tgt / target.name, target.stat, policies[1],
                                                 recheck_path=recheck_path))
        # Read the complete ZIP member to EOF, even when its contents differ, to check its CRC.
        equal = _content_hash(left, source.size, sample, report) == _content_hash(right, target.size, sample, report)
        report()
    if not equal:
        if not recheck_path:
            _stable_stat(src / source.name, source.stat)
            _stable_stat(tgt / target.name, target.stat)
        return "MODIFIED", "content_differs"
    return ("SAMPLE_MATCH", "sample_match") if sample else ("IDENTICAL", "full_match")


def _invalidate(result, reason):
    for entry in result.entries:
        if entry.status != "UNVERIFIED":
            _mark_unverified(entry, reason)


def _mark_unverified(entry, reason):
    entry.status = "UNVERIFIED"
    entry.reasons = (reason,)
    entry.detail = DETAILS[reason]


def _recheck_matches(matches, report):
    for entry, paths, count in matches:
        report("comparing", count)
        try:
            for path, expected in paths:
                _stable_stat(path, expected)
        except _DiffError as exc:
            _mark_unverified(entry, str(exc))
        except OSError:
            _mark_unverified(entry, "read_error")


def compare_folders(
    source_path: str | Path,
    target_path: str | Path,
    check_content_hash: bool = True,
    callback: Callable[[str, int], bool] | None = None,
    *,
    mode: str = "auto",
    cancel=None,
) -> FolderDiffResult:
    """Compare files with explicit evidence levels, without extracting ZIP members."""
    src, tgt = Path(os.path.abspath(source_path)), Path(os.path.abspath(target_path))
    result = FolderDiffResult(str(src), str(tgt), mode=mode)
    policies = Policy(src), Policy(tgt)
    matches = []

    def report(phase="comparing", count=0):
        if (cancel is not None and cancel.is_set()) or (callback is not None and callback(phase, count)):
            raise ScanCancelled()

    try:
        report()
        src_info = src.lstat()
        policies[0].check_ancestors(src, allow_protected=True, st=src_info)
        tgt_info = tgt.lstat()
        policies[1].check_ancestors(tgt, allow_protected=True, st=tgt_info)
        regular_source = stat.S_ISREG(src_info.st_mode)
        if regular_source and is_cloud_file_online_only(str(src)):
            raise _DiffError("protected")
        is_zip = regular_source and (src.suffix.lower() == ".zip" or zipfile.is_zipfile(src))
        result.is_source_zip = is_zip
        if (mode not in MODES or not stat.S_ISDIR(tgt_info.st_mode)
                or not (is_zip or stat.S_ISDIR(src_info.st_mode))):
            raise _DiffError("path")
        compare_mode = ("full" if is_zip else "quick") if mode == "auto" else mode
        if not check_content_hash:
            compare_mode = "size"
        result.mode = compare_mode
        budget = [FULL_TOTAL_LIMIT]

        with ExitStack() as stack:
            archive = None
            if is_zip:
                if src_info.st_size > ZIP_LIMIT:
                    raise _DiffError("limit")
                handle = stack.enter_context(_open_stable(src, src_info, policies[0]))
                try:
                    check_zip_index(src)
                except SafetyError as exc:
                    raise _DiffError("limit" if "한도" in str(exc) or "ZIP64" in str(exc) else "zip_invalid") from exc
                _stable_stat(src, src_info)
                archive = stack.enter_context(zipfile.ZipFile(handle))
                left, left_blocked = _index_zip(archive, report)
            else:
                left, left_blocked = _index_folder(src, policies[0], report)
            right, right_blocked = _index_folder(tgt, policies[1], report)

            for count, key in enumerate(sorted(left.keys() | right.keys()), 1):
                report("comparing", count)
                sources, targets = left.get(key, []), right.get(key, [])
                source_issue = _ancestor_issue(key, left_blocked) or left_blocked.get(key)
                target_issue = _ancestor_issue(key, right_blocked) or right_blocked.get(key)
                if len(sources) > 1 or len(targets) > 1 or source_issue or target_issue:
                    for items, source_side, collision in ((sources, True, "zip_duplicate" if is_zip else "collision"),
                                                            (targets, False, "collision")):
                        code = collision if len(items) > 1 else (source_issue or target_issue or "collision")
                        # Keep each ambiguous entry instead of merging normalized names.
                        for item in items:
                            reasons = tuple(dict.fromkeys((*item.reasons, code)))
                            result.entries.append(_entry("UNVERIFIED", item if source_side else None,
                                                         None if source_side else item, reasons))
                    continue

                source = next(iter(sources), None)
                target = next(iter(targets), None)
                issues = tuple(dict.fromkeys(reason for item in (source, target) if item for reason in item.reasons))
                try:
                    if issues:
                        result.entries.append(_entry("UNVERIFIED", source, target, issues))
                        continue
                    status, reason = _row(source, target, src, tgt, archive, policies, compare_mode, budget,
                                          lambda step=count: report("comparing", step))
                except ScanCancelled:
                    result.entries.append(_entry("UNVERIFIED", source, target, ("cancelled",)))
                    raise
                except _DiffError as exc:
                    status, reason = "UNVERIFIED", str(exc)
                except (zipfile.BadZipFile, EOFError, zlib.error):
                    status, reason = "UNVERIFIED", "zip_invalid"
                except NotImplementedError:
                    status, reason = "UNVERIFIED", "zip_method"
                except OSError as exc:
                    status, reason = "UNVERIFIED", "changed" if exc.errno in (errno.ENOENT, errno.ENOTDIR) else "read_error"
                entry = _entry(status, source, target, (reason,))
                result.entries.append(entry)
                if status in ("IDENTICAL", "SAMPLE_MATCH", "SIZE_MATCH"):
                    paths = [(tgt / target.name, target.stat)]
                    if not is_zip:
                        paths.append((src / source.name, source.stat))
                    matches.append((entry, paths, count))
            _recheck_matches(matches, report)
            _stable_stat(src, src_info)
            _stable_stat(tgt, tgt_info)
    except ScanCancelled:
        result.cancelled = True
        for entry, _, _ in matches:
            if entry.status != "UNVERIFIED":
                _mark_unverified(entry, "cancelled")
        if result.entries:
            try:
                _stable_stat(src, src_info)
                _stable_stat(tgt, tgt_info)
            except (OSError, _DiffError):
                _invalidate(result, "changed")
    except (_DiffError, SafetyError, OSError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
        if isinstance(exc, _DiffError):
            reason = str(exc)
        elif isinstance(exc, SafetyError):
            reason = "protected"
        elif isinstance(exc, (FileNotFoundError, NotADirectoryError)):
            reason = "path"
        elif isinstance(exc, OSError):
            reason = "read_error"
        else:
            reason = "zip_invalid"
        _invalidate(result, reason)
        if not result.entries:
            result.entries.append(_entry("UNVERIFIED", reasons=(reason,), name=src.name if result.is_source_zip else "."))
    result.summarize()
    return result
