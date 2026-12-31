#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Launch-time Android Library decisions (android_library.sh with the real
# runtime helper): a launch is a Library launch when its target is
# ROOT/PACKAGE/FILE in a valid library, whatever Leptron's settings say.
# Nothing else uses the library, Container Storage is never shared, and
# nothing is created at a missing library's location.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$repo/tests/lib/assert-status.sh"
work="$(mktemp -d)"
work="$(realpath -e -- "$work")"
trap 'rm -rf -- "$work"' EXIT
export HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config"
mkdir -p "$HOME"
LEPTON_DIR="$repo/compat_tool/liblepton"
fail() { echo "FAIL: $*"; exit 1; }
print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*"; }
lepton_tell_player() { printf '%s\n' "$@" > "$work/popup"; }
die() { printf 'DIE: %s\n' "$*"; lepton_tell_player "$@"; exit 3; }
is_sysbake() { return 1; }
get_app_id() { print org.example.game; }

library="$work/SD Card/Android_Library"
mkdir -p "${library%/*}"
python3 -B - "$repo/compat_tool/tools" "$library" <<'PY'
import sys, uuid
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parents[1] / "tests/fixtures"))
import android_library as lib
root = lib.initialize(Path(sys.argv[2]))
app = root / "org.example.game"
(app / "obb").mkdir(parents=True)
apk = app / "org.example.game.apk"
apk.write_bytes(b"PK test")
digest = lib.sha256(apk)
lib.atomic_json(app / "config.json", dict(
    schema_version=1, package="org.example.game", format=".apk", name="Game", version_name="1",
    version_code=1, sha256=digest, revision=uuid.uuid4().hex, signers=None, apks={"base.apk": digest},
    launchable_activity=".Play", shared_folders={"defaults": [], "custom": []}))
PY
managed="$library/org.example.game/org.example.game.apk"
download="$HOME/Downloads/other.apk"

# Run one launch decision in a subshell; print the outcome.
resolve() {
    (
        source "$LEPTON_DIR/android_library.sh"
        unset LEPTON_SHARED_FOLDERS
        [[ -n "${KEEP_SWITCHES:-}" ]] || unset LEPTON_VIDEO_HWACCEL LEPTON_GAMEPAD_HOTPLUG
        lepton_library_resolve "$1"
        printf 'root=%s\nmanaged=%s\nactivity=%s\nsharing=%s\nvideo=%s\nhotplug=%s\n' "$LEPTON_LIBRARY_ROOT" \
            "$LEPTON_MANAGED_APP" "${APP_ACTIVITY:-}" "${LEPTON_SHARED_FOLDERS-unset}" \
            "${LEPTON_VIDEO_HWACCEL-unset}" "${LEPTON_GAMEPAD_HOTPLUG-unset}"
    )
}

# Library launches are recognised from the shortcut's target: ROOT/PACKAGE/FILE
# with a valid ROOT/.lepton-library.json and an app entry. Leptron's settings
# are never read, so the runtime works without Leptron installed (R3).
mv "$XDG_CONFIG_HOME/lepton-x86_64/android-library.json" "$work/settings.json"
out="$(resolve "$managed")"
grep -qx "root=$library" <<< "$out" || fail "library launch not recognised without Leptron's settings"
grep -qx "managed=$library/org.example.game" <<< "$out" || fail "managed APK not recognised"
grep -qx 'activity=.Play' <<< "$out" || fail "managed activity not used"
grep -qx 'sharing=none' <<< "$out" || fail "saved shared folders not applied"
grep -qx 'video=unset' <<< "$out" && grep -qx 'hotplug=unset' <<< "$out" || fail "switches set without a saved setting"
# The app's saved switches apply; a launch option the person set wins.
python3 - "$library/org.example.game/config.json" <<'PY'
import json, sys
config = json.load(open(sys.argv[1]))
config["launch_settings"] = {"video_hwaccel": True, "gamepad_hotplug": True}
json.dump(config, open(sys.argv[1], "w"))
PY
out="$(resolve "$managed")"
grep -qx 'video=true' <<< "$out" && grep -qx 'hotplug=true' <<< "$out" || fail "saved switches not applied: $out"
out="$(KEEP_SWITCHES=1 LEPTON_VIDEO_HWACCEL=false resolve "$managed")"
grep -qx 'video=false' <<< "$out" && grep -qx 'hotplug=true' <<< "$out" || fail "launch option did not win: $out"
# Damaged settings, or settings naming another library, change nothing.
mkdir -p "$XDG_CONFIG_HOME/lepton-x86_64"
echo '{' > "$XDG_CONFIG_HOME/lepton-x86_64/android-library.json"
out="$(resolve "$managed" 2>&1)" && grep -qx "managed=$library/org.example.game" <<< "$out" ||
    fail "damaged Leptron settings stopped a library launch"
! grep -qi 'configuration' <<< "$out" || fail "the runtime read Leptron's settings: $out"
printf '{"path": "%s", "id": "%s"}\n' "$work/other" "0123456789abcdef" > "$XDG_CONFIG_HOME/lepton-x86_64/android-library.json"
out="$(resolve "$managed")" && grep -qx "managed=$library/org.example.game" <<< "$out" ||
    fail "settings naming another library stopped a library launch"
mv "$work/settings.json" "$XDG_CONFIG_HOME/lepton-x86_64/android-library.json"

# Unmanaged launches, Steam games and Google Play: no library, and no
# Container Storage (decision 78), whether or not a library is connected.
mkdir -p "${download%/*}"; printf 'PK other' > "$download"
steam_game="$HOME/.local/share/Steam/steamapps/common/G/game.apk"
mkdir -p "${steam_game%/*}"; printf 'PK steam' > "$steam_game"
for target in "$download" "" "$steam_game"; do
    out="$(resolve "$target")" || fail "unrelated launch stopped: ${target:-Google Play}"
    grep -qx 'root=' <<< "$out" && grep -qx 'managed=' <<< "$out" || fail "library used for ${target:-Google Play}"
    ! grep -q 'Container Storage' <<< "$out" || fail "Container Storage mentioned for ${target:-Google Play}"
done

# The drive is disconnected: unrelated launches continue; the library game
# says its file is missing.
mv "$work/SD Card" "$work/elsewhere"
for target in "$download" "" "$steam_game"; do
    out="$(resolve "$target")" || fail "unrelated launch stopped: ${target:-Google Play}"
    grep -qx 'root=' <<< "$out" || fail "missing library used"
done
assert_status 3 resolve "$managed" > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'DIE: The game file is missing' <<< "$out" || fail "unclear missing-file error: $out"
grep -q 'reconnect' "$work/popup" || fail "no actionable popup"
[[ ! -e "$work/SD Card" ]] || fail "a replacement library location was created"

# A mount point left behind by the drive is not the library either.
mkdir -p "$library"
out="$(resolve "$download")" && grep -qx 'root=' <<< "$out" || fail "empty mount point used as library"
assert_status 3 resolve "$managed" > /dev/null
[[ -z "$(ls -A "$library")" ]] || fail "files created at the empty mount point"
rm -rf "$work/SD Card"

# Reconnected: normal operation resumes.
mv "$work/elsewhere" "$work/SD Card"
out="$(resolve "$managed")" && grep -qx "managed=$library/org.example.game" <<< "$out" || fail "reconnected library unused"

# An invalid marker is refused, never taken for an unmanaged launch, and
# left as it is.
marker="$library/.lepton-library.json"
cp -p "$marker" "$work/marker"
for damage in '{' '{"id": ""}' '[]'; do
    printf '%s\n' "$damage" > "$marker"
    assert_status 3 resolve "$managed" > "$work/refusal"
    grep -q 'DIE: .*Android Library marker' "$work/refusal" || fail "invalid marker ($damage) not refused: $(cat "$work/refusal")"
    [[ "$(cat "$marker")" == "$damage" ]] || fail "invalid marker changed"
done
rm "$marker"; ln -s "$work/marker" "$marker"
assert_status 3 resolve "$managed" > "$work/refusal"
grep -q 'DIE: .*Android Library marker' "$work/refusal" || fail "linked marker not refused"
rm "$marker"; cp -p "$work/marker" "$marker"
# A library app's files without the marker are neither managed nor taken
# for an ordinary APK (that would start a second profile).
mv "$marker" "$work/marker"
assert_status 3 resolve "$managed" > "$work/refusal"
grep -q 'DIE: .*no library marker' "$work/refusal" || fail "library without marker not refused: $(cat "$work/refusal")"
# An APK merely named like a package, without library metadata, is ordinary.
other="$work/Downloads/org.example.other/org.example.other.apk"
mkdir -p "${other%/*}"; printf 'PK' > "$other"
out="$(resolve "$other")" && grep -qx 'root=' <<< "$out" && grep -qx 'managed=' <<< "$out" ||
    fail "a folder without library metadata was taken for a library"
mv "$work/marker" "$marker"
out="$(resolve "$managed")" && grep -qx "managed=$library/org.example.game" <<< "$out" || fail "restored marker unused"

# An interrupted library file transaction (power lost while leptron update's
# accepted APK replaced the library APK): the launch finishes it, as leptron
# recover does, and starts the new version. Before the fix the launch stopped
# with "Interrupted library update" before reaching any recovery.
python3 -B - "$repo/compat_tool/tools" "$library" <<'PY'
import os, sys, uuid
from pathlib import Path
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).parents[1] / "tests/fixtures"))
import android_library as lib
app = Path(sys.argv[2]) / "org.example.game"
_, old, apk = lib.load_app(app.parent, app.name)
pending = app / lib.JOURNAL
pending.mkdir(mode=0o700)
(pending / apk.name).write_bytes(b"PK version 2")
lib.atomic_json(pending / "config.json", dict(old, version_name="2", version_code=2,
    sha256=lib.sha256(pending / apk.name), revision=uuid.uuid4().hex, launchable_activity=".PlayTwo",
    pending_obb={}))
try:
    lib.load_app(app.parent, app.name)
    raise SystemExit("journal not detected")
except lib.Interrupted:
    pass
PY
out="$(resolve "$managed" 2>&1)" || fail "launch stopped at an interrupted library update: $out"
grep -q 'Finished an interrupted library update for org.example.game' <<< "$out" || fail "recovery not reported"
grep -qx "managed=$library/org.example.game" <<< "$out" || fail "recovered app not managed"
grep -qx 'activity=.PlayTwo' <<< "$out" || fail "recovered launch did not use the new version"
[[ "$(cat "$managed")" == "PK version 2" && ! -e "$library/org.example.game/.update" ]] || fail "journal not committed"
[[ "$(cat "$library/org.example.game/.previous/org.example.game.apk")" == "PK test" ]] || fail "previous APK not kept"
# A second launch finds nothing left to do.
out="$(resolve "$managed" 2>&1)" && ! grep -q 'Finished an interrupted' <<< "$out" || fail "recovered twice"

# An unmanaged launch must not reuse a managed profile, and vice versa a
# profile without a receipt stays legacy.
profile="$work/profile/baked"
mkdir -p "$profile"
(source "$LEPTON_DIR/android_library.sh"; lepton_managed_profile "$profile" existing) || fail "legacy profile refused"
printf '{"schema_version": 1, "package": "org.example.game", "installed": null, "pending": null}\n' \
    > "$profile/lepton-managed.json"
source "$LEPTON_DIR/android_library.sh"
assert_status 3 lepton_managed_profile "$profile" existing > "$work/refusal"
out="$(cat "$work/refusal")"
grep -q 'belongs to an Android Library app' <<< "$out" || fail "unclear managed-profile error"

# #79: only a normal session of a Library launch counts towards deleting
# migration backups: the game started, 30 s or more, not an apply-only boot.
(
    LEPTON_MANAGED_APP="$work/app" LEPTON_LIBRARY_ROOT="$library"
    get_baked_app_data_dir() { print "$profile"; }
    lepton_library_helper() { printf '%s\n' "$*" >> "$work/ended"; }
    : > "$work/ended"
    lepton_managed_session_ended "$((EPOCHSECONDS - 31))"
    [[ "$(cat "$work/ended")" == "ended $library org.example.game $profile" ]] || fail "normal session not counted"
    : > "$work/ended"
    lepton_managed_session_ended "$((EPOCHSECONDS - 5))"
    lepton_managed_session_ended ""
    LEPTON_LIBRARY_APPLY_ONLY=true lepton_managed_session_ended "$((EPOCHSECONDS - 600))"
    [[ ! -s "$work/ended" ]] || fail "short, unknown or apply-only session counted"
    lepton_library_helper() { return 1; }
    lepton_managed_session_ended "$((EPOCHSECONDS - 60))" > "$work/warning" 2>&1 || fail "a helper failure failed the launch"
    grep -q 'could not update the migration backups' "$work/warning" || fail "helper failure not reported"
    LEPTON_MANAGED_APP=""
    lepton_library_helper() { echo called >> "$work/ended"; }
    lepton_managed_session_ended "$((EPOCHSECONDS - 60))"
    [[ ! -s "$work/ended" ]] || fail "an unmanaged launch counted"
)

echo "PASS: library launches recognised from the target without Leptron settings; unmanaged, Steam and Google Play launches without library or Container Storage; missing game file; nothing created on a missing drive; reconnection; invalid markers refused; managed profile reuse; interrupted library update finished at launch; only normal Library sessions count towards migration backup deletion"
