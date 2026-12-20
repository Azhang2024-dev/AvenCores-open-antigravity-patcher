"""Windows target-access diagnostics used by the Manager patcher.

The Manager patch only needs a read/write probe to know whether it may write.
Historically every OSError was reported as 'Antigravity Manager is running'.
This module separates sharing violations from permissions/read-only errors and
uses only the standard library (ctypes on Windows).
"""

from __future__ import annotations

import ctypes
import errno as errno_module
import os
import signal
import stat
import sys
import time
from dataclasses import dataclass
from typing import Callable, Iterable

STATE_WRITABLE = "writable"
STATE_IN_USE = "in_use"
STATE_READ_ONLY = "read_only"
STATE_ACCESS_DENIED = "access_denied"
STATE_MISSING = "missing"
STATE_OTHER = "other"

SECURITY_MANDATORY_LOW_RID = 0x1000
SECURITY_MANDATORY_MEDIUM_RID = 0x2000


def integrity_level_name(rid: int) -> str:
    """Return the Windows mandatory integrity level name for an RID."""
    if rid >= 0x5000:
        return "Protected"
    if rid >= 0x4000:
        return "System"
    if rid >= 0x3000:
        return "High"
    if rid >= 0x2100:
        return "Medium Plus"
    if rid >= SECURITY_MANDATORY_MEDIUM_RID:
        return "Medium"
    if rid >= SECURITY_MANDATORY_LOW_RID:
        return "Low"
    return "Untrusted"


@dataclass(frozen=True)
class ProcessHolder:
    pid: int
    name: str = ""
    path: str = ""


@dataclass(frozen=True)
class TargetAccess:
    state: str
    path: str
    winerror: int | None = None
    errno: int | None = None
    holders: tuple[ProcessHolder, ...] = ()
    detail: str = ""

    @property
    def writable(self) -> bool:
        return self.state == STATE_WRITABLE


def _win_dll(name: str):
    return ctypes.WinDLL(name, use_last_error=True)


if os.name == "nt":
    from ctypes import wintypes

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class _RM_UNIQUE_PROCESS(ctypes.Structure):
        _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", _FILETIME)]

    class _RM_PROCESS_INFO(ctypes.Structure):
        _fields_ = [
            ("Process", _RM_UNIQUE_PROCESS),
            ("strAppName", wintypes.WCHAR * 256),
            ("strServiceShortName", wintypes.WCHAR * 64),
            ("ApplicationType", ctypes.c_int),
            ("AppStatus", wintypes.ULONG),
            ("TSSessionId", wintypes.DWORD),
            ("bRestartable", wintypes.BOOL),
        ]

    _KERNEL32 = _win_dll("kernel32")
    _KERNEL32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _KERNEL32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _KERNEL32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _KERNEL32.Process32FirstW.restype = wintypes.BOOL
    _KERNEL32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _KERNEL32.Process32NextW.restype = wintypes.BOOL
    _KERNEL32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _KERNEL32.CreateFileW.restype = wintypes.HANDLE
    _KERNEL32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _KERNEL32.TerminateProcess.restype = wintypes.BOOL
    _KERNEL32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]


def _process_path(pid: int) -> str:
    if os.name != "nt":
        return ""
    handle = _KERNEL32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if _KERNEL32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        _KERNEL32.CloseHandle(handle)


def _list_processes_win():
    records = []
    snapshot = _KERNEL32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    invalid = ctypes.c_void_p(-1).value
    if not snapshot or snapshot == invalid:
        return records
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if _KERNEL32.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                pid = int(entry.th32ProcessID)
                records.append(ProcessHolder(pid=pid, name=str(entry.szExeFile), path=_process_path(pid)))
                if not _KERNEL32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
    finally:
        _KERNEL32.CloseHandle(snapshot)
    return records


def list_processes():
    """Return accessible process records (PID, image name, executable path)."""
    if os.name != "nt":
        return []
    try:
        return _list_processes_win()
    except Exception:
        return []


def _restart_manager_holders(path: str):
    """Return [(pid, app_name)] reported by the Windows Restart Manager."""
    if os.name != "nt":
        return []
    rm = None
    handle = ctypes.wintypes.DWORD()
    try:
        rm = _win_dll("rstrtmgr")
        rm.RmStartSession.argtypes = [ctypes.POINTER(ctypes.wintypes.DWORD), ctypes.wintypes.DWORD, ctypes.wintypes.LPWSTR]
        rm.RmStartSession.restype = ctypes.wintypes.DWORD
        rm.RmRegisterResources.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.UINT, ctypes.POINTER(ctypes.wintypes.LPCWSTR), ctypes.wintypes.UINT, ctypes.c_void_p, ctypes.wintypes.UINT, ctypes.c_void_p]
        rm.RmRegisterResources.restype = ctypes.wintypes.DWORD
        rm.RmGetList.argtypes = [ctypes.wintypes.DWORD, ctypes.POINTER(ctypes.wintypes.UINT), ctypes.POINTER(ctypes.wintypes.UINT), ctypes.POINTER(_RM_PROCESS_INFO), ctypes.POINTER(ctypes.wintypes.DWORD)]
        rm.RmGetList.restype = ctypes.wintypes.DWORD
        rm.RmEndSession.argtypes = [ctypes.wintypes.DWORD]
        rm.RmEndSession.restype = ctypes.wintypes.DWORD
        key = ctypes.create_unicode_buffer(33)
        if rm.RmStartSession(ctypes.byref(handle), 0, key) != 0:
            return []
        files = (ctypes.wintypes.LPCWSTR * 1)(os.path.abspath(path))
        if rm.RmRegisterResources(handle.value, 1, files, 0, None, 0, None) != 0:
            return []
        needed = ctypes.wintypes.UINT(0)
        count = ctypes.wintypes.UINT(0)
        reasons = ctypes.wintypes.DWORD(0)
        rc = rm.RmGetList(handle.value, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
        if rc == 0:
            return []
        for _ in range(3):
            if rc != 234:  # ERROR_MORE_DATA
                return []
            capacity = max(int(needed.value), int(count.value), 1)
            infos = (_RM_PROCESS_INFO * capacity)()
            count.value = capacity
            rc = rm.RmGetList(handle.value, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons))
            if rc == 0:
                return [(int(infos[i].Process.dwProcessId), str(infos[i].strAppName)) for i in range(int(count.value))]
        return []
    except Exception:
        return []
    finally:
        if rm is not None and handle.value:
            try:
                rm.RmEndSession(handle.value)
            except Exception:
                pass


def find_process_holders(path: str) -> tuple[ProcessHolder, ...]:
    """Identify processes holding *path*: exact image matches plus Restart Manager."""
    if os.name != "nt":
        return ()
    target = os.path.normcase(os.path.abspath(path))
    records = list_processes()
    by_pid = {}
    for record in records:
        if record.path and os.path.normcase(os.path.abspath(record.path)) == target:
            by_pid[record.pid] = record
    by_pid_name = {r.pid: r for r in records if r.name}
    for pid, app_name in _restart_manager_holders(path):
        if pid <= 0 or pid in by_pid:
            continue
        known = by_pid_name.get(pid)
        by_pid[pid] = ProcessHolder(pid=pid, name=(known.name if known else app_name) or "unknown", path=(known.path if known else ""))
    return tuple(by_pid[pid] for pid in sorted(by_pid))


def format_holders(holders: Iterable[ProcessHolder]) -> str:
    return ", ".join(f"PID {h.pid} ({h.name or 'unknown'})" for h in holders)


def _readonly_attribute(path: str) -> bool:
    try:
        attrs = getattr(os.stat(path), "st_file_attributes", 0)
        return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_READONLY", 0x1))
    except OSError:
        return False


def process_integrity_rid() -> int | None:
    """Return this process's mandatory integrity RID, or None if unavailable."""
    if os.name != "nt":
        return None
    token = wintypes.HANDLE()
    kernel32 = _win_dll("kernel32")
    advapi32 = _win_dll("advapi32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return None
    try:
        needed = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(needed))
        if not needed.value:
            return None
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, 25, buffer, needed.value, ctypes.byref(needed)):
            return None
        sid = ctypes.c_void_p.from_buffer(buffer).value
        if not sid:
            return None
        count = advapi32.GetSidSubAuthorityCount(sid).contents.value
        if not count:
            return None
        return int(advapi32.GetSidSubAuthority(sid, count - 1).contents.value)
    finally:
        _KERNEL32.CloseHandle(token)


def classify_target_error(error: OSError, path: str, holder_finder: Callable[[str], tuple] | None = None) -> TargetAccess:
    """Translate an OSError from opening a target into an actionable state."""
    winerror = getattr(error, "winerror", None)
    errno_value = getattr(error, "errno", None)
    if winerror in (32, 33):  # ERROR_SHARING_VIOLATION / ERROR_LOCK_VIOLATION
        finder = holder_finder or find_process_holders
        try:
            holders = tuple(finder(path))
        except Exception:
            holders = ()
        return TargetAccess(STATE_IN_USE, path, winerror=winerror, errno=errno_value, holders=holders, detail=str(error))
    if _readonly_attribute(path):
        return TargetAccess(STATE_READ_ONLY, path, winerror=winerror, errno=errno_value, detail=str(error))
    if winerror == 5 or isinstance(error, PermissionError) or errno_value in (errno_module.EACCES, errno_module.EPERM):
        return TargetAccess(STATE_ACCESS_DENIED, path, winerror=winerror, errno=errno_value, detail=str(error))
    if isinstance(error, FileNotFoundError):
        return TargetAccess(STATE_MISSING, path, winerror=winerror, errno=errno_value, detail=str(error))
    return TargetAccess(STATE_OTHER, path, winerror=winerror, errno=errno_value, detail=str(error))


def _native_write_probe(path: str) -> int:
    """Try a read/write open with Win32 sharing and return the Win32 error code (0 = success).

    Python's CRT open() drops GetLastError and exposes only PermissionError(errno=13),
    which cannot distinguish a sharing violation from an ACL denial. CreateFileW
    preserves the actual code (32/33 versus 5).
    """
    access = 0x80000000 | 0x40000000  # GENERIC_READ | GENERIC_WRITE
    share = 0x1 | 0x2 | 0x4  # read, write, delete; do not invent extra conflicts
    handle = _KERNEL32.CreateFileW(path, access, share, None, 3, 0x80, None)  # OPEN_EXISTING
    invalid = ctypes.c_void_p(-1).value
    if not handle or handle == invalid:
        return int(ctypes.get_last_error()) or 1
    _KERNEL32.CloseHandle(handle)
    return 0


def check_target_access(path: str, probe: Callable[[str], int] | None = None, holder_finder: Callable[[str], tuple] | None = None) -> TargetAccess:
    """Probe whether *path* can be opened for read/write and classify failures."""
    if os.name != "nt":
        # POSIX Manager writes use an atomic replacement; an open executable does not block it.
        return TargetAccess(STATE_WRITABLE, path)
    try:
        info = os.stat(path)
    except FileNotFoundError as exc:
        return TargetAccess(STATE_MISSING, path, winerror=getattr(exc, "winerror", None), errno=getattr(exc, "errno", None), detail=str(exc))
    except OSError as exc:
        return classify_target_error(exc, path, holder_finder)
    if not stat.S_ISREG(info.st_mode):
        return TargetAccess(STATE_OTHER, path, detail="target is not a regular file")
    if _readonly_attribute(path):
        return TargetAccess(STATE_READ_ONLY, path, detail="FILE_ATTRIBUTE_READONLY is set")
    error_code = int((probe or _native_write_probe)(path))
    if error_code == 0:
        return TargetAccess(STATE_WRITABLE, path)
    message = ctypes.FormatError(error_code).strip() if os.name == "nt" else "probe failed"
    error = OSError(None, message)
    error.winerror = error_code
    return classify_target_error(error, path, holder_finder)


def wait_for_writable(path: str, timeout: float = 10.0, interval: float = 0.25, sleep=time.sleep, clock=time.monotonic, checker=check_target_access) -> TargetAccess:
    """Poll until writable, a non-transient condition appears, or timeout expires."""
    deadline = clock() + max(0.0, float(timeout))
    while True:
        access = checker(path)
        if access.writable or access.state != STATE_IN_USE or clock() >= deadline:
            return access
        sleep(interval)


def _manager_install_root(manager_path: str) -> str:
    abs_path = os.path.abspath(manager_path)
    resources = os.path.dirname(os.path.dirname(abs_path))
    root = os.path.dirname(resources)
    if os.path.basename(os.path.dirname(abs_path)).lower() == "bin" and os.path.basename(os.path.dirname(os.path.dirname(abs_path))).lower() == "resources":
        return root
    return ""


def collect_close_pids(target_path: str, holders: Iterable[ProcessHolder], processes: Iterable[ProcessHolder] | None = None) -> tuple[int, ...]:
    """PIDs to close after consent: detected holders and same-install Antigravity.exe only."""
    records = list(processes) if processes is not None else list_processes()
    pids = {int(h.pid) for h in holders if int(h.pid) > 0}
    root = _manager_install_root(target_path)
    if root:
        main_exe = os.path.normcase(os.path.join(root, "Antigravity.exe"))
        for rec in records:
            if rec.pid > 0 and rec.path and os.path.normcase(os.path.abspath(rec.path)) == main_exe:
                pids.add(int(rec.pid))
    pids.discard(os.getpid())
    return tuple(sorted(pids))


def terminate_pids(pids: Iterable[int]) -> dict[int, bool]:
    """Best-effort termination of exactly the supplied PIDs (never by image name)."""
    results = {}
    for pid in sorted({int(p) for p in pids if int(p) > 0}):
        if pid == os.getpid():
            results[pid] = False
            continue
        try:
            if os.name == "nt":
                handle = _KERNEL32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
                if not handle:
                    results[pid] = False
                    continue
                try:
                    results[pid] = bool(_KERNEL32.TerminateProcess(handle, 1))
                finally:
                    _KERNEL32.CloseHandle(handle)
            else:
                os.kill(pid, signal.SIGTERM)
                results[pid] = True
        except OSError:
            results[pid] = False
    return results
