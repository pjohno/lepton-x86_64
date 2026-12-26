#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Builds the OpenXR bridge into OUT (default: ./out).
#   AOSP=<Android 14 tree>  ROOTFS=<Lepton rootfs>  ./build.sh [OUT]
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; out="${1:-$here/out}"; mkdir -p "$out"
warn=(-O2 -Wall -Wextra -Wno-missing-field-initializers -Wno-cast-function-type)
g++ -std=c++17 "${warn[@]}" -I"$here/include" "$here/host/bridge.cc" -o "$out/lepton-openxr-bridge" -lvulkan -ldl -pthread &
g++ -std=c++17 -O1 -w -I"$here/include" "$here/tests/smoke.cc" -o "$out/smoke" -lvulkan -ldl &
g++ -std=c++17 "${warn[@]}" -fPIC -shared -I"$here/tests/stub" -I"$here/include" "$here/guest/runtime.cc" -o "$out/libopenxr_lepton_pc.so" -ldl -pthread &
if [[ -n "${AOSP:-}" ]]; then
    cl="$AOSP/prebuilts/clang/host/linux-x86/${CLANG_VERSION:-clang-r510928}"; bionic="$AOSP/bionic/libc"
    guest() {  # TRIPLE KERNEL_ARCH OUTPUT LIBS...
        local triple="$1" arch="$2" output="$3"; shift 3
        "$cl/bin/clang++" --target="$triple"30 -std=c++17 "${warn[@]}" -nostdinc -isystem "$(echo "$cl"/lib/clang/*/include)" \
            -isystem "$bionic/include" -isystem "$bionic/kernel/uapi/asm-$arch" -isystem "$bionic/kernel/uapi" -isystem "$bionic/kernel/android/uapi" \
            -isystem "$AOSP/system/logging/liblog/include" -isystem "$AOSP/external/vulkan-headers/include" -I"$here/include" \
            -fPIC -fno-exceptions -fno-rtti -fno-threadsafe-statics -fvisibility=hidden "$here/guest/runtime.cc" -o "$out/$output" \
            -nostdlib -shared -fuse-ld=lld -Wl,-soname,"$output" -Wl,-z,nodelete -Wl,-z,max-page-size=16384 -Wl,--no-undefined -Wl,--allow-shlib-undefined \
            "$@" "$(echo "$cl"/lib/clang/*/lib/linux/libclang_rt.builtins-"${triple%%-*}"-android.a)"
    }
    l="$ROOTFS/system/lib64/arm64"
    guest aarch64-linux-android arm64 libopenxr_lepton.so "$l/libc.so" "$l/libdl.so" "$l/liblog.so" &
    b="$ROOTFS/system/apex/com.android.runtime/lib64/bionic"
    guest x86_64-linux-android x86 libopenxr_lepton_x86_64.so "$b/libc.so" "$b/libdl.so" "$ROOTFS/system/lib64/liblog.so" &
fi
fail=0; for j in $(jobs -p); do wait "$j" || fail=1; done; exit $fail
