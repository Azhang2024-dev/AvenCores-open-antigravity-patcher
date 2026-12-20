#!/usr/bin/env python3
"""Defense-in-depth Manager flow and message-accuracy tests."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from patcher.manager.patcher import _report_access_problem, do_patch_manager  # noqa: E402
from patcher.utils.winlock import ProcessHolder, TargetAccess  # noqa: E402


class ManagerFlowSafetyTests(unittest.TestCase):
    def test_direct_patch_call_rejects_arbitrary_exe_without_touching_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "unrelated.exe"
            original = b"MZ untouched arbitrary executable"
            other.write_bytes(original)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                do_patch_manager(str(other))
            text = out.getvalue()
            self.assertIn("Invalid Antigravity Manager target", text)
            self.assertIn("not the Antigravity Manager backend", text)
            self.assertEqual(other.read_bytes(), original)
            self.assertFalse(Path(str(other) + ".agybak").exists())

    def test_in_use_message_names_actual_holder_not_manager_claim(self):
        access = TargetAccess("in_use", r"C:\demo\language_server.exe", winerror=32, holders=(ProcessHolder(4242, "demo.exe"),))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _report_access_problem(access)
        text = out.getvalue()
        self.assertIn("in use by another process", text)
        self.assertIn("Windows error 32", text)
        self.assertIn("PID 4242 (demo.exe)", text)
        self.assertNotIn("Antigravity Manager is running", text)

    def test_access_denied_message_is_not_a_running_claim(self):
        access = TargetAccess("access_denied", r"C:\demo\language_server.exe", winerror=5)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _report_access_problem(access)
        text = out.getvalue()
        self.assertIn("was denied", text)
        self.assertIn("does not prove Antigravity is running", text)
        self.assertNotIn("is in use", text)

    def test_read_only_message_is_specific(self):
        access = TargetAccess("read_only", r"C:\demo\language_server.exe")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _report_access_problem(access)
        self.assertIn("read-only", out.getvalue())
        self.assertNotIn("running", out.getvalue())

    def test_access_denied_in_low_integrity_process_explains_integrity_not_running(self):
        access = TargetAccess("access_denied", r"C:\demo\language_server.exe", winerror=5)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _report_access_problem(access, integrity_getter=lambda: 0x1000)
        text = out.getvalue()
        self.assertIn("runs at Low integrity (0x1000)", text)
        self.assertIn("cannot write files whose integrity is Medium or higher", text)
        self.assertIn("Re-extract the release ZIP", text)
        self.assertNotIn("does not prove Antigravity is running", text)

    def test_access_denied_at_medium_integrity_keeps_acl_and_security_hint(self):
        access = TargetAccess("access_denied", r"C:\demo\language_server.exe", winerror=5)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _report_access_problem(access, integrity_getter=lambda: 0x2000)
        text = out.getvalue()
        self.assertIn("permissions/ACL or security-software denial", text)
        self.assertNotIn("Low integrity", text)

    def test_unknown_holder_does_not_invent_a_process(self):
        access = TargetAccess("in_use", r"C:\demo\language_server.exe", winerror=33, holders=())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            _report_access_problem(access)
        text = out.getvalue()
        self.assertIn("holder could not be identified", text)
        self.assertNotIn("PID ", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
