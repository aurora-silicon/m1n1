/* SPDX-License-Identifier: MIT */
/*
 * Host tests for the GIC priority byte-array accessors in
 * src/hv_gic_priority.h used by GICD_IPRIORITYR and GICR_IPRIORITYR in
 * src/hv_vgic.c.
 *
 * These exist because width is log2 of the access size and the handlers are
 * reached with everything from a single byte to a 64-byte width-6 access:
 *
 *   * A byte or halfword write to one priority byte must not touch its
 *     neighbours (GICD_IPRIORITYR+995 is byte 3 of word 248).
 *   * A 64-bit or SIMD access must update every byte it covers, from the
 *     matching val[] word, without shifting a u64 by 64 or more.
 *   * GICR SGI and PPI priority blocks were the old code ignored width
 *     (offset 0 replaced a whole u32 with val[0]; other offsets stored one
 *     byte), and the PPI read path overwrote the register with *val.
 */

#include <assert.h>
#include <stdio.h>
#include <string.h>

#define HV_GIC_PRIORITY_HOST_TEST 1
#include "hv_gic_priority.h"

#define GICD_BYTES 1020u
#define GICR_BYTES 16u

static u8 gicd[GICD_BYTES];

static void reset_gicd(u8 fill)
{
    memset(gicd, fill, sizeof(gicd));
}

static void test_byte_and_narrow_accesses(void)
{
    u64 val[8] = {0};

    reset_gicd(0xaa);

    /* Windows programs one SPI priority with a byte store: only that byte
     * changes. */
    val[0] = 0x40;
    assert(gic_priority_write_bytes(gicd, 995, sizeof(gicd), val, 0));
    assert(gicd[995] == 0x40);
    assert(gicd[994] == 0xaa && gicd[996] == 0xaa);
    assert(gicd[992] == 0xaa && gicd[993] == 0xaa);

    val[0] = 0x1234;
    assert(gic_priority_write_bytes(gicd, 996, sizeof(gicd), val, 1));
    assert(gicd[996] == 0x34 && gicd[997] == 0x12);
    assert(gicd[995] == 0x40 && gicd[998] == 0xaa);

    val[0] = 0xa1b2c3d4;
    assert(gic_priority_write_bytes(gicd, 1000, sizeof(gicd), val, 2));
    assert(gicd[1000] == 0xd4 && gicd[1001] == 0xc3);
    assert(gicd[1002] == 0xb2 && gicd[1003] == 0xa1);
    assert(gicd[999] == 0xaa);

    val[0] = 0x1122334455667788UL;
    assert(gic_priority_write_bytes(gicd, 8, sizeof(gicd), val, 3));
    for (u32 i = 0; i < 8; i++)
        assert(gicd[8 + i] == (u8)(0x88 - i * 0x11));
    assert(gicd[7] == 0xaa && gicd[16] == 0xaa);

    /* Read back the same widths; upper bytes stay zero. */
    val[0] = 0xdeadbeefdeadbeefUL;
    val[1] = 0xdeadbeefdeadbeefUL;
    assert(gic_priority_read_bytes(gicd, 995, sizeof(gicd), val, 0));
    assert(val[0] == 0x40);

    val[0] = 0;
    assert(gic_priority_read_bytes(gicd, 996, sizeof(gicd), val, 1));
    assert(val[0] == 0x1234);

    val[0] = 0;
    assert(gic_priority_read_bytes(gicd, 1000, sizeof(gicd), val, 2));
    assert(val[0] == 0xa1b2c3d4);

    val[0] = 0;
    assert(gic_priority_read_bytes(gicd, 8, sizeof(gicd), val, 3));
    assert(val[0] == 0x1122334455667788UL);

    printf("  byte and narrow accesses       ok\n");
}

static void test_wide_gicd_accesses(void)
{
    u64 val[8];
    u64 out[8];

    /* Width 4 = 16 bytes = 2 u64 words. */
    reset_gicd(0x00);
    for (u32 w = 0; w < 8; w++)
        val[w] = 0;
    val[0] = 0x0706050403020100UL;
    val[1] = 0x0f0e0d0c0b0a0908UL;
    assert(gic_priority_write_bytes(gicd, 64, sizeof(gicd), val, 4));
    for (u32 i = 0; i < 16; i++)
        assert(gicd[64 + i] == (u8)i);
    assert(gicd[63] == 0x00 && gicd[80] == 0x00);

    memset(out, 0, sizeof(out));
    assert(gic_priority_read_bytes(gicd, 64, sizeof(gicd), out, 4));
    assert(out[0] == val[0] && out[1] == val[1]);
    assert(out[2] == 0 && out[7] == 0);

    /* Width 5 = 32 bytes = 4 u64 words. */
    for (u32 w = 0; w < 8; w++)
        val[w] = 0x1111111111111111UL * (w + 1);
    assert(gic_priority_write_bytes(gicd, 128, sizeof(gicd), val, 5));
    memset(out, 0, sizeof(out));
    assert(gic_priority_read_bytes(gicd, 128, sizeof(gicd), out, 5));
    for (u32 w = 0; w < 4; w++)
        assert(out[w] == val[w]);
    assert(out[4] == 0 && out[7] == 0);

    /* Width 6 = 64 bytes = all 8 u64 words. */
    for (u32 w = 0; w < 8; w++)
        val[w] = 0x0102030405060708UL * (w + 1);
    assert(gic_priority_write_bytes(gicd, 256, sizeof(gicd), val, 6));
    memset(out, 0, sizeof(out));
    assert(gic_priority_read_bytes(gicd, 256, sizeof(gicd), out, 6));
    for (u32 w = 0; w < 8; w++)
        assert(out[w] == val[w]);

    printf("  wide GICD accesses (16-64 B)   ok\n");
}

static void test_gicr_blocks(void)
{
    u32 sgi[4];
    u32 ppi[4];
    u64 val[8];
    u64 out[8];

    memset(sgi, 0, sizeof(sgi));
    memset(ppi, 0, sizeof(ppi));

    /* A 16-byte aligned SIMD store to GICR_IPRIORITYR0..3 updates all 16
     * bytes of the SGI block from both input words. */
    for (u32 w = 0; w < 8; w++)
        val[w] = 0;
    val[0] = 0x1312111017161514UL;
    val[1] = 0x1f1e1d1c1b1a1918UL;
    assert(gic_priority_write_bytes((u8 *)sgi, 0, sizeof(sgi), val, 4));
    assert(sgi[0] == 0x17161514u);
    assert(sgi[1] == 0x13121110u);
    assert(sgi[2] == 0x1b1a1918u);
    assert(sgi[3] == 0x1f1e1d1cu);

    memset(out, 0, sizeof(out));
    assert(gic_priority_read_bytes((const u8 *)sgi, 0, sizeof(sgi), out, 4));
    assert(out[0] == val[0] && out[1] == val[1]);

    /* Offset 0 with 32 bits and offset 4 with 64 bits both land exactly on
     * the bytes they cover; neighbours are preserved. */
    memset(sgi, 0, sizeof(sgi));
    val[0] = 0xdeadbeef;
    assert(gic_priority_write_bytes((u8 *)sgi, 0, sizeof(sgi), val, 2));
    val[0] = 0x0102030405060708UL;
    val[1] = 0xffffffffffffffffUL;
    assert(gic_priority_write_bytes((u8 *)sgi, 4, sizeof(sgi), val, 3));
    assert(sgi[0] == 0xdeadbeefu);
    assert(sgi[1] == 0x05060708u);
    assert(sgi[2] == 0x01020304u);
    assert(sgi[3] == 0); /* val[1] must not spill into a width-3 access */

    /* PPI block: a non-zero offset with a halfword writes two bytes, not
     * one, and a read must not modify the stored register. */
    memset(ppi, 0, sizeof(ppi));
    val[0] = 0x0000cafe;
    assert(gic_priority_write_bytes((u8 *)ppi, 10, sizeof(ppi), val, 1));
    assert(ppi[2] == 0xcafe0000u);
    assert(ppi[1] == 0 && ppi[3] == 0);

    out[0] = 0xdeadbeefdeadbeefUL;
    assert(gic_priority_read_bytes((const u8 *)ppi, 8, sizeof(ppi), out, 2));
    assert(out[0] == 0xcafe0000UL);
    assert(ppi[2] == 0xcafe0000u);
    assert(ppi[0] == 0 && ppi[1] == 0 && ppi[3] == 0);

    printf("  GICR SGI/PPI blocks            ok\n");
}

static void test_tail_and_rejections(void)
{
    u64 val[8];
    u64 out[8];

    /* A width-3 access starting in the last four bytes touches only the
     * bytes inside the array, and the missing high halfword reads zero. */
    reset_gicd(0x00);
    for (u32 w = 0; w < 8; w++)
        val[w] = 0;
    val[0] = 0x8877665544332211UL;
    assert(gic_priority_write_bytes(gicd, GICD_BYTES - 4, sizeof(gicd), val, 3));
    assert(gicd[GICD_BYTES - 4] == 0x11);
    assert(gicd[GICD_BYTES - 1] == 0x44);

    memset(out, 0, sizeof(out));
    assert(gic_priority_read_bytes(gicd, GICD_BYTES - 4, sizeof(gicd), out, 3));
    assert(out[0] == 0x0000000044332211UL);
    assert(out[1] == 0 && out[7] == 0);

    /* Invalid width or a start outside the array is refused without
     * touching state or output. */
    reset_gicd(0x5a);
    out[0] = 0x123456789abcdef0UL;
    val[0] = 0xffffffffffffffffUL;
    assert(!gic_priority_write_bytes(gicd, 0, sizeof(gicd), val, -1));
    assert(!gic_priority_write_bytes(gicd, 0, sizeof(gicd), val, 7));
    assert(!gic_priority_write_bytes(gicd, sizeof(gicd), sizeof(gicd), val, 0));
    assert(!gic_priority_write_bytes(gicd, sizeof(gicd) + 4, sizeof(gicd), val, 0));
    assert(gicd[0] == 0x5a && gicd[GICD_BYTES - 1] == 0x5a);

    assert(!gic_priority_read_bytes(gicd, 0, sizeof(gicd), out, -1));
    assert(!gic_priority_read_bytes(gicd, 0, sizeof(gicd), out, 7));
    assert(!gic_priority_read_bytes(gicd, sizeof(gicd), sizeof(gicd), out, 0));
    assert(out[0] == 0x123456789abcdef0UL);

    printf("  tail bounds and rejections     ok\n");
}

int main(void)
{
    printf("hv_vgic priority tests\n");

    test_byte_and_narrow_accesses();
    test_wide_gicd_accesses();
    test_gicr_blocks();
    test_tail_and_rejections();

    printf("all hv_vgic priority tests passed\n");
    return 0;
}
