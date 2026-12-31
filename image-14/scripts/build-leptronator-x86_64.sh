#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the ARM64 native bridge in the prepared API-34 checkout.
set -Eeuo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
integration=$root/image-14/leptronator
lock=$integration/sources.lock
mode='' output=''
usage() {
    echo 'Usage: build-leptronator-x86_64.sh --check-sources|--check|--execute [--output NEW_DIR]'
    echo 'Uses the normal prepared AOSP checkout. Output defaults to WORKSPACE/leptronator-payload.'
    echo '--check-sources only proves that both pinned commits can be fetched (no checkout needed).'
    echo 'LEPTRONATOR_BT_SOURCE and LEPTRONATOR_NBS_SOURCE (environment or .build-env) may'
    echo 'replace the canonical HTTPS URLs, for example with SSH URLs. See BUILDING.md.'
}
fail() { echo "[FAIL] $*" >&2; exit 1; }
lock_value() {
    local value
    value=$(sed -n "s/^$1=//p" "$lock")
    [[ -n "$value" ]] || fail "Missing $1 in $lock"
    printf '%s\n' "$value"
}
while (($#)); do
    case "$1" in
        --check-sources|--check|--execute) [[ -z "$mode" ]] || fail 'Choose one mode'; mode=$1; shift ;;
        --output) output=${2:?--output requires a directory}; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown option: $1" ;;
    esac
done
[[ -n "$mode" ]] || { usage >&2; exit 2; }

source "${LEPTON_BUILD_CONFIG:-$root/.build-env}"
# Never wait for a credential prompt: fetch output goes to a log file, so a
# prompt would hang invisibly. Missing access must fail immediately.
# An empty GIT_ASKPASS also stops Git falling back to a desktop askpass
# dialog; credential helpers (for example gh) and SSH agents still work.
export GIT_TERMINAL_PROMPT=0 GIT_ASKPASS='' SSH_ASKPASS_REQUIRE=never
bt_rev=$(lock_value LEPTRONATOR_REV)
nbs_rev=$(lock_value NBS_REV)
bt_url=$(lock_value LEPTRONATOR_URL)
nbs_url=$(lock_value NBS_URL)
bt_source=${LEPTRONATOR_BT_SOURCE:-$bt_url}
nbs_source=${LEPTRONATOR_NBS_SOURCE:-$nbs_url}

# Fetch exactly the pinned commit into a throwaway repository. This proves
# access and that the pin exists upstream before hours of Android compilation.
check_sources() {
    local name source revision
    sources_probe=$(mktemp -d "${TMPDIR:-/tmp}/leptronator-sources.XXXXXXXX")
    # Callers exit right after this check, so EXIT also covers fail().
    trap 'rm -rf -- "$sources_probe"' EXIT
    while read -r name source revision; do
        git init -q --bare "$sources_probe/$name"
        if ! git -C "$sources_probe/$name" -c gc.auto=0 fetch -q --depth=1 --no-tags -- "$source" "$revision" 2>"$sources_probe/$name.err"; then
            sed 's/^/    /' "$sources_probe/$name.err" >&2
            fail "Cannot fetch pinned $name $revision from $source. Check network access, and, while the repositories are private, GitHub read access for this account (see BUILDING.md, \"Translator sources\")."
        fi
        printf '[PASS] Pinned %s source reachable: %s %s\n' "$name" "$source" "$revision"
    done <<EOF
leptronator $bt_source $bt_rev
native_bridge_support $nbs_source $nbs_rev
EOF
}
if [[ "$mode" == --check-sources ]]; then
    check_sources
    exit 0
fi

source "$root/image-14/scripts/lib/workspace.sh"
lepton_workspace
lepton_source_cache_mount || { echo 'Invalid LEPTON_SOURCE_OBJECT_CACHE' >&2; exit 1; }
tree=$LEPTON_AOSP_DIR
state=$tree/.lepton-clean14-state
builder=${LEPTON_BUILD_CONTAINER:-lepton-builder-ubuntu26:latest}
jobs=${LEPTON_BUILD_JOBS:?}
output=$(lepton_output_path "${output:-${LEPTON_LEPTRONATOR_PAYLOAD:-$LEPTON_WORKSPACE/leptronator-payload}}")
lepton_output_outside "$output" "$root" "$tree" "$LEPTON_LOG_DIR" "$LEPTON_GOOGLE_INPUTS_DIR" || fail 'Unsafe payload path'
[[ "$jobs" =~ ^[1-9][0-9]*$ ]] || fail 'Invalid LEPTON_BUILD_JOBS'
[[ ! -e "$output" && ! -L "$output" ]] || fail "Payload destination already exists: $output"
[[ -O "$tree" && -f "$tree/.lepton-clean14-owner" && ! -e "$tree/.leptronator-experiment-copy" ]] ||
    fail 'Use a prepared, owned Lepton checkout'
for checkpoint in sync vendor patches; do
    [[ -f "$state/$checkpoint.done" ]] || fail "Preparation incomplete: $checkpoint"
done
for marker in reset.started patches.started add-projects.started build.running; do
    [[ ! -e "$state/$marker" ]] || fail "Preparation or image build interrupted: $marker"
done
manifest=$(lock_value AOSP_MANIFEST)
[[ "$(git -C "$tree/.repo/manifests" rev-parse HEAD)" == "$manifest" ]] ||
    fail "Leptronator requires the Android manifest at $manifest"
[[ -x "$tree/prebuilts/clang/host/linux-x86/$(lock_value TOOLCHAIN)/bin/clang" ]] ||
    fail 'Pinned Clang prebuilt missing'
[[ "$builder" == lepton-builder-ubuntu26:latest ]] || fail 'Use the Ubuntu 26 Lepton builder'
podman image exists "$builder" || fail "Missing builder: $builder"
bt=frameworks/libs/binary_translation
nbs=frameworks/libs/native_bridge_support
for project in "$bt" "$nbs"; do
    [[ -e "$tree/$project/.git" && -z "$(git -C "$tree/$project" status --porcelain)" ]] ||
        fail "Expected a clean Git worktree at $project"
done
if [[ "$mode" == --check ]]; then
    if [[ "$(git -C "$tree/$bt" rev-parse HEAD)" == "$bt_rev" &&
          "$(git -C "$tree/$nbs" rev-parse HEAD)" == "$nbs_rev" ]]; then
        echo '[PASS] Pinned translator sources already checked out'
    else
        check_sources
    fi
    printf '[PASS] Prepared Android checkout and builder for %s\n' "$output"
    exit 0
fi

exec {build_lock}>"$state/images.lock"
flock -n "$build_lock" || fail 'Another Lepton Android build is using this checkout'
python3 "$root/image-14/scripts/internal/check-active-compilation.py"
mkdir -p -- "$LEPTON_LOG_DIR"
log=$(mktemp "$LEPTON_LOG_DIR/leptronator.XXXXXXXX.log")
echo "[INFO] Building pinned ARM64 translator. Log: $log"

pin() {
    local project=$1 source=$2 revision=$3
    [[ "$revision" =~ ^[0-9a-f]{40}$ ]] || fail "Invalid source pin for $project"
    [[ -z "$(git -C "$tree/$project" status --porcelain)" ]] || fail "Local edits in $project"
    local -a git_args=(-C "$tree/$project" -c gc.auto=0 -c maintenance.auto=false)
    if [[ "$(git "${git_args[@]}" rev-parse HEAD)" != "$revision" ]]; then
        git "${git_args[@]}" fetch --no-tags -- "$source" "$revision"
        git "${git_args[@]}" checkout --detach "$revision"
    fi
    [[ "$(git "${git_args[@]}" rev-parse HEAD)" == "$revision" ]] || fail "Wrong revision in $project"
    echo "$project $revision"
}

# Subshells keep pin's own failure inside the log and report it here.
# pin ends by verifying HEAD, so a failed fetch cannot pass unnoticed.
(pin "$bt" "$bt_source" "$bt_rev") >> "$log" 2>&1 || fail "Could not check out pinned Leptronator; see $log"
(pin "$nbs" "$nbs_source" "$nbs_rev") >> "$log" 2>&1 || fail "Could not check out pinned native_bridge_support; see $log"

source "$root/image-14/scripts/lib/leptronator-product.sh"
lepton_install_translator_product "$integration/product" "$tree/device/waydroid/waydroid" ||
    fail 'Could not install the pinned translator product'
bash "$tree/$bt/leptronator/cxx18/update-links.sh" --check >> "$log" 2>&1
# libEGL patch 0010 hides the GL extensions whose functions the translator
# cannot forward; the list must match these pins before hours of compilation.
python3 "$integration/gl_extension_coverage.py" --tree "$tree" \
    --patch "$root/image-14/patches/0010-egl-hide-untranslatable-gl-extensions.patch" >> "$log" 2>&1 ||
    fail "Patch 0010's hidden GL extensions do not match the pinned translator; see $log"
toolchain_id=$(podman image inspect "$builder" --format '{{.Id}}')
mkdir -p "$tree/.leptronator-state"
{
    echo "mode=production"
    echo "leptronator=$bt_url $bt_rev"
    echo "native_bridge_support=$nbs_url $nbs_rev"
    echo "aosp_manifest=$manifest"
    echo "builder=$toolchain_id"
    echo "lock_sha256=$(sha256sum "$lock" | cut -d' ' -f1) teto=$(lock_value TETO_PATCHES)"
} > "$tree/.leptronator-state/setup.txt"

mapfile -t targets < <(sed '/^[[:space:]]*\(#\|$\)/d' "$integration/build-targets.txt")
[[ ${#targets[@]} -gt 0 ]] || fail 'Translator target list is empty'
# The collector takes every guest library installed under this product, so
# files installed by an earlier build (for example a module that a new pin no
# longer builds) must not survive. Remove only the translator product's
# installed system tree; Ninja reinstalls the current outputs from its
# intermediates. The Lepton image product (lepton_x86_64) is never touched.
translator_installed="$tree/out/target/product/leptronator_x86_64/system"
[[ ! -L "$tree/out" && ! -L "$tree/out/target" && ! -L "$tree/out/target/product" &&
   ! -L "${translator_installed%/system}" && ! -L "$translator_installed" ]] ||
    fail 'Unexpected symbolic link in the translator product output path'
rm -rf -- "$translator_installed"
# The compile writes only to the log. Report its progress (and stalls) here
# once a minute; the follower stops when this script exits, whatever the result.
python3 -I -B "$root/image-14/scripts/internal/build-progress.py" follow --label 'Translator build' --log "$log" &
follower=$!
trap 'kill "$follower" 2>/dev/null || true' EXIT
podman run --rm -i --network=none --userns=keep-id --group-add keep-groups \
    --security-opt=label=disable --hostname=lepton-build \
    -e BUILD_USERNAME=lepton -e BUILD_HOSTNAME=lepton-build \
    -e LUNCH="$(lock_value LUNCH)" -e JOBS="$jobs" \
    "${LEPTON_SOURCE_CACHE_MOUNT[@]}" -v "$tree:/workspace/output:rw" -w /workspace/output \
    "$builder" /bin/bash -s -- berberis_arm64_host_tests "${targets[@]}" >> "$log" 2>&1 <<'INNER' || fail "Translator compilation failed; see $log"
set -eo pipefail
source build/envsetup.sh >/dev/null
lunch "$LUNCH"
m -j"$JOBS" "$@"
INNER
kill "$follower" 2>/dev/null || true
wait "$follower" 2>/dev/null || true
trap - EXIT
[[ -d "$translator_installed" ]] || fail "Translator compilation installed nothing; see $log"
parent=$(dirname -- "$output")
mkdir -p -- "$parent"
work=$(mktemp -d "$parent/.leptronator-build.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
candidate="$work/${output##*/}"
bash "$root/image-14/scripts/internal/collect-leptronator-payload.sh" --tree "$tree" --output "$candidate"
# Use the pinned toolchain's readelf: hosts need not have LLVM installed.
python3 "$integration/cxx_abi_audit.py" --payload "$candidate/payload" --json "$candidate/CXX_ABI_AUDIT.json" \
    --readelf "$tree/prebuilts/clang/host/linux-x86/$(lock_value TOOLCHAIN)/bin/llvm-readelf" \
    > "$candidate/CXX_ABI_AUDIT.txt" || { cat -- "$candidate/CXX_ABI_AUDIT.txt" >&2; fail 'C++ ABI audit failed'; }
mv -T --no-clobber -- "$candidate" "$output"
[[ ! -e "$candidate" ]] || fail "Payload destination appeared during build: $output"
echo "[PASS] ARM64 payload built and audited: $output"
