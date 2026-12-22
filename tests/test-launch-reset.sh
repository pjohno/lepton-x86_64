#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# LEPTON_RESET_APP_DATA=true for an Android Library app (a Steam launch
# option, Gaming Mode or Desktop Mode alike). Real launcher functions
# (android_library.sh, check_kept_app_data, clear_baked_app_data) and the
# real runtime helper and its reset (lepton_reset.py).
# A fake Podman, Steam folder and library; nothing real is touched.
#
# Before the fix the launch stopped with "Refusing LEPTON_RESET_APP_DATA for
# an Android Library app".
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$repo/tests/lib/assert-status.sh"
work="$(mktemp -d)"
work="$(realpath -e -- "$work")"
trap 'chmod -R u+rwx "$work" 2>/dev/null; rm -rf -- "$work"' EXIT
export HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config" XDG_DATA_HOME="$work/home/.local/share"
export XDG_RUNTIME_DIR="$work/run"
export XDG_CACHE_HOME="$work/cache" LEPTON_RUNTIME_HELPER="$repo/compat_tool/tools/lepton_runtime.py"
mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
LEPTON_DIR="$repo/compat_tool/liblepton"
fail() { echo "FAIL: $*" >&2; exit 1; }

source "$LEPTON_DIR/utils.sh"
source "$LEPTON_DIR/android_library.sh"
for fn in profile_has_no_mounts clear_baked_app_data lepton_reset_notice lepton_runtime_fingerprint \
          existing_app_profile check_kept_app_data lepton_tool_for_profile lepton_profile_refused \
          lepton_runtime_helper lepton_runtime_check lepton_use_pinned_base lepton_prepare_reset_base \
          lepton_runtime_command; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$LEPTON_DIR/liblepton.sh")"
done
eval "$(sed -n "/^function get_baked_app_data_dir()/,/^}/p" "$LEPTON_DIR/baking.sh")"
for fn in google_play_mode lepton_session_name; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$LEPTON_DIR/google_games.sh")"
done
die() { printf 'DIE: %s\n' "$*"; lepton_tell_player "$@"; exit 3; }
is_sysbake() { return 1; }
is_app() { true; }
is_app_baked() { return 1; }
get_app_id() { print org.example.game; }
findmnt() { :; }
# The launcher's own Podman checks (container state); the runtime helper
# gets the fake below through LEPTON_PODMAN.
podman() {
    case "$1 ${2:-}" in
        'container exists') return "${CONTAINER_EXISTS:-1}" ;;
        'container inspect') [[ "${CONTAINER_EXISTS:-1}" == 0 ]] || return 125; echo "${RUNNING:-false}" ;;
        *) return 0 ;;
    esac
}
cat > "$work/podman" <<'PODMAN'
#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
if args[:1] == ["ps"]:
    print(os.environ.get("PODMAN_FAKE_CONTAINERS", "[]"))
elif args[:1] == ["unshare"]:
    if args[1:3] == ["cat", "/proc/self/mountinfo"]:
        print(os.environ.get("PODMAN_FAKE_NS_MOUNTS", ""), end="")
        sys.exit(0)
    sys.exit(subprocess.call(args[1:]))
elif args[:1] == ["rm"]:
    sys.exit(0)
else:
    sys.exit(125)
PODMAN
chmod +x "$work/podman"
export LEPTON_PODMAN="$work/podman" LEPTON_MOUNTINFO="$work/mountinfo"
echo "1 0 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw" > "$LEPTON_MOUNTINFO"

# The runtime fingerprint inputs.
export LEPTON_TEST_ROOTFS="$work/rootfs"
LEPTON_TOOL_SYSBAKE="$work/sysbake" BAKED_SYSTEM_DATA_DIR="$work/sysbake"
mkdir -p "$LEPTON_TEST_ROOTFS/system/framework" "$LEPTON_TEST_ROOTFS/vendor" "$BAKED_SYSTEM_DATA_DIR/system"
echo android > "$LEPTON_TEST_ROOTFS/system/build.prop"
echo vendor > "$LEPTON_TEST_ROOTFS/vendor/build.prop"
echo services > "$LEPTON_TEST_ROOTFS/system/framework/services.jar"
echo packages > "$BAKED_SYSTEM_DATA_DIR/system/packages.xml"
current="$(lepton_runtime_fingerprint)"

# A library with the game (split APKs and an OBB), Container Storage, a
# Steam shortcut with artwork, the game's profile and a second profile of
# the same game (leptron run).
library="$work/SD Card/Android_Library"
steam="$HOME/.local/share/Steam"
compat="$steam/steamapps/compatdata"
profile="$compat/3000000100"
other="$HOME/.local/share/lepton-compat-data/org.example.game"
neighbour="$compat/3000000200"
mkdir -p "${library%/*}" "$steam/userdata/123/config/grid" "$compat"
python3 -B - "$repo/compat_tool/tools" "$library" "$profile" "$other" <<'PY'
import sys, uuid
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parents[1] / "tests/fixtures"))
import android_library as lib
root = lib.initialize(Path(sys.argv[2]))
app = root / "org.example.game"
(app / "obb").mkdir(parents=True)
apk = app / "org.example.game.apkm"
apk.write_bytes(b"PK split bundle")
(app / "obb/main.1.org.example.game.obb").write_bytes(b"obb")
(app / ".previous").mkdir()
(app / ".previous/org.example.game.apkm").write_bytes(b"PK older bundle")
digest = lib.sha256(apk)
lib.atomic_json(app / "config.json", dict(
    schema_version=1, package="org.example.game", format=".apkm", name="Game", version_name="1",
    version_code=1, sha256=digest, revision="r1", signers=None, apks={"base.apk": digest},
    launchable_activity=".Play", shared_folders={"defaults": [], "custom": []}))
(root / "Container Storage").mkdir()  # an earlier version's Container Storage
(root / "Container Storage/mine.txt").write_text("container storage")
library_id = lib.marker_id(root)
for profile in map(Path, sys.argv[3:5]):
    baked = profile / "baked"
    baked.mkdir(parents=True)
    lib.atomic_json(baked / "lepton-managed.json", dict(
        schema_version=1, package="org.example.game", pending=None,
        installed={"revision": "r1", "code": {"version_code": 1}},
        library={"id": library_id, "path": str(root)}))
    (app / ".profiles").mkdir(exist_ok=True)
    lib.atomic_json(app / ".profiles" / (lib.profile_key(baked) + ".json"), dict(
        schema_version=1, profile=str(profile), kind="steam", state="applied", installed_revision="r1",
        installed_version=1))
PY
make_data() {  # what a managed launch leaves in a profile
    local dir="$1"
    mkdir -p "$dir/baked/data_overlay/user/0/org.example.game/shared_prefs" "$dir/baked/data_workdir/work" \
        "$dir/internal/org.example.game" "$dir/external/Android/data/org.example.game" \
        "$dir/external/Android/obb" "$dir/external/Documents"
    echo "level=7" > "$dir/baked/data_overlay/user/0/org.example.game/shared_prefs/save.xml"
    echo settings > "$dir/internal/org.example.game/settings"
    echo save > "$dir/external/Android/data/org.example.game/save.dat"
    ln -sfn /lepton/managed-obb "$dir/external/Android/obb/org.example.game"
    echo "my note" > "$dir/external/Documents/note.txt"
    print "$current" > "$dir/baked/lepton-runtime-fingerprint"
}
make_data "$profile"
make_data "$other"
make_data "$neighbour"
echo vdf > "$steam/userdata/123/config/shortcuts.vdf"
echo png > "$steam/userdata/123/config/grid/3000000100p.png"
managed="$library/org.example.game/org.example.game.apkm"
save="$profile/baked/data_overlay/user/0/org.example.game/shared_prefs/save.xml"

snapshot() {  # every file and link with its contents, except under SKIP
    (cd "$1" && find . -path "${2:-/nothing}" -prune -o \( -type f -o -type l \) -print | LC_ALL=C sort |
        while IFS= read -r item; do
            if [[ -L "$item" ]]; then printf '%s -> %s\n' "$item" "$(readlink -- "$item")"
            else printf '%s %s\n' "$item" "$(sha256sum < "$item" | cut -d' ' -f1)"; fi
        done)
}
# The Library's shared base store gains the base a reset adopts; nothing else
# in the library changes.
library_files() { snapshot "$library" ./org.example.game/.profiles | grep -v '^\./\.lepton/bases/' || true; }
library_before="$(library_files)"
steam_before="$(snapshot "$steam/userdata")"
other_before="$(snapshot "$other")"
neighbour_before="$(snapshot "$neighbour")"
profile_before="$(snapshot "$profile")"
receipt="$library/org.example.game/.profiles/$(python3 -c 'import hashlib, os, sys; print(hashlib.sha256(os.fsencode(sys.argv[1])).hexdigest())' "$profile/baked").json"
[[ -f "$receipt" ]] || fail "fixture receipt missing"

# One Steam launch of the library game: decide the route, then the profile
# safety check (with its reset) as setup_container runs them.
launch() {
    : > "$work/popup"
    (
        export LEPTON_MESSAGE_FILE="${LEPTON_MESSAGE_FILE:-$work/popup}"
        export STEAM_COMPAT_DATA_PATH="$profile" LEPTON_CONTEXT=steamlaunch-3000000100 SteamAppId=3000000100
        lepton_library_resolve "$managed" || exit 4
        check_kept_app_data || exit 4
        echo "launched: managed=$LEPTON_MANAGED_APP"
    )
}
unchanged() {
    [[ "$(snapshot "$profile")" == "$profile_before" ]] || fail "$1: the profile changed"
    [[ -f "$receipt" ]] || fail "$1: the receipt was removed"
}

# Refusals change nothing --------------------------------------------------

# The runtime refuses a reset nobody asked for.
assert_status 1 python3 -E "$repo/compat_tool/tools/android-library-runtime" reset-profile "$profile" > "$work/refusal" 2>&1
out="$(cat "$work/refusal")"
grep -q 'only when LEPTON_RESET_APP_DATA=true' <<< "$out" || fail "unclear refusal: $out"
unchanged "no option"

# The game is running.
CONTAINER_EXISTS=0 RUNNING=true LEPTON_RESET_APP_DATA=true assert_status 4 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'is still running, so its data was not reset' "$work/popup" || fail "running refusal not shown to the player"
unchanged "running"

# Something is mounted inside the profile (seen only in Podman's namespace).
PODMAN_FAKE_NS_MOUNTS="9 1 0:5 / $profile/baked/merged rw - overlay overlay rw" \
          LEPTON_RESET_APP_DATA=true assert_status 4 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'is mounted' <<< "$out" || fail "unclear mount refusal: $out"
grep -q "org.example.game's data was not reset: .*is mounted" "$work/popup" || fail "mount refusal not shown to the player"
unchanged "mounted"

# A running container of this profile that the launcher did not name.
PODMAN_FAKE_CONTAINERS="[{\"Names\": [\"lepton-other\"], \"State\": \"running\", \"Labels\": {\"STEAM_COMPAT_DATA_PATH\": \"$profile\"}}]" \
          LEPTON_RESET_APP_DATA=true assert_status 4 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'lepton-other is running' <<< "$out" || fail "unclear container refusal: $out"
unchanged "container"

# Podman cannot be asked.
printf '#!/bin/sh\nexit 125\n' > "$work/broken-podman"; chmod +x "$work/broken-podman"
LEPTON_PODMAN="$work/broken-podman" LEPTON_RESET_APP_DATA=true assert_status 4 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'Podman did not answer' <<< "$out" || fail "unclear Podman refusal: $out"
unchanged "podman"

# A symbolic link where Lepton keeps a folder is never followed or deleted.
mkdir -p "$work/outside"; echo precious > "$work/outside/precious"
mv "$profile/internal" "$work/internal-real"
ln -s "$work/outside" "$profile/internal"
LEPTON_RESET_APP_DATA=true assert_status 4 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'not a real folder' <<< "$out" || fail "unclear link refusal: $out"
[[ "$(cat "$work/outside/precious")" == precious && -f "$save" ]] || fail "link refusal changed data"
rm "$profile/internal"; mv "$work/internal-real" "$profile/internal"
unchanged "link"

# leptron apply never resets.
LEPTON_LIBRARY_APPLY_ONLY=true LEPTON_RESET_APP_DATA=true assert_status 3 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'leptron apply, lepton-runtime launch --apply-only) does not reset game data' <<< "$out" || fail "unclear apply refusal: $out"
unchanged "apply"

# Leptron is changing the library (exclusive lock): the launch stops first.
exec {held}<"$library"
flock -x "$held"
LEPTON_RESET_APP_DATA=true assert_status 3 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'The Android Library is busy' <<< "$out" || fail "unclear busy refusal: $out"
exec {held}<&-
unchanged "busy"

# The library's drive is missing.
mv "$work/SD Card" "$work/away"
LEPTON_RESET_APP_DATA=true assert_status 3 launch > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'game file is missing.*reconnect' <<< "$out" || fail "unclear unavailable refusal: $out"
mv "$work/away" "$work/SD Card"
unchanged "unavailable"

# The reset --------------------------------------------------------------

# Without Leptron's settings: the runtime finds the library from the launch
# and the profile's own receipt, never from Leptron's configuration (R3).
settings="${XDG_CONFIG_HOME:-$HOME/.config}/lepton-x86_64"
[[ -d "$settings" ]] || fail "fixture without Leptron settings"
mv "$settings" "$work/leptron-settings"
: > "$work/message"
out="$(LEPTON_MESSAGE_FILE="$work/message" LEPTON_RESET_APP_DATA=true launch 2>&1)" || fail "managed reset failed: $out"
[[ ! -e "$settings" ]] || fail "the runtime wrote Leptron settings"
mv "$work/leptron-settings" "$settings"
! grep -q 'Refusing LEPTON_RESET_APP_DATA' <<< "$out" || fail "managed reset still refused"
grep -q "launched: managed=$library/org.example.game" <<< "$out" || fail "launch did not continue: $out"
grep -q 'creating new profile' <<< "$out" || fail "no fresh profile: $out"
# Android's data went: installed app, saves, settings, app files.
[[ ! -e "$save" && ! -e "$profile/baked/data_overlay" && ! -e "$profile/baked/data_workdir" ]] || fail "baked data kept"
[[ ! -e "$profile/internal" && ! -e "$profile/external/Android" ]] || fail "app data outside baked kept"
[[ ! -e "$profile/.lepton-removing" ]] || fail "trash left behind"
# A fresh profile: this runtime's fingerprint and a new, empty receipt.
[[ "$(cat "$profile/baked/lepton-runtime-fingerprint")" == "$current" ]] || fail "fingerprint"
python3 - "$profile/baked/lepton-managed.json" <<'PY' || fail "receipt not fresh"
import json, sys
value = json.load(open(sys.argv[1]))
assert value["package"] == "org.example.game" and value["installed"] is None, value
PY
# Kept: shared storage, every library file (APK, splits, OBB, previous
# version, metadata, Container Storage), Steam shortcut and artwork, the
# other profiles of the game and other games.
[[ "$(cat "$profile/external/Documents/note.txt")" == "my note" ]] || fail "shared storage lost"
[[ "$(library_files)" == "$library_before" ]] || fail "library files changed"
# The reset adopted this tool's base, preserved in the Library's shared store
# (a managed profile keeps no copy of its own).
base_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["runtime"]["base_id"])' "$profile/baked/profile.json")"
[[ -f "$library/.lepton/bases/$base_id/base.json" && ! -e "$profile/lepton-base" ]] || fail "reset base not in the Library store"
[[ "$(snapshot "$steam/userdata")" == "$steam_before" ]] || fail "Steam shortcut or artwork changed"
[[ "$(snapshot "$other")" == "$other_before" ]] || fail "the game's other profile changed"
[[ "$(snapshot "$neighbour")" == "$neighbour_before" ]] || fail "another game's profile changed"
# This profile's library receipt went (the install writes a new one); the
# other profile's stays.
[[ ! -e "$receipt" ]] || fail "stale receipt kept"
[[ "$(ls "$library/org.example.game/.profiles" | wc -l)" == 1 ]] || fail "other profile's receipt removed"
# The player is told, once the game closes, to remove the option.
[[ "$(head -n 1 "$work/message")" == '#lepton-notice' ]] || fail "no reset notice"
grep -q 'started with fresh Android data' "$work/message" || fail "notice text"
grep -q 'Remove LEPTON_RESET_APP_DATA=true' "$work/message" || fail "notice does not say to remove the option"
grep -q 'every launch deletes' "$work/message" || fail "notice does not explain a left option"
# A failure later in the launch replaces the notice.
LEPTON_MESSAGE_FILE="$work/message" lepton_tell_player "Android couldn't install org.example.game"
[[ "$(head -n 1 "$work/message")" == "Android couldn't install org.example.game" ]] || fail "failure hidden by notice"

# Left enabled: the next launch resets again (documented).
mkdir -p "${save%/*}"; echo "level=8" > "$save"
mkdir -p "$profile/external/Android/data/org.example.game"; echo again > "$profile/external/Android/data/org.example.game/save.dat"
out="$(LEPTON_RESET_APP_DATA=true launch 2>&1)" || fail "second reset failed: $out"
[[ ! -e "$save" && ! -e "$profile/external/Android" ]] || fail "option left enabled did not reset again"
grep -q 'Every launch with this option resets it again' <<< "$out" || fail "left option not logged"
[[ "$(library_files)" == "$library_before" ]] || fail "library changed on second reset"
# Without the option the data stays.
mkdir -p "${save%/*}"; echo "level=9" > "$save"
out="$(launch 2>&1)" || fail "normal launch failed: $out"
[[ "$(cat "$save")" == level=9 ]] || fail "data lost without the option"

# The display scripts title a notice differently from a failure.
grep -q 'title="Lepton: game data was reset"' "$repo/compat_tool/tools/lepton-display-common.sh" || fail "bridge title"
echo "PASS: LEPTON_RESET_APP_DATA resets an Android Library game's profile (baked, internal, Android/ storage, receipt) and keeps the library files, splits, OBBs, Container Storage, Steam shortcut, artwork, shared storage and other profiles; refused, changing nothing, while running, mounted, busy, unavailable, linked, under leptron apply or without Podman; notice to remove the option; left enabled it resets again"
