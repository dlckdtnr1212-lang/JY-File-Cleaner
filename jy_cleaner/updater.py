"""Official release discovery and onedir update transactions."""

from __future__ import annotations

import ctypes
import hashlib
import json
import ntpath
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile

from . import __version__

_REPO = "dlckdtnr1212-lang/JY-File-Cleaner"
_API = f"https://api.github.com/repos/{_REPO}/releases"
_DOWNLOAD = f"https://github.com/{_REPO}/releases/download"
_PRODUCT = "JY_File_Cleaner"
_VERSION = r"(?:0|[1-9][0-9]{0,4})"
_TAG = re.compile(rf"v({_VERSION})\.({_VERSION})\.({_VERSION})")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_CHUNK = 128 * 1024
_MAX_ZIP = 512 * 1024**2
_MAX_UNPACKED = 2 * 1024**3
_RESERVE = 16 * 1024**2
_WORK_PREFIX = ".jy-file-cleaner-update-"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_TOP_FOLDERS = {"_internal", "licenses"}
_TOP_DOCUMENTS = {"README.md", "README.ko.md", "DISTRIBUTION.md", "THIRD_PARTY_NOTICES.md"}
_CDN = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}


class UpdateError(Exception):
    """A public updater error code without paths or network diagnostics."""


def version_tuple(tag):
    match = _TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise UpdateError("invalid_release")
    version = tuple(map(int, match.groups()))
    if max(version) > 65535:
        raise UpdateError("invalid_release")
    return version


def package_name(tag):
    version_tuple(tag)
    return f"{_PRODUCT}_{tag}"


def executable_name(tag):
    if version_tuple(tag) >= (2, 5, 0):
        return _PRODUCT + ".exe"
    return package_name(tag) + ".exe"


@dataclass(frozen=True)
class Release:
    tag: str
    notes: str
    size: int
    digest: str = ""
    checksum_name: str = ""

    @property
    def zip_name(self):
        return package_name(self.tag) + ".zip"

    def url(self, filename):
        return f"{_DOWNLOAD}/{self.tag}/{filename}"


class _OfficialRedirect(HTTPRedirectHandler):
    def __init__(self, asset):
        self.asset = asset

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (
            not self.asset
            or target.scheme != "https"
            or target.hostname not in _CDN
            or target.netloc != target.hostname
            or target.fragment
        ):
            raise UpdateError("invalid_release")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@contextmanager
def _get(url, *, asset=False):
    if not (url.startswith(_DOWNLOAD + "/") if asset else url.startswith(_API + "/")):
        raise UpdateError("invalid_release")
    headers = {"User-Agent": f"JY-File-Cleaner/{__version__}", "Accept-Encoding": "identity"}
    if not asset:
        headers["Accept"] = "application/vnd.github+json"
    with build_opener(_OfficialRedirect(asset)).open(Request(url, headers=headers), timeout=8) as response:
        yield response


def _read_small(url, limit, *, asset=False):
    with _get(url, asset=asset) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("invalid_release")
    return data


def parse_release(data, *, expected_tag=None, current_tag=None):
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise UpdateError("invalid_release")
    tag = data.get("tag_name")
    number = version_tuple(tag)
    if expected_tag is not None and tag != expected_tag:
        raise UpdateError("invalid_release")
    if current_tag is not None and number <= version_tuple(current_tag):
        return None
    if not isinstance(data.get("assets"), list):
        raise UpdateError("invalid_release")
    assets = [asset for asset in data["assets"] if isinstance(asset, dict)]
    name = package_name(tag) + ".zip"

    def official(asset):
        filename = asset["name"]
        return asset.get("state") == "uploaded" and asset.get("browser_download_url") == f"{_DOWNLOAD}/{tag}/{filename}"

    candidates = [asset for asset in assets if asset.get("name") == name]
    if len(candidates) != 1 or not official(candidates[0]):
        raise UpdateError("invalid_release")
    candidate = candidates[0]
    size = candidate.get("size")
    if type(size) is not int or not 0 < size <= _MAX_ZIP:
        raise UpdateError("invalid_release")
    notes = data.get("body")
    notes = notes[:16000] if isinstance(notes, str) else ""
    digest = candidate.get("digest")
    if digest is not None:
        if not isinstance(digest, str) or not digest.startswith("sha256:") or not _SHA256.fullmatch(digest[7:]):
            raise UpdateError("checksum")
        return Release(tag, notes, size, digest[7:].lower())

    checksums = [a for a in assets if a.get("name") in (name + ".sha256", "SHA256_CHECKSUMS.txt")]
    if len(checksums) != 1 or not official(checksums[0]):
        raise UpdateError("checksum")
    return Release(tag, notes, size, checksum_name=checksums[0]["name"])


def _metadata(endpoint):
    try:
        return json.loads(_read_small(f"{_API}/{endpoint}", 1024**2))
    except (ValueError, UnicodeError) as exc:
        raise UpdateError("invalid_release") from exc


def latest_release(current=__version__):
    return parse_release(_metadata("latest"), current_tag="v" + current)


def _release_for_tag(tag):
    version_tuple(tag)
    return parse_release(_metadata(f"tags/{tag}"), expected_tag=tag)


def _checksum(release):
    if release.digest:
        return release.digest
    try:
        content = _read_small(release.url(release.checksum_name), 64 * 1024, asset=True).decode("utf-8-sig")
    except UnicodeError as exc:
        raise UpdateError("checksum") from exc
    matches = []
    for line in content.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?([^\r\n]+)", line)
        if match and match.group(2) == release.zip_name:
            matches.append(match.group(1).lower())
    if len(matches) != 1:
        raise UpdateError("checksum")
    return matches[0]


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise UpdateError("cancelled")


def _download(release, path, cancel):
    _cancelled(cancel)
    expected = _checksum(release)
    digest = hashlib.sha256()
    size = 0
    deadline = time.monotonic() + 300
    with _get(release.url(release.zip_name), asset=True) as response, path.open("xb") as stream:
        while chunk := response.read(_CHUNK):
            _cancelled(cancel)
            size += len(chunk)
            if size > release.size or time.monotonic() > deadline:
                raise UpdateError("download")
            digest.update(chunk)
            stream.write(chunk)
    if size != release.size or digest.hexdigest() != expected:
        raise UpdateError("checksum")
    return expected


def _safe_path(path):
    path = Path(os.path.abspath(path))
    for item in reversed((path, *path.parents)):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
            raise UpdateError("unsafe_path")
    return path


def _manifest(archive, tag, cancel=None):
    """Validate the complete namespace before any member is written."""
    root = package_name(tag)
    exe_name = executable_name(tag)
    seen = {}
    files = {}
    total = 0
    members = archive.infolist()
    if not 1 <= len(members) <= 20000:
        raise UpdateError("invalid_zip")
    for item in members:
        _cancelled(cancel)
        raw = item.orig_filename
        folder = item.is_dir()
        parts = (raw[:-1] if folder else raw).split("/")
        mode = stat.S_IFMT(item.external_attr >> 16)
        if (
            parts[0] != root
            or chr(92) in raw
            or any(not p or p in (".", "..") or ntpath.isreserved(p) or p.endswith((" ", ".")) for p in parts)
            or mode not in (0, stat.S_IFDIR if folder else stat.S_IFREG)
            or item.external_attr & _REPARSE
            or item.flag_bits & 1
        ):
            raise UpdateError("invalid_zip")
        if len(parts) == 1:
            if folder and tuple(parts) not in seen:
                seen[tuple(parts)] = True
                continue
            raise UpdateError("invalid_zip")
        relative = tuple(parts[1:])
        leaf = relative[0]
        if leaf in _TOP_FOLDERS:
            if len(relative) == 1 and not folder:
                raise UpdateError("invalid_zip")
        elif folder or len(relative) != 1 or leaf not in _TOP_DOCUMENTS | {exe_name}:
            raise UpdateError("invalid_zip")
        key = tuple(part.casefold() for part in relative)
        if key in seen:
            raise UpdateError("invalid_zip")
        seen[key] = folder
        if not folder:
            total += item.file_size
            files[relative] = item
    if any(seen.get(parts[:i]) is False for parts in seen for i in range(1, len(parts))):
        raise UpdateError("invalid_zip")
    # Windows can merge implicit parent directories with differently cased names.
    spellings = {}
    for name in [item.orig_filename.rstrip("/") for item in members]:
        parts = name.split("/")
        for i in range(1, len(parts) + 1):
            prefix = tuple(parts[:i])
            key = tuple(part.casefold() for part in prefix)
            if spellings.setdefault(key, prefix) != prefix:
                raise UpdateError("invalid_zip")
    required = {
        (exe_name,),
        ("_internal", "jy_cleaner", "web", "index.html"),
        ("_internal", "jy_cleaner", "web", "languages.json"),
        ("DISTRIBUTION.md",),
        ("THIRD_PARTY_NOTICES.md",),
    }
    runtime = any(
        len(parts) == 2 and parts[0] == "_internal"
        and re.fullmatch(r"python3[0-9]+\.dll", parts[1])
        for parts in files
    )
    python_license = any(
        len(parts) == 3 and parts[0] == "licenses" and parts[2] == "LICENSE.txt"
        and re.fullmatch(r"CPython-3\.[0-9]+\.[0-9]+", parts[1])
        for parts in files
    )
    if not required <= files.keys() or not runtime or not python_license or total > _MAX_UNPACKED:
        raise UpdateError("invalid_zip")
    return files, total


def _zip_tree(path, tag, destination=None, cancel=None, *, pending_exe=None, created=None):
    from .core import SafetyError
    from .policies import check_zip_index

    hashes = {}
    try:
        check_zip_index(path)
        with ZipFile(path) as archive:
            files, total = _manifest(archive, tag, cancel)
            if destination is not None:
                _safe_path(destination.parent)
                _require_space(destination.parent, total)
                try:
                    destination.mkdir()
                except FileExistsError as exc:
                    raise UpdateError("target_exists") from exc
                if created is not None:
                    created.append(destination)
            if pending_exe:
                files[(pending_exe,)] = files.pop((executable_name(tag),))
            for parts, item in files.items():
                _cancelled(cancel)
                with archive.open(item) as member:
                    if destination is None:
                        value = _copy_hash(member, cancel)
                    else:
                        target = destination.joinpath(*parts)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with target.open("xb") as output:
                            value = _copy_hash(member, cancel, output)
                hashes[parts] = value
    except (BadZipFile, EOFError, NotImplementedError, RuntimeError, SafetyError, ValueError) as exc:
        raise UpdateError("invalid_zip") from exc
    if destination is not None:
        _verify_product(destination / (pending_exe or executable_name(tag)), tag)
    return hashes


def _copy_hash(source, cancel=None, destination=None):
    digest = hashlib.sha256()
    while chunk := source.read(_CHUNK):
        _cancelled(cancel)
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return digest.hexdigest()


def _require_space(path, needed):
    if shutil.disk_usage(path).free < needed + _RESERVE:
        raise UpdateError("space")


def _verify_product(executable, tag):
    """Inspect Windows version resources without loading or executing the executable."""
    if sys.platform != "win32":
        raise UpdateError("unsafe_path")
    version = ctypes.WinDLL("version", use_last_error=True)
    size_fn = version.GetFileVersionInfoSizeW
    size_fn.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    size_fn.restype = wintypes.DWORD
    fetch = version.GetFileVersionInfoW
    fetch.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID]
    fetch.restype = wintypes.BOOL
    query = version.VerQueryValueW
    query.argtypes = [wintypes.LPCVOID, wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.UINT)]
    query.restype = wintypes.BOOL
    size = size_fn(str(executable), None)
    if not 0 < size <= 64 * 1024:
        raise UpdateError("invalid_product")
    data = ctypes.create_string_buffer(size)
    if not fetch(str(executable), 0, size, data):
        raise UpdateError("invalid_product")
    for key, expected in (
        ("ProductName", "JY File Cleaner"), ("ProductVersion", tag[1:]),
        ("OriginalFilename", executable_name(tag)),
    ):
        value, length = wintypes.LPVOID(), wintypes.UINT()
        resource = "\\StringFileInfo\\040904B0\\" + key
        if not query(data, resource, ctypes.byref(value), ctypes.byref(length)):
            raise UpdateError("invalid_product")
        if not length.value or ctypes.wstring_at(value, length.value).rstrip("\0") != expected:
            raise UpdateError("invalid_product")


def _verify_tree(root, expected, cancel=None):
    _safe_path(root)
    directories = {name[:i] for name in expected for i in range(1, len(name))}
    remaining = set(expected)
    stack = [root]
    while stack:
        for item in stack.pop().iterdir():
            _cancelled(cancel)
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
                raise UpdateError("unsafe_path")
            parts = item.relative_to(root).parts
            if stat.S_ISDIR(info.st_mode) and parts in directories:
                stack.append(item)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and parts in remaining:
                with item.open("rb") as stream:
                    if _copy_hash(stream, cancel) != expected[parts]:
                        raise UpdateError("unsafe_path")
                remaining.remove(parts)
            else:
                raise UpdateError("unsafe_path")
    if remaining:
        raise UpdateError("unsafe_path")


def _install_root(executable, current):
    from .core import SafetyError, check_user_protection, in_onedrive

    executable = _safe_path(executable)
    root = executable.parent
    folder_tag = root.name.removeprefix(_PRODUCT + "_")
    if root.name != _PRODUCT and (folder_tag == root.name or not _TAG.fullmatch(folder_tag)):
        raise UpdateError("unsafe_path")
    if root.parent == root or executable.name != executable_name(current):
        raise UpdateError("unsafe_path")
    if root.drive.startswith("\\") or ctypes.windll.kernel32.GetDriveTypeW(str(Path(root.anchor))) != 3:
        raise UpdateError("unsafe_path")
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    if root in (local, *local.parents) or any(
        root.is_relative_to(local / name) for name in (_PRODUCT, "JY File Cleaner")
    ):
        raise UpdateError("unsafe_path")
    try:
        check_user_protection(root, recursive=True)
    except SafetyError as exc:
        raise UpdateError("unsafe_path") from exc
    if in_onedrive(root):
        raise UpdateError("unsafe_path")
    _verify_product(executable, current)
    return root


def _write_json(path, value):
    target = path.with_suffix(".tmp")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=True)
        stream.flush()
        os.fsync(stream.fileno())
    target.replace(path)


def _stage(install, current, release, cancel):
    previous = _release_for_tag(current)
    _require_space(install.parent, previous.size + release.size)
    work = Path(tempfile.mkdtemp(prefix=_WORK_PREFIX, dir=install.parent))
    try:
        current_digest = _download(previous, work / "current.zip", cancel)
        current_tree = _zip_tree(work / "current.zip", current, cancel=cancel)
        _verify_tree(install, current_tree, cancel)
        _zip_tree(work / "current.zip", current, work / "runner", cancel)
        _require_space(work, release.size)
        next_digest = _download(release, work / "next.zip", cancel)
        _zip_tree(work / "next.zip", release.tag, work / "stage", cancel)
        _cancelled(cancel)
        _write_json(work / "plan.json", {
            "folder": install.name,
            "current": current,
            "next": release.tag,
            "current_digest": current_digest,
            "next_digest": next_digest,
        })
        return work, current_tree, hashlib.sha256((work / "plan.json").read_bytes()).hexdigest()
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def _rename(source, target):
    if os.path.lexists(target):
        raise UpdateError("unsafe_path")
    try:
        source.rename(target)
    except OSError as exc:
        if getattr(exc, "winerror", None) not in (5, 32, 33):
            raise
        time.sleep(0.4)
        if os.path.lexists(target):
            raise UpdateError("unsafe_path") from exc
        source.rename(target)


def _check_unlocked(root, files, *, allow_shared_handles=False):
    if sys.platform != "win32":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    invalid = ctypes.c_void_p(-1).value
    for attempt in range(2):
        for parts in ((), *files):
            path = root.joinpath(*parts)
            # Request DELETE access without deleting anything. Existing handles
            # or image mappings can prevent it even when a parent rename succeeds.
            flags = 0x00200000 if parts else 0x02200000  # OPEN_REPARSE_POINT | BACKUP_SEMANTICS for directories
            # Staging can coexist with handles that already permit read and delete access.
            share = 7 if allow_shared_handles or not parts else 0
            handle = create(str(path), 0x80010000, share, None, 3, flags, None)
            if handle == invalid:
                error = ctypes.get_last_error()
                if attempt == 0 and error in (5, 32, 33):
                    time.sleep(0.4)
                    break
                failure = ctypes.WinError(error)
                failure.filename = str(path)
                failure.add_note("Update lock check target: " + ("file" if parts else "directory"))
                raise failure
            kernel.CloseHandle(handle)
        else:
            return


def _restore(install, backup, failed, current_tree, next_tree):
    if not os.path.lexists(backup):
        _verify_tree(install, current_tree)
        return
    _verify_tree(backup, current_tree)
    if os.path.lexists(install):
        _verify_tree(install, next_tree)
        _check_unlocked(install, next_tree)
        _rename(install, failed)
    _rename(backup, install)


def _replace_install(work, install, tag, current_tree, next_tree, launch):
    backup = work / "backup"
    failed = work / "failed"
    stage = work / "stage"
    ready = install.parent / (work.name + ".ready")
    _verify_tree(install, current_tree)
    _verify_tree(stage, next_tree)
    if os.path.lexists(backup) or os.path.lexists(failed):
        raise UpdateError("unsafe_path")
    _check_unlocked(install, current_tree)
    _check_unlocked(stage, next_tree, allow_shared_handles=True)
    # Move the verified stage out of the runner's transaction directory first.
    # Promotion then renames between siblings, and a stage access error leaves the old install in place.
    _rename(stage, ready)
    _verify_tree(ready, next_tree)
    _rename(install, backup)
    try:
        _verify_tree(backup, current_tree)
    except BaseException:
        # A concurrent writer may have added a file during the rename.
        # Restore the complete directory before attempting promotion.
        _safe_path(backup)
        _rename(backup, install)
        raise
    try:
        _rename(ready, install)
        _verify_tree(install, next_tree)
        launch(install / executable_name(tag))
    except BaseException:
        _restore(install, backup, failed, current_tree, next_tree)
        raise


@contextmanager
def _parent_process(pid, expected_exe):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    handle = kernel.OpenProcess(0x100000 | 0x1000, False, pid)
    if not handle:
        raise UpdateError("parent")
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(buffer))
        if not kernel.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            raise UpdateError("parent")
        if Path(buffer.value) != expected_exe:
            raise UpdateError("parent")
        yield lambda timeout=120_000: kernel.WaitForSingleObject(handle, timeout)
    finally:
        kernel.CloseHandle(handle)


def _spawn(executable, *args, cwd=None):
    _safe_path(executable)
    return subprocess.Popen(
        [str(executable), *args], cwd=cwd or executable.parent, close_fds=True,
        env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
    )


def _launch(executable):
    child = _spawn(executable)
    try:
        child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        return
    raise UpdateError("worker")


def _worker_plan(work, digest):
    p = _safe_path(work / "plan.json")
    if p.stat().st_size > 4096:
        raise UpdateError("unsafe_path")
    data = p.read_bytes()
    if digest is not None and hashlib.sha256(data).hexdigest() != digest:
        raise UpdateError("checksum")
    plan = json.loads(data)
    current = plan["current"]
    next_tag = plan["next"]
    folder = plan["folder"]
    if folder != _PRODUCT and not (folder.startswith(_PRODUCT + "_") and _TAG.fullmatch(folder[len(_PRODUCT) + 1:])):
        raise UpdateError("unsafe_path")
    if current != "v" + __version__ or version_tuple(next_tag) <= version_tuple(current):
        raise UpdateError("invalid_release")
    install = work.parent / folder
    current_exe = install / executable_name(current)
    return plan, install, current_exe


def _worker_archive(work, name, tag, expected):
    p = _safe_path(work / name)
    if not _SHA256.fullmatch(expected) or not 0 < p.stat().st_size <= _MAX_ZIP:
        raise UpdateError("checksum")
    with p.open("rb") as stream:
        if _copy_hash(stream) != expected:
            raise UpdateError("checksum")
    return _zip_tree(p, tag)


def run_worker(pid=None, digest=None):
    """Run only from the verified onedir runner, outside the installation."""
    import msvcrt

    exe = Path(sys.executable)
    if (
        not getattr(sys, "frozen", False)
        or exe.parent.name != "runner"
        or not exe.parent.parent.name.startswith(_WORK_PREFIX)
        or (pid is not None and (not isinstance(digest, str) or not _SHA256.fullmatch(digest)))
    ):
        raise UpdateError("unsafe_path")
    work = _safe_path(exe.parent.parent)
    _verify_product(exe, "v" + __version__)
    plan, install, current_exe = _worker_plan(work, digest)
    lock = work / "transaction.lock"
    if os.path.lexists(lock):
        _safe_path(lock)
    with lock.open("a+b") as stream:
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        current_tree = _worker_archive(work, "current.zip", plan["current"], plan["current_digest"])
        next_tree = _worker_archive(work, "next.zip", plan["next"], plan["next_digest"])
        _verify_tree(exe.parent, current_tree)
        if pid is None:
            if (work / "result.json").is_file():
                result = json.loads(_safe_path(work / "result.json").read_text(encoding="utf-8"))
                if result.get("state") == "installed":
                    raise UpdateError("recovery_not_needed")
            _restore(install, work / "backup", work / "failed", current_tree, next_tree)
            _write_json(work / "result.json", {"state": "restored"})
            return

        _install_root(current_exe, plan["current"])
        with _parent_process(pid, current_exe) as wait:
            _write_json(work / "ready.json", {"state": "waiting"})
            deadline = time.monotonic() + 120
            while True:
                status = wait(200)
                if (work / "cancel.json").is_file():
                    _write_json(work / "result.json", {"state": "cancelled"})
                    return
                if status == 0:
                    break
                if status != 0x102 or time.monotonic() >= deadline:
                    raise UpdateError("parent")
        try:
            _install_root(current_exe, plan["current"])
            _replace_install(work, install, plan["next"], current_tree, next_tree, _launch)
        except (OSError, UpdateError):
            # Launch old only if rollback left the entire proven old tree in place.
            try:
                _verify_tree(install, current_tree)
                _launch(current_exe)
            except (OSError, UpdateError):
                pass
            raise
        _write_json(work / "result.json", {"state": "installed"})


@contextmanager
def profile_instance(wait=False):
    if sys.platform != "win32":
        yield True
        return
    profile = Path(os.environ.get("LOCALAPPDATA") or Path.home()).resolve()
    key = hashlib.sha256(os.path.normcase(str(profile)).encode("utf-8")).hexdigest()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, "Global\\JY_File_Cleaner-" + key)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    acquired = False
    try:
        status = kernel.WaitForSingleObject(handle, 15000 if wait else 0)
        if status not in (0, 0x80, 0x102):
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = status in (0, 0x80)
        yield acquired
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


class UpdateSession:
    def __init__(self):
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._release = None
        self._prepared = None
        self._active = False
        self._installed = None

    def check(self):
        with self._lock:
            if self._active or self._prepared or self._installed:
                return {"state": "busy"}
            self._active = True
            self._release = None
        try:
            release = latest_release()
            with self._lock:
                self._release = release
            return {
                "state": "available" if release else "current",
                "current": __version__,
                "latest": release.tag[1:] if release else __version__,
                "notes": release.notes if release else "",
                "can_install": bool(release and getattr(sys, "frozen", False) and sys.platform == "win32"),
            }
        finally:
            with self._lock:
                self._active = False

    def prepare(self, version):
        with self._lock:
            if self._active or self._prepared or self._installed:
                return {"state": "busy"}
            release = self._release
            if (
                release is None
                or not isinstance(version, str)
                or release.tag != "v" + version
                or not getattr(sys, "frozen", False)
            ):
                raise UpdateError("invalid_release")
            self._active = True
            self._cancel.clear()
        work = None
        try:
            install = _install_root(Path(sys.executable), "v" + __version__)
            target = install.parent / package_name(release.tag)
            if os.path.lexists(target):
                raise UpdateError("target_exists")
            _require_space(install.parent, release.size)
            work = Path(tempfile.mkdtemp(prefix=_WORK_PREFIX, dir=install.parent))
            archive = work / "next.zip"
            digest = _download(release, archive, self._cancel)
            _zip_tree(archive, release.tag, cancel=self._cancel)
            with self._lock:
                _cancelled(self._cancel)
                self._prepared = (archive, target, release.tag, digest)
                work = None
            return {"state": "prepared"}
        finally:
            try:
                if work is not None:
                    shutil.rmtree(work)
            finally:
                with self._lock:
                    self._active = False

    def cancel(self):
        with self._lock:
            if self._installed:
                return {"state": "waiting"}
            self._cancel.set()
            prepared, self._prepared = self._prepared, None
        if prepared is not None:
            shutil.rmtree(prepared[0].parent)
        return {"state": "cancelled"}

    def handoff(self):
        with self._lock:
            if self._active or self._installed or self._prepared is None:
                return {"state": "busy"}
            archive, target, tag, digest = self._prepared
            self._prepared = None
            self._active = True
        pending = executable_name(tag) + ".pending"
        cleanup_failed = False
        created = []
        try:
            if os.path.lexists(target):
                raise UpdateError("target_exists")
            with _safe_path(archive).open("rb") as stream:
                if _copy_hash(stream, self._cancel) != digest:
                    raise UpdateError("checksum")
            hashes = _zip_tree(archive, tag, target, self._cancel, pending_exe=pending, created=created)
            _verify_tree(target, hashes, self._cancel)
            with self._lock:
                _cancelled(self._cancel)
                destination = target / executable_name(tag)
                (target / pending).rename(destination)
                hashes[(destination.name,)] = hashes.pop((pending,))
                self._installed = (destination, tag, hashes)
        except (OSError, UpdateError) as exc:
            # Keep a partially populated directory inert rather than deleting files
            # that another process may have placed there while extraction was running.
            if created:
                try:
                    _safe_path(target).rmdir()
                except OSError:
                    raise UpdateError("incomplete") from exc
            raise
        finally:
            try:
                shutil.rmtree(archive.parent)
            except OSError:
                cleanup_failed = True
                if self._installed is None:
                    raise UpdateError("cleanup")
            finally:
                with self._lock:
                    self._active = False
        return {"state": "installed_cleanup" if cleanup_failed else "waiting"}

    def open_folder(self):
        with self._lock:
            if not self._installed:
                return {"state": "unavailable"}
            folder = self._installed[0].parent
        os.startfile(_safe_path(folder))
        return {"state": "opened"}

    def launch_after_close(self):
        with self._lock:
            if not self._installed:
                return
            executable, tag, hashes = self._installed
        _verify_tree(executable.parent, hashes)
        _verify_product(executable, tag)
        _spawn(executable, "--after-update")
