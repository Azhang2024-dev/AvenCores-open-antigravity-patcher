#!/usr/bin/env python3
"""CLI presentation tests for invalid Manager targets and target provenance."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from patcher.cli import print_target_info  # noqa: E402


class ManagerPresentationTests(unittest.TestCase):
    def test_launcher_is_invalid_target_and_never_not_patched(self):
        with tempfile.TemporaryDirectory() as tmp:
            launcher = Path(tmp) / "Antigravity.exe"
            launcher.write_bytes(b"MZ placeholder")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                print_target_info("", manager_path=str(launcher), agy_path="", manager_source="manual override")
            text = out.getvalue()
            self.assertIn("invalid target", text)
            self.assertIn("not applicable", text)
            self.assertIn("Antigravity.exe is the desktop launcher", text)
            self.assertIn("manual override", text)
            self.assertNotIn("not patched", text)

    def test_missing_manager_has_no_false_patch_state(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            print_target_info("", manager_path="", agy_path="")
        text = out.getvalue()
        self.assertIn("not found", text)
        self.assertNotIn("not patched", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
