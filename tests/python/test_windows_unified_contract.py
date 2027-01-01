from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


class WindowsUnifiedContractTests(unittest.TestCase):
    def test_default_image_contains_safe_capabilities(self) -> None:
        config = (ROOT / "config.h").read_text(encoding="utf-8")
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("#define ENABLE_NATIVE_AIC_PASSTHROUGH", config)
        self.assertIn("#define ENABLE_J414S_WINDOWS_MTP_HANDOFF", config)
        self.assertIn("#define ENABLE_J414S_WINDOWS_WIRELESS_HANDOFF", config)
        self.assertIn("#define ENABLE_J414S_WINDOWS_USB_HOST_HANDOFF", config)
        for obj in (
            "mtp_handoff.o",
            "wireless_handoff.o",
            "bcm4388_handoff.o",
            "hv_tpm.o",
            "kboot_gpu.o",
            "tps6598x_host_policy.o",
        ):
            self.assertIn(obj, makefile)

    def test_descriptor_handoff_core_is_linked_but_dormant(self) -> None:
        core = (ROOT / "src/bcm4388_handoff.c").read_text(encoding="utf-8")
        legacy_api = "bcm4388_legacy_dormant_handoff_install("
        self.assertIn(f"int {legacy_api}", core)
        for source in (ROOT / "src").glob("*.c"):
            if source.name != "bcm4388_handoff.c":
                self.assertNotIn(
                    legacy_api,
                    source.read_text(encoding="utf-8"),
                    source.name,
                )
        proxy = (ROOT / "proxyclient/m1n1/proxy.py").read_text(encoding="utf-8")
        self.assertNotIn("legacy_dormant_handoff", proxy)

    def test_mutating_capabilities_are_explicit(self) -> None:
        proxy = (ROOT / "proxyclient/m1n1/proxy.py").read_text(encoding="utf-8")
        wireless = (ROOT / "src/wireless_handoff.c").read_text(encoding="utf-8")
        self.assertIn("def wireless_handoff_init(self, reservation_base=None", proxy)
        self.assertIn("def top_of_memory_alloc(self, size)", proxy)
        self.assertNotIn("0x10022000000ULL", wireless)
        self.assertIn("base < guest_top + SZ_16K", wireless)
        self.assertIn("base + size > physical_top", wireless)

    def test_builder_is_source_addressed_and_fail_closed(self) -> None:
        builder = (ROOT / "tools/build-j414s-windows-unified.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('AURORA_BRANCHES = ("main", "j813")', builder)
        self.assertIn("ALLOWED_BRANCHES = AURORA_BRANCHES", builder)
        self.assertIn('"j813": "aurora.j813.m1n1-unified.v1"', builder)
        self.assertIn('"j414s": "ntasi.j414s.m1n1-unified.v1"', builder)
        self.assertIn('"--target-profile"', builder)
        self.assertIn(
            "artifact_root = args.output.resolve() / commit / fingerprint", builder
        )
        self.assertIn("len(fingerprint) != 64", builder)
        self.assertIn('artifact_dir = artifact_root / "artifacts"', builder)
        self.assertIn('f"BUILD_DIR={build_dir}"', builder)
        self.assertNotIn('"CHAINLOADING=1"', builder)
        self.assertIn('"ram_chainload_target": True', builder)
        self.assertIn('"paired-1TR recoveryOS"', builder)
        self.assertIn('"lowest_virtual_address": 0', builder)
        self.assertIn("warning: building modified m1n1 source", builder)
        self.assertIn("BCM4388_DORMANT_ORIGIN", builder)
        self.assertIn(
            '"authoritative_wireless_contract": "dynamic_reserved_wireless_handoff_v2"',
            builder,
        )
        self.assertIn("legacy_reference_fixed_layout_no_current_abi_no_call_site", builder)
        self.assertIn('"mainline_snapshot"', builder)
        self.assertIn('USB_ROLE_SWAP_EXPERIMENT = "f17a15d1"', builder)
        self.assertIn('USB_INTERNAL_PHY_HANDOFF = "da86932a"', builder)
        self.assertIn(
            'J414S_ADT_SHA256 = "93d96b4a3ea736288278606b723f263361c6ae6c3d5c4f24f08f6f7a73f4b66e"',
            builder,
        )
        self.assertIn('"regression_recovery": True', builder)
        self.assertIn("build_directory(args.output, root)", builder)
        self.assertIn('f"work-{root_key}"', builder)
        self.assertNotIn('args.output.resolve() / "work"', builder)
        self.assertNotIn("Seeding incremental m1n1 build", builder)
        self.assertNotIn('"cp", "-cR"', builder)

    def test_build_directory_is_isolated_per_resolved_source_root(self) -> None:
        module = runpy.run_path(
            str(ROOT / "tools/build-j414s-windows-unified.py")
        )
        build_directory = module["build_directory"]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            checkout_a = Path(directory) / "a"
            checkout_b = Path(directory) / "b"
            a = build_directory(output, checkout_a)
            b = build_directory(output, checkout_b)
            self.assertNotEqual(a, b)
            self.assertEqual(a, build_directory(output, checkout_a))
            self.assertEqual(a.parent, output.resolve())
            self.assertTrue(a.name.startswith("work-"))
            self.assertNotEqual(a.name, "work")
            self.assertNotEqual(b.name, "work")
            # The old shared and seeded directory must not be created.
            self.assertFalse((output.resolve() / "work").exists())

    def test_j813_seal_describes_only_the_m5_air_target(self) -> None:
        module = runpy.run_path(
            str(ROOT / "tools/build-j414s-windows-unified.py")
        )
        profile = module["target_profile"]("j813")
        self.assertEqual(profile["target"]["board"], "J813")
        self.assertEqual(profile["target"]["soc"], "T8142")
        self.assertEqual(profile["target"]["compatible"], "apple,j813")
        self.assertEqual(profile["internal_nvme"]["m1n1_access"], "read-only")
        self.assertEqual(profile["internal_nvme"]["efi_block_io_owner"], "Mu ANS DXE")
        self.assertFalse(profile["warm_usb_reenumeration_validated"])
        self.assertNotIn("xhc2_right_usb_c", profile)
        self.assertNotIn("wireless_descriptor", profile)

        required = module["REQUIRED_BINARY_SYMBOLS"]
        for symbol in (
            "chainload_load",
            "fb_init",
            "hv_map_vuart",
            "nvme_read",
            "payload_run",
            "uartproxy_run",
            "usb_iodev_shutdown",
        ):
            self.assertIn(symbol, required)
        self.assertIn(
            "T8142", module["TARGET_REQUIRED_BINARY_STRINGS"]["j813"]
        )

    def test_rust_archive_tracks_cargo_feature_flags(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn(
            "RUST_FLAGS_STAMP := $(BUILD_DIR)/.rust-cargo-flags", makefile
        )
        self.assertIn("$(RUST_FLAGS_STAMP): FORCE", makefile)
        self.assertIn(
            "$(BUILD_DIR)/$(RUST_LIB): $(RUST_FLAGS_STAMP)", makefile
        )

    def test_xhc2_typec_policy_is_bounded_and_does_not_touch_proxy(self) -> None:
        hv = (ROOT / "src/hv.c").read_text(encoding="utf-8")
        usb = (ROOT / "src/usb.c").read_text(encoding="utf-8")
        tps = (ROOT / "src/tps6598x.c").read_text(encoding="utf-8")
        policy = (ROOT / "src/tps6598x_host_policy.c").read_text(encoding="utf-8")

        self.assertIn("platform_is_j414s()", hv)
        self.assertIn("usb_hpm_handoff_host(uartproxy_iodev)", hv)
        self.assertIn("(s32)idx == preserved_index", usb)
        self.assertIn('adt_getprop(adt, node, "rid"', usb)
        self.assertIn('adt_getprop(adt, node, "port-number"', usb)
        self.assertIn('adt_getprop(adt, node, "port-location"', usb)
        self.assertIn("J414S_USB_CONTROLLER_COUNT", usb)
        self.assertIn("tps6598x_wait_plug_settled", tps)
        self.assertIn("TPS6598X_HOST_PORT_EMPTY", tps)
        self.assertNotIn(
            "i2c_smbus_write(dev->i2c, dev->addr, TPS_REG_SYSTEM_CONFIG", tps
        )
        self.assertIn("timeout_expired(timeout)", tps)
        self.assertIn("TPS6598X_HOST_POLICY_ERR_ROLE", policy)
        self.assertNotIn('tps6598x_command(dev, "GAID"', tps)

        verifier = (ROOT / "tools/verify-j414s-usb-host-adt.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"hpm2": {"rid": 2, "port-number": 3, "port-location": "right"}', verifier)
        self.assertIn('hpm5.getprop("port-location") is not None', verifier)

    def test_t8142_arms_safe_primary_tick_but_defers_secondary_tick(self) -> None:
        hv = (ROOT / "src/hv.c").read_text(encoding="utf-8")

        primary = hv.split("HV: Timer state", 1)[1].split("hv_pinned_cpu", 1)[0]
        self.assertIn("if (chip_id == T8142)", primary)
        self.assertIn("arming safe primary EL2 liveness tick", primary)
        self.assertRegex(primary, r"if \(chip_id == T8142\)[\s\S]*?hv_arm_tick\(false\);")
        self.assertRegex(primary, r"else\s*\{[\s\S]*?hv_arm_tick\(false\);")

        tick = hv.split("void hv_tick(struct exc_info *ctx)", 1)[1].split(
            "void hv_arm_tick", 1
        )[0]
        self.assertIn("hv_native_aic_mu_timer_active()", tick)
        self.assertIn("hv_native_aic_windows_active()", tick)

        secondary = hv.split("hv_configure_guest_wfi_mode();", 1)[1].split(
            "static void hv_enter_secondary", 1
        )[0]
        self.assertIn("deferring secondary EL2 host tick", secondary)
        self.assertRegex(secondary, r"else\s+hv_arm_tick\(true\);")

    def test_type5_power_states_match_apple_t6020_contract(self) -> None:
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        pmgr = (ROOT / "src/pmgr.c").read_text(encoding="utf-8")
        initial = runtime.index("static int acio_runtime_power_initial")
        running = runtime.index("static int acio_runtime_power_running")
        off = runtime.index("static int acio_runtime_power_off")
        initial_body = runtime[initial:running]
        running_body = runtime[running:off]
        down1 = initial_body.index("pmgr_adt_power_disable_index(path, 1)")
        down2 = initial_body.index("pmgr_adt_power_disable_index(path, 2)")
        down0 = initial_body.index("pmgr_adt_power_disable_index(path, 0)")
        self.assertLess(down1, down2)
        self.assertLess(down2, down0)
        self.assertIn("pmgr_adt_power_enable_index(path, 0)", running_body)
        self.assertIn("pmgr_adt_power_enable_index(path, 1)", running_body)
        self.assertIn("pmgr_adt_power_enable_index(path, 2)", running_body)
        self.assertNotIn("pmgr_adt_power_enable_index(path, 3)", running_body)
        self.assertNotIn("pmgr_t6020_acio_reconfig_enable", runtime)
        self.assertNotIn("PMGR_T6020_CIO_RECONFIG", pmgr)
        # The PS TARGET/ACTUAL poll must stay far more permissive than m1n1's
        # original 10000 us.  It is deliberately NOT expressed as 0x2ee00:
        # that constant is a raw 24 MHz tick count (~8 ms), not
        # microseconds, and it is the CIO reconfiguration pre-wait
        # rather than the PS convergence poll.  Reusing the literal here
        # re-asserted a claim that is false, so the
        # test now pins the value and forbids the bad justification.
        self.assertIn("#define PMGR_POLL_TIMEOUT 192000", pmgr)
        self.assertNotIn("Apple's TARGET/ACTUAL wait: 192000 us", pmgr)
        self.assertNotIn("#define PMGR_POLL_TIMEOUT 10000", pmgr)

    def test_type5_tunnel_teardown_is_asymmetric(self) -> None:
        """Teardown is deliberately not the mirror of bring-up.

        Activation is Tx path -> Rx path -> UP enable -> 100 ms -> DOWN
        enable. Teardown disables DOWN first then UP, deactivates Rx before
        Tx, has no delay at all, and has no counter-release step. Each of
        those is easy to "tidy up" into a symmetric mirror, which would be
        wrong, so they are pinned here.
        """
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        # Bound each slice to its own function body. Slicing to end-of-file
        # would sweep in mdelay/udelay from later, unrelated functions and the
        # assertions below would test nothing.
        def body(name: str) -> str:
            start = runtime.index(f"int {name}(")
            end = runtime.index("\n}\n", start)
            return runtime[start:end]

        up_body = body("acio_type5_usb3_tunnel_up")
        down_body = body("acio_type5_usb3_tunnel_down")

        # Bring-up: the settle sits BETWEEN the two adapter enables.
        first_enable = up_body.index("ACIO_TYPE5_USB3_ENABLE")
        settle = up_body.index("mdelay(ACIO_TYPE5_USB3_SETTLE_MS)")
        second_enable = up_body.index("ACIO_TYPE5_USB3_ENABLE", first_enable + 1)
        self.assertLess(first_enable, settle)
        self.assertLess(settle, second_enable)

        # Teardown: no delay anywhere, and no counter release. Assert on the
        # APIs, not on the word "counter" -- the function's own comment
        # explains why there is no counter release, and a bare substring
        # search matches that prose rather than any code.
        self.assertNotIn("mdelay", down_body)
        self.assertNotIn("ACIO_TYPE5_CONFIG_COUNTERS", down_body)
        self.assertNotIn("acio_type5_counter_clear_offset", down_body)
        # ...and the explanation for that absence must survive.
        self.assertIn("NO counter-release step", down_body)

        # Teardown disables the DOWN adapter before the UP adapter.
        self.assertLess(down_body.index("down_adapter"), down_body.index("up_adapter"))

    def test_type5_run_id_distinguishes_runs(self) -> None:
        """A result must be attributable to the run that produced it.

        Phase and error names recur across runs, so matching on them can
        report a previous run's residue as the current run's success. The
        monotonic run_id is the only field that can distinguish them, so it
        must be bumped on every entry and must survive an abort's wipe.
        """
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        header = (ROOT / "src/acio.h").read_text(encoding="utf-8")
        self.assertIn("u32 run_id;", header)
        self.assertIn("runtime->run_id++;", runtime)
        # The bump must precede the bad-phase rejection *within
        # firmware_start*, so a caller can tell its request was seen even when
        # it was refused. Scope the search to that function: the same
        # bad-phase code is also emitted by the router executor earlier in the
        # file, and matching that one tests nothing.
        start = runtime.index("int acio_type5_firmware_start(")
        body = runtime[start:]
        bump = body.index("runtime->run_id++;")
        reject = body.index("ACIO_TYPE5_E_BAD_PHASE, runtime->phase")
        self.assertLess(bump, reject)
        # abort() memsets the runtime; run_id must be preserved across it.
        self.assertIn("u32 preserved_run_id = runtime->run_id;", runtime)
        self.assertIn("runtime->run_id = preserved_run_id;", runtime)

    def test_type5_adopts_preloaded_running_firmware(self) -> None:
        discovery = (ROOT / "src/acio.c").read_text(encoding="utf-8")
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        self.assertIn('adt_getprop(adt, nub_node, "pre-loaded", NULL)', discovery)
        self.assertIn('adt_getprop(adt, nub_node, "running", NULL)', discovery)
        self.assertIn("firmware_preloaded_running", runtime)
        discover = runtime.index("acio_discover_resources(index, &runtime->resources)")
        validate = runtime.index("acio_type5_fw_bundle_validate(bundle, bundle_size, &view)")
        self.assertLess(discover, validate)
        self.assertIn("if (!runtime->resources.firmware_preloaded_running &&", runtime)
        branch = runtime.index("if (runtime->resources.firmware_preloaded_running)")
        self.assertGreater(runtime.index("acio_type5_copy_firmware(&runtime->resources", branch),
                           branch)

    def test_type5_leaves_vdd_cio_with_usb_aon_owner(self) -> None:
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        self.assertNotIn("toggle_vdd_cio", runtime)
        self.assertNotIn("smc_write_u32", runtime)
        self.assertIn("VDD_CIO remains owned", runtime)

    def test_type5_matches_apple_power_phy_running_order(self) -> None:
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        start = runtime.index("int acio_type5_firmware_start")
        initial = runtime.index("acio_runtime_power_initial(index)", start)
        phy = runtime.index("atcphy_prepare_routed_mode(index, mode, flipped)", start)
        running = runtime.index("acio_runtime_power_running(index)", start)
        self.assertLess(initial, phy)
        self.assertLess(phy, running)

    def test_type5_control_dma_uses_adt_dart_window(self) -> None:
        runtime = (ROOT / "src/acio_runtime.c").read_text(encoding="utf-8")
        self.assertIn("dart_find_iova(", runtime)
        # The control-ring IOVA must come from the device's own DART window.
        # The exact spelling moved into a local when the failure path started
        # reporting vm_base, so assert the intent rather than the expression.
        self.assertIn("u64 vm_base = dart_vm_base(control->dart);", runtime)
        self.assertIn("vm_base + ACIO_CONTROL_PAGE_SIZE", runtime)
        self.assertNotIn("0x20000000", runtime)
        self.assertIn("control->iova_base = dart_find_iova", runtime)
        self.assertNotIn("ACIO_CONTROL_IOVA_BASE", runtime)



class SealJ873LineageTests(unittest.TestCase):
    def _git(self, root: Path, *args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(root), *args], text=True
        ).strip()

    def _fixture(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "m1n1"
        (root / "src").mkdir(parents=True)
        self._git(root, "init", "-q", "-b", "main")
        self._git(root, "config", "user.email", "test@example.invalid")
        self._git(root, "config", "user.name", "Test")
        (root / "main.txt").write_text("main\n", encoding="utf-8")
        self._git(root, "add", "main.txt")
        self._git(root, "commit", "-q", "-m", "main base")
        main_commit = self._git(root, "rev-parse", "HEAD")
        self._git(root, "checkout", "-q", "--orphan", "j873")
        self._git(root, "rm", "-rf", "-q", ".")
        (root / "j873.txt").write_text("j873\n", encoding="utf-8")
        self._git(root, "add", "j873.txt")
        self._git(
            root,
            "commit",
            "-q",
            "-m",
            "feat(dart): add dormant BCM4388 SID1 handoff core",
        )
        j873_commit = self._git(root, "rev-parse", "HEAD")
        self._git(root, "checkout", "-q", "-b", "feat/tpm-chosen-base")
        (root / "tpm.txt").write_text("tpm\n", encoding="utf-8")
        self._git(root, "add", "tpm.txt")
        self._git(root, "commit", "-q", "-m", "tpm feature")
        feature_commit = self._git(root, "rev-parse", "HEAD")
        return root, main_commit, j873_commit, feature_commit

    def _builder(self):
        return runpy.run_path(str(ROOT / "tools/build-j414s-windows-unified.py"))

    def test_j873_lineage_policy_allows_descendant_feature_branches_only(self):
        root, main_commit, j873_commit, feature_commit = self._fixture()
        module = self._builder()
        policy = module["j873_lineage_policy"](
            root, "feat/tpm-chosen-base", feature_commit
        )
        self.assertEqual(policy["policy"], "j873-lineage")
        self.assertEqual(policy["lineage_head"], j873_commit)
        self.assertEqual(policy["merge_base"], j873_commit)
        self.assertIn("feat/", policy["allowed_branch_prefixes"])
        self.assertEqual(
            module["j873_lineage_policy"](root, "j873", j873_commit)["merge_base"],
            j873_commit,
        )
        self.assertIsNone(
            module["j873_lineage_policy"](
                root, "feat/tpm-chosen-base", main_commit
            )
        )
        self.assertIsNone(
            module["j873_lineage_policy"](root, "topic/other", j873_commit)
        )

    def test_mainline_snapshot_records_unrelated_j873_history(self):
        root, main_commit, j873_commit, _ = self._fixture()
        module = self._builder()
        snapshot = module["mainline_snapshot"](root, j873_commit)
        self.assertEqual(snapshot["head"], main_commit)
        self.assertIsNone(snapshot["merge_base"])
        self.assertEqual(snapshot["relation"], "no-common-ancestor")
        self.assertIsNone(snapshot["cherry_distinct_commits"])
        self.assertEqual(snapshot["j873_merge_base"], j873_commit)

        self._git(root, "checkout", "-q", "-b", "feature-main", main_commit)
        (root / "extra.txt").write_text("extra\n", encoding="utf-8")
        self._git(root, "add", "extra.txt")
        self._git(root, "commit", "-q", "-m", "extra")
        extra = self._git(root, "rev-parse", "HEAD")
        self._git(root, "checkout", "-q", "main")
        (root / "main-only.txt").write_text("main only\n", encoding="utf-8")
        self._git(root, "add", "main-only.txt")
        self._git(root, "commit", "-q", "-m", "main ahead")
        common = module["mainline_snapshot"](root, extra)
        self.assertEqual(common["merge_base"], main_commit)
        self.assertEqual(common["cherry_distinct_commits"], 1)
        self.assertNotIn("relation", common)

    def test_validate_seals_j873_lineage_and_records_no_common_ancestor(self):
        root, main_commit, j873_commit, feature_commit = self._fixture()
        validate = self._builder()["validate"]
        validate.__globals__["WINDOWS_LINEAGES"] = (j873_commit,)
        validate.__globals__["REQUIRED_SOURCE"] = {}
        with patch.dict(os.environ, {"AURORADBG_SOURCE_FINGERPRINT": "f" * 64}):
            branch, commit, proofs, provenance, source_state = validate(root)
        self.assertEqual(branch, "feat/tpm-chosen-base")
        self.assertEqual(commit, feature_commit)
        self.assertEqual(proofs, {})
        self.assertTrue(source_state["clean"])
        self.assertEqual(source_state["fingerprint"], "f" * 64)
        self.assertEqual(provenance["branch_policy"]["policy"], "j873-lineage")
        self.assertEqual(
            provenance["branch_policy"]["lineage_head"], j873_commit
        )
        self.assertEqual(
            provenance["branch_policy"]["merge_base"], j873_commit
        )
        snapshot = provenance["mainline_snapshot"]
        self.assertEqual(snapshot["head"], main_commit)
        self.assertIsNone(snapshot["merge_base"])
        self.assertEqual(snapshot["relation"], "no-common-ancestor")
        self.assertIsNone(snapshot["cherry_distinct_commits"])
        self.assertEqual(snapshot["j873_merge_base"], j873_commit)
        self.assertEqual(provenance["windows_native_aic_ancestor"], j873_commit)

        for branch in ("topic/unrelated", "feat/unrelated"):
            self._git(root, "checkout", "-q", "-B", branch, main_commit)
            validate.__globals__["WINDOWS_LINEAGES"] = (main_commit,)
            with self.subTest(branch=branch), self.assertRaisesRegex(
                SystemExit, "refusing branch"
            ):
                validate(root)


if __name__ == "__main__":
    unittest.main()
