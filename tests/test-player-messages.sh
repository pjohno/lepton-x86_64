#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Launch failures reach the player: die() and the other launch exits leave a
# message for the Gamescope bridge's popup (LEPTON_MESSAGE_FILE). The first,
# most specific message wins; nothing is written without the bridge's file.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
for fn in lepton_tell_player lepton_notice_player die; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/utils.sh")"
done
eval "$(grep '^LEPTON_NOTICE_LINE=' "$repo/compat_tool/liblepton/utils.sh")"
msg="$work/message"
# die: logged on stderr and shown to the player, then exits 1.
: > "$msg"
if (LEPTON_MESSAGE_FILE="$msg" die "This game only contains ARM64 code." "Select an NDK tool.") 2> "$work/err"; then fail 'die returned'; fi
[[ "$(cat "$msg")" == $'This game only contains ARM64 code.\nSelect an NDK tool.' ]] || fail 'die message not passed on'
grep -qx 'This game only contains ARM64 code.' "$work/err"
# A specific message is kept; the generic die that follows does not replace it.
(LEPTON_MESSAGE_FILE="$msg" die "Profile safety check failed; existing data preserved") 2>/dev/null || true
[[ "$(head -1 "$msg")" == 'This game only contains ARM64 code.' ]] || fail 'specific message overwritten'
# No bridge file, a missing file or a symlink: log only.
(die "outside a game launch") 2>/dev/null || true
(LEPTON_MESSAGE_FILE="$work/missing" die x) 2>/dev/null || true; [[ ! -e "$work/missing" ]]
ln -s "$work/target" "$work/link"
(LEPTON_MESSAGE_FILE="$work/link" die x) 2>/dev/null || true; [[ ! -e "$work/target" ]]
# A notice (a game that started, such as after a data reset) is marked for
# the bridge's title, never replaces a failure, and gives way to one.
: > "$msg"
LEPTON_MESSAGE_FILE="$msg" lepton_notice_player "Game data was reset."
[[ "$(cat "$msg")" == $'#lepton-notice\nGame data was reset.' ]] || fail 'notice not marked'
(LEPTON_MESSAGE_FILE="$msg" die "Android couldn't install the game.") 2>/dev/null || true
[[ "$(cat "$msg")" == "Android couldn't install the game." ]] || fail 'failure hidden behind a notice'
LEPTON_MESSAGE_FILE="$msg" lepton_notice_player "late notice"
[[ "$(cat "$msg")" == "Android couldn't install the game." ]] || fail 'notice replaced a failure'
(LEPTON_MESSAGE_FILE="$work/link" lepton_notice_player x); [[ ! -e "$work/target" ]] || fail 'notice through a link'
# The bridge shows a notice under its own title, without the marker line.
(
    eval "$(sed -n '/^show_launch_message() {/,/^}/p' "$repo/compat_tool/tools/lepton-display-common.sh")"
    lepton_dialog() { printf 'TITLE=%s\n%s\n' "$1" "$2"; }
    message_file="$work/shown"; app_id=7
    printf '#lepton-notice\nGame data was reset.\n' > "$message_file"
    show_launch_message > "$work/dialog"
    printf 'It failed.\n' > "$message_file"
    show_launch_message >> "$work/dialog"
)
grep -qx 'TITLE=Lepton: game data was reset' "$work/dialog" || fail 'notice title'
grep -qx 'TITLE=Lepton: game could not start' "$work/dialog" || fail 'failure title'
! grep -q '#lepton-notice' "$work/dialog" || fail 'marker shown to the player'
# The launch exits that used to be silent now go through die / the player.
lepton="$repo/compat_tool/lepton"
grep -q 'die "This file doesn.t look like an Android app' "$lepton" || fail 'no-package exit is silent'
grep -q 'die "Android can.t start ${APP_PACKAGE_ID:-this game}: its APK names no app to launch' "$lepton" || fail 'malformed-APK exit is silent'
grep -q "die \"This Lepton tool's files are incomplete" "$repo/compat_tool/liblepton/baking.sh" || fail 'unbaked exit is silent'
# A failed install ends the launch with a message instead of leaving Android
# waiting for the app (a black screen until Stop); the profile is kept.
branch="$(sed -n '/elif app_install_needed; then/,/^        fi$/p' "$lepton")"
grep -q 'lepton_tell_player "Android couldn.t install' <<< "$branch" || fail 'install failure is silent'
grep -q 'Nothing has been deleted' <<< "$branch"
after="$(grep -A4 'lepton_tell_player "Android couldn' <<< "$branch")"
grep -qx ' *teardown' <<< "$after" && grep -qx ' *exit 1' <<< "$after" || fail 'install failure does not end the launch'
! grep -qE 'clear_baked_app_data|rm -rf' <<< "$branch" || fail 'install failure path deletes data'
echo 'PASS: player messages: die and silent launch exits reach the popup; specific message kept; notices marked, titled and never hiding a failure; log only without the bridge; failed install ends the launch, data kept'
