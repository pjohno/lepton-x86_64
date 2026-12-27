#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# One command from an already packaged Android 14 rootfs to an installable
# Steam Deck bundle: stage -> Deck tools -> isolated sysbake -> package
# (-> optional transfer). Every step is an existing, separately testable script.
# Never modifies an existing stage, bundle or Steam installation.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT="$(cd -- "$SCRIPT_DIR/../.." && pwd -P)"
CONFIG="${LEPTON_BUILD_CONFIG:-$ROOT/.build-env}"
MODE=''
BUNDLE_ID=''
STAGE=''
BUNDLE_DIR=''
DECK_IP=''
SYSBAKE_RENDERING=software
SYSBAKE_TIMEOUT=600
DEPLOY_ARGS=()
NATIVE_ONLY=false
WITH_NDK=false
LEPTRONATOR_PAYLOAD=''
PROVISION_ARGS=()
BUNDLE_ARGS=()
CAPABILITY_ARGS=()
TV=false; PREFIX=lepton-x86_64-; TV_STAGE=''; TV_OPTION=''

usage() {
    cat <<'HELP'
Usage: bash image-14/scripts/make-deck-bundle-x86_64.sh --check|--execute --bundle-id ID [options]

Builds a Steam Deck bundle from the workspace's packaged rootfs (rootfs/,
made by build-images-x86_64.sh), or --rootfs-source DIR.
Use build-incremental-bundle-x86_64.sh for an already prepared checkout with
isolated image/rootfs/stage/bundle outputs. Use image-14/do_build_x86_64.sh
for a fresh Android checkout.

Options:
  --stage-dir DIR             New stage (default: workspace stages/ID, or
                              stages/tv-ID with --tv)
  --bundle-dir DIR            Archive directory (default: workspace bundles/)
  --rootfs-source DIR         Alternative packaged Android 14 x86_64 rootfs
  --leptronator-payload DIR   Use a verified ARM64 payload from the normal builder
                              (default: workspace leptronator-payload/)
  --native-only               Build a native x86_64 comparison bundle
  --with-ndk [--ndk-payload DIR]          Add local ARM64 NDK translation
  --with-gapps [--google-images DIR]      Add local Google Play services
                              (default inputs: workspace google-inputs/)
  --with-widevine              Add Widevine L3 DRM from the same Google image
  --tv                        Android TV bundle, lepton-tv-x86_64-ID, from the
                              same rootfs (not with the Google options above)
  --services-jar FILE         Tested framework override (older rootfs + GApps)
  --tool-id ID / --tool-name NAME         Steam tool identity
  --from-stage DIR | --adb-zip FILE       Offline Deck tool provisioning (the
                              staged ADB is never put in the archive)
  --sysbake-rendering software|amd|intel        (default software; no GPU needed)
  --sysbake-timeout SECONDS               (default 600)
  --deck-ip IPv4              Transfer archive, checksum and installer after packaging

--check checks bundle/sysbake host capabilities (including BinderFS), inputs
and destinations. Probes use disposable files/namespaces; no stage is created.
The archive does not contain Google's adb: the Deck installer downloads it.
Afterwards on the Deck: bash ~/Downloads/lepton-deck-bundles/<name>.install.sh
HELP
}
fail() { printf '[FAIL] %s\n' "$*" >&2; exit 1; }
info() { printf '[INFO] %s\n' "$*"; }
step() { printf '\n=== %s ===\n' "$*"; }

while (($#)); do
    case "$1" in
        --check|--execute) [[ -z "$MODE" ]] || fail 'Choose one mode'; MODE="$1"; shift ;;
        --bundle-id) BUNDLE_ID="${2:?--bundle-id requires ID}"; shift 2 ;;
        --stage-dir) STAGE="${2:?--stage-dir requires DIR}"; shift 2 ;;
        --bundle-dir) BUNDLE_DIR="${2:?--bundle-dir requires DIR}"; shift 2 ;;
        --deck-ip) DECK_IP="${2:?--deck-ip requires IPv4}"; shift 2 ;;
        --native-only) NATIVE_ONLY=true; shift ;;
        --leptronator-payload) LEPTRONATOR_PAYLOAD="${2:?--leptronator-payload requires a path}"; shift 2 ;;
        --rootfs-source|--ndk-payload|--google-images|--services-jar)
            DEPLOY_ARGS+=("$1" "${2:?$1 requires a value}"); shift 2 ;;
        --with-ndk) WITH_NDK=true; DEPLOY_ARGS+=("$1"); CAPABILITY_ARGS+=("$1"); shift ;;
        --with-gapps|--with-widevine) DEPLOY_ARGS+=("$1"); CAPABILITY_ARGS+=("$1"); shift ;;
        --tv) TV=true; DEPLOY_ARGS+=("$1"); shift ;;
        --tool-id|--tool-name) BUNDLE_ARGS+=("$1" "${2:?$1 requires a value}"); shift 2 ;;
        --from-stage|--adb-zip) PROVISION_ARGS+=("$1" "${2:?$1 requires a value}"); shift 2 ;;
        --sysbake-rendering) SYSBAKE_RENDERING="${2:?}"; shift 2 ;;
        --sysbake-timeout) SYSBAKE_TIMEOUT="${2:?}"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "Unknown argument: $1" ;;
    esac
done
[[ -n "$MODE" && -n "$BUNDLE_ID" ]] || { usage >&2; fail 'A mode and --bundle-id are required'; }
[[ "$BUNDLE_ID" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && ${#BUNDLE_ID} -le 64 ]] ||
    fail 'Bundle ID must be 1-64 letters, digits, dots, hyphens or underscores'
[[ "$SYSBAKE_RENDERING" == software || "$SYSBAKE_RENDERING" == amd || "$SYSBAKE_RENDERING" == intel ]] || fail 'Invalid --sysbake-rendering'
[[ "$SYSBAKE_TIMEOUT" =~ ^[1-9][0-9]*$ ]] || fail 'Invalid --sysbake-timeout'
if [[ "$TV" == true ]]; then
    [[ "$WITH_NDK" == false && " ${DEPLOY_ARGS[*]} " != *' --with-gapps '* && " ${DEPLOY_ARGS[*]} " != *' --with-widevine '* ]] ||
        fail '--tv cannot be combined with --with-gapps, --with-widevine or --with-ndk'
    PREFIX=lepton-tv-x86_64-; TV_STAGE=tv-; TV_OPTION=' --tv'
fi
[[ $(id -u) -ne 0 ]] || fail 'Run as a normal user (without sudo)'
[[ -f "$CONFIG" ]] || fail "Missing $CONFIG (copy .build-env.example)"
# shellcheck source=/dev/null
source "$CONFIG"
: "${LEPTON_OUTPUT_DIR:?Set LEPTON_OUTPUT_DIR in .build-env}"
source "$SCRIPT_DIR/lib/workspace.sh"
lepton_workspace
if [[ "$NATIVE_ONLY" == true || "$WITH_NDK" == true ]]; then
    [[ -z "$LEPTRONATOR_PAYLOAD" ]] || fail 'Choose only one translator mode'
    [[ "$NATIVE_ONLY" == false || "$WITH_NDK" == false ]] || fail 'Choose only one translator mode'
else
    LEPTRONATOR_PAYLOAD="${LEPTRONATOR_PAYLOAD:-${LEPTON_LEPTRONATOR_PAYLOAD:-$LEPTON_WORKSPACE/leptronator-payload}}"
    [[ -f "$LEPTRONATOR_PAYLOAD/SHA256SUMS" ]] ||
        fail "Missing ARM64 payload at $LEPTRONATOR_PAYLOAD. Run build-leptronator-x86_64.sh --execute first."
    DEPLOY_ARGS+=(--leptronator-payload "$LEPTRONATOR_PAYLOAD")
fi

STAGE="$(realpath -m -- "${STAGE:-$LEPTON_STAGES_DIR/$TV_STAGE$BUNDLE_ID}")"
BUNDLE_DIR="$(realpath -m -- "${BUNDLE_DIR:-$LEPTON_DECK_BUNDLE_DIR}")"
ARCHIVE="$BUNDLE_DIR/$PREFIX$BUNDLE_ID.tar.gz"
[[ ! -e "$STAGE" && ! -L "$STAGE" ]] || fail "Stage already exists (choose another --bundle-id or --stage-dir): $STAGE"
[[ ! -e "$ARCHIVE" && ! -L "$ARCHIVE" ]] || fail "Bundle already exists: $ARCHIVE"
[[ "$BUNDLE_DIR" != "$STAGE" && "$BUNDLE_DIR" != "$STAGE/"* ]] || fail 'Bundle directory must be outside the stage'

# The stage is created inside its parent and filled by rsync, so every staged
# file inherits that parent's default POSIX ACL (or, for parents mkdir -p will
# create, the nearest existing ancestor's). Isolated sysbake then rejects the
# rootfs; detect it now, read-only, before anything is created.
PRIVATE_STORAGE="$SCRIPT_DIR/internal/private_storage.py"
command -v python3 >/dev/null || fail 'Missing preflight executable: python3 (install python3)'
ACL_RC=0
ACL_SOURCE="$(python3 -I -B "$PRIVATE_STORAGE" inherited-acl "$(dirname -- "$STAGE")")" || ACL_RC=$?
case "$ACL_RC" in
    0) ;;
    1) fail "The new stage would inherit the default POSIX ACL of $ACL_SOURCE (often a home or workspace folder shared with another user); isolated sysbake would later stop with \"Staged rootfs carries POSIX ACLs\" because rootless Android cannot boot from it. Choose a --stage-dir under a directory without default ACLs, or remove the default ACL from that directory yourself (setfacl -k \"$ACL_SOURCE\"). Nothing was changed." ;;
    *) fail "Cannot check the stage location for inherited POSIX ACLs: $(dirname -- "$STAGE")" ;;
esac
# The archive is written by tar without --acls, so an ACL on the bundle
# directory never reaches the bundle (and the installer drops inherited ACLs
# on the Deck). Report it only.
ACL_RC=0
ACL_SOURCE="$(python3 -I -B "$PRIVATE_STORAGE" inherited-acl "$BUNDLE_DIR")" || ACL_RC=$?
case "$ACL_RC" in
    0) ;;
    1) info "Bundle directory inherits the default ACL of $ACL_SOURCE; the archive does not record ACLs, so this is harmless." ;;
    *) fail "Cannot check the bundle directory for inherited POSIX ACLs: $BUNDLE_DIR" ;;
esac

TRANSFER_ARGS=()
[[ -z "$DECK_IP" ]] || TRANSFER_ARGS=(--deck-ip "$DECK_IP")

info "Bundle ID: $BUNDLE_ID"
info "Stage: $STAGE"
info "Bundle: $ARCHIVE"
info "Sysbake: $SYSBAKE_RENDERING rendering"
[[ -z "$DECK_IP" ]] || info "Transfer to: deck@$DECK_IP (after packaging)"

step 'Check: complete bundle host capabilities'
command -v python3 >/dev/null || fail 'Missing preflight executable: python3 (install python3)'
[[ -z "$DECK_IP" ]] || CAPABILITY_ARGS+=(--transfer)
python3 "$SCRIPT_DIR/internal/check-host-capabilities.py" --workflow bundle \
    --workspace "$LEPTON_WORKSPACE" --rendering "$SYSBAKE_RENDERING" "${CAPABILITY_ARGS[@]}" || fail 'Bundle/sysbake host capabilities failed; no stage was created'

step 'Check: stage inputs'
bash "$SCRIPT_DIR/internal/deploy-compat-x86_64.sh" --check --stage-dir "$STAGE" "${DEPLOY_ARGS[@]}"
if [[ "$MODE" == --check ]]; then
    info 'Bundle/sysbake host capabilities checked. Generated stage assets and Android boot are validated during --execute.'
    printf '[PASS] Bundle pipeline preflight passed; nothing was changed\n'
    exit 0
fi

step '1/4 Stage Android rootfs and launcher'
mkdir -p -- "$(dirname -- "$STAGE")" "$BUNDLE_DIR"
bash "$SCRIPT_DIR/internal/deploy-compat-x86_64.sh" --execute --stage-dir "$STAGE" "${DEPLOY_ARGS[@]}"

step '2/4 Provision Steam Deck tools (inotify-tools; ADB for local testing only)'
bash "$SCRIPT_DIR/internal/provision-deck-tools.sh" --execute --stage-dir "$STAGE" "${PROVISION_ARGS[@]}"
bash "$SCRIPT_DIR/internal/provision-deck-tools.sh" --check --stage-dir "$STAGE"

step '3/4 Bake Android system data (private Podman storage)'
bash "$SCRIPT_DIR/internal/sysbake-isolated-x86_64.sh" --check --stage-dir "$STAGE" --rendering "$SYSBAKE_RENDERING"
bash "$SCRIPT_DIR/internal/sysbake-isolated-x86_64.sh" --execute --stage-dir "$STAGE" \
    --timeout "$SYSBAKE_TIMEOUT" --rendering "$SYSBAKE_RENDERING"

step '4/4 Package bundle and installer'
bash "$SCRIPT_DIR/internal/deploy-compat-x86_64.sh" --package-only --execute --stage-dir "$STAGE" \
    --bundle-dir "$BUNDLE_DIR" --bundle-id "$BUNDLE_ID" "${BUNDLE_ARGS[@]}" "${TRANSFER_ARGS[@]}"

printf '\n[PASS] Bundle ready: %s\n' "$ARCHIVE"
if [[ -z "$DECK_IP" ]]; then
    info "The stage is no longer needed: podman unshare rm -rf \"$STAGE\""
    printf '[INFO] Send it with: bash image-14/scripts/transfer-deck-bundle.sh%s --bundle-id %q --bundle-dir %q --deck-ip DECK_IP\n' "$TV_OPTION" "$BUNDLE_ID" "$BUNDLE_DIR"
fi
