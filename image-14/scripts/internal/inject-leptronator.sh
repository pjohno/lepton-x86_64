#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Inject a source-built Digitalis (Berberis) ARM64
# native bridge payload into a NEW copy of a Lepton Android 14 x86_64 rootfs.
# Modelled on image-14/scripts/internal/inject-ndk-translation.sh. Never edits
# the source rootfs, the payload, any image, sysbake, Podman or Steam install.
#
#   inject-leptronator.sh --check|--execute --rootfs DIR --payload PAYLOAD_ID_DIR --output NEW_DIR
#
# PAYLOAD_ID_DIR is a collect-leptronator-payload.sh output (payload/,
# SHA256SUMS, INVENTORY.txt, PROVENANCE.txt, licenses/). --execute creates
# NEW_DIR containing:
#   rootfs/                         independent rootfs with the bridge
#   LEPTRONATOR-INJECTION-REPORT.txt audit and provenance
#   payload-PROVENANCE.txt, payload-INVENTORY.txt, payload-SHA256SUMS
#   licenses/                       licence and notice texts of the payload
#
# Not injected, ever: Google NDK translation, ro.ndk_translation.*,
# berberis.rc, binfmt_misc registrations, program runners,
# ro.enable.native.bridge.exec, GApps, Widevine.
set -Eeuo pipefail
umask 022

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
info() { printf 'INFO: %s\n' "$*"; }
usage() { sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

mode=--check src='' pdir='' out=''
while (($#)); do
    case "$1" in
        --check|--execute) mode=$1; shift ;;
        --rootfs) src=${2:?}; shift 2 ;;
        --payload) pdir=${2:?}; shift 2 ;;
        --output) out=${2:?}; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1" ;;
    esac
done
[[ -n "$src" && -n "$pdir" && -n "$out" ]] || { usage >&2; fail 'Missing required argument'; }
for cmd in rsync sha256sum realpath python3 find grep cmp mktemp; do
    command -v "$cmd" >/dev/null || fail "Missing tool: $cmd"
done
src=$(realpath -e -- "$src") || fail 'Source rootfs does not exist'
pdir=$(realpath -e -- "$pdir") || fail 'Payload does not exist'
payload=$pdir/payload
manifest=$pdir/SHA256SUMS
out=$(realpath -m -- "$out")
parent=$(dirname -- "$out")
[[ -d "$src" && -d "$payload" && ! -L "$src" && ! -L "$payload" && -f "$manifest" ]] || fail 'Bad rootfs or payload layout'
[[ "$mode" == --check || -d "$parent" && ! -L "$parent" ]] || fail 'Output parent must exist and not be a symlink'
[[ "$out" != / && "$out" != "$HOME" && "$out" != "$src" && "$out" != "$pdir" ]] || fail 'Unsafe output directory'
[[ "$out" != "$src/"* && "$out" != "$pdir/"* && "$src" != "$out/"* && "$pdir" != "$out/"* ]] || fail 'Overlapping paths'
[[ ! -e "$out" && ! -L "$out" ]] || fail "Output already exists: $out"

# Source rootfs: a native x86_64 Lepton Android 14 rootfs with the bridge off.
[[ -f "$src/system/build.prop" && -f "$src/vendor/build.prop" && -x "$src/system/bin/sh" ]] || fail 'Not a complete Android rootfs'
[[ -f "$src/vendor/lib64/hw/vulkan.radeon.so" ]] || fail 'Lepton RADV Vulkan driver missing'
grep -qx 'ro.build.version.sdk=34' "$src/system/build.prop" || fail 'Expected Android 14/API 34'
grep -qx 'ro.product.cpu.abi=x86_64' "$src/system/build.prop" || fail 'Expected x86_64 rootfs'
[[ $(grep -c '^ro.dalvik.vm.native.bridge=0$' "$src/system/build.prop") -eq 1 ]] || fail 'Expected exactly one disabled native bridge property'
if grep -rqsE '^ro\.(ndk_translation\.|dalvik\.vm\.isa\.arm64=|enable\.native\.bridge\.exec)' \
        "$src/system/build.prop" "$src/vendor/build.prop" "$src/vendor/odm/etc/build.prop"; then
    fail 'Source rootfs already carries translator properties'
fi
[[ ! -e "$src/system/lib64/libndk_translation.so" && ! -e "$src/system/lib64/libberberis_arm64.so" \
   && ! -e "$src/system/lib64/arm64" && ! -e "$src/system/bin/arm64" ]] || fail 'Source rootfs already has an ARM64 bridge'
odm_prop=vendor/odm/etc/build.prop
props=(system/build.prop vendor/build.prop)
[[ -f "$src/$odm_prop" ]] && props+=("$odm_prop")

# Payload: checksums, allowlist, required files, no forbidden content.
[[ -z $(find "$payload" -type l -print -quit) ]] || fail 'Symlink in payload'
[[ -z $(find "$payload" ! -type f ! -type d -print -quit) ]] || fail 'Unexpected file type in payload'
for file in PROVENANCE.txt INVENTORY.txt SHA256SUMS; do
    [[ -s "$pdir/$file" && ! -L "$pdir/$file" ]] || fail "Missing payload metadata: $file"
done
python3 - "$manifest" "$payload" <<'PYMANIFEST'
import re
import sys
from pathlib import Path

manifest, payload = map(Path, sys.argv[1:])
declared = set()
for line in manifest.read_text().splitlines():
    match = re.fullmatch(r"[0-9a-f]{64}  (system/[a-zA-Z0-9_./+-]+)", line)
    if not match:
        raise SystemExit("Invalid payload checksum record")
    name = match[1]
    if name in declared:
        raise SystemExit(f"Duplicate payload checksum record: {name}")
    declared.add(name)
present = {path.relative_to(payload).as_posix() for path in payload.rglob("*") if path.is_file()}
if declared != present:
    raise SystemExit("Payload files differ from checksum manifest")
PYMANIFEST
(cd "$payload" && sha256sum --strict --quiet -c -- "$manifest") || fail 'Payload checksum verification failed'
expected=$(wc -l < "$manifest")
for rel in system/lib64/libberberis_arm64.so system/lib64/libberberis_exec_region.so \
           system/lib64/libberberis_proxy_libc.so system/lib64/libberberis_proxy_libm.so \
           system/bin/arm64/linker64 system/etc/ld.config.arm64.txt \
           system/lib64/arm64/libc.so system/lib64/arm64/libm.so system/lib64/arm64/libdl.so \
           system/lib64/arm64/ld-android.so system/lib64/arm64/libnative_bridge_vdso.so; do
    [[ -s "$payload/$rel" ]] || fail "Required payload file missing: $rel"
done
count=0
while IFS= read -r -d '' f; do
    rel=${f#"$payload"/}
    case "$rel" in
        system/lib64/libberberis_arm64.so|system/lib64/libberberis_exec_region.so|\
        system/lib64/libberberis_proxy_*.so|system/lib64/arm64/*|\
        system/bin/arm64/linker64|system/bin/arm64/app_process64|system/etc/ld.config.arm64.txt|\
        system/etc/cpuinfo.arm64.txt) ;;
        *) fail "Unexpected payload entry: $rel" ;;
    esac
    case "$rel" in *ndk_translation*|*berberis.rc|*binfmt_misc*|*program_runner*|system/lib64/arm64/libgui.so)
        fail "Forbidden payload entry: $rel" ;; esac
    [[ ! -e "$src/$rel" && ! -L "$src/$rel" ]] || fail "Would overwrite an existing Lepton file: $rel"
    ((count+=1))
done < <(find "$payload" -type f -print0)
[[ "$count" -eq "$expected" ]] || fail 'Payload changed during preflight'
info "Source rootfs: $src"
info "Payload: $pdir ($count verified files)"
info "New stage rootfs: $out/rootfs"
if [[ "$mode" == --check ]]; then
    echo 'PASS: Leptronator injection preflight succeeded (no files modified)'
    exit 0
fi

work=$(mktemp -d "$parent/.leptronator-inject.XXXXXXXX")
trap '[[ -z "${work:-}" ]] || rm -rf -- "$work"' EXIT
mkdir "$work/rootfs"
info 'Copying source rootfs...'
rsync -a --no-owner --no-group -- "$src/" "$work/rootfs/"
info 'Adding translator payload...'
rsync -a --no-owner --no-group -- "$payload/" "$work/rootfs/"
(cd "$work/rootfs" && sha256sum --strict --quiet -c -- "$manifest") || fail 'Staged payload checksum verification failed'
# Keep pre-existing directory modes; strip setuid/setgid on new directories.
python3 - "$src" "$work/rootfs" "$payload" <<'PY'
import os, stat, sys
from pathlib import Path
src, rootfs, payload = map(Path, sys.argv[1:])
for parent, dirs, _ in os.walk(payload):
    for rel in [Path(parent).relative_to(payload)] + [Path(parent, d).relative_to(payload) for d in dirs]:
        target, original = rootfs / rel, src / rel
        if original.is_dir() and not original.is_symlink():
            os.chmod(target, stat.S_IMODE(original.lstat().st_mode))
        elif target.is_dir() and not target.is_symlink():
            os.chmod(target, stat.S_IMODE(target.lstat().st_mode) & ~(stat.S_ISUID | stat.S_ISGID))
PY
# Executables in the guest bin dir must stay executable (linker64, app_process64).
chmod 0755 "$work/rootfs/system/bin/arm64/"*

# Build-time properties, exact-match edits in the copy only.
python3 - "$work/rootfs" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
abi = ("x86_64", "x86_64,arm64-v8a")
changes = {
    "system/build.prop": {
        "ro.dalvik.vm.native.bridge": ("0", "libberberis_arm64.so"),
        "ro.system.product.cpu.abilist": abi,
        "ro.system.product.cpu.abilist64": abi,
    },
    "vendor/build.prop": {
        "ro.vendor.product.cpu.abilist": abi,
        "ro.vendor.product.cpu.abilist64": abi,
    },
}
odm = "vendor/odm/etc/build.prop"
if (root / odm).is_file():
    changes[odm] = {"ro.odm.product.cpu.abilist": abi, "ro.odm.product.cpu.abilist64": abi}
for rel, props in changes.items():
    target = root / rel
    lines = target.read_text().splitlines(keepends=True)
    for key, (old, new) in props.items():
        hits = [i for i, l in enumerate(lines) if l.rstrip("\r\n") == f"{key}={old}"]
        if len(hits) != 1:
            raise SystemExit(f"Expected exactly one {key}={old} in {rel}")
        i = hits[0]
        lines[i] = f"{key}={new}\n"
        if key == "ro.dalvik.vm.native.bridge":
            # Upstream enable_arm64_to_x86_64.mk values, minus ro.enable.native.bridge.exec
            # (binfmt_misc/exec support is excluded).
            lines[i + 1:i + 1] = ["ro.dalvik.vm.isa.arm64=x86_64\n",
                                  "ro.berberis.flags=disable-ir-check\n"]
    target.write_text("".join(lines))
PY

# Verify: every pre-existing file except the property files is byte-identical,
# and the only additions are the payload files. This covers the AMD (RADV) and
# Intel (ANV/Iris) graphics drivers and every other platform library.
info 'Verifying the copy against the source (checksums)...'
rsync -rlcn --out-format='%n' -- "$src/" "$work/rootfs/" > "$work/.changed" || fail 'rsync comparison failed'
rsync -rlcn --out-format='%n' -- "$work/rootfs/" "$src/" > "$work/.reverse" || fail 'rsync comparison failed'
changed=$(grep -v '/$' "$work/.changed" || true)
expected_changed=$(printf '%s\n' "${props[@]}" | sort)
[[ "$(sort <<<"$changed")" == "$expected_changed" ]] || fail "Unexpected changes vs source: $(tr '\n' ' ' <<<"$changed")"
added=$(grep -v '/$' "$work/.reverse" | sort | comm -23 - <(printf '%s\n' "${props[@]}" | sort) || true)
rm -f -- "$work/.changed" "$work/.reverse"
[[ "$added" == "$(cut -c67- "$manifest" | sort)" ]] || fail 'Added files differ from the payload manifest'
cmp -s "$src/vendor/lib64/hw/vulkan.radeon.so" "$work/rootfs/vendor/lib64/hw/vulkan.radeon.so" || fail 'RADV changed'
if [[ -f "$src/vendor/lib64/hw/vulkan.intel.so" ]]; then
    cmp -s "$src/vendor/lib64/hw/vulkan.intel.so" "$work/rootfs/vendor/lib64/hw/vulkan.intel.so" || fail 'ANV changed'
fi
for rel in "${props[@]}"; do
    ! cmp -s "$src/$rel" "$work/rootfs/$rel" || fail "Expected $rel to change"
done
if grep -rqsE '^ro\.(ndk_translation\.|enable\.native\.bridge\.exec)' "${props[@]/#/$work/rootfs/}"; then
    fail 'Forbidden property present after injection'
fi

cp -- "$pdir/PROVENANCE.txt" "$work/payload-PROVENANCE.txt"
cp -- "$pdir/INVENTORY.txt" "$work/payload-INVENTORY.txt"
cp -- "$manifest" "$work/payload-SHA256SUMS"
for file in CXX_ABI_AUDIT.txt CXX_ABI_AUDIT.json; do
    if [[ -f "$pdir/$file" && ! -L "$pdir/$file" ]]; then
        install -m 644 -- "$pdir/$file" "$work/$file"
    fi
done
for file in LICENSE NOTICE TETO-NOTICE NBS-LICENSE NBS-NOTICE \
            LLVM-Apache-2.0-WITH-LLVM-exception.txt Arm-optimized-routines-MIT-OR-Apache-2.0-WITH-LLVM-exception.txt \
            MapLibre-Native-BSD-2-Clause.txt bionic-strtol-BSD-3-Clause.txt googletest-BSD-3-Clause.txt \
            MIT-leptronator-tools.txt zlib.txt; do
    path=$pdir/licenses/$file
    if [[ -e "$path" ]]; then
        [[ -f "$path" && ! -L "$path" ]] || fail "Unexpected license file: $path"
        install -D -m 644 -- "$path" "$work/licenses/$file"
    fi
done
# AOSP texts named in image-14/leptronator/payload-notices.txt and the
# per-file index written by the collector.
notices=$(dirname -- "$(realpath -e -- "${BASH_SOURCE[0]}")")/../../leptronator/payload-notices.txt
[[ -f "$notices" ]] || fail "Missing $notices"
mapfile -t aosp_texts < <(awk '!/^[[:space:]]*(#|$)/ && $2 != "-" { print $1 }' "$notices" | sort -u)
if [[ -e "$pdir/licenses/PAYLOAD-NOTICES.txt" ]]; then
    for file in PAYLOAD-NOTICES.txt "${aosp_texts[@]/#/aosp/}"; do
        path=$pdir/licenses/$file
        [[ -f "$path" && ! -L "$path" ]] || fail "Missing or unexpected license file: $path"
        install -D -m 644 -- "$path" "$work/licenses/$file"
    done
fi
{
    echo 'Experimental Lepton Android 14 rootfs with the Leptronator (Digitalis/Berberis) ARM64 native bridge'
    echo "Created: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "Source rootfs: $src"
    echo "Payload: $pdir ($count files, manifest sha256 $(sha256sum "$manifest" | cut -d' ' -f1))"
    echo 'Translator: /system/lib64/libberberis_arm64.so (NativeBridgeItf, Digitalis source build)'
    echo 'Properties: ro.dalvik.vm.native.bridge=libberberis_arm64.so, ro.dalvik.vm.isa.arm64=x86_64,'
    echo '            ro.berberis.flags=disable-ir-check (upstream default), ABI lists x86_64,arm64-v8a'
    echo "Property files edited: ${props[*]}"
    echo "Staged system/build.prop sha256 $(sha256sum "$work/rootfs/system/build.prop" | cut -d' ' -f1)"
    echo 'Not present: Google NDK translation, ro.ndk_translation.*, berberis.rc, binfmt_misc,'
    echo '             program runners, ro.enable.native.bridge.exec, GApps, Widevine'
    echo 'Verified: all other files byte-identical to the source (incl. GPU drivers); additions == payload'
    for rel in "${props[@]}"; do
        echo "Original $rel sha256 $(sha256sum "$src/$rel" | cut -d' ' -f1)"
    done
    echo 'Licences: licenses/ (per payload file: licenses/PAYLOAD-NOTICES.txt when present).'
    echo 'Translator licensing and provenance: payload-PROVENANCE.txt and Leptronator'"'"'s'
    echo '  leptronator/docs/PROVENANCE.md (Digitalis sources assessed as Apache-2.0).'
} > "$work/LEPTRONATOR-INJECTION-REPORT.txt"
[[ ! -e "$out" ]] || fail 'Destination appeared during preparation'
mv -T -- "$work" "$out"
work=''
echo "PASS: Injected rootfs at $out/rootfs"
echo "PASS: Report at $out/LEPTRONATOR-INJECTION-REPORT.txt"
