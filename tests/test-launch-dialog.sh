#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# lepton-launch-dialog (MT-005): the launch checks' dialogs use the bridge's
# Gaming Mode route (a scaled kdialog on Steam's X11 display, tagged with the
# game's AppID) and a regular dialog on a desktop; OK/Yes is exit 0, anything
# else 1, nothing to show it with 3. Fake kdialog, zenity and X11 tools.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
helper="$repo/compat_tool/tools/lepton-launch-dialog"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir -p "$work/bin"
fake() { printf '#!/bin/bash\n%s\n' "$2" > "$work/bin/$1"; chmod +x "$work/bin/$1"; }
# kdialog: records how it was run; its answer is FAKE_ANSWER (0 OK/Yes, 1 No).
fake kdialog 'printf "kdialog QT=%s SCALE=%s DISPLAY=%s" "${QT_QPA_PLATFORM:-}" "${QT_SCALE_FACTOR:-}" "${DISPLAY:-}" >> "$LOG"
printf " [%s]" "$@" >> "$LOG"; echo >> "$LOG"
[[ "${QT_QPA_PLATFORM:-}" != xcb ]] || sleep 0.3
exit "${FAKE_ANSWER:-0}"'
fake zenity 'printf "zenity"  >> "$LOG"; printf " [%s]" "$@" >> "$LOG"; echo >> "$LOG"; exit "${FAKE_ANSWER:-0}"'
fake xwininfo '[[ -n "${FAKE_NO_WINDOW:-}" ]] || echo "     0x500009 \"Lepton: copy game data\": (\"kdialog\")  600x300+0+0  +0+0"'
fake xprop 'echo "xprop DISPLAY=${DISPLAY:-} $*" >> "$LOG"'
base=(env -i PATH="$work/bin:/usr/bin:/bin" HOME="$work" LOG="$work/log")
gaming=(DISPLAY=:0 GAMESCOPE_WAYLAND_DISPLAY=gamescope-0 SteamAppId=4242)
kde=(XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE WAYLAND_DISPLAY=wayland-0)
run() { rm -f "$work/log"; status=0; "${base[@]}" "$@" > "$work/out" 2> "$work/err" || status=$?; }
log() { cat "$work/log" 2>/dev/null || true; }

# Gaming Mode: a question on Steam's X11 display, scaled, with its labels,
# tagged with the AppID; Yes is 0.
run "${gaming[@]}" "$helper" question 'Lepton: copy game data' 'Copy it?' 'Copy data' 'Exit'
[[ $status == 0 ]] || fail "Gaming Mode Yes: status $status"
grep -qxF 'kdialog QT=xcb SCALE=2 DISPLAY=:0 [--title] [Lepton: copy game data] [--no-label] [Exit] [--yes-label] [Copy data] [--yesno] [Copy it?]' "$work/log" ||
    fail "Gaming Mode question: $(log)"
grep -qxF 'xprop DISPLAY=:0 -id 0x500009 -f STEAM_GAME 32c -set STEAM_GAME 4242' "$work/log" || fail "not tagged: $(log)"
# No (or closed) is 1.
run "${gaming[@]}" FAKE_ANSWER=1 "$helper" question 'Lepton: copy game data' 'Copy it?' 'Copy data' 'Exit'
[[ $status == 1 ]] || fail "Gaming Mode No: status $status"
# An info with one Exit button (the success message).
run "${gaming[@]}" "$helper" info 'Lepton: copy game data' 'Copied.' 'Exit'
grep -qxF 'kdialog QT=xcb SCALE=2 DISPLAY=:0 [--title] [Lepton: copy game data] [--ok-label] [Exit] [--msgbox] [Copied.]' "$work/log" ||
    fail "Gaming Mode info: $(log)"
# A window that cannot be tagged would stay behind Steam: closed, not 0.
run "${gaming[@]}" FAKE_NO_WINDOW=1 "$helper" question 'Lepton: copy game data' 'Copy it?' 'Copy data' 'Exit'
[[ $status == 1 ]] || fail "untagged window: status $status"
grep -q 'Could not identify the kdialog window' "$work/err" || fail 'untagged window not reported'
# A non-Steam shortcut's AppID comes from SteamGameId, as in the bridge.
run DISPLAY=:0 GAMESCOPE_WAYLAND_DISPLAY=gamescope-0 SteamGameId="$(python3 -c "print((3000000100 << 32) | 0x02000000)")" \
    "$helper" error 'Lepton: copy game data' 'No.'
grep -qF 'STEAM_GAME 3000000100' "$work/log" || fail "SteamGameId AppID: $(log)"

# KDE desktop: a regular Wayland dialog, nothing tagged.
run "${kde[@]}" "$helper" info 'Lepton: copy game data' 'Copied.' 'Exit'
[[ $status == 0 ]] || fail "desktop: status $status"
grep -qxF 'kdialog QT=wayland SCALE= DISPLAY= [--title] [Lepton: copy game data] [--ok-label] [Exit] [--msgbox] [Copied.]' "$work/log" ||
    fail "desktop info: $(log)"
! grep -q '^xprop' "$work/log" || fail 'desktop dialog tagged'
# LEPTON_DIALOG=zenity: zenity with the same labels.
run "${kde[@]}" LEPTON_DIALOG=zenity FAKE_ANSWER=1 "$helper" question 'T' 'Copy it?' 'Copy data' 'Exit'
[[ $status == 1 ]] || fail "zenity No: status $status"
grep -qxF 'zenity [--question] [--ok-label=Copy data] [--cancel-label=Exit] [--no-markup] [--title=T] [--text=Copy it?]' "$work/log" ||
    fail "zenity question: $(log)"
# Gaming Mode without an AppID cannot tag: an ordinary window instead.
run DISPLAY=:0 GAMESCOPE_WAYLAND_DISPLAY=gamescope-0 "$helper" error 'T' 'No.'
grep -q '^kdialog QT=xcb SCALE= DISPLAY=:0 ' "$work/log" || fail "no AppID: $(log)"
# A local-desktop installation outside SteamOS is always on the desktop.
mkdir -p "$work/tool/tools"
cp "$helper" "$repo/compat_tool/tools/lepton-dialog-common.sh" "$work/tool/tools/"
echo local-desktop > "$work/tool/install-profile"
if ! grep -Eq '^ID=("steamos"|steamos)$' /etc/os-release 2>/dev/null; then
    run "${gaming[@]}" WAYLAND_DISPLAY=wayland-0 "$work/tool/tools/lepton-launch-dialog" error 'T' 'No.'
    grep -q '^kdialog QT=wayland ' "$work/log" || fail "local-desktop: $(log)"
fi

# Nothing to show it on: 3, and nothing run.
run SteamAppId=4242 "$helper" error 'T' 'No.'
[[ $status == 3 && ! -e "$work/log" ]] || fail "no display: status $status"
mkdir -p "$work/plain"   # the basic tools, but neither kdialog nor zenity
for tool in realpath dirname cat grep timeout; do ln -s "$(command -v "$tool")" "$work/plain/$tool"; done
run "${kde[@]}" PATH="$work/plain" /bin/bash "$helper" error 'T' 'No.'
[[ $status == 3 ]] || fail "no dialog tool: status $status"
run "${gaming[@]}" "$helper" error 'T'
[[ $status == 2 ]] || fail "usage: status $status"
run "${gaming[@]}" "$helper" sideways 'T' 'x'
[[ $status == 2 ]] || fail "unknown kind: status $status"

echo 'PASS: launch dialog: Gaming Mode kdialog scaled on X11 and tagged with the AppID (also from SteamGameId), Yes/No and Exit labels, untagged windows closed; desktop and zenity dialogs; local-desktop on the desktop; no display or tool reported (3); usage refused'
