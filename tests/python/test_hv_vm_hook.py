# SPDX-License-Identifier: MIT
"""Host tests for scalar VM proxy hooks in HV.handle_vm_hook().

map_essential() registers Python hooks (PMGR, CPU start, RVBAR, ...) whose
callbacks take and return one integer. The hypervisor delivers the access
width as log2 of bytes and puts up to eight u64 words in data.data for SIMD
widths. These tests pin the Python side of that contract:

  * widths 0..3 (1, 2, 4, 8 bytes) pass and return a scalar;
  * a 64-bit write or read is a scalar too, not a word array;
  * widths above 3 (16..64 bytes) are refused explicitly instead of
    truncating to the first word or indexing past a scalar return value.
"""

import struct
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "proxyclient"))

from m1n1.hv import HV
from m1n1.hv.types import VMProxyHookData

BASE = 0x200000000
CTX_DATA = 0x1000
ID = 1


def hook_blob(addr, width, write, words=(0,)):
    """Build a VMProxyHookData payload exactly as the EL2 hook fills it."""
    flags = width | (0x20 if write else 0) | (0x40 if width > 3 else 0)
    data = list(words) + [0] * (8 - len(words))
    return struct.pack("<IIQ8Q", flags, ID, addr, *data)


class FakeIface:
    def __init__(self, blob):
        self.blob = blob

    def readstruct(self, addr, cls):
        assert cls is VMProxyHookData
        return cls.parse(self.blob)


class FakeProxy:
    def __init__(self):
        self.mem = bytearray(128)

    def write64(self, addr, val):
        off = addr - CTX_DATA
        assert 0 <= off <= len(self.mem) - 8, f"{addr:#x}"
        self.mem[off:off + 8] = struct.pack("<Q", val)

    def word_at_hook_data(self):
        return struct.unpack_from("<Q", self.mem, 16)[0]


def make_hv(blob, read=None, write=None):
    hv = types.SimpleNamespace(
        iface=FakeIface(blob),
        p=FakeProxy(),
        vm_hooks=[None, (read, write, BASE, {})],
    )
    ctx = types.SimpleNamespace(data=CTX_DATA)
    return hv, ctx


class TestScalarVmHook(unittest.TestCase):
    def test_write_widths_0_to_3_pass_a_scalar(self):
        cases = {
            0: 0x41,
            1: 0x1234,
            2: 0xdeadbeef,
            3: 0x1122334455667788,
        }
        for width, value in cases.items():
            calls = []

            def wh(base, off, data, bits):
                calls.append((base, off, data, bits))

            addr = BASE + 0x20
            blob = hook_blob(addr, width, write=True, words=(value,))
            hv, ctx = make_hv(blob, write=wh)

            self.assertTrue(HV.handle_vm_hook(hv, ctx))
            self.assertEqual(calls, [(BASE, 0x20, value, 8 << width)])
            self.assertIsInstance(calls[0][2], int)

    def test_64bit_write_does_not_pass_a_word_array(self):
        seen = []

        def wh(base, off, data, bits):
            seen.append((data, bits))

        addr = BASE + 0x28
        hv, ctx = make_hv(hook_blob(addr, 3, True, (0x0102030405060708,)), write=wh)
        HV.handle_vm_hook(hv, ctx)
        self.assertEqual(seen, [(0x0102030405060708, 64)])

    def test_read_widths_0_to_3_write_one_word(self):
        cases = {
            0: 0x5a,
            1: 0xcafe,
            2: 0x89abcdef,
            3: 0x0123456789abcdef,
        }
        for width, value in cases.items():
            seen = []

            def rh(base, off, bits, value=value):
                seen.append((base, off, bits))
                return value

            addr = BASE + 0x30
            hv, ctx = make_hv(hook_blob(addr, width, False), read=rh)

            self.assertTrue(HV.handle_vm_hook(hv, ctx))
            self.assertEqual(seen, [(BASE, 0x30, 8 << width)])
            self.assertEqual(hv.p.word_at_hook_data(), value)

    def test_scalar_read_accepts_a_single_word_list(self):
        hv, ctx = make_hv(hook_blob(BASE, 3, False), read=lambda *a: [0x42])
        HV.handle_vm_hook(hv, ctx)
        self.assertEqual(hv.p.word_at_hook_data(), 0x42)

    def test_read_masks_the_value_to_64_bits(self):
        hv, ctx = make_hv(hook_blob(BASE + 4, 3, False), read=lambda *a: -1)
        HV.handle_vm_hook(hv, ctx)
        self.assertEqual(hv.p.word_at_hook_data(), 0xffffffffffffffff)

    def test_read_returning_several_words_is_refused(self):
        hv, ctx = make_hv(hook_blob(BASE + 8, 2, False),
                          read=lambda *a: [1, 2])
        with self.assertRaises(ValueError):
            HV.handle_vm_hook(hv, ctx)
        self.assertEqual(hv.p.word_at_hook_data(), 0)

    def test_wide_accesses_are_refused_before_calling_the_hook(self):
        for width in (4, 5, 6):
            calls = []

            def rh(*args, calls=calls):
                calls.append(args)
                return 0

            def wh(*args, calls=calls):
                calls.append(args)

            addr = BASE + 0x40
            hv, ctx = make_hv(hook_blob(addr, width, False, (1,) * 8), read=rh)
            with self.assertRaises(NotImplementedError) as cm:
                HV.handle_vm_hook(hv, ctx)
            self.assertIn("scalar hooks", str(cm.exception))
            hv, ctx = make_hv(hook_blob(addr, width, True, (1,) * 8), write=wh)
            with self.assertRaises(NotImplementedError):
                HV.handle_vm_hook(hv, ctx)
            self.assertEqual(calls, [])
            self.assertEqual(hv.p.word_at_hook_data(), 0)

    def test_missing_direction_is_refused(self):
        hv, ctx = make_hv(hook_blob(BASE, 2, True))
        with self.assertRaises(NotImplementedError):
            HV.handle_vm_hook(hv, ctx)
        hv, ctx = make_hv(hook_blob(BASE, 2, False))
        with self.assertRaises(NotImplementedError):
            HV.handle_vm_hook(hv, ctx)


if __name__ == "__main__":
    unittest.main()
