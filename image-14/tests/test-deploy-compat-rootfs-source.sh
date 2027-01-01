#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Regression tests for default and alternate rootfs staging.
# Uses a disposable synthetic checkout; never touches an actual Lepton build.
set -Eeuo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
DEPLOY="$REPO/image-14/scripts/internal/deploy-compat-x86_64.sh"
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT

FAKE="$TMP/fake-repo"
OUTPUT="$TMP/output"
BIN="$TMP/bin"
mkdir -p "$FAKE/image-14/scripts/internal" "$FAKE/image-14/scripts/lib" "$FAKE/compat_tool/liblepton/apk_extractor" \
    "$OUTPUT/rootfs" "$OUTPUT/native-bridge-research/test-rootfs" "$BIN"
cp "$DEPLOY" "$FAKE/image-14/scripts/internal/"
cp "$REPO/image-14/scripts/internal/package-host-tools.py" "$FAKE/image-14/scripts/internal/"
cp "$REPO/image-14/scripts/lib/host-tools.json" "$FAKE/image-14/scripts/lib/"
cp "$REPO/image-14/scripts/lib/workspace.sh" "$FAKE/image-14/scripts/lib/"
mkdir -p "$FAKE/compat_tool/liblepton/ndk_auxv"
cp "$REPO/compat_tool/liblepton/ndk_auxv/"{build.sh,validate.sh,ndk_auxv.c} "$FAKE/compat_tool/liblepton/ndk_auxv/"
# Stand-in for the VR bridge build (its real build needs the Android sources).
mkdir -p "$FAKE/openxr-bridge"
cat > "$FAKE/openxr-bridge/build.sh" <<'STUB'
#!/usr/bin/env bash
# Stand-in for the real bridge build: same interface, no Android sources.
set -euo pipefail
[[ -z "${BRIDGE_FAIL:-}" ]] || { echo 'ERROR: OpenXR bridge: fixture failure' >&2; exit 1; }
[[ -n "$AOSP" ]]
[[ "$1" != --check ]] || exit 0
[[ "$1" == --bundle && -f "$ROOTFS/system/build.prop" ]]
mkdir -p "$2"
for f in lepton-openxr-bridge libopenxr_lepton_x86_64.so; do echo fixture > "$2/$f"; done
STUB
# Carry the actual host tools through the real stage rsync path.
rsync -a --exclude=__pycache__/ "$REPO/compat_tool/tools/" "$FAKE/compat_tool/tools/"
: > "$FAKE/compat_tool/lepton"
: > "$FAKE/compat_tool/liblepton/apk_extractor/Makefile"
printf 'LEPTON_OUTPUT_DIR=%q\n' "$OUTPUT" > "$FAKE/.build-env"

NORMAL="$OUTPUT/rootfs"
BRIDGE="$OUTPUT/native-bridge-research/test-rootfs"
for src in "$NORMAL" "$BRIDGE"; do
    mkdir -p "$src/system/bin" "$src/vendor/lib64/hw"
    printf '#!/system/bin/sh\n' > "$src/system/bin/sh"
    chmod +x "$src/system/bin/sh"
    printf 'radeon-test-fixture\n' > "$src/vendor/lib64/hw/vulkan.radeon.so"
    printf 'ro.build.version.sdk=34\n' > "$src/system/build.prop"
done
printf 'ro.dalvik.vm.native.bridge=0\nro.product.cpu.abilist=x86_64\n' >> "$NORMAL/system/build.prop"
printf 'ro.dalvik.vm.native.bridge=libndk_translation.so\n' >> "$BRIDGE/system/build.prop"

# Check and execution dependencies are all local. Avoid compiling Rust in the test.
cat > "$BIN/cargo" <<'STUB'
#!/usr/bin/env bash
exit 0
STUB
cat > "$BIN/make" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == -C && "$3" == install-native ]]
mkdir -p "$2/bin"
printf '#!/bin/sh\nexit 0\n' > "$2/bin/apk-info-extractor"
chmod +x "$2/bin/apk-info-extractor"
STUB
chmod +x "$BIN/cargo" "$BIN/make"
export PATH="$BIN:$PATH"

run() { bash "$FAKE/image-14/scripts/internal/deploy-compat-x86_64.sh" "$@"; }
expect_fail() {
    if run "$@" > "$TMP/failure.log" 2>&1; then
        echo "FAIL: unexpectedly succeeded: $*" >&2
        exit 1
    fi
}

# Exercise the real build/validator offline with a host compiler standing in
# for AOSP Clang. Production still uses its Android target and pinned compiler.
mkdir -p "$OUTPUT/aosp/prebuilts/clang/host/linux-x86/clang-r510928/bin"
cat > "$OUTPUT/aosp/prebuilts/clang/host/linux-x86/clang-r510928/bin/clang" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == --target=x86_64-linux-android34 ]]
shift
exec cc -D__ANDROID__ "$@"
STUB
chmod +x "$OUTPUT/aosp/prebuilts/clang/host/linux-x86/clang-r510928/bin/clang"

# The original default remains selected when --rootfs-source is omitted.
run --check --stage-dir "$OUTPUT/standard-stage" > "$TMP/default.log"
grep -Fq "Source: $NORMAL" "$TMP/default.log"

# Alternate source can be checked without producing any files.
run --check --rootfs-source "$BRIDGE" --stage-dir "$OUTPUT/bridge-stage" > "$TMP/bridge.log"
grep -Fq "Source: $BRIDGE" "$TMP/bridge.log"
[[ ! -e "$OUTPUT/bridge-stage" ]]

# Safety: a stage folder is always required (nothing is ever staged inside the
# repository), no symlink rootfs, no nesting.
expect_fail --check
grep -Fq -- '--stage-dir is required' "$TMP/failure.log"
expect_fail --execute
[[ ! -e "$FAKE/compat_tool/images" ]]
expect_fail --check --rootfs-source "$BRIDGE"
expect_fail --check --stage-dir "$FAKE/inside-repo"
ln -s "$BRIDGE" "$OUTPUT/bridge-symlink"
expect_fail --check --rootfs-source "$OUTPUT/bridge-symlink" --stage-dir "$OUTPUT/bridge-stage"
expect_fail --check --rootfs-source "$BRIDGE" --stage-dir "$BRIDGE/nested-stage"

# Stage a real copy of the alternate source and confirm no source mutation.
run --execute --rootfs-source "$BRIDGE" --stage-dir "$OUTPUT/bridge-stage" > "$TMP/executed.log"
STAGED="$OUTPUT/bridge-stage/compat_tool/images/rootfs"
[[ -d "$STAGED" && ! -L "$STAGED" ]]
cmp "$BRIDGE/system/build.prop" "$STAGED/system/build.prop"
[[ -x "$OUTPUT/bridge-stage/compat_tool/liblepton/apk_extractor/bin/apk-info-extractor" ]]
[[ ! -e "$BRIDGE/nested-stage" ]]

# Existing stages are inspectable in check mode but cannot be overwritten.
run --check --rootfs-source "$BRIDGE" --stage-dir "$OUTPUT/bridge-stage" > /dev/null
expect_fail --execute --rootfs-source "$BRIDGE" --stage-dir "$OUTPUT/bridge-stage"
expect_fail --check --stage-dir "$OUTPUT/bridge-stage" # Default differs.
expect_fail --check --rootfs-source "$STAGED" --stage-dir "$OUTPUT/bridge-stage"

# Default execution still uses the standard rootfs and fresh separate stage.
run --execute --stage-dir "$OUTPUT/standard-stage" > /dev/null
"${PACKAGED_PYTHON:-python3}" -I -B "$REPO/tests/fixtures/check-packaged-host.py" "$OUTPUT/standard-stage" "$REPO"

cmp "$NORMAL/system/build.prop" "$OUTPUT/standard-stage/compat_tool/images/rootfs/system/build.prop"
base_shim="$OUTPUT/standard-stage/compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so"
bash "$REPO/compat_tool/liblepton/ndk_auxv/validate.sh" "$base_shim"
[[ -z "$(find "$OUTPUT/standard-stage/compat_tool/images/rootfs" -name liblepton_ndk_auxv.so -print)" ]]
# The shim is compiled straight into the stage; the checkout is not written.
[[ ! -e "$FAKE/compat_tool/liblepton/ndk_auxv/bin" ]]
# The VR bridge is in every stage by default, built for it and never copied from
# the checkout. A failed build makes no stage; leaving it out must be explicit.
vr="compat_tool/liblepton/openxr"
[[ -s "$OUTPUT/standard-stage/$vr/lepton-openxr-bridge" && -s "$OUTPUT/standard-stage/$vr/libopenxr_lepton_x86_64.so" ]]
mkdir -p "$FAKE/$vr"
echo stale > "$FAKE/$vr/stale-file"
BRIDGE_FAIL=1 expect_fail --check --stage-dir "$OUTPUT/vr-stage"
grep -Fq 'LEPTON_BUILD_VR=false' "$TMP/failure.log"
BRIDGE_FAIL=1 expect_fail --execute --stage-dir "$OUTPUT/vr-stage"
[[ ! -e "$OUTPUT/vr-stage" ]]
LEPTON_BUILD_VR=maybe expect_fail --check --stage-dir "$OUTPUT/vr-stage"
BRIDGE_FAIL=1 LEPTON_BUILD_VR=false run --execute --stage-dir "$OUTPUT/no-vr-stage" > "$TMP/no-vr.log"
grep -Fq 'will not run VR apps' "$TMP/no-vr.log"
[[ ! -e "$OUTPUT/no-vr-stage/$vr" ]]
run --execute --stage-dir "$OUTPUT/vr-stage" > /dev/null
[[ -s "$OUTPUT/vr-stage/$vr/lepton-openxr-bridge" && ! -e "$OUTPUT/vr-stage/$vr/stale-file" ]]
rm -r -- "$FAKE/$vr"
# Compiler failure cannot fall back to a stale binary or produce a stage, even
# when a valid-looking developer build is left in the checkout.
clang="$OUTPUT/aosp/prebuilts/clang/host/linux-x86/clang-r510928/bin/clang"
mkdir -p "$FAKE/compat_tool/liblepton/ndk_auxv/bin"
printf 'void stale(void) {}\n' | cc -x c -shared -nostdlib -fPIC -Wl,-soname,liblepton_ndk_auxv.so \
    -o "$FAKE/compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so" -
mv "$clang" "$clang.saved"
printf '#!/bin/sh\nexit 1\n' > "$clang"
chmod +x "$clang"
expect_fail --execute --stage-dir "$OUTPUT/failed-stage"
[[ ! -e "$OUTPUT/failed-stage" ]]
[[ -z "$(find "$OUTPUT" -maxdepth 1 -name '.lepton-deck-stage.*' -print)" ]]

[[ -f "$NORMAL/system/build.prop" && -f "$BRIDGE/system/build.prop" ]]

mv "$clang.saved" "$clang"

# --tv changes a copy of the same rootfs, with the code of lepton-customize tv.
cp "$REPO/image-14/scripts/internal/make-tv-image.py" "$FAKE/image-14/scripts/internal/"
expect_fail --check --tv --stage-dir "$OUTPUT/tv-stage"
grep -Fq 'Android TV image: Missing Android file' "$TMP/failure.log"
python3 -B "$REPO/tests/test-customize-tv.py" --write-image "$NORMAL"
(cd "$NORMAL" && find . -type f -print0 | sort -z | xargs -0 sha256sum) > "$TMP/before-tv"
for option in --with-gapps --with-widevine --with-ndk; do
    expect_fail --check --tv "$option" --stage-dir "$OUTPUT/tv-stage"
    grep -Fq -- '--tv cannot be combined' "$TMP/failure.log"
done
run --check --tv --stage-dir "$OUTPUT/tv-stage" > /dev/null
[[ ! -e "$OUTPUT/tv-stage" ]]
run --execute --tv --stage-dir "$OUTPUT/tv-stage" > /dev/null
tv_root="$OUTPUT/tv-stage/compat_tool/images/rootfs"
[[ -f "$tv_root/vendor/etc/permissions/tv_core_hardware.xml" && ! -e "$tv_root/vendor/etc/permissions/handheld_core_hardware.xml" ]]
grep -Eq '^key 1 +BACK$' "$tv_root/system/usr/keylayout/Generic.kl"
[[ -f "$tv_root/system/priv-app/TvProvider/TvProvider.apk" && ! -e "$tv_root/system/etc/lepton-tv" ]]
(cd "$tv_root" && sha256sum --quiet -c "$OUTPUT/tv-stage/compat_tool/provenance/tv/SHA256SUMS")
grep -Fq 'build scripts (--tv)' "$OUTPUT/tv-stage/compat_tool/provenance/tv/README.txt"
(cd "$NORMAL" && sha256sum --quiet -c "$TMP/before-tv")
[[ ! -e "$NORMAL/vendor/etc/permissions/tv_core_hardware.xml" ]]

# Opt-in NDK deployment invokes the real injector, never downloads a payload,
# and leaves the original native source untouched. Only the compiler is stubbed.
cp "$REPO/image-14/scripts/internal/inject-ndk-translation.sh" "$FAKE/image-14/scripts/internal/"
cat > "$NORMAL/system/build.prop" <<'PROPS'
ro.build.version.sdk=34
ro.product.cpu.abi=x86_64
ro.dalvik.vm.native.bridge=0
ro.system.product.cpu.abilist=x86_64
ro.system.product.cpu.abilist64=x86_64
ro.system.product.cpu.abilist32=
PROPS
mkdir -p "$NORMAL/vendor"
cat > "$NORMAL/vendor/build.prop" <<'PROPS'
ro.vendor.product.cpu.abilist=x86_64
ro.vendor.product.cpu.abilist64=x86_64
ro.vendor.product.cpu.abilist32=
PROPS
payload="$TMP/translator/payload"
mkdir -p "$payload/system/lib64/arm64" "$payload/system/bin/arm64" "$payload/system/etc"
for name in libndk_translation.so libndk_translation_exec_region.so libndk_translation_proxy_libEGL.so libndk_translation_proxy_libvulkan.so; do
    printf 'test-%s\n' "$name" > "$payload/system/lib64/$name"
done
for name in libc.so libnative_bridge_vdso.so; do printf 'test\n' > "$payload/system/lib64/arm64/$name"; done
for name in linker64 app_process64; do printf 'test\n' > "$payload/system/bin/arm64/$name"; done
printf 'test\n' > "$payload/system/etc/ld.config.arm64.txt"
for number in $(seq 1 50); do printf 'test\n' > "$payload/system/lib64/arm64/test-$number.so"; done
(cd "$payload" && find . -type f -print0 | sort -z | xargs -0 sha256sum) > "$TMP/translator/SHA256SUMS"
expect_fail --check --with-ndk --ndk-payload "$payload" # New stage required.
expect_fail --check --with-ndk --stage-dir "$OUTPUT/ndk-stage" # Payload required.
expect_fail --check --ndk-payload "$payload" --stage-dir "$OUTPUT/ndk-stage"
run --check --with-ndk --ndk-payload "$payload" --stage-dir "$OUTPUT/ndk-stage" > "$TMP/ndk-check.log"
[[ ! -e "$OUTPUT/ndk-stage" ]]
run --execute --with-ndk --ndk-payload "$payload" --stage-dir "$OUTPUT/ndk-stage" > "$TMP/ndk-execute.log"
ndk_root="$OUTPUT/ndk-stage/compat_tool/images/rootfs"
grep -qx 'ro.dalvik.vm.native.bridge=libndk_translation.so' "$ndk_root/system/build.prop"
grep -qx 'ro.ndk_translation.flags=accurate-sigsegv' "$ndk_root/system/build.prop"
grep -qx 'ro.dalvik.vm.native.bridge=0' "$NORMAL/system/build.prop"
[[ ! -e "$NORMAL/system/lib64/libndk_translation.so" ]]
[[ -s "$OUTPUT/ndk-stage/compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so" ]]
# The stale checkout binary planted above was not copied into this stage.
not_stale() { ! cmp -s "$FAKE/compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so" "$1"; }
not_stale "$OUTPUT/ndk-stage/compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so"
[[ -s "$OUTPUT/ndk-stage/compat_tool/ndk-provenance/NDK-INJECTION-REPORT.txt" ]]
expect_fail --execute --with-ndk --ndk-payload "$payload" --stage-dir "$OUTPUT/ndk-stage"
echo 'PASS: Default/alternate/TV/opt-in NDK staging, preflight, isolation and overwrite guards'
