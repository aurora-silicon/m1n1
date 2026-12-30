#!/bin/sh
# SPDX-License-Identifier: MIT
#
# Host tests for the GIC priority byte-array accessors used by the vGIC
# distributor and redistributor handlers (src/hv_gic_priority.h). No hardware
# and no cross toolchain are needed.

set -eu

repo_dir=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
build_dir=$(mktemp -d "${TMPDIR:-/tmp}/m1n1-hv-vgic-tests.XXXXXX")
trap 'rm -rf "$build_dir"' EXIT HUP INT TERM

cc=${CC:-clang}
common_flags="-std=c11 -Wall -Wextra -Werror -Wconversion -Wsign-conversion -pedantic"

"$cc" $common_flags \
    -I"$repo_dir/src" \
    "$repo_dir/tests/hv_vgic/test_hv_vgic_priority.c" \
    -o "$build_dir/test_hv_vgic_priority"
"$build_dir/test_hv_vgic_priority"

"$cc" $common_flags \
    -fsanitize=address,undefined \
    -fno-omit-frame-pointer \
    -I"$repo_dir/src" \
    "$repo_dir/tests/hv_vgic/test_hv_vgic_priority.c" \
    -o "$build_dir/test_hv_vgic_priority-sanitized"
ASAN_OPTIONS=detect_leaks=0 "$build_dir/test_hv_vgic_priority-sanitized"
