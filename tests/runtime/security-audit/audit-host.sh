#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Boot STAGE with run-apk.sh (APK running), then record the container's
# security configuration from the host and from inside as container root.
#   audit-host.sh STAGE APK OUT [run-apk options...]
set -Eeuo pipefail
STAGE=${1:?}; APK=${2:?}; OUT=${3:?}; shift 3
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$OUT"
start=$(date +%s)
bash "$HERE/../run-apk.sh" --stage-dir "$STAGE" --apk "$APK" --app --timeout 150 --seconds 75 "$@" --execute > "$OUT/run-apk.log" 2>&1 &
RUN=$!
work=''
for _ in $(seq 240); do
    for w in $(ls -td "$STAGE"/.jni-smoke-work.* 2>/dev/null); do
        [[ $(stat -c %Y "$w") -ge $start ]] && { work=$w; break; }
    done
    [[ -n "$work" && -f "$work/app-pid.txt" && -s "$work/app-pid.txt" ]] && break
    kill -0 "$RUN" 2>/dev/null || break
    sleep 1
done
P="$work/bin/podman"
c=$("$P" ps --format '{{.Names}}' | grep '^lepton-' | head -1)
echo "work=$work container=$c" > "$OUT/meta.txt"
"$P" inspect "$c" > "$OUT/inspect.json"
cat "$HERE/audit-inside.sh" | "$P" exec -i "$c" /system/bin/sh > "$OUT/inside.txt" 2>&1 || true
"$P" exec "$c" /system/bin/getprop > "$OUT/getprop.txt" 2>&1 || true
# Which host directories can container root write? Probe each bind mount
# destination that is a directory (run-apk's homes and stages are test data).
python3 -I - "$OUT/inspect.json" <<'PY' > "$OUT/bind-dirs.txt" || true
import json, sys
for m in json.load(open(sys.argv[1]))[0]["Mounts"]:
    if m.get("Type") == "bind":
        print(m["Destination"], ",".join(m.get("Options", [])), "RW" if m.get("RW") else "RO", m["Source"], sep="\t")
PY
while IFS=$'\t' read -r dest opts rw src; do
    [[ -d "$src" ]] || continue
    res=$("$P" exec "$c" /system/bin/sh -c 'f="$1/.lepton-audit-probe"; if (echo x > "$f") 2>/dev/null; then rm -f "$f"; echo WRITABLE; else echo not-writable; fi' sh "$dest" 2>&1)
    printf '%s\t%s\t%s\n' "$res" "$rw" "$dest"
done < "$OUT/bind-dirs.txt" > "$OUT/host-dir-writability.txt"
"$P" exec "$c" /system/bin/logcat -d -b all > "$OUT/logcat-all.txt" 2>&1 || true
grep -E 'avc: *denied' "$OUT/logcat-all.txt" > "$OUT/avc.txt" || true
ss -ltnup > "$OUT/host-listeners.txt" 2>&1 || true
# The pasta command line shows what is forwarded and on which address.
ps -eo pid,lstart,args | grep '[p]asta' > "$OUT/pasta.txt" 2>&1 || true
# Reachability of each debug port on loopback and on the host's LAN address.
lan=$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}')
for label in adb_port gdb_port lldb_port; do
    port=$("$P" inspect -f "{{ index .Config.Labels \"$label\" }}" "$c" 2>/dev/null || true)
    for addr in 127.0.0.1 ${lan:+"$lan"}; do
        python3 -I - "$addr" "$port" "$label" <<'PY' >> "$OUT/reachability.txt" 2>&1 || true
import socket, sys
addr, port, label = sys.argv[1], sys.argv[2], sys.argv[3]
if not port.isdigit():
    print(f"{label} {addr}: no port"); sys.exit()
s = socket.socket(); s.settimeout(3)
try:
    s.connect((addr, int(port))); print(f"{label} {addr}:{port} OPEN")
except OSError as e:
    print(f"{label} {addr}:{port} closed ({e.__class__.__name__})")
PY
    done
done
# An adb client on loopback, through the stage's own adb.
adbp=$("$P" inspect -f '{{ index .Config.Labels "adb_port" }}' "$c" 2>/dev/null || true)
ADB="$STAGE/tools/platform-tools/adb"
if [[ "$adbp" =~ ^[0-9]+$ && -x "$ADB" ]]; then
    srv=$((adbp + 10000))
    # The launcher's key, from the isolated home run-apk gives the launcher.
    key="$work/home/.local/share/lepton/adb/adbkey"
    mkdir -p "$OUT/nokey-home" "$OUT/key-home"
    # user builds leave adbd off; start it exactly as the launcher's adb install does.
    {
        echo "== before"
        "$P" exec "$c" /system/bin/sh -c 'for p in ro.build.type ro.debuggable init.svc.adbd sys.usb.config persist.sys.usb.config; do echo "$p=$(getprop $p)"; done' 2>&1
        "$P" exec "$c" /system/bin/sh -c '[ "$(getprop init.svc.adbd)" = running ] || setprop sys.usb.config adb' 2>&1
        sleep 3
        echo "== after the launcher's on-demand start"
        "$P" exec "$c" /system/bin/sh -c 'for p in init.svc.adbd sys.usb.config; do echo "$p=$(getprop $p)"; done' 2>&1
    } > "$OUT/adb-on-demand.txt" 2>&1 || true
    {
        echo "== /adb_keys in the container"
        "$P" exec "$c" /system/bin/sh -c 'ls -l /adb_keys /data/misc/adb 2>&1; wc -l < /adb_keys' 2>&1
        echo "== without a key (expect unauthorized when ro.adb.secure=1)"
        env -u ADB_VENDOR_KEYS HOME="$OUT/nokey-home" timeout 20 "$ADB" -P "$((srv + 1))" connect "localhost:$adbp" 2>&1
        sleep 3
        env -u ADB_VENDOR_KEYS HOME="$OUT/nokey-home" timeout 10 "$ADB" -P "$((srv + 1))" devices 2>&1
        env -u ADB_VENDOR_KEYS HOME="$OUT/nokey-home" timeout 15 "$ADB" -P "$((srv + 1))" -s "localhost:$adbp" shell id 2>&1
        env HOME="$OUT/nokey-home" timeout 10 "$ADB" -P "$((srv + 1))" kill-server 2>&1
    } > "$OUT/adb-nokey.txt" 2>&1 || true
    [[ -s "$key" ]] && export ADB_VENDOR_KEYS="$key"
    export HOME="$OUT/key-home"
    {
        echo "ADB_VENDOR_KEYS=${ADB_VENDOR_KEYS:-<none>}"
        # As the launcher's install session does: connect and address localhost.
        echo "== adb connect localhost:$adbp"
        timeout 20 "$ADB" -P "$srv" connect "localhost:$adbp" 2>&1
        timeout 30 "$ADB" -P "$srv" -s "localhost:$adbp" wait-for-device 2>&1
        timeout 10 "$ADB" -P "$srv" devices -l 2>&1
        timeout 15 "$ADB" -P "$srv" -s "localhost:$adbp" shell id 2>&1
        echo "== adb root (refused on production builds)"
        timeout 15 "$ADB" -P "$srv" -s "localhost:$adbp" root 2>&1
        timeout 10 "$ADB" -P "$srv" kill-server 2>&1
    } > "$OUT/adb-client.txt" 2>&1 || true
fi
wait "$RUN" || echo "run-apk exit $?" >> "$OUT/run-apk.log"
cp "$work/lepton.log" "$OUT/" 2>/dev/null || true
echo "audit written to $OUT"
