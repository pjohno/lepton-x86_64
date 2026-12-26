#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Builds the OpenXR bridge.
#   AOSP=<Android 14 tree> ROOTFS=<Lepton rootfs> build.sh --bundle OUT
#       exactly the files a bundle needs (deploy-compat-x86_64.sh runs this)
#   AOSP=<Android 14 tree> build.sh --check
#       only checks what --bundle needs
#   [AOSP=... ROOTFS=...] build.sh [OUT]
#       development: also the PC test programs; the Android side only with AOSP
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mode=dev
case "${1:-}" in
    --bundle) mode=bundle; shift; [[ -n "${1:-}" ]] || { echo 'ERROR: --bundle needs an output folder' >&2; exit 2; } ;;
    --check) mode=check; shift ;;
    -*) sed -n 3,10p "$0" >&2; exit 2 ;;
esac
out="${1:-$here/out}"
fail() { echo "ERROR: OpenXR bridge: $*" >&2; exit 1; }

cl="${AOSP:-}/prebuilts/clang/host/linux-x86/${CLANG_VERSION:-clang-r510928}"; bionic="${AOSP:-}/bionic/libc"
if [[ "$mode" != dev ]]; then
    [[ -n "${AOSP:-}" ]] || fail 'AOSP is not set'
    [[ -x "$cl/bin/clang++" ]] || fail "AOSP Clang missing: $cl/bin/clang++"
    for d in "$bionic/include" "$bionic/kernel/uapi" "$AOSP/system/logging/liblog/include" "$AOSP/external/vulkan-headers/include"; do
        [[ -d "$d" ]] || fail "Android headers missing: $d"
    done
    command -v g++ >/dev/null || fail 'g++ missing (Fedora: gcc-c++, Ubuntu: g++)'
    printf '#include <vulkan/vulkan.h>\nint main() { return vkEnumerateInstanceVersion(nullptr) == 12345; }\n' |
        g++ -x c++ - -o /dev/null -lvulkan 2>/dev/null ||
        fail 'Vulkan development files missing (Fedora: vulkan-headers vulkan-loader-devel, Ubuntu: libvulkan-dev)'
    [[ "$mode" != check ]] || exit 0
    [[ -d "${ROOTFS:-}" ]] || fail "ROOTFS is not a folder: ${ROOTFS:-not set}"
fi

mkdir -p "$out"
warn=(-O2 -Wall -Wextra -Wno-missing-field-initializers -Wno-cast-function-type)
jobs=()
g++ -std=c++17 "${warn[@]}" -I"$here/include" "$here/host/bridge.cc" -o "$out/lepton-openxr-bridge" -lvulkan -ldl -pthread & jobs+=($!)
if [[ "$mode" == dev ]]; then
    g++ -std=c++17 -O1 -w -I"$here/include" "$here/tests/smoke.cc" -o "$out/smoke" -lvulkan -ldl & jobs+=($!)
    g++ -std=c++17 "${warn[@]}" -fPIC -shared -I"$here/tests/stub" -I"$here/include" "$here/guest/runtime.cc" -o "$out/libopenxr_lepton_pc.so" -ldl -pthread & jobs+=($!)
fi
if [[ -n "${AOSP:-}" ]]; then
    guest() {  # TRIPLE KERNEL_ARCH OUTPUT LIBS...
        local triple="$1" arch="$2" output="$3"; shift 3
        "$cl/bin/clang++" --target="$triple"30 -std=c++17 "${warn[@]}" -nostdinc -isystem "$(echo "$cl"/lib/clang/*/include)" \
            -isystem "$bionic/include" -isystem "$bionic/kernel/uapi/asm-$arch" -isystem "$bionic/kernel/uapi" -isystem "$bionic/kernel/android/uapi" \
            -isystem "$AOSP/system/logging/liblog/include" -isystem "$AOSP/external/vulkan-headers/include" -I"$here/include" \
            -fPIC -fno-exceptions -fno-rtti -fno-threadsafe-statics -fvisibility=hidden "$here/guest/runtime.cc" -o "$out/$output" \
            -nostdlib -shared -fuse-ld=lld -Wl,-soname,"$output" -Wl,-z,nodelete -Wl,-z,max-page-size=16384 -Wl,--no-undefined -Wl,--allow-shlib-undefined \
            "$@" "$(echo "$cl"/lib/clang/*/lib/linux/libclang_rt.builtins-"${triple%%-*}"-android.a)"
    }
    b="$ROOTFS/system/apex/com.android.runtime/lib64/bionic"
    guest x86_64-linux-android x86 libopenxr_lepton_x86_64.so "$b/libc.so" "$b/libdl.so" "$ROOTFS/system/lib64/liblog.so" & jobs+=($!)
    # A rootfs without an ARM64 translator cannot run ARM64 apps.
    l="$ROOTFS/system/lib64/arm64"
    if [[ -f "$l/liblog.so" ]]; then
        guest aarch64-linux-android arm64 libopenxr_lepton.so "$l/libc.so" "$l/libdl.so" "$l/liblog.so" & jobs+=($!)
    else
        echo 'OpenXR bridge: this rootfs has no ARM64 translator; building for x86_64 apps only'
    fi
fi
failed=0; for j in "${jobs[@]}"; do wait "$j" || failed=1; done
((!failed)) || fail 'build failed'
