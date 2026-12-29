# SPDX-License-Identifier: MIT
"""Host tests for attach_tpm()'s /chosen/aura,tpm-base handoff.

Mu publishes TPM2 and MSFT0101 only when /chosen/aura,tpm-base holds exactly
eight little-endian bytes. The property must exist before start() uploads the
ADT, and a failed attach must publish nothing and leave no engine, profile or
partial state behind.
"""

import struct
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "proxyclient"))

from m1n1 import hv as hv_module
from m1n1.adt import ADTNode, ADTNodeStruct, load_adt
from m1n1.hv import HV
from m1n1.hv.types import TraceMode
from m1n1.utils import DictRangeMap, irange


BASE = 0x200800000
PROP = "aura,tpm-base"
ARM_IO_START = 0x10000000
ARM_IO_SIZE = 0x300000000  # 0x10000000..0x400000000: covers 4- and 8-byte bases


def _node(name, props=None, children=None):
    values = {"name": name.encode() + b"\0", **(props or {})}
    return dict(
        property_count=len(values),
        child_count=len(children or []),
        properties=[
            dict(name=k, size=len(v), value=v) for k, v in values.items()
        ],
        children=children or [],
    )


def _arm_io(devices=None, size=ARM_IO_SIZE):
    return _node(
        "arm-io",
        props={
            "#address-cells": struct.pack("<I", 2),
            "#size-cells": struct.pack("<I", 2),
            "ranges": struct.pack("<QQQ", ARM_IO_START, ARM_IO_START, size),
        },
        children=list(devices or []),
    )


def _adt(with_chosen=True, arm_io=None):
    children = []
    if with_chosen:
        children.append(_node("chosen"))
    children.append(arm_io if arm_io is not None else _arm_io())
    root = _node(
        "device-tree",
        props={
            "#address-cells": struct.pack("<I", 2),
            "#size-cells": struct.pack("<I", 2),
        },
        children=children,
    )
    return load_adt(ADTNodeStruct.build(root))


def _active_mmio_maps(hv):
    active = []
    for zone, maps in hv.mmio_maps.items():
        filtered = {
            ident: entry for ident, entry in maps.items()
            if not (ident == "HW" and entry[0] == TraceMode.OFF)
        }
        if filtered:
            active.append((zone, filtered))
    return active


def _raw_chosen_prop(adt):
    root = ADTNodeStruct.parse(adt.build())
    for child in root.children:
        props = {p.name: p for p in child.properties}
        name = props.get("name")
        if name is not None and name.value.rstrip(b"\0") == b"chosen":
            prop = props.get(PROP)
            if prop is None:
                return None
            return prop.size, prop.value
    raise AssertionError("chosen node missing from rebuilt ADT")


class FakeDirtyMaps:
    def __init__(self):
        self.zones = []

    def set(self, zone):
        self.zones.append(zone)


class FakeProxy:
    def __init__(self, map_result=0):
        self.map_result = map_result
        self.maps = []

    def hv_map_tpm(self, base, mode):
        self.maps.append((base, mode))
        return self.map_result


class FakeProfile:
    def __init__(self, host, path):
        self.host = host
        self.path = path
        self.dir = None

    def open(self, create=False):
        self.host.events.append(("profile_open", self.path, create))
        if self.host.open_error is not None:
            raise self.host.open_error
        self.dir = str(self.path)
        return self

    def close(self):
        self.host.events.append(("profile_close", self.path))
        if self.host.close_error is not None:
            raise self.host.close_error


class FakeSwtpmEngine:
    def __init__(self, host, profile_dir):
        self.host = host
        self.profile_dir = profile_dir

    def start(self):
        self.host.events.append(("engine_start", self.profile_dir))
        if self.host.start_error is not None:
            raise self.host.start_error

    def stop(self):
        self.host.events.append(("engine_stop", self.profile_dir))
        if self.host.stop_error is not None:
            raise self.host.stop_error

    def send(self, cmd):
        raise AssertionError("attach_tpm() must not send TPM commands")


class FakeHost:
    def __init__(self):
        self.events = []
        self.open_error = None
        self.start_error = None
        self.probe_error = None
        self.stop_error = None
        self.close_error = None
        self.engines = []

    def TpmProfile(self, path):
        return FakeProfile(self, path)

    def SwtpmEngine(self, profile_dir):
        engine = FakeSwtpmEngine(self, profile_dir)
        self.engines.append(engine)
        return engine

    def probe(self, engine):
        self.events.append(("probe", engine.profile_dir))
        if self.probe_error is not None:
            raise self.probe_error


class CallerEngine:
    def __init__(self):
        self.profile_dir = "caller-owned"
        self.stop_calls = 0

    def stop(self):
        self.stop_calls += 1


class FakeUtils:
    def __init__(self, parange):
        self.parange = parange

    def mrs(self, reg):
        return self.parange


def _make_hv(adt=None, parange=None):
    hv = HV(None, FakeProxy(), None)
    hv.started = False
    hv.adt = adt if adt is not None else _adt()
    hv.mmio_maps = DictRangeMap()
    hv.dirty_maps = FakeDirtyMaps()
    # Match HV.init(): the baseline /arm-io HM tracer is TraceMode.OFF.
    hv.add_tracer(irange(ARM_IO_START, ARM_IO_SIZE), "HW", TraceMode.OFF)
    if parange is not None:
        hv.u = FakeUtils(parange)
    return hv


def _host(host):
    return mock.patch.object(hv_module, "load_tpm_host", return_value=host)


class TpmHandoffTests(unittest.TestCase):
    def test_publishes_explicit_eight_byte_little_endian_base(self):
        for base in (0x10000000, BASE):
            with self.subTest(base=hex(base)):
                hv = _make_hv()
                self.assertEqual(hv.attach_tpm(base=base), base)
                self.assertEqual(
                    _raw_chosen_prop(hv.adt),
                    (8, struct.pack("<Q", base)),
                )
                self.assertEqual(hv.adt["/chosen"].getprop(PROP),
                                 struct.pack("<Q", base))
                self.assertEqual(hv.p.maps, [(base, 0)])
                self.assertIsNone(hv.tpm_dev)
                self.assertIsNone(hv.tpm_engine)
                self.assertIsNone(hv.tpm_profile)
                self.assertEqual(hv.tpm_base, base)
                (zone, maps), = _active_mmio_maps(hv)
                self.assertEqual(zone, range(base, base + 0x1000))
                self.assertEqual(list(maps), ["TPM"])

    def test_publishes_only_with_engine_and_sets_state(self):
        host = FakeHost()
        hv = _make_hv()
        with _host(host):
            self.assertEqual(
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0"),
                BASE,
            )
        self.assertEqual(
            host.events,
            [
                ("profile_open", "/tmp/tpm-p0", False),
                ("engine_start", "/tmp/tpm-p0"),
                ("probe", "/tmp/tpm-p0"),
            ],
        )
        self.assertIs(hv.tpm_engine, host.engines[0])
        self.assertEqual(hv.tpm_profile.path, "/tmp/tpm-p0")
        self.assertIsNotNone(hv.tpm_dev)
        self.assertEqual(hv.p.maps, [(BASE, 1)])
        self.assertEqual(_raw_chosen_prop(hv.adt),
                         (8, struct.pack("<Q", BASE)))

    def test_create_flag_is_forwarded_to_the_profile(self):
        host = FakeHost()
        hv = _make_hv()
        with _host(host):
            hv.attach_tpm(base=BASE, profile="/tmp/fresh", create=True)
        self.assertEqual(host.events[0], ("profile_open", "/tmp/fresh", True))

    def test_default_base_comes_from_the_arm_io_window(self):
        hv = _make_hv()
        base = hv.attach_tpm()
        self.assertEqual(base, ARM_IO_START)
        self.assertEqual(_raw_chosen_prop(hv.adt),
                         (8, struct.pack("<Q", base)))

    def test_default_base_skips_windows_already_reserved(self):
        hv = _make_hv()
        first = hv.attach_tpm()
        # The TPM has no ADT node; the next default allocation still skips it.
        self.assertEqual(hv.alloc_guest_mmio_base(0x1000), first + 0x4000)

        other = _make_hv()
        other.add_tracer(irange(first, 0x1000), "OTHER", TraceMode.RESERVED)
        self.assertEqual(other.attach_tpm(), first + 0x4000)

    def test_default_base_accepts_an_exact_fit_window(self):
        hv = _make_hv(_adt(arm_io=_arm_io(size=0x1000)))
        self.assertEqual(hv.attach_tpm(), ARM_IO_START)
        self.assertEqual(_raw_chosen_prop(hv.adt),
                         (8, struct.pack("<Q", ARM_IO_START)))

    def test_base_under_baseline_hw_tracer_is_accepted(self):
        hv = _make_hv()
        # HV.init() reserved the whole arm-io window as HW/OFF.
        self.assertEqual(hv.attach_tpm(base=ARM_IO_START), ARM_IO_START)
        self.assertEqual(_raw_chosen_prop(hv.adt),
                         (8, struct.pack("<Q", ARM_IO_START)))

    def test_allocator_skips_published_tpm_base_property(self):
        hv = _make_hv()
        setattr(hv.adt["/chosen"], "aura,tpm_base",
                struct.pack("<Q", ARM_IO_START))
        self.assertEqual(hv.alloc_guest_mmio_base(0x1000),
                         ARM_IO_START + 0x4000)

    def test_no_free_mmio_window_fails_without_side_effects(self):
        host = FakeHost()
        # Smaller than one 4 KiB TPM page.
        hv = _make_hv(_adt(arm_io=_arm_io(size=0x800)))
        with _host(host):
            with self.assertRaisesRegex(ValueError, "no free MMIO window"):
                hv.attach_tpm()
        self.assertEqual(host.events, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertEqual(hv.p.maps, [])

    def test_second_attach_is_refused(self):
        hv = _make_hv()
        self.assertEqual(hv.attach_tpm(base=BASE), BASE)
        host = FakeHost()
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "already attached"):
                hv.attach_tpm(base=BASE + 0x4000, profile="/tmp/tpm-p0")
        self.assertEqual(host.events, [])
        self.assertEqual(hv.p.maps, [(BASE, 0)])
        self.assertEqual(_raw_chosen_prop(hv.adt),
                         (8, struct.pack("<Q", BASE)))

    def test_published_property_alone_refuses_attach(self):
        hv = _make_hv()
        setattr(hv.adt["/chosen"], "aura,tpm_base", struct.pack("<Q", BASE))
        with self.assertRaisesRegex(RuntimeError, "already attached"):
            hv.attach_tpm(base=BASE)
        self.assertEqual(hv.p.maps, [])

    def test_profile_and_engine_together_is_refused(self):
        host = FakeHost()
        engine = CallerEngine()
        hv = _make_hv()
        with _host(host):
            with self.assertRaisesRegex(ValueError, "not both"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0", engine=engine)
        self.assertEqual(host.events, [])
        self.assertEqual(engine.stop_calls, 0)
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_stage2_ipa_limit_uses_the_cpu_pa_range(self):
        self.assertEqual(_make_hv()._stage2_ipa_limit(), 1 << 36)
        self.assertEqual(_make_hv(parange=2)._stage2_ipa_limit(), 1 << 40)
        self.assertEqual(_make_hv(parange=4)._stage2_ipa_limit(), 1 << 44)

    def test_base_must_be_a_plain_int_inside_the_ipa_space(self):
        for base in (-0x1000, 0xfffffffffffff000, 1 << 36, 1 << 44, True,
                     "0x10000000"):
            with self.subTest(base=base):
                host = FakeHost()
                hv = _make_hv()
                with _host(host):
                    with self.assertRaisesRegex(ValueError, "TPM base"):
                        hv.attach_tpm(base=base, profile="/tmp/tpm-p0")
                self.assertEqual(host.events, [])
                self.assertEqual(hv.p.maps, [])
                self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_base_outside_the_mmio_window_is_refused(self):
        for base in (ARM_IO_START - 0x4000, ARM_IO_START + ARM_IO_SIZE):
            with self.subTest(base=hex(base)):
                host = FakeHost()
                hv = _make_hv()
                with _host(host):
                    with self.assertRaisesRegex(
                        ValueError, "outside the guest MMIO window"
                    ):
                        hv.attach_tpm(base=base, profile="/tmp/tpm-p0")
                self.assertEqual(host.events, [])
                self.assertEqual(hv.p.maps, [])
                self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_base_overlapping_guest_ram_is_refused(self):
        hv = _make_hv()
        hv.ram_base = ARM_IO_START
        hv.ram_size = 0x2000
        with self.assertRaisesRegex(ValueError, "overlaps guest RAM"):
            hv.attach_tpm(base=ARM_IO_START)
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_base_overlapping_an_adt_device_is_refused(self):
        dev = _node("dev", props={"reg": struct.pack("<QQ", BASE, 0x1000)})
        hv = _make_hv(_adt(arm_io=_arm_io(devices=[dev])))
        with self.assertRaisesRegex(ValueError, "overlaps ADT device"):
            hv.attach_tpm(base=BASE)
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_base_overlapping_an_existing_mmio_window_is_refused(self):
        hv = _make_hv()
        hv.add_tracer(irange(BASE, 0x1000), "OTHER", TraceMode.RESERVED)
        with self.assertRaisesRegex(
            ValueError, "overlaps an existing MMIO window"
        ):
            hv.attach_tpm(base=BASE)
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_tracer_failure_rolls_back_engine_and_profile(self):
        host = FakeHost()
        hv = _make_hv()
        with _host(host), mock.patch.object(
            hv, "add_tracer", side_effect=RuntimeError("tracer failed")
        ):
            with self.assertRaisesRegex(RuntimeError, "tracer failed"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(
            host.events,
            [
                ("profile_open", "/tmp/tpm-p0", False),
                ("engine_start", "/tmp/tpm-p0"),
                ("probe", "/tmp/tpm-p0"),
                ("engine_stop", "/tmp/tpm-p0"),
                ("profile_close", "/tmp/tpm-p0"),
            ],
        )
        self.assertEqual(hv.p.maps, [])
        self.assertEqual(_active_mmio_maps(hv), [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)

    def test_property_failure_rolls_back_tracer_and_engine(self):
        host = FakeHost()
        hv = _make_hv()
        with _host(host), mock.patch.object(
            ADTNode, "__setattr__", side_effect=RuntimeError("property failed")
        ):
            with self.assertRaisesRegex(RuntimeError, "property failed"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(
            host.events[-2:],
            [
                ("engine_stop", "/tmp/tpm-p0"),
                ("profile_close", "/tmp/tpm-p0"),
            ],
        )
        self.assertEqual(hv.p.maps, [])
        self.assertEqual(_active_mmio_maps(hv), [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)

    def test_refuses_after_start_without_side_effects(self):
        host = FakeHost()
        hv = _make_hv()
        hv.started = True
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "before hv.start"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(host.events, [])
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)
        self.assertIsNone(hv.tpm_base)

    def test_missing_chosen_fails_closed_before_side_effects(self):
        host = FakeHost()
        hv = _make_hv(_adt(with_chosen=False))
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "/chosen"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(host.events, [])
        self.assertEqual(hv.p.maps, [])

    def test_invalid_base_is_refused_before_side_effects(self):
        for base in (0, 0x1001):
            with self.subTest(base=hex(base)):
                host = FakeHost()
                hv = _make_hv()
                with _host(host):
                    with self.assertRaisesRegex(
                        ValueError, "nonzero 4 KiB aligned"
                    ):
                        hv.attach_tpm(base=base, profile="/tmp/tpm-p0")
                self.assertEqual(host.events, [])
                self.assertEqual(hv.p.maps, [])
                self.assertIsNone(_raw_chosen_prop(hv.adt))

    def test_profile_open_failure_publishes_nothing_and_skips_engine(self):
        host = FakeHost()
        host.open_error = RuntimeError("corrupt TPM profile")
        hv = _make_hv()
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "corrupt TPM profile"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(
            host.events, [("profile_open", "/tmp/tpm-p0", False)]
        )
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)

    def test_probe_failure_stops_engine_closes_profile_and_publishes_nothing(self):
        host = FakeHost()
        host.probe_error = RuntimeError("probe refused")
        hv = _make_hv()
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "probe refused"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(
            host.events,
            [
                ("profile_open", "/tmp/tpm-p0", False),
                ("engine_start", "/tmp/tpm-p0"),
                ("probe", "/tmp/tpm-p0"),
                ("engine_stop", "/tmp/tpm-p0"),
                ("profile_close", "/tmp/tpm-p0"),
            ],
        )
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_dev)
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)
        self.assertIsNone(hv.tpm_base)
        self.assertEqual(_active_mmio_maps(hv), [])

    def test_engine_start_failure_closes_profile_and_publishes_nothing(self):
        host = FakeHost()
        host.start_error = RuntimeError("swtpm start failed")
        hv = _make_hv()
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "swtpm start failed"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(
            host.events,
            [
                ("profile_open", "/tmp/tpm-p0", False),
                ("engine_start", "/tmp/tpm-p0"),
                ("profile_close", "/tmp/tpm-p0"),
            ],
        )
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)

    def test_map_failure_cleans_up_engine_and_profile(self):
        host = FakeHost()
        hv = _make_hv()
        hv.p = FakeProxy(map_result=-1)
        with _host(host):
            with self.assertRaisesRegex(Exception, "hv_map_tpm failed"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertEqual(
            host.events[-2:],
            [
                ("engine_stop", "/tmp/tpm-p0"),
                ("profile_close", "/tmp/tpm-p0"),
            ],
        )
        self.assertEqual(hv.p.maps, [(BASE, 1)])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_dev)
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)
        self.assertEqual(_active_mmio_maps(hv), [])
        for zone, name in hv.mmio_maps.items():
            self.assertNotIn("TPM", name)

    def test_caller_engine_is_left_to_its_caller_on_failure(self):
        host = FakeHost()
        host.probe_error = RuntimeError("probe refused")
        engine = CallerEngine()
        hv = _make_hv()
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "probe refused"):
                hv.attach_tpm(base=BASE, engine=engine)
        self.assertEqual(engine.stop_calls, 0)
        self.assertEqual(hv.p.maps, [])
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)

    def test_cleanup_errors_do_not_mask_the_original_failure(self):
        host = FakeHost()
        host.probe_error = RuntimeError("probe refused")
        host.stop_error = RuntimeError("stop failed")
        host.close_error = RuntimeError("close failed")
        hv = _make_hv()
        with _host(host):
            with self.assertRaisesRegex(RuntimeError, "probe refused"):
                hv.attach_tpm(base=BASE, profile="/tmp/tpm-p0")
        self.assertIn(("engine_stop", "/tmp/tpm-p0"), host.events)
        self.assertIn(("profile_close", "/tmp/tpm-p0"), host.events)
        self.assertIsNone(_raw_chosen_prop(hv.adt))
        self.assertIsNone(hv.tpm_engine)
        self.assertIsNone(hv.tpm_profile)


    def test_verify_tpm_base_property_reads_uploaded_adt_bytes(self):
        hv = _make_hv()
        with self.assertRaisesRegex(RuntimeError, "aura,tpm-base"):
            hv.verify_tpm_base_property(BASE)
        hv.attach_tpm(base=BASE)
        self.assertEqual(hv.verify_tpm_base_property(BASE), BASE)

    def test_verify_tpm_base_property_rejects_wrong_encoding_and_base(self):
        hv = _make_hv()
        hv.attach_tpm(base=BASE)
        chosen = hv.adt["/chosen"]
        setattr(chosen, "aura,tpm_base", struct.pack("<I", BASE & 0xffffffff))
        with self.assertRaisesRegex(RuntimeError, "8-byte"):
            hv.verify_tpm_base_property(BASE)
        for bad in (0, BASE + 1, 0xfffffffffffff000):
            with self.subTest(base=hex(bad)):
                with self.assertRaises(ValueError):
                    hv.verify_tpm_base_property(bad)

    def test_run_guest_attaches_and_verifies_tpm_before_start(self):
        source = (REPO / "proxyclient" / "tools" / "run_guest.py").read_text(
            encoding="utf-8")
        for flag in ("--attach-tpm", "--tpm-profile", "--tpm-create"):
            self.assertIn(flag, source)
        attach = source.index("hv.attach_tpm(")
        verify = source.index("verify_tpm_base_property(")
        start = source.rindex("hv.start()")
        self.assertLess(attach, start)
        self.assertLess(verify, start)
        try_block = source.rindex("try:", 0, attach)
        finally_block = source.index("finally:", start)
        detach = source.index("hv.detach_tpm_engine()", finally_block)
        self.assertLess(try_block, attach)
        self.assertLess(start, finally_block)
        self.assertLess(finally_block, detach)


if __name__ == "__main__":
    unittest.main()
