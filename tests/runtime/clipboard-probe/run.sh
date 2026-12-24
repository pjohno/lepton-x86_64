#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Host <-> Android clipboard check in a private nested KWin (virtual backend,
# its own D-Bus session), so the desktop session and its clipboard are untouched.
#   run.sh STAGE_DIR PROBE_APK OUT_DIR [--rendering MODE]
# Prints CLIPBOARD android_to_host=PASS|FAIL host_to_android=PASS|FAIL prelaunch=seen|missed
#   sensitive=kept|leaked|lost|unseen (only with --sensitive-first)
# --sensitive-first (first option): the app's only copy is marked sensitive;
#   success means the host kept its own text and Android pastes the secret.
# With LEPTON_CLIPBOARD_SHARING=false, also set EXPECT_SHARING=false: success
# then means nothing crossed in either direction.
# The nested compositor gets no input, so the Wayland selection serial is never
# refreshed: only orderings a user would also produce are asserted.
#  android_to_host  Android copies while the host selection predates the
#                   container (accepted with the keyboard-enter serial)
#  host_to_android  the host copies while the app has focus
#  prelaunch        host text copied before the container started, seen on first
#                   focus (informational: see the clipboard notes in the report)
set -Eeuo pipefail
STAGE=${1:?Usage: $0 STAGE_DIR PROBE_APK OUT_DIR [--rendering MODE]}
APK=${2:?}; OUT=${3:?}; shift 3
SENSITIVE_FIRST=false
if [[ "${1:-}" == --sensitive-first ]]; then SENSITIVE_FIRST=true; shift; set -- --setprop debug.lepton.clipprobe=sensitive_first "$@"; fi
REPO=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
mkdir -p "$OUT"
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
SOCKET=lepton-clip-$$
# Only KWin gets the private bus: Podman still needs the user's systemd.
setsid dbus-run-session -- kwin_wayland --virtual --no-lockscreen --no-global-shortcuts --no-kactivities \
    --socket "$SOCKET" --width 1280 --height 800 > "$OUT/kwin.log" 2>&1 &
KWIN=$!
RUN=''
cleanup() { [[ -z "$RUN" ]] || kill "$RUN" 2>/dev/null || true; wait "$RUN" 2>/dev/null || true
            kill -- "-$KWIN" 2>/dev/null || true; wait "$KWIN" 2>/dev/null || true; }
trap cleanup EXIT
for _ in $(seq 100); do [[ -S "$XDG_RUNTIME_DIR/$SOCKET" ]] && break; sleep 0.1; done
[[ -S "$XDG_RUNTIME_DIR/$SOCKET" ]] || { echo 'FAIL: nested KWin did not start' >&2; exit 1; }
export WAYLAND_DISPLAY=$SOCKET
unset DISPLAY GAMESCOPE_WAYLAND_DISPLAY
before="HOST-BEFORE-$$-$RANDOM"; during="HOST-DURING-$$-$RANDOM"
wl-copy "$before"
start=$(date +%s)
bash "$REPO/tests/runtime/run-apk.sh" --stage-dir "$STAGE" --apk "$APK" --expect-abi x86_64 --app \
    --timeout 120 --seconds 40 --display desktop "$@" --execute > "$OUT/run-apk.log" 2>&1 &
RUN=$!
log=''
for _ in $(seq 300); do
    for w in $(ls -td "$STAGE"/.jni-smoke-work.* 2>/dev/null); do
        [[ $(stat -c %Y "$w") -ge $start && -f "$w/app-logcat.log" ]] && { log="$w/app-logcat.log"; break; }
    done
    if [[ -n "$log" && -z "${at_read+x}" ]] && grep -q 'LEPTON_CLIP READ' "$log"; then
        at_read=$(timeout 5 wl-paste -n 2>/dev/null || true)
    fi
    [[ -n "$log" ]] && grep -q 'LEPTON_CLIP WROTE\|LEPTON_CLIP SENSITIVE_READ' "$log" && break
    kill -0 "$RUN" 2>/dev/null || break
    sleep 1
done
pasted=$(timeout 5 wl-paste -n 2>/dev/null || true)
marker=$([[ -n "$log" ]] && sed -n 's/.*LEPTON_CLIP WROTE text=//p' "$log" | head -1 | tr -d '\r' || true)
wl-copy "$during"
for _ in $(seq 15); do [[ -n "$log" ]] && grep -q "LEPTON_CLIP CHANGED text=$during" "$log" && break; sleep 1; done
# In --sensitive-first runs the loop above waited for SENSITIVE_READ, so
# "pasted" is the host clipboard after Android's only (sensitive) copy.
after_sensitive=''
[[ "$SENSITIVE_FIRST" != true ]] || after_sensitive=$pasted
wait "$RUN" || echo "run-apk exit $?" >> "$OUT/run-apk.log"; RUN=''
[[ -z "$log" ]] || cp "$log" "$OUT/app-logcat.log"
grep -h 'LEPTON_CLIP\|waydroidclipboard\|ClipboardService' "$OUT/app-logcat.log" 2>/dev/null | cut -c1-200 > "$OUT/clip-lines.txt" || true
a2h=FAIL; h2a=FAIL; pre=missed
[[ -n "$marker" && "$pasted" == "$marker" ]] && a2h=PASS
grep -q "LEPTON_CLIP CHANGED text=$during" "$OUT/clip-lines.txt" && h2a=PASS
grep -q -E "LEPTON_CLIP (READ .*|CHANGED )text=$before" "$OUT/clip-lines.txt" && pre=seen
printf 'host at first read: %s\nhost pasted: %s\nandroid marker: %s\n' "${at_read:-}" "$pasted" "$marker" >> "$OUT/clip-lines.txt"
secret=$(sed -n 's/.*LEPTON_CLIP SENSITIVE_WROTE text=//p' "$OUT/clip-lines.txt" | head -1 | tr -d '\r')
sensitive=unseen
if [[ -n "$secret" ]]; then
    if [[ "$after_sensitive" == "$secret" ]]; then sensitive=leaked
    elif grep -q "LEPTON_CLIP SENSITIVE_READ text=$secret" "$OUT/clip-lines.txt"; then sensitive=kept
    else sensitive=lost; fi
fi
printf 'host after sensitive copy: %s\n' "$after_sensitive" >> "$OUT/clip-lines.txt"
# kept: the host never saw it and Android pastes it; leaked: the host has it;
# lost: neither (Android pasted something else).
echo "CLIPBOARD android_to_host=$a2h host_to_android=$h2a prelaunch=$pre sensitive=$sensitive"
if [[ "$SENSITIVE_FIRST" == true ]]; then
    [[ "$sensitive" == kept && "$after_sensitive" == "$before" ]]
elif [[ "${EXPECT_SHARING:-true}" == false ]]; then
    # LEPTON_CLIPBOARD_SHARING=false: nothing crosses in either direction.
    [[ "$a2h" == FAIL && "$h2a" == FAIL ]]
else
    [[ "$a2h" == PASS && "$h2a" == PASS ]]
fi
