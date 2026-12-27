#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reuse the owned checkout; isolate all packaged outputs under a NEW test dir.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
MODE=''; ID=''; OUTPUT=''; BUNDLE_ARGS=(); CAPABILITY_ARGS=(); SYSBAKE_RENDERING=software; BUILD_TRANSLATOR=true; TV=false
usage() {
    cat <<'HELP'
Usage: bash image-14/scripts/build-incremental-bundle-x86_64.sh --check|--execute --bundle-id ID --output-dir NEW_DIR [bundle options]

Reuses the prepared AOSP checkout and updates aosp/out/ incrementally.
Creates NEW_DIR/{images,rootfs,leptronator-payload,stage,bundles}; refuses existing output paths.
Never resets sources, runs installclean, replaces previous packaged artifacts,
transfers files or installs a tool. --check changes nothing.

Bundle options are forwarded unchanged to make-deck-bundle-x86_64.sh:
  --leptronator-payload DIR   Reuse a verified ARM64 payload
  --native-only               Build a native x86_64 comparison bundle
  --with-ndk [--ndk-payload DIR] --with-gapps [--google-images DIR]
  --tv                        Android TV bundle (not with --with-*)
  --with-widevine --services-jar FILE --tool-id ID --tool-name NAME
  --from-stage DIR | --adb-zip FILE
  --sysbake-rendering software|amd|intel --sysbake-timeout SECONDS
Google/NDK inputs stay opt-in. A fresh sysbake is always generated.
HELP
}
fail() { echo "[FAIL] $*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --check|--execute) [[ -z "$MODE" ]] || fail 'Choose one mode'; MODE="$1"; shift ;;
        --bundle-id) ID="${2:?}"; shift 2 ;;
        --output-dir) OUTPUT="${2:?}"; shift 2 ;;
        --native-only) BUILD_TRANSLATOR=false; BUNDLE_ARGS+=("$1"); shift ;;
        --with-ndk) BUILD_TRANSLATOR=false; BUNDLE_ARGS+=("$1"); CAPABILITY_ARGS+=("$1"); shift ;;
        --with-gapps|--with-widevine) BUNDLE_ARGS+=("$1"); CAPABILITY_ARGS+=("$1"); shift ;;
        --tv) TV=true; BUNDLE_ARGS+=("$1"); shift ;;
        --leptronator-payload) BUILD_TRANSLATOR=false; BUNDLE_ARGS+=("$1" "${2:?}"); shift 2 ;;
        --ndk-payload|--google-images|--services-jar|--tool-id|--tool-name|--from-stage|--adb-zip|--sysbake-rendering|--sysbake-timeout)
            [[ "$1" != --sysbake-rendering ]] || SYSBAKE_RENDERING="${2:?}"
            BUNDLE_ARGS+=("$1" "${2:?}"); shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "Unknown option: $1" ;;
    esac
done
[[ -n "$MODE" && -n "$OUTPUT" && "$ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && ${#ID} -le 64 ]] || { usage >&2; exit 2; }
[[ "$TV" == false || ${#CAPABILITY_ARGS[@]} -eq 0 ]] || fail '--tv cannot be combined with --with-gapps, --with-widevine or --with-ndk'
source "${LEPTON_BUILD_CONFIG:-$ROOT/.build-env}"
source "$SCRIPT_DIR/lib/workspace.sh"
lepton_workspace
OUTPUT="$(lepton_output_path "$OUTPUT")"
[[ ! -e "$OUTPUT" && ! -L "$OUTPUT" ]] || fail "Output directory already exists: $OUTPUT"
lepton_output_outside "$OUTPUT" "$ROOT" "$LEPTON_AOSP_DIR" "$LEPTON_IMAGES_DIR" "$LEPTON_ROOTFS_DIR" "$LEPTON_STAGES_DIR" "$LEPTON_DECK_BUNDLE_DIR" "$LEPTON_LOG_DIR" "$LEPTON_GOOGLE_INPUTS_DIR" || fail 'Unsafe output directory'
# This wrapper promises a complete bundle, so reject missing sysbake/kernel
# capabilities before starting incremental Android compilation as well.
python3 "$SCRIPT_DIR/internal/check-host-capabilities.py" --workflow complete \
    --workspace "$LEPTON_WORKSPACE" --rendering "$SYSBAKE_RENDERING" \
    --jobs "${LEPTON_BUILD_JOBS:-1}" --min-free-gib "${LEPTON_MIN_FREE_GIB:-0}" "${CAPABILITY_ARGS[@]}" || fail 'Complete bundle host capabilities failed; no compilation started'
# Image preflight is read-only and checks the exact hwcomposer/source content.
bash "$SCRIPT_DIR/build-images-x86_64.sh" --check --images-dir "$OUTPUT/images" --rootfs-dir "$OUTPUT/rootfs"
if [[ "$BUILD_TRANSLATOR" == true ]]; then
    bash "$SCRIPT_DIR/build-leptronator-x86_64.sh" --check --output "$OUTPUT/leptronator-payload"
fi
if [[ "$MODE" == --check ]]; then
    # The new rootfs does not exist yet. Validate the forwarded option syntax
    # and inputs during the ordinary bundle preflight after compilation.
    echo '[PASS] Incremental image/output preflight passed; bundle input checks run after the new rootfs exists'
    exit 0
fi
bash "$SCRIPT_DIR/build-images-x86_64.sh" --execute --images-dir "$OUTPUT/images" --rootfs-dir "$OUTPUT/rootfs"
if [[ "$BUILD_TRANSLATOR" == true ]]; then
    bash "$SCRIPT_DIR/build-leptronator-x86_64.sh" --execute --output "$OUTPUT/leptronator-payload"
    BUNDLE_ARGS+=(--leptronator-payload "$OUTPUT/leptronator-payload")
fi
bash "$SCRIPT_DIR/make-deck-bundle-x86_64.sh" --execute --bundle-id "$ID" \
    --rootfs-source "$OUTPUT/rootfs" --stage-dir "$OUTPUT/stage" --bundle-dir "$OUTPUT/bundles" "${BUNDLE_ARGS[@]}"
