#!/usr/bin/env python3
"""Regression tests for the x86-64 Antigravity Manager auth gate."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from patcher.manager.patcher import MANAGER_GATE, MANAGER_GATE_X64  # noqa: E402


PREFIX = b"\x90\xcc\x00"
SUFFIX = b"\x00\x90\xcc"
GUARD = bytes.fromhex("80 78 08 00 74")
FIX = bytes.fromhex("c6 40 08 01 90 90")
STORE = bytes.fromhex("48 89 50 60")

# Loads observed across supported/recent x64 builds:
#   old builds: mov rdx, [rsp+0x78]             (disp8, 5 bytes)
#   2.40:       mov rdx, [rsp+0x90]             (disp32, 8 bytes)
#   2.41.1/2.42: mov rdx, [rsp+0x88]            (disp32, 8 bytes)
LOADS = {
    "disp8_0x78": bytes.fromhex("48 8b 54 24 78"),
    "disp32_0x90": bytes.fromhex("48 8b 94 24 90 00 00 00"),
    "disp32_0x88": bytes.fromhex("48 8b 94 24 88 00 00 00"),
}

# The pre-fix 1.3.8 regex, kept here only to document why Antigravity 2.42.0
# regressed. Production code must not use it again.
LEGACY_SIGNATURE = rb"\x80\x78\x08\x00\x74.\x48\x8b.\x24.\x48\x89.\x60"


def unpatched(load, jump_disp=b"\x47"):
    return PREFIX + GUARD + jump_disp + load + STORE + SUFFIX


def patched(load):
    return PREFIX + FIX + load + STORE + SUFFIX


class ManagerGateX64Tests(unittest.TestCase):
    def test_unpatched_old_and_new_encodings_are_found(self):
        for name, load in LOADS.items():
            with self.subTest(load=name):
                kind, offset, gate = MANAGER_GATE.resolve(unpatched(load))
                self.assertEqual(kind, "unpatched")
                self.assertEqual(offset, len(PREFIX))
                self.assertIs(gate, MANAGER_GATE_X64)

    def test_patched_old_and_new_encodings_are_recognized(self):
        for name, load in LOADS.items():
            with self.subTest(load=name):
                kind, offset, gate = MANAGER_GATE.resolve(patched(load))
                self.assertEqual(kind, "patched")
                self.assertEqual(offset, len(PREFIX))
                self.assertIs(gate, MANAGER_GATE_X64)

    def test_legacy_regex_missed_disp32_but_new_gate_does_not(self):
        import re

        sample = unpatched(LOADS["disp32_0x88"])
        self.assertIsNone(re.search(LEGACY_SIGNATURE, sample, re.S))
        kind, offset, _ = MANAGER_GATE_X64.resolve(sample)
        self.assertEqual((kind, offset), ("unpatched", len(PREFIX)))

    def test_disp32_may_use_any_signed_offset(self):
        # The disp32 field is four arbitrary little-endian bytes; exercise zero,
        # negative, and high-bit-set offsets rather than only the 2.42.0 sample.
        for raw in ("00 00 00 00", "ff ff ff ff", "80 00 00 00", "88 00 00 00"):
            load = bytes.fromhex("48 8b 94 24 " + raw)
            with self.subTest(disp=raw):
                kind, offset, _ = MANAGER_GATE_X64.resolve(unpatched(load))
                self.assertEqual((kind, offset), ("unpatched", len(PREFIX)))

    def test_absent_gate_is_rejected(self):
        with self.assertRaisesRegex(LookupError, "gate signature not found"):
            MANAGER_GATE.resolve(b"\x90" * 128)
        broken = bytes.fromhex("80 78 08 00 74 47 48 8b 94 24 88 00 00 00")
        with self.assertRaisesRegex(LookupError, "gate signature not found"):
            MANAGER_GATE.resolve(PREFIX + broken + SUFFIX)

    def test_duplicate_unpatched_gate_is_rejected(self):
        data = unpatched(LOADS["disp8_0x78"]) + b"\xcc" * 17 + unpatched(LOADS["disp32_0x88"])
        # The x64 gate reports the specific ambiguity. The architecture-level
        # MultiGate still refuses the file (its final LookupError comes from the
        # arm64 fallback), so neither path can guess a write offset.
        with self.assertRaisesRegex(LookupError, "not unique"):
            MANAGER_GATE_X64.resolve(data)
        with self.assertRaises(LookupError):
            MANAGER_GATE.resolve(data)

    def test_invalid_load_modrm_is_not_accepted(self):
        # mod=00 with SIB is [rsp] without a displacement, not a token load.
        bad_load = bytes.fromhex("48 8b 14 24")
        with self.assertRaisesRegex(LookupError, "gate signature not found"):
            MANAGER_GATE.resolve(PREFIX + GUARD + b"\x47" + bad_load + STORE + SUFFIX)


if __name__ == "__main__":
    unittest.main(verbosity=2)
