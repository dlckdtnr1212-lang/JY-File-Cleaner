"""Windows Shell IFileOperation, recycle-only. No permanent-delete fallback."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import uuid

from .core import check_user_protection


class GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def parse(cls, value):
        return cls((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le))


class RecycleGuard:
    """IFileOperationProgressSink: veto non-recycle operations and verify the result."""
    def __init__(self):
        pointer, dword, hr = ctypes.c_void_p, wintypes.DWORD, ctypes.c_long
        self.recycled = False
        self.error = None
        self.references = 1
        self.callbacks = []
        allowed_iids = {uuid.UUID(value).bytes_le for value in (
            "00000000-0000-0000-c000-000000000046", "04b0f1a7-9490-44bc-96e1-4296a31252e2")}

        def query(this, iid, output):
            if ctypes.string_at(iid, 16) not in allowed_iids:
                output[0] = None
                return -2147467262  # E_NOINTERFACE
            output[0] = self.pointer.value
            self.references += 1
            return 0

        def add_ref(this):
            self.references += 1
            return self.references

        def release(this):
            self.references -= 1
            return self.references

        def pre_delete(this, flags, item):
            if not flags & 0x80:  # TSF_DELETE_RECYCLE_IF_POSSIBLE
                self.error = "휴지통 작업이 아닌 삭제 요청을 차단했습니다"
                return -2147467260  # E_ABORT
            return 0

        def post_delete(this, flags, item, result, recycled_item):
            if result < 0:
                self.error = f"휴지통 이동 실패 (HRESULT 0x{result & 0xffffffff:08X})"
            elif not recycled_item:
                self.error = "Windows가 휴지통 항목을 반환하지 않아 이동을 확인할 수 없습니다"
            else:
                self.recycled = True
            return 0

        # Exact IFileOperationProgressSink vtable order (IUnknown + 16 methods).
        signatures = [
            (hr, [pointer, ctypes.POINTER(pointer)], query),
            (wintypes.ULONG, [], add_ref), (wintypes.ULONG, [], release),
            (hr, [], None), (hr, [hr], None),
            (hr, [dword, pointer, pointer], None),
            (hr, [dword, pointer, pointer, hr, pointer], None),
            (hr, [dword, pointer, pointer, pointer], None),
            (hr, [dword, pointer, pointer, pointer, hr, pointer], None),
            (hr, [dword, pointer, pointer, pointer], None),
            (hr, [dword, pointer, pointer, pointer, hr, pointer], None),
            (hr, [dword, pointer], pre_delete),
            (hr, [dword, pointer, hr, pointer], post_delete),
            (hr, [dword, pointer, pointer], None),
            (hr, [dword, pointer, pointer, pointer, dword, hr, pointer], None),
            (hr, [dword, dword], None), (hr, [], None), (hr, [], None), (hr, [], None),
        ]
        for result, args, handler in signatures:
            callback = ctypes.WINFUNCTYPE(result, pointer, *args)(handler or (lambda *args: 0))
            self.callbacks.append(callback)
        self.vtable = (pointer * len(self.callbacks))(*(ctypes.cast(c, pointer).value for c in self.callbacks))
        self.instance = ctypes.pointer(ctypes.cast(self.vtable, ctypes.POINTER(pointer)))
        self.pointer = ctypes.cast(self.instance, pointer)


def recycle(path: Path):
    if sys.platform != "win32" or sys.getwindowsversion().major < 10:
        raise OSError("Windows 10 이상에서만 휴지통 이동을 지원합니다")
    path = Path(os.path.abspath(path))
    if str(path).startswith(("\\\\", "\\\\?\\")):
        raise OSError("네트워크/장치 경로는 휴지통 이동 대상에서 제외됩니다")
    ole = ctypes.OleDLL("ole32")
    shell = ctypes.WinDLL("shell32")
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel.GetDriveTypeW.restype = wintypes.UINT
    if kernel.GetDriveTypeW(path.anchor) != 3:  # DRIVE_FIXED
        raise OSError("휴지통 안전성을 위해 로컬 고정 디스크만 지원합니다")
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoUninitialize.argtypes = []
    ole.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, wintypes.DWORD,
                                   ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    ole.CoCreateInstance.restype = ctypes.c_long
    shell.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p,
                                                 ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    shell.SHCreateItemFromParsingName.restype = ctypes.c_long

    def checked(hr):
        if hr < 0:
            raise OSError(f"Windows 휴지통 작업 실패 (HRESULT 0x{hr & 0xffffffff:08X})")

    def call(obj, slot, arguments, *values):
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        method = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *arguments)(table[slot])
        return method(obj, *values)

    checked(ole.CoInitializeEx(None, 2))  # STA, initialized independently in each worker.
    operation, item = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        clsid = GUID.parse("3ad05575-8857-4850-9277-11b85bdb8e09")
        iid = GUID.parse("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
        checked(ole.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(operation)))
        # RECYCLEONDELETE | EARLYFAILURE | ADDUNDORECORD | NOERRORUI | SILENT
        # NO_CONNECTED_ELEMENTS: never include an unselected companion folder.
        # NOCONFIRMATION suppresses duplicate Shell prompts after the app's confirmation.
        # RECYCLEONDELETE is mandatory; never retry without it or use DeleteFile.
        flags = 0x00080000 | 0x00100000 | 0x20000000 | 0x0400 | 0x0004 | 0x2000 | 0x0010
        checked(call(operation, 5, [wintypes.DWORD], flags))
        shell_iid = GUID.parse("43826d1e-e718-42ee-bc55-a1e261c37bfe")
        checked(shell.SHCreateItemFromParsingName(str(path), None, ctypes.byref(shell_iid), ctypes.byref(item)))
        guard = RecycleGuard()
        checked(call(operation, 18, [ctypes.c_void_p, ctypes.c_void_p], item, guard.pointer))
        check_user_protection(path, recursive=True)
        checked(call(operation, 21, []))
        aborted = wintypes.BOOL()
        checked(call(operation, 22, [ctypes.POINTER(wintypes.BOOL)], ctypes.byref(aborted)))
        if aborted.value:
            raise OSError("Windows가 휴지통 이동을 취소했습니다")
        if guard.error or not guard.recycled:
            raise OSError(guard.error or "Windows 휴지통 처리 결과를 확인할 수 없습니다")
        if os.path.lexists(path):
            raise OSError("원본이 남아 있어 휴지통 이동 완료를 확인할 수 없습니다")
    finally:
        if item:
            call(item, 2, [])
        if operation:
            call(operation, 2, [])
        ole.CoUninitialize()
