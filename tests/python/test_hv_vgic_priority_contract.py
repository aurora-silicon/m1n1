# SPDX-License-Identifier: MIT
"""Source contracts for the vGIC priority width fixes.

The byte-array logic itself is exercised natively by
tests/hv_vgic/run-host-tests.sh. These checks keep the distributor and
redistributor handlers wired to it, so a later edit cannot bring back the
width-blind GICR path, the PPI read that overwrote state, or open-coded
u64 shifts for wide GICD accesses.
"""

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
VGIC = (ROOT / "src" / "hv_vgic.c").read_text(encoding="utf-8")
HELPER = (ROOT / "src" / "hv_gic_priority.h").read_text(encoding="utf-8")


class HvVgicPriorityContractTests(unittest.TestCase):
    def test_handler_includes_shared_accessors(self):
        self.assertIn('#include "hv_gic_priority.h"', VGIC)
        self.assertIn("gic_priority_write_bytes(", HELPER)
        self.assertIn("gic_priority_read_bytes(", HELPER)

    def test_distributor_uses_the_accessors(self):
        dist = VGIC[VGIC.index("static bool handle_vgic_dist_access("):
                    VGIC.index("static bool handle_vgic_redist_access(")]
        self.assertEqual(dist.count("gic_priority_write_bytes("), 1)
        self.assertEqual(dist.count("gic_priority_read_bytes("), 1)

    def test_redistributor_uses_the_accessors(self):
        # SGI write/read + PPI write/read.
        redist = VGIC[VGIC.index("static bool handle_vgic_redist_access("):]
        self.assertEqual(redist.count("gic_priority_write_bytes("), 2)
        self.assertEqual(redist.count("gic_priority_read_bytes("), 2)

    def test_priority_paths_no_longer_ignore_width(self):
        self.assertNotIn("TODO: handle width", VGIC)
        self.assertNotIn("gicr_ppi_ipriority_reg[reg_num] = *val;", VGIC)
        self.assertNotIn("prio[first_intid + i] = (u8)(*val >> (8 * i));", VGIC)

    def test_wide_widths_are_bounded_by_helper(self):
        self.assertIn("width <= 6", HELPER)
        self.assertIn("words = nbytes > 8 ? nbytes >> 3 : 1u", HELPER)


if __name__ == "__main__":
    unittest.main()
