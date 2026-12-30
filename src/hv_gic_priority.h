/* SPDX-License-Identifier: MIT */

#ifndef HV_GIC_PRIORITY_H
#define HV_GIC_PRIORITY_H

#ifdef HV_GIC_PRIORITY_HOST_TEST
/* Host build: same shim style as src/hv_xfer.h. */
#include <stdbool.h>
#include <stdint.h>
typedef uint8_t u8;
typedef uint32_t u32;
/* `unsigned long`, not uint64_t: on the aarch64-linux-gnu target uint64_t IS
 * unsigned long. */
typedef unsigned long u64;
#else
#include "types.h"
#endif

/*
 * Byte-array accessors for GICD_IPRIORITYR and GICR_IPRIORITYR.
 *
 * The priority registers are byte arrays: byte N holds the priority of INTID N.
 * The guest may access them with any width the hypervisor emulates, from one
 * byte up to a 64-byte SIMD or DC ZVA access (width is log2 of bytes; see
 * hv_emulate_rw() in hv_vm.c). For widths above 8 bytes, val[] holds one u64
 * per 8-byte word (HV_MAX_RW_WORDS == 8).
 *
 * Both accessors refuse invalid widths and a start offset outside the array.
 * Accesses that start inside the array but extend past its end touch only the
 * bytes that exist; the remaining bytes read as zero.
 */

static inline bool gic_priority_width_valid(int width)
{
    /* HV_MAX_RW_SIZE is 64 bytes, so the widest valid access is width 6. */
    return width >= 0 && width <= 6;
}

static inline bool gic_priority_write_bytes(u8 *prio, u32 first, u32 count,
                                            const u64 *val, int width)
{
    if (!gic_priority_width_valid(width) || first >= count)
        return false;

    u32 nbytes = 1u << (u32)width;

    for (u32 i = 0; i < nbytes; i++) {
        if (first + i >= count)
            break;
        prio[first + i] = (u8)(val[i >> 3] >> (8u * (i & 7u)));
    }

    return true;
}

static inline bool gic_priority_read_bytes(const u8 *prio, u32 first, u32 count,
                                           u64 *val, int width)
{
    if (!gic_priority_width_valid(width) || first >= count)
        return false;

    u32 nbytes = 1u << (u32)width;
    u32 words = nbytes > 8 ? nbytes >> 3 : 1u;

    for (u32 w = 0; w < words; w++)
        val[w] = 0;

    for (u32 i = 0; i < nbytes; i++) {
        if (first + i >= count)
            break;
        val[i >> 3] |= (u64)prio[first + i] << (8u * (i & 7u));
    }

    return true;
}

#endif /* HV_GIC_PRIORITY_H */
