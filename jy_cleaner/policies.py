"""Explicit cleanup consent, project relationships and read-only Windows context."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import hashlib
import ast
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
import time
import uuid
import zipfile

from .core import (Candidate, FileFact, Finding, Policy, PROTECTED, REVIEW, SAFE,
                   SafetyError, ScanCancelled, fingerprint, hash_file, in_onedrive,
                   inspect_tree, key, within, backup_name)

POLICY = "정책 적용 시 일괄 정리"
ARTIFACT_SUFFIXES = {".tmp", ".temp", ".log", ".o", ".obj", ".pch", ".ilk", ".tlog"}
REMNANT_SUFFIXES = {".tmp", ".temp", ".log", ".old"}
BUILD_PREFIX = "pyinstaller-pkg:"
SOURCE_SUFFIXES = {".py", ".pyw", ".pyi", ".js", ".ts", ".c", ".h", ".cpp", ".cs", ".java", ".rs", ".go"}


def absolute(path):
    return Path(os.path.abspath(path))


def normalized(name):
    return re.sub(r"[^a-z0-9가-힣]", "", name.lower())


def protected_signature(path):
    if path.suffix.lower() == ".zip" or in_onedrive(path) or not path.is_file():
        return ""
    with path.open("rb") as stream:
        header = stream.read(32)
    if header.startswith((b"SQLite format 3\0", b"MZ", b"GGUF", b"GGML", b"%PDF-", b"\x89PNG\r\n", b"\xff\xd8\xff", b"PK\x03\x04")):
        return "내용 시그니처가 DB/실행 파일/모델/문서/압축 데이터에 해당 · 임시 이름이어도 보호"
    return ""


def outside_complement_scope(path):
    for name in ("TEMP", "TMP"):
        value = os.environ.get(name)
        if value and within(path, absolute(value)):
            return "일반 Windows 임시 영역은 보완 정리 범위에서 제외"
    parts = [part.lower() for part in path.parts]
    for left, right in zip(parts, parts[1:]):
        if (left, right) in {("chrome", "user data"), ("edge", "user data"), ("firefox", "profiles")}:
            return "브라우저 캐시/사용 기록 영역은 보완 정리 범위에서 제외"
    return ""


def verified_build_package(path, root, context, cancel=None):
    """Prove a *working* PKG is byte-identical to the archive in its finished EXE.

    Only the standard, completed, one-file PyInstaller layout is supported. Spec
    and TOC files are parsed as data, never imported or executed. No environment,
    source, executable, PYZ or arbitrary build directory is made disposable.
    """
    path = absolute(path)
    work = path.parent
    project = work.parent.parent
    if (path.suffix.lower() != ".pkg" or work.name != path.stem or work.parent.name != "build"
            or in_onedrive(path) or any(backup_name(p) for p in path.parents)):
        raise SafetyError("지원하는 PyInstaller 작업 PKG 경로가 아님")
    policy = Policy(absolute(root))
    policy.check(path, path.lstat())
    local_policy = Policy(project)
    name = path.stem
    exe = project / "dist" / (name + ".exe")
    source, spec = project / (name + ".py"), project / (name + ".spec")
    inputs = [source, spec, work / "Analysis-00.toc", work / "PKG-00.toc", work / "EXE-00.toc", exe]
    if context.protection(path) or context.protection(exe) or normalized(name) in context.running_names:
        raise SafetyError("현재 실행/설치 프로그램과 연결된 빌드 보호")
    snapshots = {}
    for item in [path, *inputs]:
        local_policy.check_ancestors(item, allow_protected=item == exe)
        if item == exe and local_policy.context_reason(item) not in {"", "실행 파일/설치 메타데이터를 포함한 프로그램 폴더 보호"}:
            raise SafetyError("완성품 보존 경로의 보호 상태 확인 불가")
        st = item.lstat()
        if not stat.S_ISREG(st.st_mode) or in_onedrive(item):
            raise SafetyError("빌드 근거가 일반 로컬 파일이 아님")
        snapshots[item] = fingerprint(st)
    if not 88 < snapshots[path][3] <= 512 * 1024 * 1024:
        raise SafetyError("작업 PKG 분석 크기 한도")
    for item in inputs[:-1]:
        if snapshots[item][3] > (4 * 1024 * 1024 if item == source else 256 * 1024):
            raise SafetyError("빌드 메타데이터 분석 한도")
    if any(snapshots[item][4] > snapshots[exe][4] for item in (source, spec, path)):
        raise SafetyError("완성품 이후 소스/빌드 변경 · 빌드 중이거나 미완료")
    tree = ast.parse(spec.read_text(encoding="utf-8-sig"))
    assignments = {}
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)):
            raise SafetyError("사용자 정의 spec은 자동 정리하지 않음")
        target = node.targets[0].id
        if target in assignments:
            raise SafetyError("중복 spec 설정")
        assignments[target] = node.value
    if set(assignments) != {"a", "pyz", "exe"} or [assignments[n].func.id for n in ("a", "pyz", "exe")] != ["Analysis", "PYZ", "EXE"]:
        raise SafetyError("표준 onefile spec 구조가 아님")
    analysis, pyz, executable = (assignments[n] for n in ("a", "pyz", "exe"))
    if len(analysis.args) != 1 or ast.literal_eval(analysis.args[0]) != [source.name]:
        raise SafetyError("현재 소스와 빌드 spec 연결 불일치")
    options = {k.arg: ast.literal_eval(k.value) for k in analysis.keywords}
    if any(options.get(k) for k in ("binaries", "datas", "hiddenimports", "hookspath", "hooksconfig", "runtime_hooks")):
        raise SafetyError("외부 데이터/사용자 hook spec 보호")
    if len(pyz.args) != 1 or ast.unparse(pyz.args[0]) != "a.pure" or pyz.keywords:
        raise SafetyError("비표준 PYZ 설정")
    if [ast.unparse(a) for a in executable.args] != ["pyz", "a.scripts", "a.binaries", "a.datas", "[]"]:
        raise SafetyError("외부 PKG 의존 또는 비표준 onefile 설정")
    options = {k.arg: ast.literal_eval(k.value) for k in executable.keywords}
    if options.get("name") != name or options.get("exclude_binaries") or options.get("append_pkg", True) is not True:
        raise SafetyError("PKG가 내장되는 onefile 설정이 아님")
    # Explicit user-code references to work products invalidate the assumption of
    # an independent intermediate. Dynamic dependencies remain outside this rule.
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"(?:^|[/\\])build(?:[/\\]|$)|\.pkg\b", node.value, re.I):
                raise SafetyError("소스가 빌드 경로/PKG를 직접 참조함")
    a = ast.literal_eval(inputs[2].read_text(encoding="utf-8-sig"))
    p = ast.literal_eval(inputs[3].read_text(encoding="utf-8-sig"))
    e = ast.literal_eval(inputs[4].read_text(encoding="utf-8-sig"))
    if (not isinstance(a, tuple) or a[0] != [str(source)] or not isinstance(p, tuple) or key(Path(p[0])) != key(path)
            or not isinstance(e, tuple) or len(e) != 22 or key(Path(e[0])) != key(exe) or key(Path(e[14])) != key(path)):
        raise SafetyError("현재 원본·PKG·완성 EXE의 빌드 기록 연결 불일치")
    size = snapshots[path][3]
    with path.open("rb") as pkg, exe.open("rb") as finished:
        handles = [fingerprint(os.fstat(stream.fileno())) for stream in (pkg, finished)]
        def identity(fp):
            # Windows infers executable permission bits from a pathname but not
            # an open handle. File identity/type/size/mtime must still agree.
            return fp[0], fp[1], stat.S_IFMT(fp[2]), fp[3], fp[4]
        if identity(handles[0]) != identity(snapshots[path]) or identity(handles[1]) != identity(snapshots[exe]):
            raise SafetyError("빌드 근거 핸들/경로 불일치")
        if finished.read(2) != b"MZ" or snapshots[exe][3] <= size:
            raise SafetyError("완성 EXE 형식 불일치")
        finished.seek(0x3c)
        pe_offset = struct.unpack("<I", finished.read(4))[0]
        if not 64 <= pe_offset < min(snapshots[exe][3] - size, 1024 * 1024):
            raise SafetyError("완성 EXE 헤더 범위 불일치")
        finished.seek(pe_offset)
        if finished.read(4) != b"PE\0\0":
            raise SafetyError("PE 실행 파일이 아님")
        pkg.seek(-88, 2)
        magic, length, offset, toc_size, version, library = struct.unpack("!8sIIII64s", pkg.read(88))
        if (magic != b"MEI\014\013\012\013\016" or length != size or offset + toc_size != size - 88
                or not 0 < toc_size <= 256 * 1024 or not library.startswith(b"python")):
            raise SafetyError("PyInstaller 내장 아카이브 형식 불일치")
        pkg.seek(0)
        finished.seek(-size, 2)
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            if cancel and cancel.is_set():
                raise ScanCancelled()
            data = pkg.read(min(1024 * 1024, remaining))
            if not data or data != finished.read(len(data)):
                raise SafetyError("작업 PKG와 완성 EXE 내장 내용이 다름")
            digest.update(data)
            remaining -= len(data)
        if [fingerprint(os.fstat(stream.fileno())) for stream in (pkg, finished)] != handles:
            raise SafetyError("비교 중 빌드 변경")
    if any(fingerprint(item.lstat()) != fp for item, fp in snapshots.items()):
        raise SafetyError("비교 중 빌드 근거 변경")
    return BUILD_PREFIX + digest.hexdigest(), tuple((str(item), fp) for item, fp in snapshots.items())


@dataclass
class SystemContext:
    installed_paths: tuple[Path, ...] = ()
    installed_names: tuple[str, ...] = ()
    running_paths: tuple[Path, ...] = ()
    running_names: tuple[str, ...] = ()
    data_roots: tuple[Path, ...] = ()
    complete: bool = False
    errors: tuple[str, ...] = ()

    @classmethod
    def collect(cls):
        """Read uninstall keys and process metadata; never invoke MSI inventory/repair."""
        paths, names, running, running_names, errors = set(), set(), set(), set(), []
        roots = tuple(absolute(p) for n in ("LOCALAPPDATA", "APPDATA") if (p := os.environ.get(n)))
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                    try:
                        with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall", 0,
                                            winreg.KEY_READ | view) as parent:
                            for index in range(winreg.QueryInfoKey(parent)[0]):
                                try:
                                    with winreg.OpenKey(parent, winreg.EnumKey(parent, index)) as app:
                                        values = {}
                                        for name in ("DisplayName", "InstallLocation", "DisplayIcon"):
                                            try:
                                                values[name] = winreg.QueryValueEx(app, name)[0]
                                            except FileNotFoundError:
                                                pass
                                        if isinstance(values.get("DisplayName"), str):
                                            names.add(normalized(values["DisplayName"]))
                                        location = values.get("InstallLocation")
                                        if isinstance(location, str) and location.strip():
                                            candidate = Path(os.path.expandvars(location.strip('" ')))
                                            if candidate.is_absolute() and candidate.parent != candidate:
                                                paths.add(absolute(candidate))
                                            else:
                                                errors.append("설치 경로가 드라이브 루트/상대 경로여서 보호 범위 확인 불가")
                                        icon = values.get("DisplayIcon")
                                        if isinstance(icon, str):
                                            match = re.match(r'^"?(.+?\.exe)', os.path.expandvars(icon), re.I)
                                            if match:
                                                executable = Path(match.group(1))
                                                if executable.is_absolute() and executable.parent.parent != executable.parent:
                                                    paths.add(absolute(executable).parent)
                                except OSError as exc:
                                    errors.append("설치 항목 일부 조회 불가: " + str(exc))
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        errors.append("설치 목록 조회 불가: " + str(exc))
            script = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
                      "@(Get-Process | ForEach-Object { [pscustomobject]@{name=$_.ProcessName;path=$_.Path} }) | ConvertTo-Json -Compress")
            process = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, encoding="utf-8-sig", timeout=20, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            entries = json.loads(process.stdout)
            if isinstance(entries, dict):
                entries = [entries]
            for entry in entries:
                if entry.get("name"):
                    running_names.add(normalized(entry["name"]))
                if entry.get("path"):
                    running.add(absolute(entry["path"]))
                elif entry.get("name") not in {"Idle", "System", "Secure System", "Registry", "Memory Compression"}:
                    errors.append("일부 프로세스 실행 경로 확인 불가")
        except (OSError, ValueError, ImportError, subprocess.SubprocessError) as exc:
            errors.append("설치·실행 문맥 조회 불가: " + str(exc))
        return cls(tuple(paths), tuple(names), tuple(running), tuple(running_names), roots,
                   not errors, tuple(sorted(set(errors))))

    def owner(self, path):
        for root in self.data_roots:
            if within(path, root) and path != root:
                return path.relative_to(root).parts[0]
        return ""

    def protection(self, path):
        if any(within(path, root) for root in self.installed_paths):
            return "설치 목록의 정상 프로그램 경로 보호"
        if any(within(path, executable.parent) for executable in self.running_paths if executable.parent.parent != executable.parent):
            return "현재 실행 프로세스와 연결된 프로그램 경로 보호"
        owner = normalized(self.owner(path))
        if len(owner) >= 4 and any(owner in name or name in owner for name in self.installed_names + self.running_names if len(name) >= 4):
            return "설치/실행 프로그램과 이름이 연결된 사용자 데이터 보호"
        return ""


class PolicyStore:
    def __init__(self, path):
        self.path = Path(path)
        self.rules = []
        self.error = ""
        try:
            if self.path.stat().st_size > 8 * 1024 * 1024:
                raise ValueError("정책 파일 8 MiB 한도 초과")
            document = json.loads(self.path.read_text(encoding="utf-8"))
            if document.get("version") != 1 or not isinstance(document.get("rules"), list):
                raise ValueError("지원하지 않는 정책 형식")
            if not all(isinstance(r, dict) and isinstance(r.get("id"), str)
                       and r.get("kind") in {"file", "project_backup", "retention", "duplicates", "artifacts", "app_remnants"}
                       for r in document["rules"]):
                raise ValueError("정책 항목 형식 오류")
            ids = set()
            for rule in document["rules"]:
                if rule["id"] in ids:
                    raise ValueError("중복 정책 식별자")
                ids.add(rule["id"])
                fields = {"file": ("path",), "project_backup": ("project",), "artifacts": ("scope", "project"),
                          "duplicates": ("scope", "keep_root"), "app_remnants": ("scope",), "retention": ("project", "scope")}[rule["kind"]]
                if not all(isinstance(rule.get(name), str) and "\0" not in rule[name] and Path(rule[name]).is_absolute() for name in fields):
                    raise ValueError("정책의 절대 경로 형식 오류")
                if rule["kind"] == "file":
                    if not isinstance(rule.get("snapshot"), list) or len(rule["snapshot"]) != 7 or not re.fullmatch("[0-9a-f]{64}", rule.get("sha256", "")):
                        raise ValueError("파일 내용 승인 형식 오류")
                elif rule["kind"] != "retention":
                    cutoff(rule["before"])
                if rule["kind"] == "retention":
                    if (rule.get("mode") not in {"selected", "before", "keep_latest"}
                            or type(rule.get("keep_latest")) is not int or not 0 <= rule["keep_latest"] <= 1000
                            or type(rule.get("discard_differences")) is not bool
                            or len(rule.get("project_identity", [])) != 2):
                        raise ValueError("백업 보존 정책 형식 오류")
                    if rule["mode"] == "before":
                        cutoff(rule["before"])
                    if rule["mode"] == "keep_latest" and rule["keep_latest"] < 1:
                        raise ValueError("최신 백업은 최소 1개 보존해야 합니다")
                    if rule["mode"] == "selected" and (not isinstance(rule.get("archives"), list) or not rule["archives"]):
                        raise ValueError("지정 백업 승인 대상 없음")
                    for binding in rule.get("archives", []):
                        if (not isinstance(binding, dict) or not Path(binding.get("path", "")).is_absolute()
                                or len(binding.get("snapshot", [])) != 7
                                or not re.fullmatch("[0-9a-f]{64}", binding.get("sha256", ""))):
                            raise ValueError("지정 백업 내용 식별 정보 오류")
                if rule["kind"] == "project_backup" and not isinstance(rule.get("discard_history", False), bool):
                    raise ValueError("과거 내용 폐기 승인 형식 오류")
                if rule["kind"] == "app_remnants" and (not isinstance(rule.get("app_name"), str) or rule.get("removed_confirmed") is not True):
                    raise ValueError("프로그램 제거 확인 형식 오류")
            self.rules = document["rules"]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            self.error = str(exc)

    def save(self):
        if self.error:
            raise SafetyError("기존 정책 파일 오류: 덮어쓰지 않습니다. " + self.error)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        document = json.dumps({"version": 1, "rules": self.rules}, ensure_ascii=False, indent=2)
        if len(document.encode("utf-8")) > 8 * 1024 * 1024:
            raise SafetyError("정책 저장 한도 초과: 개별 파일 대신 범위 정책을 사용하세요")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".policy-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(document)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and temporary.exists():
                temporary.unlink()

    def add(self, kind, **values):
        rule = dict(values, id=uuid.uuid4().hex, kind=kind, approved_at=datetime.now().astimezone().isoformat())
        previous = list(self.rules)
        self.rules.append(rule)
        try:
            self.save()
        except Exception:
            self.rules = previous
            raise
        return rule

    def approve_project(self, project, before, discard_history=False):
        project = absolute(project)
        if not project.is_dir() or project.parent == project:
            raise SafetyError("존재하는 프로젝트 폴더를 지정하세요")
        cutoff(before)
        return self.add("project_backup", project=str(project), before=before,
                        discard_history=bool(discard_history), archive_parent=str(project.parent))

    def prepare_retention(self, project, scope, *, mode="selected", archives=(), before="", keep_latest=0,
                          discard_differences=False, relations=None, source="사용자 정책 창"):
        """Read-only policy proposal. Persistence requires approve_retention."""
        project, scope = absolute(project), absolute(scope)
        Policy(project).check_ancestors(project, allow_protected=True)
        Policy(scope).check_ancestors(scope, allow_protected=True)
        if not project.is_dir() or not scope.is_dir() or project.parent == project or in_onedrive(scope):
            raise SafetyError("실제 로컬 원본과 백업 보관 폴더를 지정하세요")
        if mode not in {"selected", "before", "keep_latest"} or type(keep_latest) is not int or not 0 <= keep_latest <= 1000:
            raise SafetyError("지원하지 않는 백업 보존 기준")
        if mode == "before":
            cutoff(before)
        if mode == "keep_latest" and keep_latest < 1:
            raise SafetyError("최신 백업은 최소 1개 보존해야 합니다")
        bindings = []
        for archive in dict.fromkeys(absolute(p) for p in archives):
            if archive.parent != scope or within(archive, project) or archive.suffix.lower() != ".zip":
                raise SafetyError("원본 밖의 지정 보관 폴더에 있는 ZIP만 승인할 수 있습니다")
            Policy(scope).check(archive, archive.lstat())
            relation = (relations or {}).get(archive) or inspect_project_archive(archive, self)
            if relation.project != project or not relation.complete:
                raise SafetyError("원본과 ZIP 관계 분석이 완전하지 않습니다")
            if (relation.changed or relation.unique) and not discard_differences:
                raise SafetyError("과거 차이/고유 자료의 복구 이력도 폐기한다는 승인이 필요합니다")
            st = archive.lstat()
            if tuple(relation.archive_snapshot) != fingerprint(st):
                raise SafetyError("분석 이후 ZIP 변경 · 다시 검색하세요")
            bindings.append(dict(path=str(archive), snapshot=list(fingerprint(st)), sha256=relation.archive_digest,
                analysis={name: getattr(relation, name) for name in ("matched", "changed", "unique", "sensitive", "latest_archive",
                          "issues", "difference_types", "unique_types")}))
        if mode == "selected" and not bindings:
            raise SafetyError("이 정책으로 폐기할 백업을 지정하세요")
        st = project.lstat()
        return dict(project=str(project), project_identity=[st.st_dev, st.st_ino], scope=str(scope),
                        mode=mode, archives=bindings, before=before, keep_latest=keep_latest,
                        discard_differences=bool(discard_differences), consent_source=source)

    def approve_retention(self, project, scope, **options):
        return self.add("retention", **self.prepare_retention(project, scope, **options))

    def approve_scope(self, kind, scope, before, *, project=None, keep_root=None, app_name="", removed=False):
        if kind not in {"duplicates", "artifacts", "app_remnants"}:
            raise SafetyError("지원하지 않는 정책 종류")
        scope = absolute(scope)
        if scope.parent == scope or not scope.is_dir():
            raise SafetyError("드라이브 전체에 폐기 정책을 적용할 수 없습니다. 구체적인 폴더를 선택하세요")
        cutoff(before)
        values = {"scope": str(scope), "before": before}
        if kind == "artifacts":
            project = absolute(project)
            if scope == project or not within(scope, project) or not project.is_dir():
                raise SafetyError("작업 산출물은 실제 프로젝트 아래의 별도 폴더로 제한합니다")
            values["project"] = str(project)
        if kind == "duplicates":
            keeper = absolute(keep_root)
            if not keeper.is_dir() or within(keeper, scope) or within(scope, keeper):
                raise SafetyError("정리 폴더와 겹치지 않는 원본 보존 폴더를 지정하세요")
            values["keep_root"] = str(keeper)
        if kind == "app_remnants":
            if not app_name.strip() or not removed:
                raise SafetyError("제거한 프로그램 이름과 제거 사실 확인이 필요합니다")
            values.update(app_name=app_name.strip(), removed_confirmed=True)
        return self.add(kind, **values)

    def _file_values(self, candidate, root):
        if candidate.safety == PROTECTED:
            raise SafetyError("보호 파일의 폐기는 승인할 수 없습니다")
        from .core import revalidate, PROTECTED_SUFFIXES
        revalidate(root, candidate)
        st = candidate.path.lstat()
        Policy(absolute(root)).check(candidate.path, st)
        if not stat.S_ISREG(st.st_mode) or in_onedrive(candidate.path):
            raise SafetyError("동기화 경로 밖의 단일 일반 파일만 승인할 수 있습니다")
        signature = protected_signature(candidate.path)
        if signature:
            raise SafetyError(signature)
        if candidate.path.suffix.lower() == ".zip":
            relation = inspect_project_archive(candidate.path, self)
            if relation.sensitive:
                raise SafetyError("중요한 고유 백업 자료는 개별 승인으로도 폐기하지 않습니다")
            if not relation.project:
                if st.st_size > 64 * 1024 * 1024:
                    raise SafetyError("연결되지 않은 큰 ZIP은 내용 검토 후 프로젝트 정책을 사용하세요")
                with zipfile.ZipFile(candidate.path) as archive:
                    if any(set(Path(e.filename).suffixes) & (PROTECTED_SUFFIXES - SOURCE_SUFFIXES) for e in archive.infolist()):
                        raise SafetyError("현재 원본이 확인되지 않은 DB/설정/문서 백업 보호")
        digest, fact = hash_file(FileFact(candidate.path, st.st_size, st.st_mtime, st.st_mtime_ns, st.st_ctime_ns), Policy(absolute(root)))
        return dict(path=str(candidate.path), snapshot=list(fact.snapshot), sha256=digest)

    def approve_file(self, candidate, root):
        return self.add("file", **self._file_values(candidate, root))

    def approve_files(self, candidates, root):
        values = [self._file_values(candidate, root) for candidate in candidates]
        rules = [dict(value, id=uuid.uuid4().hex, kind="file", approved_at=datetime.now().astimezone().isoformat())
                 for value in values]
        previous = list(self.rules)
        self.rules.extend(rules)
        try:
            self.save()
        except Exception:
            self.rules = previous
            raise
        return rules

    def revoke(self, rule_id):
        previous = self.rules
        self.rules = [rule for rule in self.rules if rule.get("id") != rule_id]
        try:
            self.save()
        except Exception:
            self.rules = previous
            raise


def cutoff(value):
    return datetime.strptime(value, "%Y-%m-%d").timestamp()


def policy_label(rule):
    if rule["kind"] == "retention":
        mode = rule["mode"]
        criterion = (f"지정 백업 {len(rule['archives'])}개만 폐기" if mode == "selected" else
                     f"{rule['before']} 이전 ZIP" if mode == "before" else "이전 ZIP")
        if rule["keep_latest"]:
            criterion += f" · 최신 {rule['keep_latest']}개 보존"
        return f"{Path(rule['project']).name} · 원본 보존 · {criterion}"
    return {"project_backup": "기존 동일 내용 백업", "duplicates": "승인 폴더의 독립 중복 사본",
            "artifacts": "프로젝트 산출물", "app_remnants": "제거 확인 프로그램 잔여물", "file": "내용 지정 파일"}.get(rule["kind"], rule["kind"])


@dataclass
class ProjectRelation:
    archive: Path
    project: Path | None = None
    complete: bool = False
    matched: int = 0
    changed: int = 0
    unique: int = 0
    new_current: int = 0
    sensitive: int = 0
    latest_current: float = 0
    latest_archive: float = 0
    reason: str = ""
    archive_digest: str = ""
    issues: list = field(default_factory=list)
    archive_snapshot: tuple = ()
    difference_types: dict = field(default_factory=dict)
    unique_types: dict = field(default_factory=dict)


def backup_content_type(name):
    path = Path(name)
    suffix = path.suffix.lower()
    if suffix in {".db", ".sqlite", ".sqlite3", ".mdb", ".duckdb", ".db3"}:
        return "DB/복구 데이터"
    if suffix in SOURCE_SUFFIXES:
        return "소스 이력"
    if suffix in {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml", ".env"}:
        return "설정/프로젝트 상태"
    if suffix in {".pyc", ".pyo", ".log", ".tmp", ".temp", ".obj", ".o", ".pyz"}:
        return "빌드/작업 산출물"
    if suffix in {".txt", ".md", ".csv", ".pdf", ".docx", ".hwp", ".xlsx"}:
        return "문서/보고서"
    return "기타 보관 자료"


def project_for(archive, store):
    stem = re.sub(r"\s*\(\d+\)$", "", archive.stem)
    stem = re.sub(r"(?:[_ -](?:backup|before|old|v\d+|20\d\d)[_ .-]?.*)$", "", stem, flags=re.I)
    proposals = [absolute(r["project"]) for r in store.rules if r.get("kind") in {"project_backup", "retention"}
                 and absolute(r.get("scope", r.get("archive_parent", Path(r["project"]).parent))) == archive.parent]
    proposals.append(archive.parent / stem)
    for project in proposals:
        if normalized(stem) == normalized(project.name) and project.is_dir() and not within(archive, project):
            return project
    return None


def check_zip_index(path):
    """Bound central-directory allocation before ZipFile builds its member list."""
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - 65557))
        tail = stream.read(65557)
    position = tail.rfind(b"PK\x05\x06")
    if position < 0 or len(tail) - position < 22:
        raise SafetyError("ZIP 끝 목록 확인 불가")
    _, disk, cd_disk, count_disk, count, size, offset, comment = struct.unpack("<4s4H2LH", tail[position:position + 22])
    if disk or cd_disk or count != count_disk or count > 20000 or size > 32 * 1024 * 1024:
        raise SafetyError("ZIP 분할/목록 크기 한도 초과")
    if offset == 0xffffffff or count == 0xffff or size == 0xffffffff or position + 22 + comment != len(tail):
        raise SafetyError("ZIP64/비표준 끝 목록: 자동 정책 분석 제외")


def inspect_project_archive(archive, store, cancel=None, cache=None):
    from .core import PROTECTED_SUFFIXES
    archive = absolute(archive)
    relation = ProjectRelation(archive, project_for(archive, store))
    if not relation.project:
        relation.reason = "대응하는 현재 원본 폴더 연결 불가 · 폐기 미확정"
        return relation
    project = relation.project
    ppolicy = Policy(project)
    apolicy = Policy(archive.parent)
    current = {}
    try:
        if cancel and cancel.is_set():
            raise ScanCancelled()
        st = archive.lstat()
        if st.st_size > 8 * 1024 * 1024 * 1024:
            raise SafetyError("ZIP 8 GiB 분석 한도 초과")
        apolicy.check_ancestors(archive, allow_protected=True)
        check_zip_index(archive)
        cache = cache if cache is not None else {}
        archive_key = (archive, fingerprint(st))
        if archive_key not in cache:
            cache[archive_key], _ = hash_file(FileFact(archive, st.st_size, st.st_mtime, st.st_mtime_ns, st.st_ctime_ns), apolicy, cancel)
        relation.archive_digest = cache[archive_key]
        relation.archive_snapshot = fingerprint(st)
        # Explicit retirement of this exact content does not depend on how far
        # current development has progressed. Reuse the consent-time inventory
        # after verifying the complete ZIP hash; do not repeatedly decompress it.
        for rule in store.rules:
            if rule.get("kind") != "retention" or rule["mode"] != "selected" or not rule["discard_differences"]:
                continue
            origin = project.lstat()
            if absolute(rule["project"]) != project or [origin.st_dev, origin.st_ino] != rule["project_identity"]:
                continue
            binding = next((b for b in rule["archives"] if key(absolute(b["path"])) == key(archive)), None)
            if (binding and binding["snapshot"] == list(fingerprint(st)) and binding["sha256"] == relation.archive_digest
                    and binding.get("analysis")):
                for name, value in binding["analysis"].items():
                    if name in {"matched", "changed", "unique", "sensitive", "latest_archive", "issues", "difference_types", "unique_types"}:
                        setattr(relation, name, value)
                relation.complete = True
                relation.reason = (f"승인 당시 원본 관계 분석 재사용: {project} · 동일 {relation.matched} / 차이 {relation.changed} / "
                                   f"고유 {relation.unique} · 현재 원본 경로/식별 확인 · 전체 ZIP SHA-256 재검증")
                if fingerprint(archive.lstat()) != fingerprint(st):
                    raise SafetyError("승인 근거 재사용 중 ZIP 변경")
                return relation
        manifest_key = ("manifest", project)
        excluded = set()
        if manifest_key not in cache:
            pending = [project]
            while pending:
                folder = pending.pop()
                ppolicy.check_ancestors(folder, allow_protected=True)
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if cancel and cancel.is_set():
                            raise ScanCancelled()
                        path = Path(entry.path)
                        if path.name in {".git", ".venv", "venv", "node_modules", "__pycache__"}:
                            continue
                        try:
                            ppolicy.check_ancestors(path, allow_protected=True)
                        except (OSError, SafetyError):
                            excluded.add(path)
                            continue
                        info = path.lstat()
                        if stat.S_ISDIR(info.st_mode):
                            pending.append(path)
                        elif stat.S_ISREG(info.st_mode):
                            current[path.relative_to(project).as_posix()] = (path, info)
                            if len(current) > 200000:
                                raise SafetyError("원본 목록 200,000개 한도 초과")
            cache[manifest_key] = (current, excluded)
        current, excluded = cache[manifest_key]
        relation.latest_current = max((s.st_mtime for p, s in current.values()), default=0)
        seen = set()
        with zipfile.ZipFile(archive) as stream:
            entries = [e for e in stream.infolist() if not e.is_dir()]
            if not entries or len(entries) > 20000 or sum(e.file_size for e in entries) > 8 * 1024 * 1024 * 1024:
                raise SafetyError("ZIP 빈 목록/개수/펼친 용량 분석 한도")
            for entry in entries:
                if cancel and cancel.is_set():
                    raise ScanCancelled()
                relative = Path(entry.filename.replace("/", os.sep))
                parts = relative.parts
                if parts and normalized(parts[0]) == normalized(project.name):
                    relative = Path(*parts[1:])
                name = relative.as_posix()
                target = absolute(project / relative)
                if relative.is_absolute() or not within(target, project) or name in seen or entry.file_size > 2 * 1024 * 1024 * 1024:
                    raise SafetyError("ZIP 중복/경로 이탈/파일 크기 한도")
                if any(within(target, omitted) for omitted in excluded):
                    raise SafetyError("ZIP의 원본 경로가 링크/접근 제한 영역과 겹침 · 폐기 미확정")
                if any(p in {".git", ".venv", "node_modules"} for p in relative.parts):
                    raise SafetyError("ZIP에 복구/환경 메타데이터 포함")
                seen.add(name)
                relation.latest_archive = max(relation.latest_archive, datetime(*entry.date_time).timestamp())
                archived = hashlib.sha256()
                with stream.open(entry) as contents:
                    read = 0
                    while data := contents.read(1024 * 1024):
                        if cancel and cancel.is_set():
                            raise ScanCancelled()
                        read += len(data)
                        if read > 2 * 1024 * 1024 * 1024:
                            raise SafetyError("ZIP 스트림 한도 초과")
                        archived.update(data)
                same = False
                if name in current:
                    path, info = current[name]
                    if fingerprint(path.lstat()) != fingerprint(info):
                        raise SafetyError("관계 비교 중 현재 원본 변경")
                    if info.st_size == entry.file_size:
                        file_key = (path, fingerprint(info))
                        if file_key not in cache:
                            cache[file_key], _ = hash_file(FileFact(path, info.st_size, info.st_mtime,
                                info.st_mtime_ns, info.st_ctime_ns), ppolicy, cancel)
                        same = cache[file_key] == archived.hexdigest()
                    relation.matched += same
                    relation.changed += not same
                else:
                    relation.unique += 1
                suffixes = {s.lower() for s in relative.suffixes}
                if not same and suffixes & (PROTECTED_SUFFIXES - SOURCE_SUFFIXES):
                    relation.sensitive += 1
                if not same:
                    relation.issues.append((name, "내용 다름" if name in current else "현재에 없음",
                                            bool(suffixes & (PROTECTED_SUFFIXES - SOURCE_SUFFIXES))))
                    kind = backup_content_type(name)
                    count, size = relation.difference_types.get(kind, (0, 0))
                    relation.difference_types[kind] = (count + 1, size + entry.file_size)
                    if name not in current:
                        count, size = relation.unique_types.get(kind, (0, 0))
                        relation.unique_types[kind] = (count + 1, size + entry.file_size)
        relation.new_current = len(set(current) - seen)
        if fingerprint(archive.lstat()) != fingerprint(st):
            raise SafetyError("분석 중 ZIP 변경")
        relation.complete = True
        relation.reason = (f"원본 {project} 존재 · SHA-256 동일 {relation.matched}개 / 다른 내용 {relation.changed}개 / "
                           f"현재에 없는 항목 {relation.unique}개 / 현재에만 {relation.new_current}개 · "
                           f"원본 최신 수정 {datetime.fromtimestamp(relation.latest_current):%Y-%m-%d} · 복구 필요성은 정책으로 확인")
        if excluded:
            relation.reason += f" · ZIP과 겹치지 않는 링크/제한 경로 {len(excluded)}개는 원본 신규 목록 집계에서 제외"
        if relation.issues:
            examples = [item for item in relation.issues if item[2]] or relation.issues
            relation.reason += " · 차이 예: " + "; ".join(f"{name} ({status})" for name, status, critical in examples[:3])
            relation.reason += " · 고유 항목 유형: " + (", ".join(f"{kind} {v[0]}개" for kind, v in relation.unique_types.items()) or "없음")
    except ScanCancelled:
        raise
    except Exception as exc:
        relation.reason = "관계 분석 미완료: " + str(exc)
    return relation


def original_roots(store):
    return {absolute(r[name]) for r in store.rules for name in ("project", "keep_root") if r.get(name)}


def hard_protection(row, root, store, context, check_policy=None):
    excluded = outside_complement_scope(row.path)
    if excluded and row.safety != SAFE:
        return excluded
    try:
        info = row.path.lstat()
        (check_policy or Policy(root)).check(row.path, info)
        signature = protected_signature(row.path)
        if signature:
            return signature
    except (OSError, SafetyError) as exc:
        return str(exc)
    reason = context.protection(row.path)
    if reason:
        return reason
    for original in original_roots(store):
        if within(row.path, original):
            # Derived output folders can be explicitly scoped, never source/DB/docs.
            if any(r.get("kind") == "artifacts" and within(row.path, absolute(r["scope"]))
                   and absolute(r["project"]) == original for r in store.rules):
                continue
            return "정책에서 지정한 현재 프로젝트/원본 보존 경로 보호"
    return ""


def retention_check(row, rule, store, root, relations=None, cancel=None, selected_paths=()):
    """Consent is scoped to backup history; it never overrides a path protection."""
    project, scope = absolute(rule["project"]), absolute(rule["scope"])
    if row.path.suffix.lower() != ".zip" or row.path.parent != scope or within(row.path, project):
        return False, "정책의 프로젝트 ZIP 보관 범위 밖"
    Policy(project).check_ancestors(project, allow_protected=True)
    Policy(scope).check_ancestors(scope, allow_protected=True)
    origin = project.lstat()
    if not stat.S_ISDIR(origin.st_mode) or [origin.st_dev, origin.st_ino] != rule["project_identity"]:
        return False, "보존할 현재 원본이 없거나 다른 폴더로 교체됨"
    info = row.path.lstat()
    fp = fingerprint(info)
    if row.snapshot and row.snapshot != ((".", fp),):
        return False, "검색 이후 ZIP 식별 정보/크기/수정 시점 변경"
    binding = next((b for b in rule["archives"] if key(absolute(b["path"])) == key(row.path)), None)
    if rule["mode"] == "selected":
        if not binding:
            return False, "이 정책에서 지정하지 않은 다른 백업 · 보존"
        if list(fp) != binding["snapshot"]:
            return False, "승인 이후 지정 백업 변경 · 재승인 필요"
    elif project_for(row.path, store) != project:
        return False, "프로젝트 이름/보관 폴더 연결 불일치"
    relation = (relations or {}).get(row.path)
    if relation is None and rule["mode"] != "selected":
        relation = inspect_project_archive(row.path, store, cancel)
    if relation and (relation.project != project or not relation.complete or relation.archive_snapshot != fp):
        return False, "ZIP 관계 분석 미완료 또는 분석 이후 변경"
    if rule["mode"] != "selected" and relation is None:
        return False, "범위 정책에 필요한 원본/ZIP 비교 근거 없음"
    if relation and (relation.changed or relation.unique) and not rule["discard_differences"]:
        return False, "과거 차이/고유 복구 자료 폐기 미승인"
    if binding and not rule["discard_differences"] and relation is None:
        relation = inspect_project_archive(row.path, store, cancel)
        if not relation.complete or relation.changed or relation.unique:
            return False, "동일 내용 보존 조건 변경"
    if relation:
        digest = relation.archive_digest
    else:
        digest, _ = hash_file(FileFact(row.path, info.st_size, info.st_mtime, info.st_mtime_ns, info.st_ctime_ns), Policy(root), cancel)
    if binding and digest != binding["sha256"]:
        return False, "승인한 ZIP 내용 SHA-256 불일치"
    if row.approval_digest and digest != row.approval_digest:
        return False, "검색 당시 ZIP 내용과 불일치"
    if rule["mode"] == "before" and (info.st_mtime >= cutoff(rule["before"]) or relation.latest_archive >= cutoff(rule["before"])):
        return False, "ZIP 또는 내부 최신 항목이 기준일 이전이 아님"
    if rule["keep_latest"]:
        verified = []
        with os.scandir(scope) as entries:
            for entry in entries:
                if cancel and cancel.is_set():
                    raise ScanCancelled()
                path = Path(entry.path)
                if path.suffix.lower() != ".zip" or project_for(path, store) != project:
                    continue
                Policy(scope).check(path, path.lstat())
                item = (relations or {}).get(path) or inspect_project_archive(path, store, cancel)
                if not item.complete or item.archive_snapshot != fingerprint(path.lstat()):
                    return False, "최신 보존 백업의 내용/접근 검증이 불완전함"
                verified.append((path.lstat().st_mtime_ns, key(path), path))
                if len(verified) > 256:
                    return False, "보존 백업 목록 검증 한도 초과"
        kept = [p for _, _, p in sorted(verified, reverse=True)[:rule["keep_latest"]]]
        if row.path in kept:
            return False, f"최신 {rule['keep_latest']}개 보존 대상"
        if len(kept) < rule["keep_latest"] or any(any(within(p, s) for s in selected_paths or ()) for p in kept):
            return False, "보존할 백업 부족 또는 다른 선택 항목과 충돌"
    return True, ("명시적으로 지정한 과거 백업 폐기 승인" if rule["mode"] == "selected" else
                  f"프로젝트 보존 기준 충족 · 최신 {rule['keep_latest']}개 보존")


def rule_matches(row, rule, store, context, root, relations=None, cancel=None, checked=False, check_policy=None):
    if in_onedrive(row.path) or (not checked and hard_protection(row, root, store, context, check_policy)):
        return False
    kind = rule.get("kind")
    info = row.path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return False
    if kind == "retention":
        return retention_check(row, rule, store, root, relations, cancel)[0]
    if kind == "file":
        if key(row.path) != key(absolute(rule["path"])) or list(fingerprint(info)) != rule["snapshot"]:
            return False
        digest, _ = hash_file(FileFact(row.path, info.st_size, info.st_mtime, info.st_mtime_ns, info.st_ctime_ns), Policy(root), cancel)
        return digest == rule["sha256"]
    if info.st_mtime >= cutoff(rule["before"]):
        return False
    if kind == "project_backup":
        relation = (relations or {}).get(row.path) or inspect_project_archive(row.path, store, cancel)
        return (relation.project == absolute(rule["project"]) and relation.complete and not relation.sensitive
                and relation.latest_archive < cutoff(rule["before"])
                and (rule.get("discard_history") or not (relation.changed or relation.unique)))
    if not within(row.path, absolute(rule["scope"])):
        return False
    if kind == "artifacts":
        return row.path.suffix.lower() in ARTIFACT_SUFFIXES and absolute(rule["project"]).is_dir()
    if kind == "duplicates":
        return any(any(within(m.path, absolute(rule["keep_root"])) for m in g.members) for g in row.duplicate_groups)
    if kind == "app_remnants":
        owner = context.owner(row.path)
        return (context.complete and rule.get("removed_confirmed") and owner
                and normalized(owner) == normalized(rule["app_name"])
                and row.path.suffix.lower() in REMNANT_SUFFIXES
                and not context.protection(row.path))
    return False


def apply_decisions(result, store, context=None, cancel=None, progress=None):
    """Re-evaluate saved analysis in a worker without walking the whole drive again."""
    context = context or SystemContext()
    if not result.decision_base:
        result.decision_base = tuple(result.candidates + result.protected)
    rows = list(result.decision_base)
    result.relations = {}
    cache = dict(getattr(result, "content_hashes", {}))
    result.policy_status = {r["id"]: dict(label=policy_label(r), count=0, size=0, blocked={}) for r in store.rules}

    def policy_note(rule, row, matched, reason):
        relation = result.relations.get(row.path)
        kind = rule["kind"]
        relevant = (matched or
            (kind in {"retention", "project_backup"} and relation and relation.project == absolute(rule["project"])) or
            (kind == "file" and key(row.path) == key(absolute(rule["path"]))) or
            (kind in {"duplicates", "artifacts", "app_remnants"} and within(row.path, absolute(rule["scope"]))))
        if not relevant:
            return
        status = result.policy_status[rule["id"]]
        if matched:
            status["count"] += 1
            status["size"] += row.size
        else:
            status["blocked"][reason] = status["blocked"].get(reason, 0) + 1
    result.context_notes = list(context.errors)
    if store.error:
        result.context_notes.append("저장 정책을 적용하지 않음: " + store.error)
    for row in rows:
        if cancel and cancel.is_set():
            raise ScanCancelled()
        if row.path.suffix.lower() == ".zip" and row.safety != PROTECTED:
            if progress:
                progress({"phase": "policy", "path": str(row.path), "files": result.files_seen,
                          "folders": result.folders_seen, "bytes": 0})
            relation = inspect_project_archive(row.path, store, cancel, cache)
            result.relations[row.path] = relation
    updated = []
    protection_policy = Policy(result.root, scanning=True)
    for row in rows:
        if cancel and cancel.is_set():
            raise ScanCancelled()
        relation = result.relations.get(row.path)
        details = row.details
        if relation:
            details += " · " + relation.reason
        reason = hard_protection(row, result.root, store, context, protection_policy)
        if row.safety == PROTECTED and row.category != "일반 파일":
            reason = reason or row.reason
        if reason:
            for rule in store.rules:
                policy_note(rule, row, False, reason)
            updated.append(replace(row, safety=PROTECTED, details=details + " · " + reason))
            continue
        if row.path.suffix.lower() == ".pkg" and row.category == "일반 파일":
            try:
                evidence, proof = verified_build_package(row.path, result.root, context, cancel)
                st = row.path.lstat()
                # The search snapshot still has to match; this is a file-only
                # rule, never permission to move the build directory or its EXE.
                if st.st_size != row.size or st.st_mtime != row.modified:
                    raise SafetyError("검색 이후 빌드 산출물 변경")
                updated.append(replace(row, category="검증된 빌드 중간 산출물", safety=SAFE,
                    reason="PyInstaller 작업 PKG · 완성 EXE 내장 아카이브와 전체 SHA-256/내용 일치",
                    snapshot=((".", fingerprint(st)),), evidence=evidence, build_proof=proof,
                    details=details + " · 원본·spec·빌드 기록 연결 확인 · 보존 완성품 " + proof[-1][0] + " · 소스 보존"))
                continue
            except ScanCancelled:
                raise
            except (OSError, ValueError, TypeError, IndexError, KeyError, SyntaxError, RecursionError, struct.error, SafetyError) as exc:
                details += " · 빌드 자동 정리 제외: " + str(exc)
        if row.safety == SAFE:
            updated.append(row)
            continue
        app_owner = context.owner(row.path)
        if app_owner:
            row = replace(row, context_group="프로그램 잔여 의심: " + app_owner)
            details += (f" · 프로그램 데이터 소유 폴더 {app_owner}: 설치/실행 연결 미확인, 제거 잔여물 확정 아님"
                        + (" · 조회 불완전" if not context.complete else ""))
        applied = None
        for rule in store.rules if not store.error else []:
            try:
                if rule["kind"] == "retention":
                    matches, why = retention_check(row, rule, store, result.root, result.relations, cancel)
                else:
                    matches = rule_matches(row, rule, store, context, result.root, result.relations, cancel, checked=True)
                    why = "날짜·범위·보존 사본·실행/설치 조건 불충족"
                policy_note(rule, row, matches, why)
                if matches:
                    applied = rule
                    for other_rule in store.rules[store.rules.index(rule) + 1:]:
                        policy_note(other_rule, row, False, "다른 승인 정책으로 이미 묶음")
                    break
            except ScanCancelled:
                raise
            except (OSError, ValueError, KeyError, TypeError, SafetyError) as exc:
                result.context_notes.append("정책 재검증 실패: " + str(exc))
        if applied:
            # Preserve legacy classifications and snapshots for the existing validator.
            st = row.path.lstat()
            snapshot = row.snapshot or ((".", fingerprint(st)),)
            row = replace(row, safety=POLICY, approval_id=applied["id"], approval_store=str(store.path), snapshot=snapshot,
                          approval_digest=relation.archive_digest if relation else "",
                          context_group=policy_label(applied),
                          details=details + f" · {policy_label(applied)} · 정책 {applied['id'][:8]} 적용")
        else:
            # Historical differences describe impact. They are not a permanent
            # veto on informed backup-retirement consent. Unique databases are
            # still protected by default; only explicit history consent can
            # retire the archive, never the current DB/source/configuration.
            unique_db = relation and any(status == "현재에 없음" and backup_content_type(name) == "DB/복구 데이터"
                                         for name, status, critical in relation.issues)
            state = PROTECTED if unique_db else REVIEW if (relation or row.category == "일반 파일") else row.safety
            row = replace(row, safety=state, details=details + (" · 유일한 DB 복구 자료 포함 · 미승인 중요 백업 보호" if unique_db else ""))
        updated.append(row)
    def stages(row):
        relation = result.relations.get(row.path)
        return replace(row, analysis_steps=(
            "1 생성 목적: " + ("프로젝트 복구/버전 백업" if relation and relation.project else row.category),
            "2 사용 관계: " + (str(relation.project) + " 현재 원본 보존" if relation and relation.project else row.context_group or row.details or row.reason),
            "3 원본/대체: " + (relation.reason if relation else "동일 내용 사본 존재 · 경로별 필요성은 별도 판단" if row.duplicate_groups else "대체/재생성 근거는 해당 검증 결과에 한정"),
            "4 삭제 영향: " + (f"과거 내용 차이 {relation.changed}개 / 현재 없는 자료 {relation.unique}개 · 백업 복구 이력 소실" if relation else "현재 프로그램/개인 자료는 보호 · 미확정 사용 관계는 보류"),
            "5 결정: " + row.safety + (" · 승인 정책 " + row.approval_id[:8] if row.approval_id else " · " + row.reason)))
    updated = [stages(row) for row in updated]
    result.content_hashes = {k: v for k, v in cache.items() if isinstance(k[0], Path)}
    result.candidates = [r for r in updated if r.safety != PROTECTED]
    result.protected = [r for r in updated if r.safety == PROTECTED]
    result.policy_path = str(store.path)
    by_path = {r.path: r for r in updated}
    result.findings = [replace(f, reason=result.relations[f.path].reason, safety=by_path[f.path].safety)
                       if f.kind == "백업·과거 버전" and f.path in result.relations and f.path in by_path else f
                       for f in result.findings]
    result.candidates.sort(key=lambda r: ({SAFE: 0, POLICY: 1, REVIEW: 2}.get(r.safety, 3), r.category, str(r.path)))
    return result


def validate_approval(row, root, context=None, check_policy=None, selected_paths=None):
    store = PolicyStore(row.approval_store)
    if store.error:
        raise SafetyError("승인 정책 파일을 재확인할 수 없습니다")
    rule = next((r for r in store.rules if r.get("id") == row.approval_id), None)
    if rule and rule["kind"] == "retention":
        why = hard_protection(row, root, store, context or SystemContext.collect(), check_policy)
        if why:
            raise SafetyError(why)
        matched, why = retention_check(row, rule, store, root, selected_paths=selected_paths)
        if not matched:
            raise SafetyError(why)
        return
    if not rule or not rule_matches(row, rule, store, context or SystemContext.collect(), root, check_policy=check_policy):
        raise SafetyError("승인 정책이 취소되었거나 경로·내용·원본·설치/실행 상태가 변경됨")
