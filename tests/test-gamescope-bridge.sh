#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# lepton-gamescope-bridge: Desktop Mode is a movable window by default, fullscreen
# only on request; Gaming Mode keeps its SDL/X11 fullscreen command line and
# Steam window tagging. Fake gamescope/kscreen-doctor/X11 tools; clean env.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
bridge="$repo/compat_tool/tools/lepton-gamescope-bridge"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
real_grep="$(command -v grep)"
mkdir -p "$work/bin"
fake() { printf '#!/bin/bash\n%s\n' "$2" > "$work/bin/$1"; chmod +x "$work/bin/$1"; }
# Records its options (up to --) and Gaming Mode's environment, lives briefly
# so Gaming Mode can find and tag its window.
fake gamescope 'args=(); for a in "$@"; do [[ "$a" == -- ]] && break; args+=("$a"); done
echo "$$" > "$WORK/gamescope.pid"
echo "gamescope ${args[*]}" >> "$LOG"
echo "env SDL_VIDEODRIVER=${SDL_VIDEODRIVER:-} ENABLE_GAMESCOPE_WSI=${ENABLE_GAMESCOPE_WSI:-}" >> "$LOG"
# Like Lepton refusing a profile: leave a message for the bridge to show.
[[ -z "${FAKE_MESSAGE:-}" ]] || printf "%s\n" "$FAKE_MESSAGE" > "$LEPTON_MESSAGE_FILE"
[[ -z "${FAKE_LOG:-}" ]] || printf "%s\n" "$FAKE_LOG" > "$LEPTON_MESSAGE_FILE.log"
if [[ "${SDL_VIDEODRIVER:-}" == x11 ]]; then
    # Gaming Mode: run the wrapper on the nested X display, then optionally
    # dock (or undock) while the game runs.
    shift ${#args[@]}; shift
    DISPLAY=:9 WAYLAND_DISPLAY=gamescope-9 "$@"
    if [[ -n "${FAKE_DOCK_TO:-}" ]]; then sleep 0.3; echo "$FAKE_DOCK_TO" > "$WORK/external"; sleep 0.6; fi
    sleep 0.6
fi'
fake kscreen-doctor '[[ -n "${KSCREEN_JSON:-}" ]] || exit 1; printf "%s\n" "$KSCREEN_JSON"'
fake busctl '[[ -n "${GNOME_JSON:-}" && "$*" == *GetCurrentState* ]] || exit 1; printf "%s\n" "$GNOME_JSON"'
fake xdpyinfo 'echo "  dimensions:    1280x800 pixels (338x211 millimeters)"'
fake xwininfo 'echo "     0x400001 \"gamescope\": (\"gamescope\" \"gamescope\")  1280x800+0+0  +0+0"
echo "     0x500002 \"Lepton: game could not start\": (\"kdialog\")  600x300+0+0  +0+0"
echo "     0x500003 \"Lepton Binder Unavailable\": (\"kdialog\")  600x300+0+0  +0+0"'
fake xprop 'if [[ "$*" == *_NET_WM_PID* ]]; then echo "_NET_WM_PID(CARDINAL) = $(cat "$WORK/gamescope.pid" 2>/dev/null)"
elif [[ "$*" == *" STEAM_GAME" && "$*" != *-set* ]]; then echo "STEAM_GAME(CARDINAL) = ${SteamAppId:-}"
elif [[ "$*" == "-root GAMESCOPE_"* ]]; then
    # As on a Deck: Steam'"'"'s Gamescope (pid 500) has Xwayland servers 0 (:0 or
    # :5, Steam itself) and 1 (:1, games); only server 0 says whether the
    # display is external. :2 is another Gamescope that says the opposite.
    external="$(cat "$WORK/external" 2>/dev/null || true)"
    case "${DISPLAY:-}" in
        :0|:5) pid=500 server=0 ;;
        :1) pid=500 server=1 external="" ;;
        :2) pid=600 server=0; [[ -z "$external" ]] || external=$((1 - external)) ;;
        *) pid="" server="" external="" ;;
    esac
    case "${!#}" in
        GAMESCOPE_PID) value="$pid" ;;
        GAMESCOPE_XWAYLAND_SERVER_ID) value="$server" ;;
        GAMESCOPE_DISPLAY_IS_EXTERNAL) value="$external" ;;
        *) value="" ;;
    esac
    if [[ -n "$value" ]]; then echo "${!#}(CARDINAL) = $value"; else echo "${!#}:  not found."; fi
    echo "xprop DISPLAY=${DISPLAY:-} $*" >> "$WORK/root-queries"
elif [[ "$*" == *STEAM_TOUCH_CLICK_MODE* ]]; then echo "xprop DISPLAY=${DISPLAY:-} $*" >> "$LOG"
else echo "xprop $*" >> "$LOG"; fi'
fake kdialog 'echo "kdialog QT=${QT_QPA_PLATFORM:-} SCALE=${QT_SCALE_FACTOR:-} DISPLAY=${DISPLAY:-} $*" >> "$LOG"; [[ "${QT_QPA_PLATFORM:-}" != xcb ]] || sleep 0.5'
# Binder present: the bridge's preflight reads /proc/filesystems with grep.
fake grep "[[ \"\${!#}\" == /proc/filesystems ]] && exit \${FAKE_NO_BINDER:-0}; exec '$real_grep' \"\$@\""
fake direct-game 'echo "direct GAMESCOPE_WAYLAND_DISPLAY=${GAMESCOPE_WAYLAND_DISPLAY:-}" >> "$LOG"'

deck='{"outputs":[{"enabled":true,"priority":0,"rotation":8,"scale":1,"currentModeId":"1","modes":[{"id":"1","size":{"width":800,"height":1280}}]}]}'
monitor() { printf '{"outputs":[{"enabled":true,"priority":1,"rotation":1,"scale":%s,"currentModeId":"m","modes":[{"id":"m","size":{"width":%s,"height":%s}}]}]}' "$3" "$1" "$2"; }
base=(env -i PATH="$work/bin:/usr/bin:/bin" HOME="$work" WORK="$work" LOG="$work/log" SteamAppId=123)
kde=(XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR="$work")
gaming=(DISPLAY=:0 GAMESCOPE_WAYLAND_DISPLAY=gamescope-0)
python3 - "$work/wayland-0" <<'PY'
import socket, sys
s = socket.socket(socket.AF_UNIX)
s.bind(sys.argv[1])
PY
run() { rm -f "$work/log" "$work/gamescope.pid" "$work/external"; [[ -z "${EXTERNAL:-}" ]] || echo "$EXTERNAL" > "$work/external"; "${base[@]}" "$@" "$bridge" direct-game > "$work/out" 2> "$work/err" || fail "bridge failed: $* ($(cat "$work/err"))"; }
expect() { local got; got="$("$real_grep" '^gamescope ' "$work/log")"; [[ "$got" == "gamescope $1" ]] || fail "expected 'gamescope $1', got '$got'"; }
desktop_cmd() { echo "--backend wayland --expose-wayland ${2:+-f }-W ${1%x*} -H ${1#*x} -w ${1%x*} -h ${1#*x} --default-touch-mode ${3:-1}"; }
gaming_cmd() { echo "--backend sdl --expose-wayland -f -W ${1%x*} -H ${1#*x} -w ${1%x*} -h ${1#*x} --default-touch-mode ${2:-4}"; }
no_tagging() { ! "$real_grep" -q STEAM_GAME "$work/log" || fail 'desktop window tagged as a Steam X11 window'; }

# Desktop Mode default on a Steam Deck (panel 800x1280, rotated): 1024x640 window.
run "${kde[@]}" KSCREEN_JSON="$deck"
expect "$(desktop_cmd 1024x640)"; no_tagging
"$real_grep" -qx 'Lepton Desktop Mode touch mode: 1 (--default-touch-mode 1)' "$work/out"
"$real_grep" -q 'mode: desktop; resolution: 1024x640; windowed' "$work/out"
"$real_grep" -qx 'env SDL_VIDEODRIVER= ENABLE_GAMESCOPE_WSI=0' "$work/log"
# Size unknown (no kscreen-doctor answer): same safe window.
run "${kde[@]}"
expect "$(desktop_cmd 1024x640)"
# Other screens: 80% of the logical desktop, 16:10, even sizes.
run "${kde[@]}" KSCREEN_JSON="$(monitor 1920 1080 1)"; expect "$(desktop_cmd 1382x864)"
run "${kde[@]}" KSCREEN_JSON="$(monitor 2560 1440 1.5)"; expect "$(desktop_cmd 1228x768)"
run "${kde[@]}" KSCREEN_JSON="$(monitor 2560 1600 1)"; expect "$(desktop_cmd 2048x1280)"
# The old opt-in is now the default and still accepted.
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_DESKTOP_WINDOWED=1; expect "$(desktop_cmd 1024x640)"

# GNOME (no kscreen-doctor answer): Mutter's DisplayConfig over busctl. The
# primary logical monitor's current mode is used, rotated and scaled like KDE.
# mutter W H SCALE TRANSFORM [PRIMARY_FIRST]: a primary monitor DP-1 plus a
# non-primary 1280x1024 HDMI-A-1 listed first, so the primary must be chosen.
mutter() {
    printf '{"type":"(ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv})","data":[1,'
    printf '[[["HDMI-A-1","v","p","s"],[["1280x1024@60",1280,1024,60.0,1.0,[1.0],{"is-current":{"type":"b","data":true}}]],{}],'
    printf '[["DP-1","v","p","s"],[["1920x1080@60",1920,1080,60.0,1.0,[1.0],{}],["%sx%s@60",%s,%s,60.0,%s,[1.0],{"is-current":{"type":"b","data":true}}]],{}]],' "$1" "$2" "$1" "$2" "$3"
    printf '[[1920,0,1.0,0,false,[["HDMI-A-1","v","p","s"]],{}],[0,0,%s,%s,true,[["DP-1","v","p","s"]],{}]],{}]}' "$3" "$4"
}
gnome=(XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=GNOME WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR="$work")
run "${gnome[@]}" GNOME_JSON="$(mutter 3440 1440 1 0)"; expect "$(desktop_cmd 1842x1152)"  # height-limited
run "${gnome[@]}" GNOME_JSON="$(mutter 3440 1440 1 0)" LEPTON_DESKTOP_FULLSCREEN=1; expect "$(desktop_cmd 3440x1440 -f)"
"$real_grep" -q 'mode: desktop; resolution: 3440x1440; fullscreen' "$work/out"
run "${gnome[@]}" GNOME_JSON="$(mutter 2560 1440 1.5 0)"; expect "$(desktop_cmd 1228x768)"
run "${gnome[@]}" GNOME_JSON="$(mutter 800 1280 1 3)" LEPTON_DESKTOP_FULLSCREEN=1; expect "$(desktop_cmd 1280x800 -f)"
# Neither KDE nor GNOME answers: the same safe 1024x640 window.
run "${gnome[@]}"; expect "$(desktop_cmd 1024x640)"

# Every supported Gamescope touch mode is accepted explicitly on the desktop.
# In particular, touchscreen testing can restore passthrough (4).
for touch_mode in 0 1 4; do
    run "${kde[@]}" LEPTON_DESKTOP_TOUCH_MODE="$touch_mode"
    expect "$(desktop_cmd 1024x640 '' "$touch_mode")"; no_tagging
    "$real_grep" -qx "Lepton Desktop Mode touch mode: $touch_mode (--default-touch-mode $touch_mode)" "$work/out"
done
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_DESKTOP_FULLSCREEN=1 LEPTON_DESKTOP_TOUCH_MODE=4
expect "$(desktop_cmd 1280x800 -f 4)"
# Empty, out-of-range and non-integer values fail before Gamescope starts.
for touch_mode in '' -1 2 3 5 6 7 99 hover 04 1.0 '0 4' '--help' $'0\n4'; do
    rm -f "$work/log" "$work/gamescope.pid"
    if "${base[@]}" "${kde[@]}" LEPTON_DESKTOP_TOUCH_MODE="$touch_mode" "$bridge" direct-game > "$work/out" 2> "$work/err"; then
        fail "accepted invalid LEPTON_DESKTOP_TOUCH_MODE: $touch_mode"
    else
        result=$?
    fi
    [[ "$result" == 2 ]] || fail "invalid touch mode returned $result instead of 2"
    "$real_grep" -q 'Invalid LEPTON_DESKTOP_TOUCH_MODE:.*expected 0 (hover), 1 (left-click, default), or 4' "$work/err" || fail 'touch mode diagnostic missing'
    [[ ! -e "$work/log" && ! -e "$work/gamescope.pid" ]] || fail 'invalid touch mode launched a command'
done

# Explicit fullscreen: the main screen's real size, rotation applied.
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_DESKTOP_FULLSCREEN=1
expect "$(desktop_cmd 1280x800 -f)"; no_tagging
"$real_grep" -q 'resolution: 1280x800; fullscreen' "$work/out"
run "${kde[@]}" KSCREEN_JSON="$(monitor 2560 1440 1.5)" LEPTON_DESKTOP_FULLSCREEN=1; expect "$(desktop_cmd 2560x1440 -f)"
# Both requested: stay windowed, say so.
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_DESKTOP_FULLSCREEN=1 LEPTON_DESKTOP_WINDOWED=1
expect "$(desktop_cmd 1024x640)"; "$real_grep" -q 'both set; using a window' "$work/err"

# Custom resolution: Android's size and the window's; fullscreen only on request.
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_RESOLUTION=1600x900; expect "$(desktop_cmd 1600x900)"
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_RESOLUTION=1600x900 LEPTON_DESKTOP_FULLSCREEN=1; expect "$(desktop_cmd 1600x900 -f)"
run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_RESOLUTION=huge; expect "$(desktop_cmd 1024x640)"
"$real_grep" -q 'Invalid LEPTON_RESOLUTION: huge' "$work/err"

# Gaming Mode: SDL/X11 fullscreen at the X11 screen's size, Steam window tagged;
# Desktop Mode options do not apply.
for extra in "" LEPTON_DESKTOP_FULLSCREEN=1 LEPTON_DESKTOP_WINDOWED=1; do
    run "${gaming[@]}" ${extra:+"$extra"}
    expect "$(gaming_cmd 1280x800)"
    "$real_grep" -qx 'Lepton Gaming Mode touch mode: 4 (automatic: display type unknown)' "$work/out"
    "$real_grep" -qx 'env SDL_VIDEODRIVER=x11 ENABLE_GAMESCOPE_WSI=0' "$work/log"
    "$real_grep" -qx 'xprop -id 0x400001 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log" || fail 'Gaming Mode window not tagged'
    "$real_grep" -q 'mode: gaming; resolution: 1280x800; fullscreen' "$work/out"
done
run "${gaming[@]}" LEPTON_RESOLUTION=1920x1080; expect "$(gaming_cmd 1920x1080)"
run "${gaming[@]}" LEPTON_RESOLUTION=huge; expect "$(gaming_cmd 1280x800)"
# Experimental Gaming Mode overrides change only the touch argument.
for touch_mode in 0 1 4; do
    run "${gaming[@]}" LEPTON_GAMING_TOUCH_MODE="$touch_mode" LEPTON_DESKTOP_TOUCH_MODE=invalid LEPTON_RESOLUTION=1920x1080
    expect "$(gaming_cmd 1920x1080 "$touch_mode")"
    "$real_grep" -qx "Lepton Gaming Mode touch mode: $touch_mode (LEPTON_GAMING_TOUCH_MODE)" "$work/out"
    "$real_grep" -qx 'env SDL_VIDEODRIVER=x11 ENABLE_GAMESCOPE_WSI=0' "$work/log"
    "$real_grep" -qx 'xprop -id 0x400001 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log"
done
for touch_mode in '' -1 2 3 5 6 7 99 hover 04 1.0 '0 4' '--help' $'0\n4'; do
    rm -f "$work/log" "$work/gamescope.pid"
    if "${base[@]}" "${gaming[@]}" LEPTON_GAMING_TOUCH_MODE="$touch_mode" "$bridge" direct-game > "$work/out" 2> "$work/err"; then
        fail "accepted invalid LEPTON_GAMING_TOUCH_MODE: $touch_mode"
    else
        result=$?
    fi
    [[ "$result" == 2 ]] || fail "invalid Gaming Mode touch mode returned $result instead of 2"
    "$real_grep" -q 'Invalid LEPTON_GAMING_TOUCH_MODE:.*expected 0 (hover), 1 (left-click), or 4' "$work/err" || fail 'Gaming Mode touch diagnostic missing'
    [[ ! -e "$work/log" && ! -e "$work/gamescope.pid" ]] || fail 'invalid Gaming Mode touch mode launched a command'
done
# Automatic Gaming Mode touch: passthrough (4) on the built-in touchscreen,
# left-click (1) on an external display, where mode 4 would drop all mouse input.
gaming_fast=("${gaming[@]}" LEPTON_TOUCH_WATCH_INTERVAL=0.1)
EXTERNAL=0 run "${gaming_fast[@]}"; expect "$(gaming_cmd 1280x800 4)"
"$real_grep" -qx 'Lepton Gaming Mode touch mode: 4 (automatic: built-in display)' "$work/out" || fail 'built-in display not reported'
! "$real_grep" -q STEAM_TOUCH_CLICK_MODE "$work/log" || fail 'touch mode changed without docking'
EXTERNAL=1 run "${gaming_fast[@]}"; expect "$(gaming_cmd 1280x800 1)"
"$real_grep" -qx 'Lepton Gaming Mode touch mode: 1 (automatic: external display)' "$work/out" || fail 'external display not reported'
"$real_grep" -qx 'direct GAMESCOPE_WAYLAND_DISPLAY=gamescope-9' "$work/log" || fail 'Gaming Mode wrapper did not run the game'
# Docking and undocking while the game runs switch the nested display's mode.
EXTERNAL=0 run "${gaming_fast[@]}" FAKE_DOCK_TO=1; expect "$(gaming_cmd 1280x800 4)"
"$real_grep" -qx 'xprop DISPLAY=:9 -root -f STEAM_TOUCH_CLICK_MODE 32c -set STEAM_TOUCH_CLICK_MODE 1' "$work/log" || fail 'docking did not switch to mode 1'
"$real_grep" -qx 'Lepton Gaming Mode touch mode: 1 (automatic: now on the external display)' "$work/out" || fail 'docking not reported'
EXTERNAL=1 run "${gaming_fast[@]}" FAKE_DOCK_TO=0; expect "$(gaming_cmd 1280x800 1)"
"$real_grep" -qx 'xprop DISPLAY=:9 -root -f STEAM_TOUCH_CLICK_MODE 32c -set STEAM_TOUCH_CLICK_MODE 4' "$work/log" || fail 'undocking did not restore mode 4'
# Steam's display stays untouched, and no helper file is left behind.
! "$real_grep" -q 'DISPLAY=:0 .*STEAM_TOUCH_CLICK_MODE' "$work/log" || fail "changed Steam's own touch mode"
[[ -z "$(find "$work" -maxdepth 1 -name 'lepton-display.*')" ]] || fail 'display file left behind'
# Games get Gamescope's second Xwayland (:1), which does not say whether the
# display is external: the bridge asks Steam's own (server 0, here :5) of the
# same Gamescope, and ignores another Gamescope (:2) that says the opposite.
mkdir -p "$work/x11-sockets"; touch "$work/x11-sockets/"{X1,X2,X5,Xbogus}
game_display=(DISPLAY=:1 GAMESCOPE_WAYLAND_DISPLAY=gamescope-0 LEPTON_TOUCH_WATCH_INTERVAL=0.1 LEPTON_X11_SOCKET_DIR="$work/x11-sockets")
EXTERNAL=1 run "${game_display[@]}"; expect "$(gaming_cmd 1280x800 1)"
"$real_grep" -qx 'Lepton Gaming Mode touch mode: 1 (automatic: external display)' "$work/out" || fail 'external display not found from the game display'
EXTERNAL=0 run "${game_display[@]}"; expect "$(gaming_cmd 1280x800 4)"
"$real_grep" -qx 'Lepton Gaming Mode touch mode: 4 (automatic: built-in display)' "$work/out" || fail 'built-in display not found from the game display'
rm -f "$work/root-queries"
EXTERNAL=0 run "${game_display[@]}" FAKE_DOCK_TO=1; expect "$(gaming_cmd 1280x800 4)"
"$real_grep" -qx 'xprop DISPLAY=:9 -root -f STEAM_TOUCH_CLICK_MODE 32c -set STEAM_TOUCH_CLICK_MODE 1' "$work/log" || fail 'docking not followed from the game display'
# The display found is kept: the watcher asks it directly, not every socket.
[[ "$("$real_grep" -c 'DISPLAY=:2 ' "$work/root-queries")" -le 2 ]] || fail 'status display searched again on every check'
# Without Steam's Gamescope (no server 0 of the same pid): mode 4, unknown.
rm -f "$work/x11-sockets/X5"
EXTERNAL=1 run "${game_display[@]}"; expect "$(gaming_cmd 1280x800 4)"
"$real_grep" -qx 'Lepton Gaming Mode touch mode: 4 (automatic: display type unknown)' "$work/out" || fail 'unknown display not reported'
# An explicit mode is kept: no detection change, no live switching.
EXTERNAL=1 run "${gaming_fast[@]}" LEPTON_GAMING_TOUCH_MODE=4 FAKE_DOCK_TO=0; expect "$(gaming_cmd 1280x800 4)"
! "$real_grep" -q STEAM_TOUCH_CLICK_MODE "$work/log" || fail 'explicit touch mode was switched'

# Gaming overrides, including invalid values, never affect nested Desktop Mode.
for touch_mode in 0 1 4 '' invalid; do
    run "${kde[@]}" LEPTON_GAMING_TOUCH_MODE="$touch_mode"
    expect "$(desktop_cmd 1024x640)"; no_tagging
    run "${kde[@]}" KSCREEN_JSON="$deck" LEPTON_GAMING_TOUCH_MODE="$touch_mode" LEPTON_DESKTOP_TOUCH_MODE=4 LEPTON_DESKTOP_FULLSCREEN=1
    expect "$(desktop_cmd 1280x800 -f 4)"; no_tagging
done
# Desktop touch overrides (even invalid ones) never affect Gaming Mode.
for touch_mode in 0 4 6 '' invalid; do
    run "${gaming[@]}" LEPTON_DESKTOP_TOUCH_MODE="$touch_mode"
    expect "$(gaming_cmd 1280x800)"
    "$real_grep" -qx 'env SDL_VIDEODRIVER=x11 ENABLE_GAMESCOPE_WSI=0' "$work/log"
    "$real_grep" -qx 'xprop -id 0x400001 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log"
done
# Explicit mode overrides detection.
run "${kde[@]}" "${gaming[@]}" LEPTON_DISPLAY_MODE=gaming LEPTON_DESKTOP_TOUCH_MODE=invalid; expect "$(gaming_cmd 1280x800)"

# Uncertain detection never picks Gaming Mode's fullscreen on a Wayland desktop.
run WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR="$work" DISPLAY=:0
expect "$(desktop_cmd 1024x640)"; "$real_grep" -q 'display mode uncertain' "$work/err"
# A Gamescope session is Gaming Mode even with Wayland variables present.
run "${gaming[@]}" WAYLAND_DISPLAY=gamescope-0 XDG_RUNTIME_DIR="$work"; expect "$(gaming_cmd 1280x800)"
# X11 only: the desktop Wayland backend cannot run; previous path, with a warning.
run DISPLAY=:0; expect "$(gaming_cmd 1280x800)"; "$real_grep" -q 'no Wayland display' "$work/err"

# Experimental direct desktop path stays opt-in and unchanged: no Gamescope.
for extra in '' LEPTON_DESKTOP_TOUCH_MODE=4 LEPTON_DESKTOP_TOUCH_MODE=invalid LEPTON_GAMING_TOUCH_MODE=1 LEPTON_GAMING_TOUCH_MODE=invalid; do
    run "${kde[@]}" LEPTON_DESKTOP_DIRECT=1 ${extra:+"$extra"}
    ! "$real_grep" -q '^gamescope' "$work/log" || fail 'LEPTON_DESKTOP_DIRECT started Gamescope'
    "$real_grep" -qx 'direct GAMESCOPE_WAYLAND_DISPLAY=wayland-0' "$work/log"
done

# Normal launches show no popup and leave no message file behind.
run "${kde[@]}" KSCREEN_JSON="$deck"
! "$real_grep" -q '^kdialog' "$work/log" || fail 'popup without a message'
# A launch Lepton refused: its message as a popup once Gamescope exits.
# Desktop: a regular Wayland dialog.
mkdir -p "$work/.steam/steam"
run "${kde[@]}" KSCREEN_JSON="$deck" FAKE_MESSAGE='com.example.game cannot start. Nothing has been deleted.'
"$real_grep" -qx 'kdialog QT=wayland SCALE= DISPLAY= --title Lepton: game could not start --error com.example.game cannot start. Nothing has been deleted.' "$work/log" || fail 'desktop popup missing'
"$real_grep" -qx 'Details: ~/.steam/steam/logs/lepton-steamlaunch-123.log' "$work/log" || fail 'popup lacks the log location'
[[ -z "$(find "$work" -maxdepth 1 -name 'lepton-message.*')" ]] || fail 'message file left behind'
# A Library app logs under its App Profile's context: Lepton names that log.
run "${kde[@]}" KSCREEN_JSON="$deck" FAKE_MESSAGE='com.example.game cannot start.' \
    FAKE_LOG="/$work/.steam/steam/logs/lepton-steamlaunch-profile-abc123.log"
"$real_grep" -qx 'Details: ~/.steam/steam/logs/lepton-steamlaunch-profile-abc123.log' "$work/log" || fail 'popup names the wrong log'
[[ -z "$(find "$work" -maxdepth 1 -name 'lepton-message.*')" ]] || fail 'log record left behind'
# A recorded log elsewhere is not believed.
run "${kde[@]}" KSCREEN_JSON="$deck" FAKE_MESSAGE='com.example.game cannot start.' FAKE_LOG="/etc/passwd"
"$real_grep" -qx 'Details: ~/.steam/steam/logs/lepton-steamlaunch-123.log' "$work/log" || fail 'popup trusted a foreign log path'
# Without Steam the launcher logs to the state folder, and the popup says so.
rmdir "$work/.steam/steam" "$work/.steam"
run "${kde[@]}" KSCREEN_JSON="$deck" FAKE_MESSAGE='com.example.game cannot start.'
"$real_grep" -qx 'Details: ~/.local/state/lepton/logs/lepton-steamlaunch-123.log' "$work/log" || fail 'popup names the Steam log folder without Steam'
# Gaming Mode: scaled X11 dialog on Steam's display, tagged so Steam shows it.
run "${gaming[@]}" FAKE_MESSAGE='com.example.game cannot start.'
"$real_grep" -qx 'kdialog QT=xcb SCALE=2 DISPLAY=:0 --title Lepton: game could not start --error com.example.game cannot start.' "$work/log" || fail 'Gaming Mode popup missing'
"$real_grep" -qx 'xprop -id 0x500002 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log" || fail 'Gaming Mode popup not tagged'
"$real_grep" -qx 'xprop -id 0x400001 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log"
# Binder preflight uses the same popup, before any Gamescope starts.
for mode in kde gaming; do
    declare -n envs="$mode"; rm -f "$work/log"
    if "${base[@]}" "${envs[@]}" FAKE_NO_BINDER=1 "$bridge" direct-game > "$work/out" 2> "$work/err"; then fail 'started without Binder'; fi
    "$real_grep" -q -- '--title Lepton Binder Unavailable --error Android Binder kernel support is unavailable.' "$work/log" || fail "$mode Binder popup missing"
    ! "$real_grep" -q '^gamescope' "$work/log" || fail 'Gamescope started without Binder'
    unset -n envs
done
"$real_grep" -qx 'xprop -id 0x500003 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log" || fail 'Binder popup not tagged'

# SteamRT64 Gaming Mode (2026-11 Steam client): host X11 tools may be missing
# or unable to reach Steam's display. Each X11 step degrades with a message;
# none may end the launch silently (set -e), and Gamescope is never orphaned.
x11=(env -i PATH="$work/x11:$work/bin:/usr/bin:/bin" HOME="$work" WORK="$work" LOG="$work/log" SteamAppId=123 "${gaming[@]}")
x11_run() { rm -f "$work/log" "$work/gamescope.pid"; "${x11[@]}" "$@" "$bridge" direct-game > "$work/out" 2> "$work/err"; }
mkdir -p "$work/x11"
xfake() { printf '#!/bin/bash\n%s\n' "$2" > "$work/x11/$1"; chmod +x "$work/x11/$1"; }
missing_xdpyinfo() { xfake xdpyinfo 'echo "bash: xdpyinfo: command not found" >&2; exit 127'; }
# xdpyinfo unusable: the real size comes from the root window via xwininfo.
missing_xdpyinfo
xfake xwininfo 'if [[ "$*" == "-root" ]]; then printf "  Width: 1920\n  Height: 1080\n"; else exec "$WORK/bin/xwininfo" "$@"; fi'
x11_run || fail "launch ended when xdpyinfo was unusable: $(cat "$work/err")"
expect "$(gaming_cmd 1920x1080)"
"$real_grep" -q 'WARNING: xdpyinfo cannot read the X11 screen size on :0' "$work/err" || fail 'xdpyinfo failure not reported'
"$real_grep" -qx 'Screen size from xwininfo: 1920x1080' "$work/out"
"$real_grep" -qx 'xprop -id 0x400001 -f STEAM_GAME 32c -set STEAM_GAME 123' "$work/log" || fail 'window not tagged after size fallback'
"$real_grep" -qx 'Lepton Gaming Mode X11: DISPLAY=:0 XAUTHORITY=<unset>; xdpyinfo='"$work"'/x11/xdpyinfo xwininfo='"$work"'/x11/xwininfo xprop='"$work"'/bin/xprop awk='"$(command -v awk)" "$work/out" || fail 'X11 environment not logged'
# Neither tool can read the display: the documented 1280x800 fallback.
xfake xwininfo 'if [[ "$*" == "-root" ]]; then echo "xwininfo: error: unable to open display \":0\"" >&2; exit 1; fi; exec "$WORK/bin/xwininfo" "$@"'
x11_run || fail "launch ended when no X11 size was available: $(cat "$work/err")"
expect "$(gaming_cmd 1280x800)"
"$real_grep" -q 'WARNING: Invalid or unavailable resolution' "$work/err"
"$real_grep" -q 'xwininfo cannot read the X11 screen size either' "$work/err"
# An explicit size skips every query (the field workaround) and still tags.
x11_run LEPTON_RESOLUTION=1280x800 || fail 'explicit resolution launch failed'
expect "$(gaming_cmd 1280x800)"; ! "$real_grep" -q 'cannot read the X11 screen size' "$work/err"
rm -f "$work/x11/"*
# _NET_WM_PID unreadable: tagging is retried and reported; the bridge still
# waits for its Gamescope (which must not be orphaned) and passes its status.
xfake xprop 'echo "X Error of failed request: BadWindow" >&2; exit 1'
x11_run || fail "launch ended when xprop failed: $(cat "$work/err")"
"$real_grep" -q '^gamescope ' "$work/log" || fail 'Gamescope not started'
"$real_grep" -q 'WARNING: Gamescope window was not identified or tagged with STEAM_GAME 123' "$work/err"
! "$real_grep" -q 'stopped at line' "$work/err" || fail "bridge stopped early: $(cat "$work/err")"
[[ -s "$work/gamescope.pid" ]] && ! kill -0 "$(cat "$work/gamescope.pid")" 2>/dev/null || fail 'bridge returned while Gamescope still ran'
# STEAM_GAME cannot be set: reported, retried, no early exit.
xfake xprop 'if [[ "$*" == *_NET_WM_PID* ]]; then exec "$WORK/bin/xprop" "$@"; fi; [[ "$*" != *-set* ]] || { echo "X Error: BadAccess" >&2; exit 1; }'
x11_run || fail "launch ended when STEAM_GAME could not be set: $(cat "$work/err")"
"$real_grep" -q 'WARNING: could not set STEAM_GAME on Gamescope window 0x400001; retrying' "$work/err"
"$real_grep" -q 'WARNING: Gamescope window was not identified or tagged' "$work/err"
rm -f "$work/x11/"*
# Successful tagging is confirmed by reading STEAM_GAME back; the base layer
# order is logged read-only and never changed by the bridge.
xfake xprop 'case "$*" in *_NET_WM_PID*|*-set*) exec "$WORK/bin/xprop" "$@" ;; *-root*) echo "xprop $*" >> "$LOG"; echo "GAMESCOPECTRL_BASELAYER_APPID(CARDINAL) = 769, 123" ;; *) echo "STEAM_GAME(CARDINAL) = 123" ;; esac'
x11_run || fail 'tagged launch failed'
"$real_grep" -qx 'Assigned Steam AppID 123 to window 0x400001 (_NET_WM_PID '"$(cat "$work/gamescope.pid")"'; STEAM_GAME confirmed)' "$work/out" || fail "tag not confirmed: $(cat "$work/out")"
"$real_grep" -qx 'Gamescope base layer: 769, 123' "$work/out"
! "$real_grep" -q -- '-root.*-set\|-set.*GAMESCOPECTRL' "$work/log" || fail 'bridge changed the Gamescope layer order'
rm -f "$work/x11/"*
# STEAM_GAME reads back wrong: not reported as confirmed; one warning, retries,
# and the launch continues to its normal end (no termination, no orphan).
xfake xprop 'case "$*" in *_NET_WM_PID*|*-set*) exec "$WORK/bin/xprop" "$@" ;; *-root*) exit 1 ;; *) echo "STEAM_GAME(CARDINAL) = 999" ;; esac'
x11_run || fail "launch ended when STEAM_GAME could not be confirmed: $(cat "$work/err")"
! "$real_grep" -q 'STEAM_GAME confirmed' "$work/out" || fail 'unconfirmed STEAM_GAME reported as confirmed'
[[ "$("$real_grep" -c "reads back as '999', expected 123; retrying" "$work/err")" == 1 ]] || fail "readback warning missing or repeated: $(cat "$work/err")"
"$real_grep" -q 'WARNING: Gamescope window was not identified or tagged' "$work/err"
! kill -0 "$(cat "$work/gamescope.pid")" 2>/dev/null || fail 'Gamescope still running after the bridge'
rm -f "$work/x11/"*

# Lifecycle: the nested Gamescope never outlives the bridge.
# Long-running Gamescope that stops on TERM after its own (graceful) delay.
# Its PID file means "ready": written only once the TERM trap is installed.
xfake gamescope 'echo "gamescope $*" >> "$LOG"
trap '"'"'echo "gamescope got TERM" >> "$LOG"; /bin/sleep "${FAKE_STOP_DELAY:-0}"; echo "gamescope stopped cleanly" >> "$LOG"; kill "$!" 2>/dev/null; exit 0'"'"' TERM
echo "$$" > "$WORK/gamescope.pid"
/bin/sleep 60 & wait'
alive() { kill -0 "$1" 2>/dev/null; }
wait_for() { local n; for ((n = 0; n < 100; n++)); do "$@" && return 0; /bin/sleep 0.05; done; return 1; }
# 1. Unexpected error after Gamescope started: the bridge reports it and stops
#    Gamescope instead of leaving it (and Android) running. The failing
#    command first waits (at most 5s) for Gamescope to be ready for TERM.
xfake sleep 'n=0; while [ ! -s "$WORK/gamescope.pid" ] && [ "$n" -lt 100 ]; do n=$((n + 1)); /bin/sleep 0.05; done; exit 1'
xfake xwininfo 'exit 0'
if x11_run; then fail 'bridge ignored a failing command'; fi
"$real_grep" -qE '^ERROR: lepton-gamescope-bridge stopped at line [0-9]+: sleep 0.25 \(exit 1\)$' "$work/err" || fail "unexpected stop was silent: $(cat "$work/err")"
"$real_grep" -qx 'gamescope got TERM' "$work/log" || fail 'Gamescope not stopped after an unexpected error'
! alive "$(cat "$work/gamescope.pid")" || fail 'Gamescope orphaned after an unexpected error'
rm -f "$work/x11/sleep" "$work/x11/xwininfo"
# 2. Steam Stop (TERM) and Ctrl+C (INT) to the bridge: forwarded, and the
#    bridge waits for a slow graceful stop instead of returning early.
for sig in TERM INT; do
    rm -f "$work/log" "$work/gamescope.pid"
    env --default-signal=INT,TERM "${x11[@]}" FAKE_STOP_DELAY=1 "$bridge" direct-game > "$work/out" 2> "$work/err" &
    bridge_pid=$!
    wait_for "$real_grep" -q 'STEAM_GAME confirmed' "$work/out" || fail "$sig: bridge never tagged its window"
    kill "-$sig" "$bridge_pid"
    wait "$bridge_pid" || true
    "$real_grep" -qx 'gamescope stopped cleanly' "$work/log" || fail "$sig: bridge returned before Gamescope finished stopping"
    ! alive "$(cat "$work/gamescope.pid")" || fail "$sig: Gamescope still running after the bridge"
    ! "$real_grep" -q 'killing it' "$work/err" || fail "$sig: graceful stop was force-killed"
done
# 3. A Gamescope that ignores TERM is killed after LEPTON_BRIDGE_STOP_TIMEOUT.
xfake gamescope 'echo "$$" > "$WORK/gamescope.pid"; echo "gamescope $*" >> "$LOG"; trap "" TERM; exec /bin/sleep 60'
rm -f "$work/log" "$work/gamescope.pid"
env --default-signal=INT,TERM "${x11[@]}" LEPTON_BRIDGE_STOP_TIMEOUT=1 "$bridge" direct-game > "$work/out" 2> "$work/err" &
bridge_pid=$!
wait_for test -s "$work/gamescope.pid" || fail 'stubborn Gamescope never started'
/bin/sleep 0.3
kill -TERM "$bridge_pid"; wait "$bridge_pid" || true
"$real_grep" -q 'did not stop within 1s after TERM; killing it' "$work/err" || fail "stubborn Gamescope not reported: $(cat "$work/err")"
wait_for sh -c '! kill -0 "$1" 2>/dev/null' sh "$(cat "$work/gamescope.pid")" || fail 'stubborn Gamescope survived the bridge'
rm -f "$work/x11/"*

# Any other unexpected stop names its line and command instead of vanishing.
xfake sleep 'exit 1'
xfake xwininfo 'exit 0'
xfake gamescope 'echo "$$" > "$WORK/gamescope.pid"; echo "gamescope $*" >> "$LOG"; exec /bin/sleep 0.6'
if x11_run; then fail 'bridge ignored a failing command'; fi
"$real_grep" -qE '^ERROR: lepton-gamescope-bridge stopped at line [0-9]+: sleep 0.25 \(exit 1\)$' "$work/err" || fail "unexpected stop was silent: $(cat "$work/err")"
rm -f "$work/x11/"*

# The bridge never asks Gamescope for a borderless window.
! "$real_grep" -qE -- '(^|[[:space:]])(-b|--borderless)([[:space:]]|$)' "$bridge" || fail 'bridge passes --borderless'
echo 'PASS: gamescope bridge: desktop default 1, Gaming Mode automatic touch (4 built-in, 1 external, live on docking) and overrides 0/1/4, scoped validation and logging, window/fullscreen sizing and Steam tagging, direct Wayland unchanged, refused launches and missing Binder shown as popups; SteamRT64 Gaming Mode X11 failures degrade with messages (size fallback, confirmed STEAM_GAME readback, tagging retries, no silent stop, nested Gamescope never orphaned and given time for graceful Stop)'
