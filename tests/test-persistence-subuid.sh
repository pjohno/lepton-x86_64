#!/usr/bin/env bash
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work=$(mktemp -d /tmp/lepton-subuid.XXXXXXXX)
trap 'podman unshare rm -rf -- "$work"' EXIT
for fn in profile_has_no_mounts clear_baked_app_data remove_baked_workdirs remove_prefix remove_prefix_dir remove_owned_prefix; do
 eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/liblepton.sh")"
done
print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*"; }
get_baked_app_data_dir() { print "$STEAM_COMPAT_DATA_PATH/baked"; }
# The reset runs in the runtime helper (android_profiles.launch_reset) with the real Podman.
lepton_library_helper() { python3 -E "$repo/compat_tool/tools/android-library-runtime" "$@"; }
export STEAM_COMPAT_DATA_PATH="$work/compatdata/123" LEPTON_CONTEXT="steamlaunch-$(basename "$work")"
mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game" "$STEAM_COMPAT_DATA_PATH/baked/data_workdir/work"
podman unshare sh -c 'echo synthetic-save > "$1/save"; chown -R 10000:10000 "$1"; chmod 700 "$1"; chmod 600 "$1/save"' sh "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game"
before=$(podman unshare sha256sum "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game/save")
# Reproduce the old failure mechanism on this disposable fixture only. This
# establishes permission behaviour, not the cause of any historical Deck save.
if rm -rf -- "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game" 2> "$work/legacy-removal.log"; then
    echo 'FAIL: expected host deletion to be blocked by subordinate-UID ownership' >&2
    exit 1
fi
[[ "$(podman unshare sha256sum "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game/save")" == "$before" ]]
LEPTON_PREFIX=$(mktemp -d /tmp/lepton-context.XXXXXXXX)
LEPTON_PREFIX_OWNED=$LEPTON_PREFIX
remove_prefix
[[ "$(podman unshare sha256sum "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game/save")" == "$before" ]]
[[ "$(podman unshare stat -c %u:%g "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/user/0/game/save")" == 10000:10000 ]]
# Android's /data itself belongs to a subordinate ID (system), as on the Deck:
# moving it aside needs Podman's namespace (a plain rename is refused).
podman unshare sh -c 'chown 10000:10000 "$1"; chmod 771 "$1"' sh "$STEAM_COMPAT_DATA_PATH/baked/data_overlay"
mkdir -p "$STEAM_COMPAT_DATA_PATH/external/Android/data/game" "$STEAM_COMPAT_DATA_PATH/external/Documents"
echo note > "$STEAM_COMPAT_DATA_PATH/external/Documents/note"
podman unshare sh -c 'echo app > "$1/save"; chown -R 10000:10000 "$1"' sh "$STEAM_COMPAT_DATA_PATH/external/Android/data/game"
LEPTON_RESET_APP_DATA=true clear_baked_app_data disposable-fixture-reset
[[ -z "$(ls -A "$STEAM_COMPAT_DATA_PATH/baked")" ]]
[[ ! -e "$STEAM_COMPAT_DATA_PATH/external/Android" && ! -e "$STEAM_COMPAT_DATA_PATH/.lepton-removing" ]]
[[ "$(cat "$STEAM_COMPAT_DATA_PATH/external/Documents/note")" == note ]]
echo 'PASS: historical deletion failure mechanism reproduced; subordinate-UID save bytes and ownership survive cleanup; explicit disposable reset of subordinate-UID folders succeeds and keeps shared files'
