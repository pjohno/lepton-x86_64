#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run the security probe as an ordinary app in an isolated run-apk.sh test
# (private home, profile and Podman storage) and collect its results.
#   run.sh STAGE_DIR PROBE_APK OUT_DIR [run-apk options...]
# Writes OUT_DIR/secprobe.txt ("SECPROBE <check> EXPOSED|BLOCKED|INFO ...").
# The probe writes and removes one file in each host-mounted directory it can
# write: run it only through run-apk.sh's isolated test homes, never against a
# real Steam installation.
set -Eeuo pipefail
STAGE=${1:?Usage: $0 STAGE_DIR PROBE_APK OUT_DIR [run-apk options...]}
APK=${2:?}; OUT=${3:?}; shift 3
REPO=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
mkdir -p "$OUT"
start=$(date +%s)
bash "$REPO/tests/runtime/run-apk.sh" --stage-dir "$STAGE" --apk "$APK" --expect-abi x86_64 --app \
    --timeout 150 --seconds 45 "$@" --execute > "$OUT/run-apk.log" 2>&1 &
RUN=$!
log=''
for _ in $(seq 400); do
    for w in $(ls -td "$STAGE"/.jni-smoke-work.* 2>/dev/null); do
        [[ $(stat -c %Y "$w") -ge $start && -f "$w/app-logcat.log" ]] && { log="$w/app-logcat.log"; break; }
    done
    [[ -n "$log" ]] && grep -q 'SECPROBE DONE' "$log" && break
    kill -0 "$RUN" 2>/dev/null || break
    sleep 1
done
wait "$RUN" || echo "run-apk exit $?" >> "$OUT/run-apk.log"
# --profile runs keep their logs in the profile folder instead.
if [[ -z "$log" ]]; then
    dir=$(sed -n 's/.*logs retained at //p' "$OUT/run-apk.log" | tail -1)
    [[ -n "$dir" && -f "$dir/app-logcat.log" ]] && log="$dir/app-logcat.log"
fi
[[ -n "$log" ]] && cp "$log" "$OUT/app-logcat.log"
grep -ho 'SECPROBE .*' "$OUT/app-logcat.log" 2>/dev/null | grep -v '^SECPROBE *$' > "$OUT/secprobe.txt" || true
grep -q 'SECPROBE DONE' "$OUT/secprobe.txt" || { echo 'FAIL: probe did not finish' >&2; exit 1; }
! grep -q '^SECPROBE [a-z_]* FAIL' "$OUT/secprobe.txt" || { grep '^SECPROBE [a-z_]* FAIL' "$OUT/secprobe.txt" >&2; echo 'FAIL: functional check failed' >&2; exit 1; }
printf 'SECPROBE summary: %s EXPOSED, %s BLOCKED\n' \
    "$(grep -c '^SECPROBE [a-z_]* EXPOSED' "$OUT/secprobe.txt")" "$(grep -c '^SECPROBE [a-z_]* BLOCKED' "$OUT/secprobe.txt")"
