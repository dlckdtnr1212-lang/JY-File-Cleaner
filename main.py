"""JY File Cleaner v2.5.1 — Main Entry Point.

Developer: JYrun
Supports modern pywebview Web UI (default) with automatic fallback to classic Tkinter GUI.
Usage:
    JY_File_Cleaner.exe           # Default: launches modern pywebview WebView2 GUI
    JY_File_Cleaner.exe --classic # Fallback: launches classic Tkinter GUI
"""

import ctypes
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import traceback
import webbrowser
import winreg

from jy_cleaner import __version__

WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


_UI_LANGUAGES = ("ko", "en")
_UI_MESSAGE_FIELDS = {
    "search_summary": {"label", "count", "bytes", "protectionLabel", "protected", "errors"},
    "search_error": {"detail"},
    "search_filter_error": {"detail"},
    "search_select_file": {"name"},
    "protection_remove_prompt": {"path"},
    "copy_approval": {"destination", "count", "bytes"},
    "approval_other_filters": {"visible", "hidden", "total"},
    "approval_additional_paths": {"count"},
    "approval_photo_candidate": {"name", "size", "path"},
    "approval_photo_original": {"name", "size", "path"},
    "web_003": {"p1", "p2", "p3"},
    "web_023": {"p1"},
    "web_138": {"p1"},
    "web_detail_364": {"p1"},
    "web_detail_546": {"p1"},
    "tk_098": {"p1", "p3", "p5", "p7", "p9", "p11"},
    "tk_100": {"p1"},
    "startup_launch_failed": {"logPath"},
}
_UI_PLACEHOLDER = re.compile(r"\{([A-Za-z][A-Za-z0-9]*)\}")


def _web_index_path() -> Path:
    home_page = Path(__file__).parent / "jy_cleaner" / "web" / "index.html"
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        for parent in (Path(bundle) / "jy_cleaner", Path(bundle)):
            candidate = parent / "web" / "index.html"
            if candidate.exists():
                return candidate
    return home_page


def _read_ui_messages(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    messages = {}
    for key, entry in document.items():
        if not isinstance(entry, dict) or entry.keys() != set(_UI_LANGUAGES):
            continue
        if any(not isinstance(value, str) or not value.strip() for value in entry.values()):
            continue
        fields = {language: _UI_PLACEHOLDER.findall(value) for language, value in entry.items()}
        if fields["ko"] or fields["en"]:
            expected = _UI_MESSAGE_FIELDS.get(key, set(fields["ko"]))
            if any(len(names) != len(expected) or set(names) != expected for names in fields.values()):
                continue
        elif key in _UI_MESSAGE_FIELDS:
            continue
        messages[key] = entry
    return messages


def _read_ui_language(path: Path) -> str:
    try:
        preference = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "ko"
    if (not isinstance(preference, dict) or preference.keys() != {"language"}
            or preference["language"] not in _UI_LANGUAGES):
        raise ValueError("Invalid language preference")
    return preference["language"]


def _write_ui_language(path: Path, language: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".language-", suffix=".tmp", delete=False) as stream:
            temporary_path = Path(stream.name)
            json.dump({"language": language}, stream)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _language_state(index_path: Path | None = None) -> tuple[Path, str, dict, str]:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    path = root / "JY_File_Cleaner" / "language.json"
    messages = _read_ui_messages((index_path or _web_index_path()).with_name("languages.json"))
    if not messages:
        return path, "ko", {}, "dictionary"
    try:
        return path, _read_ui_language(path), messages, ""
    except (OSError, ValueError):
        return path, "ko", messages, "settings"


def _ui_text(messages: dict, language: str, key: str, fallback: str, **values) -> str:
    template = messages.get(key, {}).get(language, fallback) if language == "en" else fallback
    if not values:
        return template
    if any(name not in values for name in _UI_PLACEHOLDER.findall(template)):
        template = fallback
    return _UI_PLACEHOLDER.sub(lambda match: str(values.get(match[1], match[0])), template)


def get_log_dir() -> Path:
    """Get persistent directory for startup and error logs in %LOCALAPPDATA%."""
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    log_dir = Path(local_app_data) / "JY_File_Cleaner" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        log_dir = Path(os.path.expanduser("~"))
    return log_dir


def log_startup(message: str) -> None:
    """Append a timestamped message to startup.log."""
    try:
        log_file = get_log_dir() / "startup.log"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"[{now}] {message}\n")
    except Exception:
        pass


def log_error(err_msg: str, exc: Exception = None) -> Path:
    """Write comprehensive traceback to startup_error.log."""
    log_file = get_log_dir() / "startup_error.log"
    try:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"=== Startup Error at {now} ===\n")
            f.write(f"Message: {err_msg}\n")
            f.write(f"Python: {sys.version}\n")
            f.write(f"Executable: {sys.executable}\n")
            f.write(f"sys.frozen: {getattr(sys, 'frozen', False)}\n")
            f.write(f"sys._MEIPASS: {getattr(sys, '_MEIPASS', 'N/A')}\n")
            f.write(f"sys.argv: {sys.argv}\n")
            if exc:
                f.write(f"Exception Type: {type(exc).__name__}\n")
                f.write(f"Exception: {exc}\n")
                f.write(traceback.format_exc())
            f.write("\n" + "=" * 50 + "\n\n")
    except Exception:
        pass
    return log_file


def is_webview2_installed() -> tuple[bool, str]:
    """Check if Microsoft Edge WebView2 Runtime is available on Windows."""
    if sys.platform != "win32":
        return False, "Not Windows"

    # Known WebView2 runtime & preview channel GUIDs
    channel_guids = [
        ("{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "Evergreen Runtime"),
        ("{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}", "Beta Channel"),
        ("{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}", "Dev Channel"),
        ("{65C35B14-6C1D-4122-AC46-7148CC9D6497}", "Canary Channel"),
    ]
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\EdgeUpdate\Clients"),
    ]

    for guid, desc in channel_guids:
        for root, base_path in roots:
            full_path = rf"{base_path}\{guid}"
            try:
                with winreg.OpenKey(root, full_path) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    if pv and str(pv).strip() not in ("", "0.0.0.0"):
                        return True, f"{desc} v{pv}"
            except Exception:
                continue

    # Secondary check: pywebview winforms helper
    try:
        import webview.platforms.winforms as wf
        if wf._is_chromium():
            return True, "pywebview chromium detection"
    except Exception:
        pass

    return False, "WebView2 Runtime not found in system registry"


def show_native_message_box(title: str, text: str, buttons: int = 0) -> int:
    """Show a Windows native message box without requiring Tkinter or external GUI libraries.
    
    buttons:
        0 = OK (MB_OK)
        4 = Yes/No (MB_YESNO)
    Returns:
        1 = IDOK
        6 = IDYES
        7 = IDNO
    """
    if sys.platform == "win32":
        try:
            return ctypes.windll.user32.MessageBoxW(0, text, title, buttons | 0x40)  # 0x40 = MB_ICONINFORMATION
        except Exception:
            pass
    # Fallback to tkinter
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        if buttons == 4:
            res = messagebox.askyesno(title, text)
            root.destroy()
            return 6 if res else 7
        else:
            messagebox.showinfo(title, text)
            root.destroy()
            return 1
    except Exception:
        return 1


def unblock_internal_assemblies() -> None:
    """Defense-in-depth: Remove Zone.Identifier alternate data stream from internal DLLs."""
    if sys.platform != "win32":
        return
    try:
        base_dir = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
        cleaned = 0
        for root, _, files in os.walk(base_dir):
            for fn in files:
                if fn.lower().endswith(".dll"):
                    zone_path = os.path.join(root, fn) + ":Zone.Identifier"
                    if os.path.exists(zone_path):
                        try:
                            os.remove(zone_path)
                            cleaned += 1
                        except Exception:
                            pass
        if cleaned > 0:
            log_startup(f"Unblocked {cleaned} internal assembly file(s) with Zone.Identifier.")
    except Exception as e:
        log_startup(f"unblock_internal_assemblies notice: {e}")


def run():
    from jy_cleaner.updater import UpdateError, profile_instance, run_worker

    if len(sys.argv) > 1 and sys.argv[1] in ("--update-worker", "--recover-update"):

        try:
            if sys.argv[1] == "--recover-update" and len(sys.argv) == 2:
                run_worker()
            else:
                raise UpdateError("invalid_request")
        except (OSError, ValueError, KeyError, UpdateError) as exc:
            log_error("Update worker stopped", exc)
            _, language, messages, _ = _language_state()
            text = _ui_text(
                messages, language, "update_worker_notice",
                "업데이트 작업을 완료하지 못했습니다. 앱 창을 모두 닫은 뒤 보존된 업데이트 폴더와 시작 로그를 확인하세요.",
            )
            show_native_message_box("JY File Cleaner", text, buttons=0)
            raise SystemExit(1) from exc
        return

    with profile_instance(wait=sys.argv[1:] == ["--after-update"]) as acquired:
        if acquired:
            run_gui()
            return
        _, language, messages, _ = _language_state()
        text = _ui_text(messages, language, "update_instance_busy", "JY File Cleaner가 이미 실행 중입니다.")
        show_native_message_box("JY File Cleaner", text, buttons=0)
        raise SystemExit(1)


def run_gui():
    from jy_cleaner.updater import UpdateError
    log_startup(f"Starting application: argv={sys.argv}, frozen={getattr(sys, 'frozen', False)}")

    # If user explicitly requests classic Tkinter GUI
    if "--classic" in sys.argv or "-c" in sys.argv:
        log_startup("User requested classic GUI via argument.")
        from jy_cleaner.gui import main
        main()
        return

    # 1. Pre-check WebView2 availability
    has_webview2, wv_info = is_webview2_installed()
    log_startup(f"WebView2 check: available={has_webview2}, info={wv_info}")

    if not has_webview2:
        log_startup("WebView2 missing. Prompting user with options.")
        _, language, messages, _ = _language_state()
        prompt_title = f"JY File Cleaner v{__version__} — " + _ui_text(messages, language, "startup_notice", "안내")
        prompt_msg = (
            "최신 웹 인터페이스(8개 메뉴 Fluent UI)를 사용하려면 'Microsoft Edge WebView2 런타임'이 필요합니다.\n\n"
            "현재 PC에 WebView2 런타임이 설치되어 있지 않거나 감지되지 않았습니다.\n\n"
            "• [예(Y)] : 마이크로소프트 공식 WebView2 설치 페이지를 열고 다운로드합니다 (권장)\n"
            "• [아니오(N)] : 기본 레거시 GUI(Tkinter)로 계속 실행합니다"
        )
        choice = show_native_message_box(prompt_title, _ui_text(messages, language, "startup_runtime_missing", prompt_msg), buttons=4)  # MB_YESNO
        if choice == 6:  # IDYES
            log_startup("User chose to open WebView2 download page.")
            try:
                webbrowser.open(WEBVIEW2_BOOTSTRAPPER_URL)
            except Exception as e:
                log_error("Failed to open browser for WebView2 download", e)

            sub_msg = (
                "마이크로소프트 공식 WebView2 다운로드 페이지를 열었습니다.\n"
                "런타임 설치 완료 후 프로그램을 다시 실행하시면 최신 화면이 표시됩니다.\n\n"
                "지금 기본 GUI(Tkinter)로 임시 실행하시겠습니까?"
            )
            sub_choice = show_native_message_box(prompt_title, _ui_text(messages, language, "startup_download_opened", sub_msg), buttons=4)
            if sub_choice != 6:
                log_startup("User opted to exit after opening download page.")
                return

        log_startup("Falling back to classic Tkinter GUI due to missing WebView2.")
        from jy_cleaner.gui import main
        main()
        return

    # 2. Defense-in-depth: Unblock internal assemblies if Zone.Identifier was propagated from download
    unblock_internal_assemblies()

    # 3. Attempt to launch modern pywebview WebView2 GUI
    try:
        from jy_cleaner.webview_ui import launch_webview_gui
        log_startup("Launching WebView2 GUI...")
        launch_update = launch_webview_gui()
        log_startup("WebView2 GUI terminated normally.")
    except Exception as e:
        err_file = log_error("Failed to launch WebView2 GUI", e)
        log_startup(f"WebView2 GUI launch failed: {e}. Offering classic GUI.")

        _, language, messages, _ = _language_state()
        warn_title = f"JY File Cleaner v{__version__} — " + _ui_text(messages, language, "startup_launch_notice", "실행 안내")
        warn_msg = (
            "최신 웹 인터페이스를 시작할 수 없습니다.\n\n"
            "상세 내용은 로그 파일에 저장되었습니다:\n{logPath}\n\n"
            "기본 화면(Tkinter)으로 계속 실행하시겠습니까?\n"
            "[아니오]를 선택하면 프로그램을 종료합니다."
        )
        choice = show_native_message_box(
            warn_title,
            _ui_text(messages, language, "startup_launch_failed", warn_msg, logPath=err_file),
            buttons=4,
        )
        if choice == 6:  # IDYES
            log_startup("User chose classic GUI after WebView2 launch failed.")
            from jy_cleaner.gui import main
            main()
        else:
            log_startup("User opted to exit after WebView2 launch failed.")
        return

    try:
        if launch_update is not None:
            launch_update()
    except (OSError, ValueError, UpdateError) as exc:
        log_error("Could not launch the verified update", exc)


if __name__ == "__main__":
    run()

