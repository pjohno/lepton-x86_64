#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Ends the helper and the app abruptly in the middle of rendering, several
# times, and checks that SteamVR survives. Needs SteamVR with a headset.
#   stop-test.sh OUT_DIR [ROUNDS]
out="$1"; rounds="${2:-6}"; sock="$XDG_RUNTIME_DIR/lepton-xr-stop.sock"
ids() { echo "$(pgrep -x vrserver) $(pgrep -x vrcompositor)"; }
before="$(ids)"; [[ "$before" =~ [0-9]+\ [0-9]+ ]] || { echo "SKIP: SteamVR is not running with a headset"; exit 77; }
for ((i = 1; i <= rounds; i++)); do
    "$out/lepton-openxr-bridge" "$sock" 2>"$out/stop.log" & helper=$!
    until [[ -S "$sock" ]]; do sleep 0.05; done
    LEPTON_XR_SOCKET="$sock" "$out/smoke" "$out/libopenxr_lepton_pc.so" 20 >/dev/null 2>&1 & app=$!
    for ((k = 0; k < 100; k++)); do grep -q 'frame 1:' "$out/stop.log" && break; sleep 0.1; done
    sleep "0.$((RANDOM % 900 + 100))"
    if ((i % 2)); then how=helper; kill -TERM "$helper"; else how=app; kill -KILL "$app"; fi
    for ((k = 0; k < 50; k++)); do grep -q ': done' "$out/stop.log" && break; sleep 0.1; done
    kill "$helper" "$app" 2>/dev/null; wait "$helper" "$app" 2>/dev/null
    grep -q 'frame 1:' "$out/stop.log" && grep -q ': done' "$out/stop.log" || { echo "FAIL round $i ($how): no clean exit"; cat "$out/stop.log"; exit 1; }
    sleep 1.5
    [[ "$(ids)" == "$before" ]] || { echo "FAIL round $i ($how): SteamVR restarted or died ($before -> $(ids))"; exit 1; }
    echo "round $i: stopped the $how mid-frame, SteamVR fine"; rm -f "$sock"
done
echo PASS
