#!/usr/bin/env python3
"""Windows target-access diagnostics tests, including a real exclusive file handle."""

import ctypes
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from patcher.utils import winlock as wl  # noqa: E402

# A separate process holds the target with FILE_SHARE = 0 until stdin closes.
HOLDER_CODE = r'''
import ctypes, sys
from ctypes import wintypes
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = wintypes.HANDLE
k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
k.CloseHandle.argtypes = [wintypes.HANDLE]
h = k.CreateFileW(sys.argv[1], 0xC0000000, 0, None, 3, 0x80, None)
if not h or h == ctypes.c_void_p(-1).value:
    print("ERROR", ctypes.get_last_error(), flush=True)
    sys.exit(1)
print("LOCKED", flush=True)
sys.stdin.read()
k.CloseHandle(h)
'''


@unittest.skipUnless(os.name == "nt", "Windows-specific target-access diagnostics")
class WindowsTargetAccessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.target = Path(self._tmp.name) / "target.bin"
        self.target.write_bytes(b"original")
        self.children = []

    def tearDown(self):
        for proc in self.children:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except OSError:
                    pass
        try:
            os.chmod(self.target, stat.S_IREAD | stat.S_IWRITE)
        except OSError:
            pass
        self._tmp.cleanup()

    def _spawn_holder(self):
        proc = subprocess.Popen(
            [sys.executable, "-u", "-c", HOLDER_CODE, str(self.target)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.children.append(proc)
        line = proc.stdout.readline().strip()
        self.assertEqual(line, "LOCKED", msg=proc.stderr.read() if proc.poll() is not None else "helper did not lock")
        return proc

    def _spawn_bystander(self):
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(120)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.children.append(proc)
        return proc

    def test_ordinary_file_is_writable(self):
        access = wl.check_target_access(str(self.target))
        self.assertEqual(access.state, wl.STATE_WRITABLE)
        self.assertTrue(access.writable)

    def test_process_integrity_probe_reports_current_process_level(self):
        rid = wl.process_integrity_rid()
        self.assertIsNotNone(rid)
        self.assertGreaterEqual(rid, wl.SECURITY_MANDATORY_MEDIUM_RID)
        self.assertEqual(wl.integrity_level_name(0x1000), "Low")
        self.assertEqual(wl.integrity_level_name(0x2000), "Medium")
        self.assertEqual(wl.integrity_level_name(0x3000), "High")

    def test_read_only_attribute_is_not_reported_as_running(self):
        os.chmod(self.target, stat.S_IREAD)
        access = wl.check_target_access(str(self.target))
        self.assertEqual(access.state, wl.STATE_READ_ONLY)
        self.assertFalse(access.writable)

    def test_exclusive_holder_is_in_use_and_identified(self):
        holder = self._spawn_holder()
        access = wl.check_target_access(str(self.target))
        self.assertEqual(access.state, wl.STATE_IN_USE)
        self.assertIn(access.winerror, (32, 33))
        self.assertIn(holder.pid, [h.pid for h in access.holders], msg=f"holders={access.holders}")

    def test_scoped_close_frees_file_without_touching_same_image_bystander(self):
        holder = self._spawn_holder()
        bystander = self._spawn_bystander()
        access = wl.check_target_access(str(self.target))
        pids = wl.collect_close_pids(str(self.target), access.holders, processes=wl.list_processes())
        self.assertIn(holder.pid, pids)
        self.assertNotIn(bystander.pid, pids)
        results = wl.terminate_pids([holder.pid])
        self.assertTrue(results.get(holder.pid))
        holder.wait(timeout=5)
        released = wl.wait_for_writable(str(self.target), timeout=5.0, interval=0.05)
        self.assertTrue(released.writable, msg=f"still {released}")
        self.assertIsNone(bystander.poll(), "unrelated same-name process must stay alive")

    def test_collect_close_pids_is_bounded_to_install_root(self):
        root = r"D:\Games\Antigravity"
        target = root + r"\resources\bin\language_server.exe"
        fake = [
            wl.ProcessHolder(10, "Antigravity.exe", root + r"\Antigravity.exe"),
            wl.ProcessHolder(11, "Antigravity.exe", root + r"\Antigravity.exe"),
            wl.ProcessHolder(12, "Antigravity.exe", r"D:\Other\Antigravity.exe"),
            wl.ProcessHolder(13, "notepad.exe", root + r"\notepad.exe"),
        ]
        holders = [wl.ProcessHolder(20, "holder.exe", r"C:\Temp\holder.exe")]
        pids = wl.collect_close_pids(target, holders, processes=fake)
        self.assertEqual(set(pids), {10, 11, 20})

    def test_error_classification(self):
        sharing = PermissionError(13, "sharing violation")
        sharing.winerror = 32
        sharing.errno = 13
        holders = [wl.ProcessHolder(4242, "demo.exe")]
        state = wl.classify_target_error(sharing, str(self.target), holder_finder=lambda _: (holders[0],))
        self.assertEqual(state.state, wl.STATE_IN_USE)
        self.assertEqual(state.winerror, 32)
        self.assertEqual(state.holders, tuple(holders))
        denied = PermissionError(13, "access denied")
        denied.winerror = 5
        denied.errno = 13
        denied_state = wl.classify_target_error(denied, str(self.target))
        self.assertEqual(denied_state.state, wl.STATE_ACCESS_DENIED)
        missing = wl.classify_target_error(FileNotFoundError(2, "missing"), str(self.target))
        self.assertEqual(missing.state, wl.STATE_MISSING)
        other = wl.classify_target_error(OSError(22, "odd"), str(self.target))
        self.assertEqual(other.state, wl.STATE_OTHER)

    def test_wait_polls_until_released_or_timeout(self):
        now = {"t": 0.0}
        def sleep(dt): now["t"] += dt
        def checker(_path):
            if now["t"] >= 0.5:
                return wl.TargetAccess(wl.STATE_WRITABLE, "x")
            return wl.TargetAccess(wl.STATE_IN_USE, "x")
        released = wl.wait_for_writable("x", timeout=2.0, interval=0.25, sleep=sleep, clock=lambda: now["t"], checker=checker)
        self.assertTrue(released.writable)
        self.assertAlmostEqual(now["t"], 0.5)
        now["t"] = 0.0
        timed = wl.wait_for_writable("x", timeout=0.5, interval=0.25, sleep=sleep, clock=lambda: now["t"], checker=lambda _p: wl.TargetAccess(wl.STATE_IN_USE, "x"))
        self.assertEqual(timed.state, wl.STATE_IN_USE)
        self.assertAlmostEqual(now["t"], 0.5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
