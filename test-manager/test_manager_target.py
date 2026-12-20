#!/usr/bin/env python3
"""Manager target validation tests: reject arbitrary EXEs, remap the desktop launcher."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from patcher.manager.discovery import is_manager_backend, resolve_manager_path, resolve_manager_target  # noqa: E402


class ManagerTargetResolutionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "antigravity"
        self.bin_dir = self.root / "resources" / "bin"
        self.bin_dir.mkdir(parents=True)
        self.backend = self.bin_dir / "language_server.exe"
        self.backend.write_bytes(b"MZ backend placeholder")
        self.launcher = self.root / "Antigravity.exe"
        self.launcher.write_bytes(b"MZ launcher placeholder")

    def tearDown(self):
        self._tmp.cleanup()

    def test_app_directory_resolves_to_backend(self):
        result = resolve_manager_target(str(self.root))
        self.assertTrue(result.ok)
        self.assertEqual(result.code, "directory")
        self.assertEqual(os.path.normcase(result.path), os.path.normcase(str(self.backend)))

    def test_backend_file_is_accepted_directly(self):
        result = resolve_manager_target(str(self.backend))
        self.assertTrue(result.ok)
        self.assertEqual(result.code, "backend")
        self.assertEqual(result.path, str(self.backend))
        self.assertEqual(resolve_manager_path(str(self.backend)), str(self.backend))

    def test_desktop_launcher_is_remapped_to_backend(self):
        result = resolve_manager_target(str(self.launcher))
        self.assertTrue(result.ok)
        self.assertTrue(result.redirected_from_launcher)
        self.assertEqual(os.path.normcase(result.path), os.path.normcase(str(self.backend)))
        self.assertIn("desktop launcher", result.reason)

    def test_launcher_without_backend_is_rejected_with_reason(self):
        self.backend.unlink()
        result = resolve_manager_target(str(self.launcher))
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "launcher_without_backend")
        self.assertEqual(result.path, "")
        self.assertIn("not found", result.reason)

    def test_arbitrary_existing_file_is_rejected(self):
        other = self.root / "helper.exe"
        other.write_bytes(b"MZ not manager")
        result = resolve_manager_target(str(other))
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "unsupported_file")
        self.assertEqual(result.path, "")
        self.assertEqual(resolve_manager_path(str(other)), "")
        self.assertIn("not the Antigravity Manager backend", result.reason)

    def test_plain_text_file_is_rejected(self):
        txt = self.root / "notes.txt"
        txt.write_text("hello", encoding="utf-8")
        result = resolve_manager_target(str(txt))
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "unsupported_file")

    def test_missing_path_and_empty_input_are_rejected(self):
        missing = resolve_manager_target(str(self.root / "missing.exe"))
        self.assertFalse(missing.ok)
        self.assertEqual(missing.code, "not_found")
        self.assertEqual(resolve_manager_target("").code, "empty")
        self.assertEqual(resolve_manager_target("   ").code, "empty")

    def test_directory_without_backend_is_rejected(self):
        root2 = Path(self._tmp.name) / "empty_app"
        root2.mkdir()
        result = resolve_manager_target(str(root2))
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "backend_not_found")

    def test_is_manager_backend_checks_file_identity_not_just_existence(self):
        self.assertTrue(is_manager_backend(str(self.backend)))
        self.assertFalse(is_manager_backend(str(self.launcher)))
        self.assertFalse(is_manager_backend(str(self.root)))
        self.assertFalse(is_manager_backend(str(self.root / "missing")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
