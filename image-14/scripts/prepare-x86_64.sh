#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Lepton Android 14 x86_64 -- isolated, logged source preparation.
set -Eeuo pipefail

usage() {
  cat <<'HELP'
Usage: prepare-x86_64.sh --check | --sync-only | --resume-sync | --vendor-only | --patch-only | --execute | --resume | --reset | --add-projects
  --check    Read-only inspection; no downloads or filesystem changes.
  --sync-only    Create fresh checkout and sync Android sources only.
  --resume-sync  Resume source synchronization, without copying or patching.
  --vendor-only  Install vendored projects in an already synced checkout.
  --patch-only   Apply patches after vendored projects are verified.
  --execute      Create new checkout, sync, vendor sources, and apply patches.
  --resume       Resume an interrupted download/copy; never replay interrupted patches.
  --reset        Existing synced checkout: discard every change to the Android
                 sources, remove installed build outputs (m installclean),
                 install current local manifests and sync pinned projects
                 (downloading new/changed sources), then vendor and patch again.
                 Retry --reset after any interrupted reset.
                 Recovers old, verified-idle Git index locks automatically;
                 active/ambiguous locks stop with manual recovery guidance.
                 Keep other Git/repo operations stopped during reset.
  --add-projects Fully prepared checkout: install NEW local manifest files and
                 sync only the projects they add (no reset, no rebuild of
                 existing outputs). Installed manifests must be unchanged. A
                 <remove-project> is retired by moving its clean, unpatched
                 worktree to <workspace>/aosp-retired/<UTC time>/ (never
                 deleted); replacements must use a new path.
Configuration: repository-root .build-env (copy .build-env.example and customize).
HELP
}
[[ $# == 1 ]] || { usage >&2; exit 2; }
ACTION=$1
case "$ACTION" in --check|--sync-only|--resume-sync|--vendor-only|--patch-only|--execute|--resume|--reset|--add-projects) ;; *) usage >&2; exit 2;; esac

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
IMAGE="$ROOT/image-14"
CONFIG="${LEPTON_BUILD_CONFIG:-$ROOT/.build-env}"
[[ -f "$CONFIG" ]] || { echo "ERROR: Missing $CONFIG" >&2; exit 1; }
# Trusted local developer-controlled shell configuration only.
source "$CONFIG"
BUILDER="${LEPTON_BUILD_CONTAINER:-lepton-builder:latest}"
case "$BUILDER" in
  lepton-builder:latest|lepton-builder-ubuntu26:latest) ;;
  *) echo "ERROR: Unsupported source builder: $BUILDER" >&2; exit 1 ;;
esac
for variable in LEPTON_OUTPUT_DIR LEPTON_BUILD_TARGET LEPTON_BUILD_JOBS LEPTON_MIN_FREE_GIB; do
  [[ -n "${!variable:-}" ]] || { echo "ERROR: Missing config: $variable" >&2; exit 1; }
done
[[ "$LEPTON_BUILD_TARGET" == aosp_lepton_x86_64-ap2a-user ||
   "$LEPTON_BUILD_TARGET" == aosp_lepton_x86_64-ap2a-userdebug ]] || {
  echo "ERROR: Unsupported build target: $LEPTON_BUILD_TARGET" >&2; exit 1;
}
[[ $LEPTON_MIN_FREE_GIB =~ ^[0-9]+$ && $LEPTON_BUILD_JOBS =~ ^[1-9][0-9]*$ ]] || {
  echo 'ERROR: Invalid numeric configuration' >&2; exit 1;
}
source "$IMAGE/scripts/lib/workspace.sh"
lepton_workspace
lepton_source_cache_mount || { echo 'Invalid LEPTON_SOURCE_OBJECT_CACHE' >&2; exit 1; }
TARGET="$LEPTON_AOSP_DIR"
PARENT=$(dirname -- "$TARGET")
LOG_DIR="$LEPTON_LOG_DIR"
HOME_REAL=$(realpath -m -- "$HOME")
ROOT_REAL=$(realpath -m -- "$ROOT")

err() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
info() { printf '%s\n' "$*"; }
under() { [[ "$1" == "$2" || "$1" == "$2/"* ]]; }

# Never allow the new output or log path to overlap repository, each other,
# existing working trees, or the user's home directory itself.
[[ "$TARGET" != / && "$TARGET" != "$HOME_REAL" ]] || err 'Unsafe output destination'
! under "$TARGET" "$ROOT_REAL" && ! under "$ROOT_REAL" "$TARGET" || err 'Output overlaps Git checkout'
! under "$TARGET" "$LOG_DIR" && ! under "$LOG_DIR" "$TARGET" || err 'Logs and output overlap'
[[ "$LOG_DIR" != / && "$LOG_DIR" != "$HOME_REAL" ]] || err 'Unsafe log directory'
[[ ! -L "$LEPTON_OUTPUT_DIR" && ! -L "$TARGET" ]] || err 'Workspace or checkout path is a symlink'
if [[ ! -e "$PARENT" ]]; then
  if [[ "$ACTION" == --execute || "$ACTION" == --sync-only ]]; then
    [[ -d "$(dirname -- "$PARENT")" ]] || err "Parent of the workspace does not exist: $(dirname -- "$PARENT")"
    lepton_create_workspace "$PARENT" || err "Cannot create workspace: $PARENT"
    info "Created workspace: $PARENT"
  else
    info "[INFO] Workspace will be created by --execute: $PARENT"
    PARENT=$(dirname -- "$PARENT")
  fi
fi
[[ -d "$PARENT" ]] || err "Output parent does not exist: $PARENT"
[[ -w "$PARENT" ]] || err "Output parent not writable: $PARENT"

# Prevent a fresh checkout being created inside any existing AOSP checkout.
# Resolve the parent (not the future target) to account for symlinks.
CANONICAL_PARENT=$(realpath -e -- "$PARENT")
[[ "$CANONICAL_PARENT" == "$PARENT" ]] || err "Output parent uses an alias: $PARENT"
ancestor="$PARENT"
while [[ "$ancestor" != / ]]; do
  [[ ! -e "$ancestor/.repo" && ! -f "$ancestor/build/envsetup.sh" ]] || \
    err "Output nested in an existing AOSP checkout: $ancestor"
  ancestor=$(dirname -- "$ancestor")
done

# Defend against an existing protected AOSP checkout at any path, including
# path aliases.  No use of --force-* or cleanup flags anywhere in this script.
[[ ! -f "$TARGET/build/envsetup.sh" || -f "$TARGET/.lepton-clean14-owner" ]] || \
  err 'Unmarked existing AOSP checkout: refusing to modify'

SUBMODULES=(image-14/android_hardware_waydroid image-14/android_vendor_waydroid)
MANIFESTS="$IMAGE/android_vendor_valve/manifest_scripts/manifests-34"
for tool in git podman realpath df awk findmnt rsync cmp python3 flock; do
  command -v "$tool" >/dev/null || err "Missing host tool: $tool"
done
[[ -d "$MANIFESTS" ]] || err 'Missing manifests directory'
for name in 00-remotes 01-removes 02-waydroid 10-valve-remotes 11-removes 12-valve-replacements; do
  [[ -f "$MANIFESTS/$name.xml" ]] || err "Missing manifest $name.xml"
done
for name in \
  "$IMAGE/android_device_valve_lepton/ubpf/ubpf_syscall.h" \
  "$IMAGE/scripts/internal/sync-sources.sh" \
  "$IMAGE/.buildscripts/copy_vendored_projects.sh" \
  "$IMAGE/android_vendor_valve/patches/apply-patches.sh" \
  "$IMAGE/patches/0001-mesa-android-sdk34-link-libzstd.patch" \
  "$IMAGE/patches/0002-radv-android-yv12-hardware-buffers.patch" \
  "$IMAGE/patches/0004-minigbm-gbm-mesa-driver.patch" \
  "$IMAGE/patches/0007-eventhub-preserve-evdev-axes.patch" \
  "$IMAGE/patches/0008-inputreader-separate-steam-input-pads.patch" \
  "$IMAGE/patches/0009-hwc-local-wayland-fullscreen.patch" \
  "$IMAGE/patches/0010-egl-hide-untranslatable-gl-extensions.patch" \
  "$IMAGE/patches/0011-hwc-present-framebuffer-after-color-layers.patch" \
  "$IMAGE/patches/0012-hwc-window-close-android14-task-codes.patch" \
  "$IMAGE/patches/0013-minigbm-gbm-mesa-no-allocator-map.patch" \
  "$IMAGE/patches/0014-minigbm-gbm-mesa-blob-cpu-surface.patch" \
  "$IMAGE/patches/0015-libopus-float-decode-x86_64.patch" \
  "$IMAGE/patches/0016-minigbm-gbm-mesa-blob-direct-map.patch" \
  "$IMAGE/patches/0017-ffmpeg-x86_64-without-vulkan.patch" \
  "$IMAGE/patches/0018-stagefright-plugins-without-raw-codec-data.patch" \
  "$IMAGE/patches/0019-mesa-android-gallium-va.patch" \
  "$IMAGE/patches/0020-intel-media-driver-android14-clang.patch" \
  "$IMAGE/patches/0021-stagefright-plugins-drm-prime-buffer-id.patch" \
  "$IMAGE/patches/0023-stagefright-plugins-hw-download-native-format.patch" \
  "$IMAGE/patches/0024-stagefright-plugins-va-capabilities-and-diagnostics.patch" \
  "$IMAGE/patches/0025-stagefright-plugins-hevc-main10-profile.patch" \
  "$IMAGE/patches/0026-stagefright-plugins-va-max-picture-size.patch" \
  "$IMAGE/patches/0027-frameworks-av-codec2-ffmpeg-size-limits.patch" \
  "$IMAGE/patches/0028-stagefright-plugins-copy-back-step-timing.patch" \
  "$IMAGE/patches/0029-stagefright-plugins-copy-back-download.patch" \
  "$IMAGE/patches/0030-stagefright-plugins-va-direct-output.patch" \
  "$IMAGE/patches/0031-hwc-clipboard-sharing-opt-out.patch" \
  "$IMAGE/patches/0033-radv-android-ycbcr-descriptor-pools.patch" \
  "$IMAGE/patches/0034-frameworks-av-codec2-sw-decoders-picture-width.patch"; do
  [[ -f "$name" ]] || err "Missing required file: $name"
done
podman image exists "$BUILDER" || err "Missing builder image: $BUILDER"

# Pinned revision verification: never reset an initialized submodule.
PENDING=()
for path in "${SUBMODULES[@]}"; do
  state=$(git -C "$ROOT" submodule status -- "$path")
  [[ -n "$state" ]] || err "Unregistered submodule: $path"
  case "${state:0:1}" in
    ' ')
      [[ -z "$(git -C "$ROOT/$path" status --porcelain)" ]] || err "Dirty submodule: $path"
      info "[PASS] Pinned, clean submodule: $path" ;;
    '-')
      [[ ! -d "$ROOT/$path" || -z "$(find "$ROOT/$path" -mindepth 1 -maxdepth 1 -print -quit)" ]] || \
        err "Uninitialized submodule directory contains files: $path"
      info "[INFO] Will initialize pinned submodule: $path"
      PENDING+=("$path") ;;
    *) err "Mismatched/conflicted submodule: $path ($state)" ;;
  esac
done

free_kib=$(df -Pk "$PARENT" | awk 'END {print $4}')
free_gib=$((free_kib / 1024 / 1024))
info "Destination: $TARGET"
info "Available space: $free_gib GiB; required: $LEPTON_MIN_FREE_GIB GiB"
(( free_gib >= LEPTON_MIN_FREE_GIB )) || err 'Insufficient free space'
info "Builder: $BUILDER ($(podman image inspect "$BUILDER" --format '{{.Id}}'))"
info "Source commit: $(git -C "$ROOT" rev-parse HEAD)"

MARKER="$TARGET/.lepton-clean14-owner"
STATE="$TARGET/.lepton-clean14-state"
owner_content="$(git -C "$ROOT" rev-parse HEAD)"
if [[ "$ACTION" == --execute || "$ACTION" == --sync-only ]]; then
  [[ ! -e "$TARGET" && ! -L "$TARGET" ]] || err 'Fresh target exists; use --resume only for a marked checkout'
elif [[ "$ACTION" == --reset ]]; then
  [[ -f "$MARKER" && -d "$STATE" ]] || err 'No checkout prepared by this workflow to reset'
  [[ -f "$STATE/sync.done" || -f "$STATE/reset-sources.done" ]] || err 'Source synchronization incomplete: use --resume first'
elif [[ "$ACTION" == --add-projects ]]; then
  # The owner marker may name an older repository commit: adding projects is
  # how a prepared checkout follows new manifests without a reset.
  [[ -f "$MARKER" && -d "$STATE" ]] || err 'No checkout prepared by this workflow'
  for marker in sync.done vendor.done patches.done; do
    [[ -f "$STATE/$marker" ]] || err "Checkout is not fully prepared (missing $marker)"
  done
  [[ ! -e "$STATE/reset.started" ]] || err 'Reset was interrupted: rerun --reset first'
  [[ ! -e "$STATE/patches.started" ]] || err 'Patching was interrupted: inspect manually'
  [[ ! -e "$STATE/build.running" ]] || err 'An image build is running or was interrupted; resolve it first'
elif [[ "$ACTION" == --resume || "$ACTION" == --resume-sync || "$ACTION" == --vendor-only || "$ACTION" == --patch-only ]]; then
  [[ -f "$MARKER" && -d "$STATE" ]] || err 'No owned checkout state to resume'
  [[ "$(cat "$MARKER")" == "$owner_content" ]] || err 'Checkout belongs to a different repository commit'
  [[ ! -e "$STATE/reset.started" ]] || err 'Reset was interrupted: rerun --reset before resuming'
  [[ ! -e "$STATE/patches.started" || -e "$STATE/patches.done" ]] || \
    err 'Inherited/custom patching was interrupted: inspect manually; auto-resume is disabled'
fi

if [[ "$ACTION" == --check ]]; then
  if [[ -e "$TARGET" || -L "$TARGET" ]]; then
    if [[ -f "$MARKER" ]]; then
      info '[INFO] Existing marked checkout; --execute is not allowed (use --reset to re-prepare it)'
    else
      info '[FAIL] Destination already exists and is not owned by this workflow'
      exit 1
    fi
  else
    info '[PASS] New destination is absent'
  fi
  info '[PASS] Read-only preparation inspection completed; no downloads started'
  exit 0
fi

# A stable file outside project clean paths; never unlink this lock file.
# flock is released by the kernel after the last workflow/container child exits.
mkdir -p -- "$LOG_DIR"
exec {PREPARE_LOCK}>"$LOG_DIR/prepare.lock"
flock -n "$PREPARE_LOCK" || err 'Another preparation operation is running; wait before retrying'
# Recheck after acquiring the workflow lock (a prior reset may have just failed).
if [[ "$ACTION" != --reset && -e "$STATE/reset.started" ]]; then
  err 'Reset was interrupted: rerun --reset before resuming'
fi

# Log preparation outside the AOSP directory so logs remain after failed stages.
mkdir -p -- "$LOG_DIR"
LOG_FILE="$LOG_DIR/prepare-$(date -u +%Y%m%dT%H%M%SZ)-$$.log"
exec > >(tee -a -- "$LOG_FILE") 2>&1
info "Persistent log: $LOG_FILE"
info "Action: $ACTION"

if (( ${#PENDING[@]} )); then
  git -C "$ROOT" submodule update --init -- "${PENDING[@]}"
fi
for path in "${SUBMODULES[@]}"; do
  state=$(git -C "$ROOT" submodule status -- "$path")
  [[ "${state:0:1}" == ' ' ]] || err "Submodule verification failed: $path"
  [[ -z "$(git -C "$ROOT/$path" status --porcelain)" ]] || err "Dirty submodule: $path"
done

if [[ "$ACTION" == --execute || "$ACTION" == --sync-only ]]; then
  mkdir -- "$TARGET" || err 'Failed to create fresh output directory'
  printf '%s\n' "$owner_content" > "$MARKER"
  mkdir -- "$STATE"
fi

# This repo project is overwritten by the pinned hardware submodule during
# vendoring. Supply its Git objects locally too: the historical GitLab branch
# need not be reachable (or even contain the Android 14 sources we build).
bash "$IMAGE/scripts/internal/seed-waydroid-mirror.sh" \
  "$IMAGE/android_hardware_waydroid" "$STATE/waydroid-mirror.git"

# Read-only source checkout inside Podman and writable output mount are
# explicit; never invoke container.sh, which has optional SSH/root rewrites.
run_in_builder() {
  local started=$SECONDS heartbeat_pid result=0
  # A heartbeat is an elapsed-time indicator, not proof of network activity.
  (
    sleeper=''
    trap '[[ -z "$sleeper" ]] || kill "$sleeper" 2>/dev/null || true' EXIT
    trap 'exit 0' TERM INT
    while :; do
      sleep 60 &
      sleeper=$!
      wait "$sleeper" || exit 0
      printf '[%s] [HEARTBEAT] Container stage running for %dm; log: %s\n' \
        "$(date -u +%H:%M:%SZ)" "$(( (SECONDS-started)/60 ))" "$LOG_FILE"
    done
  ) &
  heartbeat_pid=$!
  # --network=host avoids the observed pasta AVC on the Codes symlink.
  # Do not use :U or :Z on the shared family volume.
  if podman run --rm -i \
    --network=host \
    --userns=keep-id \
    --group-add keep-groups \
    --security-opt=label=disable \
    --hostname=lepton-build \
    -e LEPTON_BUILD_TARGET="$LEPTON_BUILD_TARGET" \
    -e GIT_CONFIG_COUNT=1 \
    -e GIT_CONFIG_KEY_0=url.file:///workspace/output/.lepton-clean14-state/waydroid-mirror.git.insteadOf \
    -e GIT_CONFIG_VALUE_0=https://gitlab.steamos.cloud/frame-public/android_hardware_waydroid \
    -e TERM=xterm "${LEPTON_SOURCE_CACHE_MOUNT[@]}" \
    -v "$IMAGE:/workspace:ro" \
    -v "$TARGET:/workspace/output:rw" \
    -w /workspace/output \
    "$BUILDER" /bin/bash -se; then
    result=0
  else
    result=$?
  fi
  kill "$heartbeat_pid" 2>/dev/null || true
  wait "$heartbeat_pid" 2>/dev/null || true
  if (( result != 0 )); then
    printf '[%s] [FAIL] Container stage failed (exit %d); log: %s\n' \
      "$(date -u +%H:%M:%SZ)" "$result" "$LOG_FILE" >&2
  fi
  return "$result"
}

if [[ "$ACTION" == --add-projects ]]; then
  info "[$(date -u +%H:%M:%SZ)] [START] Add projects from new local manifests"
  PLAN="$STATE/add-projects.plan"
  RETIRE_ROOT="$LEPTON_WORKSPACE/aosp-retired"
  ! under "$RETIRE_ROOT" "$TARGET" || err 'Retired projects would stay inside the checkout'
  # Rerunning after an interruption is safe: retired worktrees and installed
  # manifests are recognised. Image builds refuse to start meanwhile.
  touch "$STATE/add-projects.started"
  python3 -B "$IMAGE/scripts/internal/add-projects.py" --manifests "$MANIFESTS" \
    --checkout "$TARGET" --provenance "$IMAGE/scripts/lib/image-provenance.sh" \
    --retire-root "$RETIRE_ROOT" --plan "$PLAN" --execute
  if [[ ! -s "$PLAN" ]]; then
    rm -- "$STATE/add-projects.started"
    info '[PASS] No new manifests; checkout unchanged'
    exit 0
  fi
  run_in_builder <<'INNER'
set -Eeuo pipefail
cd /workspace/output
plan=.lepton-clean14-state/add-projects.plan
mapfile -t manifests < <(awk '$1 == "manifest" {print $2}' "$plan")
mapfile -t projects < <(awk '$1 == "project" {print $2}' "$plan")
mapfile -t mirrors < <(awk '$1 == "mirror" {print $2}' "$plan")
for name in "${mirrors[@]}"; do
  cp "/workspace/android_vendor_valve/manifest_scripts/manifests-34/$name" \
    "vendor/extra/manifest_scripts/manifests-34/$name"
  echo "[INFO] Mirrored $name into vendor/extra (copied tree)"
done
for name in "${manifests[@]}"; do
  [[ ! -e ".repo/local_manifests/$name" ]] || { echo "Manifest appeared meanwhile: $name"; exit 1; }
  cp "/workspace/android_vendor_valve/manifest_scripts/manifests-34/$name" ".repo/local_manifests/$name"
  echo "[INFO] Installed local manifest $name"
done
if (( ${#projects[@]} )); then
  echo "[$(date -u +%H:%M:%SZ)] [START] Synchronizing ${#projects[@]} new project(s)"
  python3 -B /workspace/scripts/internal/build-progress.py tty --label 'New projects' -- \
    .repo/repo/repo sync -j4 "${projects[@]}"
fi
.repo/repo/repo manifest -r -o .lepton-resolved-manifest.xml
echo "[$(date -u +%H:%M:%SZ)] [PASS] New projects synchronized; resolved manifest updated"
INNER
  mv -- "$PLAN" "$STATE/add-projects-$(date -u +%Y%m%dT%H%M%SZ).done"
  rm -- "$STATE/add-projects.started"
  info "[$(date -u +%H:%M:%SZ)] [PASS] Projects added; existing sources and build outputs untouched"
  exit 0
fi

if [[ "$ACTION" == --reset ]]; then
  info "[$(date -u +%H:%M:%SZ)] [START] Reset: Android sources back to the pinned manifest"
  # Keep old stage evidence until reset AND installclean succeed. All source
  # consumers reject reset.started, including after SIGKILL/power loss.
  touch "$STATE/reset.started"
  if [[ ! -f "$STATE/reset-sources.done" ]]; then
    python3 -B "$IMAGE/scripts/internal/recover-source-locks.py" "$TARGET"
    run_in_builder <<'INNER'
set -Eeuo pipefail
bash /workspace/scripts/internal/reset-sources.sh
INNER
    # Once manifests change, an interrupted sync may have missing worktrees.
    # Retry synchronization directly instead of resetting those partial trees.
    touch "$STATE/reset-sources.done"
  fi
  rm -f -- "$STATE/sync.done" "$STATE/vendor.done" "$STATE/patches.done" "$STATE/patches.started"
  info "[$(date -u +%H:%M:%SZ)] [PASS] Sources reset; synchronizing current manifests"
fi

# Detect whether repo synced completely before doing any vendored copies.
if [[ ! -f "$STATE/sync.done" ]]; then
  info "[$(date -u +%H:%M:%SZ)] [START] Stage 1: Android repo init and synchronization"
  run_in_builder <<'INNER'
set -Eeuo pipefail
[[ "$(readlink -f /workspace/output)" == /workspace/output ]] || { echo 'Unexpected output path'; exit 1; }
bash /workspace/scripts/internal/sync-sources.sh \
  /workspace/output /workspace/android_vendor_valve/manifest_scripts/manifests-34
INNER
  touch "$STATE/sync.done"
  info "[$(date -u +%H:%M:%SZ)] [PASS] Stage 1 complete; resolved manifest recorded"
fi

if [[ "$ACTION" == --reset ]]; then
  printf '%s\n' "$owner_content" > "$MARKER"
  rm -- "$STATE/reset-sources.done"
  rm -- "$STATE/reset.started"
  info "[$(date -u +%H:%M:%SZ)] [PASS] Reset and synchronization complete; vendoring and patching again"
fi

if [[ "$ACTION" == --sync-only || "$ACTION" == --resume-sync ]]; then
  info "[$(date -u +%H:%M:%SZ)] [PASS] Source synchronization checkpoint reached"
  info "Resolved manifest: $TARGET/.lepton-resolved-manifest.xml"
  info 'No vendored projects copied and no patches or builds started.'
  exit 0
fi

if [[ "$ACTION" == --vendor-only || "$ACTION" == --patch-only ]]; then
  [[ -f "$STATE/sync.done" ]] || err 'Source synchronization incomplete'
fi
if [[ "$ACTION" == --patch-only ]]; then
  [[ -f "$STATE/vendor.done" ]] || err 'Vendored project installation incomplete'
fi

if [[ ! -f "$STATE/vendor.done" && "$ACTION" != --patch-only ]]; then
  info '=== Stage 2: Vendored project installation ==='
  # This stage deliberately runs only once after successful source sync.
  run_in_builder <<'INNER'
set -Eeuo pipefail
cd /workspace/output
[[ -f .repo/manifest.xml && -f build/envsetup.sh ]] || { echo 'Missing synced AOSP checkout'; exit 1; }
/workspace/.buildscripts/copy_vendored_projects.sh
INNER
  touch "$STATE/vendor.done"
fi

if [[ "$ACTION" == --vendor-only ]]; then
  info '[PASS] Vendored project checkpoint reached'
  info 'No inherited or custom patches applied.'
  exit 0
fi

if [[ ! -f "$STATE/patches.done" ]]; then
  [[ ! -e "$STATE/patches.started" ]] || err 'Patching was interrupted; manual recovery required'
  info '=== Stage 3: Inherited + custom x86_64 patches ==='
  touch "$STATE/patches.started"
  run_in_builder <<'INNER'
set -Eeuo pipefail
cd /workspace/output
# Android envsetup and inherited patches are not nounset-safe.
# Keep errexit and pipefail enabled.
# Use deterministic, build-only Git committer identity for git am.
export GIT_COMMITTER_NAME="Lepton Build Automation"
export GIT_COMMITTER_EMAIL="lepton-build@localhost"
set +u
source build/envsetup.sh >/dev/null
command -v apply-patches >/dev/null || { echo 'apply-patches missing from envsetup'; exit 1; }
apply-patches
set -u
apply_custom() {
  local project="$1" patch="$2" label="$3"
  [[ -d "$project/.git" || -f "$project/.git" ]] || { echo "No Git project: $project"; return 1; }
  if git -C "$project" apply --reverse --check "$patch" >/dev/null 2>&1; then
    echo "Already applied: $label"
  else
    git -C "$project" apply --check "$patch"
    git -C "$project" apply "$patch"
    echo "Applied: $label"
  fi
}
apply_custom /workspace/output/external/mesa /workspace/patches/0001-mesa-android-sdk34-link-libzstd.patch Mesa-zstd
apply_custom /workspace/output/external/mesa /workspace/patches/0002-radv-android-yv12-hardware-buffers.patch RADV-YV12
apply_custom /workspace/output/external/minigbm /workspace/patches/0004-minigbm-gbm-mesa-driver.patch minigbm
apply_custom /workspace/output/frameworks/native /workspace/patches/0007-eventhub-preserve-evdev-axes.patch EventHub
apply_custom /workspace/output/frameworks/native /workspace/patches/0008-inputreader-separate-steam-input-pads.patch SteamInputPads
apply_custom /workspace/output/hardware/waydroid /workspace/patches/0009-hwc-local-wayland-fullscreen.patch LocalWaylandFullscreen
apply_custom /workspace/output/frameworks/native /workspace/patches/0010-egl-hide-untranslatable-gl-extensions.patch NdkGlExtensions
apply_custom /workspace/output/hardware/waydroid /workspace/patches/0011-hwc-present-framebuffer-after-color-layers.patch HwcColorLayerPresent
apply_custom /workspace/output/hardware/waydroid /workspace/patches/0012-hwc-window-close-android14-task-codes.patch HwcWindowCloseTaskCodes
apply_custom /workspace/output/external/minigbm /workspace/patches/0013-minigbm-gbm-mesa-no-allocator-map.patch MinigbmNoAllocatorMap
apply_custom /workspace/output/external/minigbm /workspace/patches/0014-minigbm-gbm-mesa-blob-cpu-surface.patch MinigbmBlobCpuSurface
apply_custom /workspace/output/external/libopus /workspace/patches/0015-libopus-float-decode-x86_64.patch LibopusFloatX86_64
apply_custom /workspace/output/external/minigbm /workspace/patches/0016-minigbm-gbm-mesa-blob-direct-map.patch MinigbmBlobDirectMap
apply_custom /workspace/output/external/ffmpeg /workspace/patches/0017-ffmpeg-x86_64-without-vulkan.patch FfmpegNoVulkan
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0018-stagefright-plugins-without-raw-codec-data.patch StagefrightNoRawCodecData
apply_custom /workspace/output/external/mesa /workspace/patches/0019-mesa-android-gallium-va.patch MesaGalliumVA
apply_custom /workspace/output/external/intel-media-driver /workspace/patches/0020-intel-media-driver-android14-clang.patch IntelMediaDriverClang
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0021-stagefright-plugins-drm-prime-buffer-id.patch StagefrightPrimeBufferId
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0023-stagefright-plugins-hw-download-native-format.patch StagefrightNativeDownload
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0024-stagefright-plugins-va-capabilities-and-diagnostics.patch StagefrightVaCapabilities
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0025-stagefright-plugins-hevc-main10-profile.patch StagefrightHevcMain10
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0026-stagefright-plugins-va-max-picture-size.patch StagefrightVaMaxSize
apply_custom /workspace/output/frameworks/av /workspace/patches/0027-frameworks-av-codec2-ffmpeg-size-limits.patch Codec2FfmpegSizeLimits
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0028-stagefright-plugins-copy-back-step-timing.patch StagefrightCopyBackTiming
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0029-stagefright-plugins-copy-back-download.patch StagefrightCopyBackDownload
apply_custom /workspace/output/external/stagefright-plugins /workspace/patches/0030-stagefright-plugins-va-direct-output.patch StagefrightVaDirectOutput
apply_custom /workspace/output/hardware/waydroid /workspace/patches/0031-hwc-clipboard-sharing-opt-out.patch HwcClipboardSharingOptOut
apply_custom /workspace/output/external/mesa /workspace/patches/0033-radv-android-ycbcr-descriptor-pools.patch RADV-YCbCrPools
apply_custom /workspace/output/frameworks/av /workspace/patches/0034-frameworks-av-codec2-sw-decoders-picture-width.patch Codec2SoftPictureWidth
INNER
  touch "$STATE/patches.done"
  rm -- "$STATE/patches.started"
fi

info '=== Preparation complete ==='
info "Resolved manifest: $TARGET/.lepton-resolved-manifest.xml"
info "Logs: $LOG_FILE"
info 'No Android images were built and nothing was sent to a Steam Deck.'
