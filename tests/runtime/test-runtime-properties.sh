#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Exercise generated properties, preserving the default media behavior.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
LEPTON_DIR="$ROOT/compat_tool/liblepton"  # normally set by liblepton.sh
source "$ROOT/compat_tool/liblepton/properties.sh"
# GPU selection comes from mounting.sh; a fake host with one AMD GPU.
for fn in lepton_render_nodes lepton_host_gpu_vendor lepton_vulkan_hal lepton_selected_gpu lepton_gpu_render_node; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$ROOT/compat_tool/liblepton/mounting.sh")"
done
mkdir -p "$work/drm/renderD128/device"
echo 0x1002 > "$work/drm/renderD128/device/vendor"; echo 0x163f > "$work/drm/renderD128/device/device"
export LEPTON_SYSFS_DRM="$work/drm"
prefix() { printf '%s' "$work"; }
print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*"; }
steamos_devmode_enabled() { return 1; }
is_app() { return 1; }
is_app_baked() { return 1; }
is_sysbake() { return 0; }
android_sdk_version() { printf '%s' "$probe_sdk"; }
export LEPTON_CONTEXT='test'
export LEPTON_FORCE_SOFTWARE=false
probe_sdk=34
unset LEPTON_CODEC2 LEPTON_FORWARD_WEB_INTENTS
export LEPTON_DMA_HEAP_DEVICE="$work/no-dma-heap"   # host without a usable DMA heap
# Fake images: an allocator wrapper without and with patch 0013's marker.
mkdir -p "$work/rootfs-old/vendor/lib64" "$work/rootfs-new/vendor/lib64"
printf 'ELF...gbm_mesa_alloc...' > "$work/rootfs-old/vendor/lib64/libgbm_mesa_wrapper.so"
printf 'ELF...\0lepton-gbm-allocator-no-map-probe\0...' > "$work/rootfs-new/vendor/lib64/libgbm_mesa_wrapper.so"
export LEPTON_TEST_ROOTFS="$work/rootfs-old"
setup_props > "$work/log"
# The silent-media cause is logged, naming the heap; properties are unchanged.
grep -qx "Android media decoders (Codec2): off: this Android image needs host heap access for them, and $work/no-dma-heap does not exist on this host; music and video apps will be silent, games' own audio is unaffected. Images with patch 0013 need no host access." "$work/log"
touch "$work/plain-file"
LEPTON_DMA_HEAP_DEVICE="$work/plain-file" setup_props > "$work/log"
grep -q "heap access for them, and $work/plain-file is not a character device;" "$work/log"
grep -qx 'debug.stagefright.ccodec=0' "$work/lepton.prop"
grep -qx 'persist.lepton.forward_web_intents=false' "$work/lepton.prop"
grep -qx 'debug.stagefright.ccodec=0' "$work/lepton.prop"
! grep -q 'c2-poolmask' "$work/lepton.prop"
# x86_64 hardware graphics: the detected GPU's Vulkan driver and render node.
grep -qx 'ro.hardware.vulkan=radeon' "$work/lepton.prop"
grep -qx 'gralloc.gbm.device=/dev/dri/renderD128' "$work/lepton.prop"
# NVIDIA first, Intel second: ANV, and gralloc on the Intel node.
mkdir -p "$work/drm-intel/renderD128/device" "$work/drm-intel/renderD129/device"
echo 0x10de > "$work/drm-intel/renderD128/device/vendor"; echo 0x8086 > "$work/drm-intel/renderD129/device/vendor"
LEPTON_SYSFS_DRM="$work/drm-intel" setup_props
grep -qx 'ro.hardware.vulkan=intel' "$work/lepton.prop"
grep -qx 'gralloc.gbm.device=/dev/dri/renderD129' "$work/lepton.prop"
# Software rendering: no hardware HAL and no render node.
LEPTON_FORCE_SOFTWARE=true setup_props
grep -qx 'ro.hardware.vulkan=pastel' "$work/lepton.prop"
! grep -q 'gralloc.gbm.device' "$work/lepton.prop"
LEPTON_SYSFS_DRM="$work/drm" setup_props
# Valve upstream: shared-library replacements by GNU build ID.
grep -qx 'ro.lepton.soreplace.25f52dbf904d24e2=/data/steamvr/runtime/bin/androidarm64/libopenxr_loader.so' "$work/lepton.prop"
LEPTON_FORWARD_WEB_INTENTS=true setup_props > /dev/null
grep -qx 'persist.lepton.forward_web_intents=true' "$work/lepton.prop"

# Media decoders (Codec2). Images with patch 0013 use Valve's gralloc pool
# mask and need no host device, whatever the user's groups.
assert_mode() {  # expected-mode expected-ccodec expected-mask|none
    [[ "$(lepton_codec2_mode)" == "$1" ]] || { echo "FAIL: mode $(lepton_codec2_mode), expected $1"; exit 1; }
    setup_props > "$work/log"
    grep -qx "debug.stagefright.ccodec=$2" "$work/lepton.prop" || { echo "FAIL: ccodec for $1"; exit 1; }
    if [[ "$3" == none ]]; then
        if grep -q 'c2-poolmask' "$work/lepton.prop"; then echo "FAIL: pool mask set for $1"; exit 1; fi
    else
        grep -qx "debug.stagefright.c2-poolmask=$3" "$work/lepton.prop" || { echo "FAIL: mask for $1"; exit 1; }
    fi
}
LEPTON_TEST_ROOTFS="$work/rootfs-new" assert_mode blob 4 0xfc0000
if grep -q 'media decoders' "$work/log"; then echo 'FAIL: decoders reported off on a fixed image'; exit 1; fi
LEPTON_TEST_ROOTFS="$work/rootfs-new" LEPTON_DMA_HEAP_DEVICE=/dev/null assert_mode blob 4 0xfc0000
# Older images: the heap if usable (no BLOB mask: it crashes their AMD
# allocator at boot), otherwise off with the reason.
assert_mode off 0 none
LEPTON_DMA_HEAP_DEVICE=/dev/null assert_mode heap 4 none
if grep -q 'media decoders' "$work/log"; then echo 'FAIL: decoders reported off with a usable heap'; exit 1; fi
LEPTON_TEST_ROOTFS="$work/missing" LEPTON_DMA_HEAP_DEVICE=/dev/null assert_mode heap 4 none
# Intel (iris) rejects BLOB imports from gralloc without patch 0014, so an
# image with only 0013 keeps the heap path there, or reports decoders off.
LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-new" assert_mode off 0 none
grep -q 'off: on Intel graphics this Android image needs host heap access for them, and .*Images with patches 0013 and 0014 need no host access.$' "$work/log" || { echo 'FAIL: Intel reason'; exit 1; }
LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-new" LEPTON_DMA_HEAP_DEVICE=/dev/null assert_mode heap 4 none
# Images with 0013 and 0014: gralloc BLOB pools on Intel, no host heap needed.
mkdir -p "$work/rootfs-intel/vendor/lib64" "$work/rootfs-0014-only/vendor/lib64"
cp "$work/rootfs-new/vendor/lib64/libgbm_mesa_wrapper.so" "$work/rootfs-intel/vendor/lib64/"
printf 'ELF...\0lepton-gbm-blob-cpu-surface\0...' > "$work/rootfs-intel/vendor/lib64/libminigbm_gralloc_gbm_mesa.so"
LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" assert_mode blob 4 0xfc0000
if grep -q 'media decoders' "$work/log"; then echo 'FAIL: decoders reported off on a fixed Intel image'; exit 1; fi
# 0014 without 0013 is not enough (the old allocator still maps), on Intel or AMD.
cp "$work/rootfs-old/vendor/lib64/libgbm_mesa_wrapper.so" "$work/rootfs-0014-only/vendor/lib64/"
cp "$work/rootfs-intel/vendor/lib64/libminigbm_gralloc_gbm_mesa.so" "$work/rootfs-0014-only/vendor/lib64/"
LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-0014-only" assert_mode off 0 none
LEPTON_TEST_ROOTFS="$work/rootfs-0014-only" assert_mode off 0 none
# AMD needs only 0013; the fixed Intel image is also fine there.
LEPTON_TEST_ROOTFS="$work/rootfs-intel" assert_mode blob 4 0xfc0000
# Software rendering on Intel is fine with any image.
LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_FORCE_SOFTWARE=true assert_mode blob 4 0xfc0000
# Software rendering uses gralloc.default, which handles BLOB in any image.
LEPTON_FORCE_SOFTWARE=true assert_mode blob 4 0xfc0000
# The overlay's wrapper is the one Android loads, so it decides first.
mkdir -p "$work/tool/liblepton" "$work/tool/images/rootfs_overlay/vendor/lib64"
cp "$work/rootfs-old/vendor/lib64/libgbm_mesa_wrapper.so" "$work/tool/images/rootfs_overlay/vendor/lib64/"
if LEPTON_DIR="$work/tool/liblepton" LEPTON_TEST_ROOTFS="$work/rootfs-new" lepton_gralloc_blob_safe; then
    echo 'FAIL: unfixed overlay wrapper ignored'; exit 1
fi
cp "$work/rootfs-new/vendor/lib64/libgbm_mesa_wrapper.so" "$work/tool/images/rootfs_overlay/vendor/lib64/"
LEPTON_DIR="$work/tool/liblepton" LEPTON_TEST_ROOTFS="$work/rootfs-old" lepton_gralloc_blob_safe
# Explicit choices: false always off; true forces blob (testing).
LEPTON_TEST_ROOTFS="$work/rootfs-new" LEPTON_CODEC2=false assert_mode off 0 none
grep -qx 'Android media decoders (Codec2): off (LEPTON_CODEC2=false); music and video apps will be silent' "$work/log"
LEPTON_CODEC2=true assert_mode blob 4 0xfc0000
# Android 11 has its own decoders: Codec2 off, nothing to report.
probe_sdk=30
LEPTON_TEST_ROOTFS="$work/rootfs-new" assert_mode off 0 none
if grep -q 'media decoders' "$work/log"; then echo 'FAIL: decoders reported off on Android 11'; exit 1; fi
probe_sdk=34
# The heap is passed into the container only in heap mode.
grep -q 'if \[\[ "$(lepton_codec2_mode)" == heap \]\]; then' "$ROOT/compat_tool/liblepton/mounting.sh"
grep -q 'podman_mount_entry "$(lepton_dma_heap_device)" "/dev/dma_heap/system" rw' "$ROOT/compat_tool/liblepton/mounting.sh"
printf 'PASS: Android URL routing default, explicit Steam opt-in, Codec2 modes (gralloc on fixed AMD/Intel images, heap or off on older ones, overlay first, software, opt-out/opt-in, Android 11), so replacements\n'

# Hardware video decoding (VA-API): off unless LEPTON_VIDEO_HWACCEL=true.
LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'debug.ffmpeg-codec2.rank=4294967295' "$work/lepton.prop"
grep -qx 'media.sf.hwaccel=0' "$work/lepton.prop"
if grep -q 'hwaccel.drm=true\|hwaccel.force' "$work/lepton.prop"; then echo 'FAIL: hwaccel options set while off'; exit 1; fi
if grep -q 'Hardware video decoding' "$work/log"; then echo 'FAIL: video decoding reported when not requested'; exit 1; fi
# Without a VA driver for the GPU in the image, FFmpeg would decode in software.
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'debug.ffmpeg-codec2.rank=4294967295' "$work/lepton.prop"
grep -q 'off; this image has no VA-API driver for the intel GPU' "$work/log" || { echo 'FAIL: no-driver message'; exit 1; }
: > "$work/rootfs-intel/vendor/lib64/i965_drv_video.so"
mkdir -p "$work/drm-amd/renderD128/device"; echo 0x1002 > "$work/drm-amd/renderD128/device/vendor"
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-amd" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'media.sf.hwaccel=0' "$work/lepton.prop"
grep -q 'no VA-API driver for the radeon GPU' "$work/log" || { echo 'FAIL: AMD without radeonsi VA driver'; exit 1; }
printf 'ELF...\0__vaDriverInit_1_23\0...' > "$work/rootfs-intel/vendor/lib64/libgallium_dri.so"
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-amd" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'media.sf.hwaccel=1' "$work/lepton.prop"
grep -q 'on, Mesa (libgallium_dri.so) using' "$work/log" || { echo 'FAIL: AMD with Mesa VA'; exit 1; }
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'debug.ffmpeg-codec2.rank=256' "$work/lepton.prop"
grep -qx 'debug.ffmpeg-codec2.rank.video=256' "$work/lepton.prop"
grep -qx 'debug.ffmpeg-codec2.rank.audio=4294967295' "$work/lepton.prop"   # audio stays on Android's decoders
grep -qx 'media.sf.hwaccel=1' "$work/lepton.prop"
grep -qx 'debug.ffmpeg-codec2.hwaccel.drm=false' "$work/lepton.prop"   # this image has no direct output
grep -qx 'debug.ffmpeg-codec2.pixel_format=YUV_420' "$work/lepton.prop"
grep -qx 'debug.ffmpeg-codec2.hwaccel.force=true' "$work/lepton.prop"   # only codecs the driver decodes
grep -q 'this image has no direct output; using copyback' "$work/log" || { echo 'FAIL: older image falls back to copyback'; exit 1; }
grep -q '; output copyback$' "$work/log" || { echo 'FAIL: copy-back output message'; exit 1; }
if grep -q 'copyback-vpp' "$work/lepton.prop"; then echo 'FAIL: removed vpp property set'; exit 1; fi
# Direct output is the default when the image's service has it (patch 0030).
mkdir -p "$work/rootfs-intel/vendor/bin/hw"
svc="$work/rootfs-intel/vendor/bin/hw/android.hardware.media.c2-ffmpeg-service"
printf 'ELF...\0LEPTON_VA_DIRECT_END\0' > "$svc"
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'debug.ffmpeg-codec2.hwaccel.drm=true' "$work/lepton.prop"
grep -qx 'debug.ffmpeg-codec2.pixel_format=YUV_420_PLANER' "$work/lepton.prop"
grep -q '; output direct$' "$work/log" || { echo 'FAIL: direct by default'; exit 1; }
if grep -q 'using copyback' "$work/log"; then echo 'FAIL: fallback note with direct available'; exit 1; fi
LEPTON_VIDEO_HWACCEL=true LEPTON_VIDEO_HWACCEL_OUTPUT=copyback LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'debug.ffmpeg-codec2.hwaccel.drm=false' "$work/lepton.prop"
grep -qx 'debug.ffmpeg-codec2.pixel_format=YUV_420' "$work/lepton.prop"
grep -q '; output copyback$' "$work/log" || { echo 'FAIL: copyback override'; exit 1; }
for bad in vpp bogus; do
    LEPTON_VIDEO_HWACCEL=true LEPTON_VIDEO_HWACCEL_OUTPUT=$bad LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
    grep -qx 'debug.ffmpeg-codec2.hwaccel.drm=false' "$work/lepton.prop"
    grep -q "OUTPUT=$bad is not direct or copyback; using copyback" "$work/log" || { echo "FAIL: output value $bad"; exit 1; }
done
rm -- "$svc"
# Off: no output properties at all.
LEPTON_VIDEO_HWACCEL_OUTPUT=direct LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
if grep -q 'hwaccel.drm\|pixel_format\|copyback-vpp' "$work/lepton.prop"; then echo 'FAIL: output properties while off'; exit 1; fi
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -q 'Hardware video decoding (VA-API, experimental): on, i965_drv_video.so using /dev/dri/renderD129' "$work/log" || { echo 'FAIL: video decoding on message'; exit 1; }
: > "$work/rootfs-intel/vendor/lib64/iHD_drv_video.so"
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -q 'on, iHD_drv_video.so i965_drv_video.so using' "$work/log" || { echo 'FAIL: iHD listed before i965'; exit 1; }
rm -- "$work/rootfs-intel/vendor/lib64/i965_drv_video.so"
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-intel" setup_props > "$work/log"
grep -qx 'media.sf.hwaccel=1' "$work/lepton.prop"   # iHD alone is enough
LEPTON_VIDEO_HWACCEL=true LEPTON_FORCE_SOFTWARE=true setup_props > "$work/log"
grep -qx 'media.sf.hwaccel=0' "$work/lepton.prop"
grep -q 'off with software rendering' "$work/log"
LEPTON_VIDEO_HWACCEL=true LEPTON_SYSFS_DRM="$work/drm-intel" LEPTON_TEST_ROOTFS="$work/rootfs-new" setup_props > "$work/log"
grep -qx 'debug.ffmpeg-codec2.rank=4294967295' "$work/lepton.prop"
grep -q "off because Android's media decoders (Codec2) are off" "$work/log"
probe_sdk=30
LEPTON_VIDEO_HWACCEL=true setup_props > "$work/log"
grep -q 'needs Android 14 x86_64' "$work/log"
probe_sdk=34
echo 'PASS: hardware video decoding off by default; opt-in ranks FFmpeg video only; refused without GPU rendering, Codec2, a VA driver for the GPU or Android 14'

# Local window policy crosses Podman via the generated property file, not env.
LEPTON_LOCAL_DISPLAY_ACTIVE=1 setup_props
if grep -q '^ro.lepton.local_' "$work/lepton.prop"; then echo 'FAIL: sysbake received local display policy'; exit 1; fi
is_sysbake() { return 1; }
app_wants_flatscreen() { return 0; }
LEPTON_LOCAL_DISPLAY_ACTIVE=0 setup_props
if grep -q '^ro.lepton.local_' "$work/lepton.prop"; then echo 'FAIL: Deck received local display policy'; exit 1; fi
LEPTON_LOCAL_DISPLAY_ACTIVE=1 LEPTON_LOCAL_FULLSCREEN=1 LEPTON_LOCAL_OUTPUT=DP-1 setup_props
grep -qx 'ro.lepton.local_display=true' "$work/lepton.prop"
grep -qx 'ro.lepton.local_fullscreen=1' "$work/lepton.prop"
grep -qx 'ro.lepton.local_output=DP-1' "$work/lepton.prop"
LEPTON_LOCAL_DISPLAY_ACTIVE=1 LEPTON_LOCAL_FULLSCREEN=0 setup_props
grep -qx 'ro.lepton.local_fullscreen=0' "$work/lepton.prop"
# Host clipboard sharing: on by default, off on request, unknown values refused.
unset LEPTON_CLIPBOARD_SHARING
setup_props >/dev/null
grep -qx 'ro.lepton.clipboard_sharing=true' "$work/lepton.prop"
for v in false 0 no off; do
    LEPTON_CLIPBOARD_SHARING=$v setup_props >/dev/null
    grep -qx 'ro.lepton.clipboard_sharing=false' "$work/lepton.prop"
done
die() { printf '%s\n' "$*" >&2; exit 1; }
if (LEPTON_CLIPBOARD_SHARING=maybe setup_props >/dev/null 2>&1); then
    echo 'FAIL: LEPTON_CLIPBOARD_SHARING=maybe accepted' >&2; exit 1
fi
echo 'PASS: local fullscreen/windowed policy reaches Android properties; Deck and sysbake excluded'
