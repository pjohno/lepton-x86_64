#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Collect a checksummed native bridge from a completed Android module build.
# Usage: collect-leptronator-payload.sh --tree CHECKOUT --output NEW_DIR
# A setup record and completed product output are required.
#
# Allowlist (only these may enter a payload):
#   system/lib64/libberberis_arm64.so, libberberis_exec_region.so,
#   system/lib64/libberberis_proxy_<lib>.so,
#   system/lib64/arm64/** (guest libraries), system/bin/arm64/{linker64,app_process64},
#   system/etc/ld.config.arm64.txt, system/etc/cpuinfo.arm64.txt
# Never included: berberis.rc, binfmt_misc/*, berberis_program_runner*,
#   ro.enable.native.bridge.exec, Google NDK translation files.
# A modified guest library (one with a host proxy) is included only together
# with its libberberis_proxy_<lib>.so; one without its proxy is left out and
# reported, never shipped half-wired.
set -Eeuo pipefail
# Manifest and inventory order must not depend on the builder's locale:
# en_GB and C collation order libEGL and libandroid differently, which
# changes the SHA256SUMS hash of byte-identical payloads.
export LC_ALL=C

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
info() { printf 'INFO: %s\n' "$*"; }
tree='' dest='' teto='' teto_notice=''
while (($#)); do
    case "$1" in
        --tree) tree=${2:?}; shift 2 ;;
        --output) dest=${2:?}; shift 2 ;;
        --teto-patches) teto=${2:?}; shift 2 ;;
        --teto-notice) teto_notice=${2:?}; shift 2 ;;
        *) fail "Unknown option $1" ;;
    esac
done
[[ -n "$tree" && -n "$dest" ]] || fail 'Specify --tree CHECKOUT and --output NEW_DIR'
source "$ROOT/scripts/lib/workspace.sh"
TREE=$(realpath -e -- "$tree")
dest=$(lepton_output_path "$dest")
lepton_output_outside "$dest" "$ROOT" "$TREE" || fail 'Unsafe payload directory'
[[ ! -e "$dest" && ! -L "$dest" ]] || fail "Payload already exists: $dest"
id=${dest##*/}
PRODUCT_OUT=$TREE/out/target/product/leptronator_x86_64
READELF=$TREE/prebuilts/clang/host/linux-x86/clang-r510928/bin/llvm-readelf
setup=$TREE/.leptronator-state/setup.txt
[[ -f "$setup" && -d "$PRODUCT_OUT/system" ]] || fail 'No prepared Leptronator product output'
if [[ -z "$teto" ]]; then
    teto=$(sed -n 's/^lock_sha256=[^ ]* teto=//p' "$setup")
    teto=${teto:-none}
fi
if [[ -z "$teto_notice" && "$teto" != none ]]; then
    teto_notice="$ROOT/leptronator/TETO-NOTICE"
fi
# Modified guest libraries and their host proxies (native_bridge_support.mk).
MODIFIED=(libaaudio libamidi libandroid libandroid_runtime libbinder_ndk libc libcamera2ndk libEGL
          libGLESv1_CM libGLESv2 libGLESv3 libjnigraphics libmediandk libnativehelper libnativewindow
          libneuralnetworks libOpenMAXAL libOpenSLES libvulkan libwebviewchromium_plat_support libm)
# Guest libraries never shipped. libgui.so is Digitalis's libgui_digitalis_guest_stub:
# android::Surface::hook_perform/hook_query return 0 without doing anything
# (a false-success stub for apps that link private libgui), so it is excluded.
REVIEW_EXCLUDED=(libgui.so)
# Host libraries Lepton's Android 14 rootfs does not ship: their proxies could
# never load, so proxy and guest library are both left out (no stubs).
#   libneuralnetworks: no com.android.neuralnetworks APEX / libneuralnetworks.so
UNSUPPORTED_ON_LEPTON=(libneuralnetworks)

mkdir -p -- "$(dirname -- "$dest")"
work=$(mktemp -d "$(dirname -- "$dest")/.collect.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
p=$work/payload
excluded=$work/excluded.txt
: > "$excluded"

add() {  # rel
    install -D -m 0644 -- "$PRODUCT_OUT/$1" "$p/$1"
}

# Host side.
for f in libberberis_arm64.so libberberis_exec_region.so; do
    [[ -f "$PRODUCT_OUT/system/lib64/$f" ]] || fail "Required host file not built: system/lib64/$f"
    add "system/lib64/$f"
done
declare -A have_proxy=()
for lib in "${MODIFIED[@]}"; do
    rel=system/lib64/libberberis_proxy_$lib.so
    if printf '%s\n' "${UNSUPPORTED_ON_LEPTON[@]}" | grep -qx -- "$lib"; then
        echo "unsupported-on-lepton $rel (host $lib.so absent from the rootfs)" >> "$excluded"
    elif [[ -f "$PRODUCT_OUT/$rel" ]]; then add "$rel"; have_proxy[$lib]=1
    else echo "proxy-not-built $rel" >> "$excluded"; fi
done

# Guest side.
[[ -f "$PRODUCT_OUT/system/bin/arm64/linker64" ]] || fail 'Guest linker64 not built'
add system/bin/arm64/linker64
[[ -f "$PRODUCT_OUT/system/bin/arm64/app_process64" ]] && add system/bin/arm64/app_process64
[[ -f "$PRODUCT_OUT/system/etc/ld.config.arm64.txt" ]] || fail 'ld.config.arm64.txt not built'
add system/etc/ld.config.arm64.txt
# Generated from Leptronator's guest CPU model (leptronator/cpuinfo); older
# translator revisions do not build it.
if [[ -f "$PRODUCT_OUT/system/etc/cpuinfo.arm64.txt" ]]; then
    add system/etc/cpuinfo.arm64.txt
else
    echo "not-built system/etc/cpuinfo.arm64.txt (translator revision predates it)" >> "$excluded"
fi
while IFS= read -r -d '' f; do
    rel=${f#"$PRODUCT_OUT"/}
    base=$(basename -- "$rel" .so)
    if printf '%s\n' "${REVIEW_EXCLUDED[@]}" | grep -qx -- "$(basename -- "$rel")"; then
        echo "review-excluded $rel" >> "$excluded"; continue
    fi
    if printf '%s\n' "${MODIFIED[@]}" | grep -qx -- "$base" && [[ -z "${have_proxy[$base]:-}" ]]; then
        echo "guest-without-proxy $rel" >> "$excluded"; continue
    fi
    add "$rel"
done < <(find "$PRODUCT_OUT/system/lib64/arm64" -type f -print0 | sort -z)

# Nothing outside the allowlist, and nothing from the exclusion list.
while IFS= read -r -d '' f; do
    rel=${f#"$p"/}
    case "$rel" in
        system/lib64/libberberis_arm64.so|system/lib64/libberberis_exec_region.so|\
        system/lib64/libberberis_proxy_*.so|system/lib64/arm64/*|\
        system/bin/arm64/linker64|system/bin/arm64/app_process64|system/etc/ld.config.arm64.txt|\
        system/etc/cpuinfo.arm64.txt) ;;
        *) fail "Outside allowlist: $rel" ;;
    esac
    case "$rel" in *berberis.rc|*binfmt_misc*|*program_runner*|*ndk_translation*) fail "Forbidden: $rel" ;; esac
done < <(find "$p" -type f -print0)

(cd "$p" && find . -type f -printf '%P\0' | sort -z | xargs -0 sha256sum) > "$work/SHA256SUMS"

{
    echo "Leptronator payload $id"
    echo "Files: $(wc -l < "$work/SHA256SUMS")"
    echo
    echo '== Included (size, ELF machine, NEEDED)'
    while read -r _ rel; do
        f=$p/$rel
        mach=$("$READELF" -h "$f" 2>/dev/null | awk -F: '/Machine/{gsub(/^ +/,"",$2);print $2}' || true)
        needed=$("$READELF" -d "$f" 2>/dev/null | sed -n 's/.*(NEEDED).*\[\(.*\)\]/\1/p' | tr '\n' ' ' || true)
        printf '%s  %s  [%s]  %s\n' "$rel" "$(stat -c %s "$f")" "${mach:-data}" "$needed"
    done < "$work/SHA256SUMS"
    echo
    echo '== Left out'
    if [[ -s "$excluded" ]]; then cat "$excluded"; else echo none; fi
} > "$work/INVENTORY.txt"

{
    echo "Payload: $id"
    echo "Collected: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "Product: aosp_leptronator_x86_64 ($TREE)"
    echo "Lepton commit: $(git -C "$ROOT" rev-parse HEAD)$(git -C "$ROOT" diff --quiet HEAD -- . || echo ' (+uncommitted leptronator changes)')"
    echo "Source setup:"; sed 's/^/  /' "$setup"
    for path in frameworks/libs/binary_translation frameworks/libs/native_bridge_support; do
        echo "$path HEAD $(git -C "$TREE/$path" rev-parse HEAD), $(git -C "$TREE/$path" status --porcelain | wc -l) uncommitted paths"
    done
    echo "Teto source patches: $teto"
    echo "C++ runtime: Route A, static libc++ 18 (clang-r510928 android_libc++/platform_noexcept/x86_64)"
    echo "Toolchain: clang-r510928"
    echo "Licence: Leptronator and native_bridge_support are Apache-2.0 (licenses/LICENSE, NOTICE,"
    echo "  NBS-LICENSE, NBS-NOTICE). The Digitalis sources are treated as Apache-2.0 under the"
    echo "  maintainer's assessment in Leptronator's leptronator/docs/PROVENANCE.md; 27 files added"
    echo "  by Digitalis carry no licence header. Teto changes: licenses/TETO-NOTICE."
    echo "  Third-party and AOSP texts per payload file: licenses/PAYLOAD-NOTICES.txt."
} > "$work/PROVENANCE.txt"

translator=$TREE/frameworks/libs/binary_translation
if [[ -f "$translator/LICENSE" && -f "$translator/NOTICE" ]]; then
    mkdir "$work/licenses"
    cp -- "$translator/LICENSE" "$translator/NOTICE" "$work/licenses/"
fi
if [[ -d "$translator/LICENSES" ]]; then
    cp -a -- "$translator/LICENSES/." "$work/licenses/"
fi
native_bridge_support=$TREE/frameworks/libs/native_bridge_support
for file in LICENSE NOTICE; do
    if [[ -f "$native_bridge_support/$file" ]]; then
        install -D -m 644 -- "$native_bridge_support/$file" "$work/licenses/NBS-$file"
    fi
done
if [[ -n "$teto_notice" ]]; then
    mkdir -p "$work/licenses"
    install -m 644 -- "$teto_notice" "$work/licenses/TETO-NOTICE"
fi

# Every payload file needs its licence and notice texts. The table names them
# per file; AOSP texts come from the prepared checkout the payload was built in.
notices=$ROOT/leptronator/payload-notices.txt
[[ -f "$notices" ]] || fail "Missing $notices"
mkdir -p "$work/licenses/aosp"
mapfile -t files < <(cut -c67- "$work/SHA256SUMS")
declare -A texts_for=() source_of=()
set -f
while read -r name source patterns; do
    [[ -z "$name" || "$name" == \#* ]] && continue
    [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9._+-]*$ && -n "$source" && -n "$patterns" ]] ||
        fail "Invalid line in payload-notices.txt: $name $source"
    if [[ "$source" == - ]]; then
        text=$name
    else
        text=aosp/$name
        [[ "$source" != /* && "$source" != *..* && -f "$TREE/$source" && ! -L "$TREE/$source" ]] ||
            fail "Missing notice in the Android checkout: $source"
        [[ -z "${source_of[$name]:-}" || "${source_of[$name]}" == "$source" ]] ||
            fail "Notice $name has two sources"
        source_of[$name]=$source
        [[ -e "$work/licenses/$text" ]] || install -m 644 -- "$TREE/$source" "$work/licenses/$text"
    fi
    [[ -f "$work/licenses/$text" && ! -L "$work/licenses/$text" ]] || fail "Missing licence text: licenses/$text"
    matched=false
    for rel in "${files[@]}"; do
        for pattern in $patterns; do
            # shellcheck disable=SC2053 # pattern match intended
            if [[ "$rel" == $pattern ]]; then
                [[ " ${texts_for[$rel]:-} " == *" $text "* ]] || texts_for[$rel]+=" $text"
                matched=true
            fi
        done
    done
    [[ "$matched" == true ]] || fail "payload-notices.txt line matches no payload file: $name $patterns"
done < "$notices"
set +f
{
    echo "Licence and notice texts for each file of payload $id"
    echo "Paths are relative to this licenses/ directory. aosp/ texts are copied"
    echo "from the Android checkout ($(sed -n 's/^AOSP_BASE=//p' "$ROOT/leptronator/sources.lock")):"
    for name in $(printf '%s\n' "${!source_of[@]}" | sort); do
        echo "  aosp/$name <- ${source_of[$name]}"
    done
    echo
    for rel in "${files[@]}"; do
        [[ -n "${texts_for[$rel]:-}" ]] || fail "No licence text for payload file $rel"
        echo "$rel:${texts_for[$rel]}"
    done
} > "$work/licenses/PAYLOAD-NOTICES.txt"

rm -- "$excluded"
mv -T --no-clobber -- "$work" "$dest"
[[ ! -e "$work" ]] || fail "Payload destination appeared during collection: $dest"
info "Payload: $dest ($(wc -l < "$dest/SHA256SUMS") files)"
sed -n '/== Left out/,$p' "$dest/INVENTORY.txt"
