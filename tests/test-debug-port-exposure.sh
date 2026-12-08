#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Debug ports (a root adbd shell, gdb and lldb) must be reachable from the
# host's loopback interface only, unless LEPTON_DEBUG_PORTS_EXPOSURE=lan asks
# for the network. pasta's "-t auto" forwards every container port in 1-32767
# to all host interfaces, so loopback debug ports must sit above that range and
# carry an explicit 127.0.0.1 rule; pasta rejects a loopback rule that overlaps
# the auto range, so a low port must stop the launch instead.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
fail() { echo "FAIL: $*" >&2; exit 1; }

# Stubs for what networking.sh needs from the rest of liblepton.
print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*"; }
die() { printf 'DIE: %s\n' "$*" >&2; exit 1; }
list_live_contexts() { printf '%s\n' ${LIVE_CONTEXTS:-}; }
podman() { # podman inspect -f FORMAT lepton-CONTEXT
    local label; label="$(sed -n 's/.*"\([a-z_]*\)".*/\1/p' <<<"$3")"
    local var="LABEL_${4#lepton-}_${label}"; printf '%s' "${!var:-}"; }
ip() { echo "1.1.1.1 via 192.168.1.1 dev eth0 src 192.168.1.50 uid 1000"; }
is_sysbake() { return 1; }
LEPTON_CONTEXT=test
PODMAN_CMDLINE=()
podman_cmdline() { PODMAN_CMDLINE+=("$@"); }
for fn in adb_port gdb_port lldb_port; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/utils.sh")"
done
# shellcheck source=../compat_tool/liblepton/networking.sh
source "$repo/compat_tool/liblepton/networking.sh"

# Runs setup_podman_network in a subshell and prints the --network value.
network() {
    ( PODMAN_CMDLINE=(); setup_podman_network
      for a in "${PODMAN_CMDLINE[@]}"; do if [[ "$a" == --network=* ]]; then printf "%s\n" "${a#--network=pasta:}"; fi; done )
}
clean_env() {
    unset LEPTON_ADB_PORT LEPTON_GDB_PORT LEPTON_LLDB_PORT LEPTON_PORT_OFFSET \
        LEPTON_DEBUG_PORTS_EXPOSURE LEPTON_NO_PORT_FORWARDING LEPTON_NO_DEBUG_PORTS LIVE_CONTEXTS
}
has() { [[ ",$1," == *",$2,"* ]]; }

# Default: auto forwarding plus loopback-only debug ports above the auto range.
clean_env
opts="$(network)"
has "$opts" "-t,auto" || fail "default lost -t auto: $opts"
for p in 45555 41337 42337; do
    has "$opts" "-t,127.0.0.1/$p" || fail "default lacks loopback rule for $p: $opts"
done
[[ "$opts" != *",-t,5555"* && "$opts" != *",-t,45555"* ]] || fail "default forwards a debug port on all interfaces: $opts"

# The second instance takes the next offset, found from the port_offset label.
clean_env; LIVE_CONTEXTS="a"; LABEL_a_port_offset=0
opts="$(network)"
has "$opts" "-t,127.0.0.1/45556" || fail "second instance did not take offset 1: $opts"
# An instance started before the label is found from its adb port, either base.
clean_env; LIVE_CONTEXTS="old new"; LABEL_old_adb_port=5555; LABEL_new_adb_port=45556
unset LABEL_a_port_offset
opts="$(network)"
has "$opts" "-t,127.0.0.1/45557" || fail "offsets from unlabelled instances not found: $opts"
unset LABEL_old_adb_port LABEL_new_adb_port

# Test mode without debug ports: nothing forwarded at all.
clean_env; export LEPTON_NO_PORT_FORWARDING=true LEPTON_NO_DEBUG_PORTS=true
opts="$(network)"
has "$opts" "-t,none" && has "$opts" "-u,none" || fail "no-debug-ports mode forwards something: $opts"

# No auto forwarding: low explicit ports are allowed, still on loopback only.
clean_env; export LEPTON_NO_PORT_FORWARDING=true LEPTON_ADB_PORT=5555 LEPTON_GDB_PORT=1337 LEPTON_LLDB_PORT=2337
opts="$(network)"
for p in 5555 1337 2337; do has "$opts" "-t,127.0.0.1/$p" || fail "no-forwarding mode lacks loopback $p: $opts"; done
[[ "$opts" != *"auto"* ]] || fail "no-forwarding mode uses auto: $opts"

# With auto forwarding, a port in the auto range must stop the launch.
clean_env; export LEPTON_ADB_PORT=5555
if out="$(network 2>&1)"; then fail "low adb port with auto forwarding was accepted: $out"; fi
[[ "$out" == *"LEPTON_DEBUG_PORTS_EXPOSURE=lan"* ]] || fail "low-port refusal does not name the opt-in: $out"
clean_env; export LEPTON_GDB_PORT=notaport
if network >/dev/null 2>&1; then fail "non-numeric gdb port accepted"; fi

# lan: the old network-wide ports, covered by auto.
clean_env; export LEPTON_DEBUG_PORTS_EXPOSURE=lan
opts="$(network)"
has "$opts" "-t,auto" || fail "lan lost -t auto: $opts"
[[ "$opts" != *"127.0.0.1"* ]] || fail "lan adds loopback rules that would conflict with auto: $opts"
[[ "$(LEPTON_DEBUG_PORTS_EXPOSURE=lan; setup_podman_port_forwards; debug_port_base adb)" == 5555 ]] || fail "lan adb base is not 5555"
clean_env; export LEPTON_DEBUG_PORTS_EXPOSURE=lan LEPTON_NO_PORT_FORWARDING=true
opts="$(network)"
for p in 5555 1337 2337; do has "$opts" "-t,$p" || fail "lan no-forwarding lacks $p: $opts"; done

# Unknown exposure values stop the launch.
clean_env; export LEPTON_DEBUG_PORTS_EXPOSURE=all
if network >/dev/null 2>&1; then fail "LEPTON_DEBUG_PORTS_EXPOSURE=all accepted"; fi

# mDNS advertising is opt-in and needs lan exposure.
mdns_block="$(sed -n '/Advertising adbd over mDNS is opt-in/,/^    fi$/p' "$repo/compat_tool/liblepton/liblepton.sh")"
[[ "$mdns_block" == *'LEPTON_ADB_MDNS:-false}" == true'* ]] || fail "mDNS publication is not opt-in"
[[ "$mdns_block" == *'debug_ports_exposure)" != lan'* ]] || fail "mDNS publication does not require lan exposure"
grep -q -- '--label port_offset=' "$repo/compat_tool/liblepton/liblepton.sh" || fail "container lacks the port_offset label"

# The launcher's adb session must address the device by the serial it connected with.
lib="$repo/compat_tool/liblepton/liblepton.sh"
connect_hosts="$(grep -o 'connect [a-z0-9.]*:"${ADB_PORT}"' "$lib" | sed 's/connect \(.*\):.*/\1/' | sort -u)"
serial_hosts="$(grep -o -- '-s "*[a-z0-9.]*:"*${ADB_PORT}' "$lib" | sed 's/-s "*\(.*\):.*/\1/' | sort -u)"
[[ -n "$connect_hosts" && "$connect_hosts" == "$serial_hosts" ]] || fail "adb connect host ($connect_hosts) differs from device serial host ($serial_hosts)"

echo 'PASS: debug ports are loopback-only by default; lan exposure and mDNS are opt-in'
