##!/bin/bash

function podman_ip()
{
    local PODMAN_IP="$(podman inspect -f '{{ index .Config.Labels "IP" }}' "lepton-${1:-${LEPTON_CONTEXT}}" 2>/dev/null || true)"
    if [[ -n "${PODMAN_IP}" ]]; then
        print "${PODMAN_IP}"
        return
    fi

    # Attempt to use the same IP as the default route so that applications that
    # lookup their own IP have a shareable value
    PODMAN_IP="$(ip route get 1.1.1.1 | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}')"
    if [[ -n "${PODMAN_IP}" ]]; then
        print "${PODMAN_IP}"
        return
    fi

    # Fallback
    local FALLBACK_SUBNET="10.0.4"
    if [[ -z "${PODMAN_IP}" ]]; then
        PODMAN_IP="${FALLBACK_SUBNET}.$(($(lepton_port_offset)*4 % 256))"
        if [[ "${PODMAN_IP}" == "${FALLBACK_SUBNET}.0" ]] || [[ "${PODMAN_IP}" == "${FALLBACK_SUBNET}.255" ]]; then
            PODMAN_IP="${FALLBACK_SUBNET}.2"
        fi
    fi
    print "${PODMAN_IP}"
}

function podman_subnet()
{
    local ip="$(podman_ip)"
    print "${ip%.*}"
}

function lepton_port_offset()
{
    if [[ "${LEPTON_PORT_OFFSET:-}" == "" ]]; then
        setup_podman_port_forwards
    fi
    print "${LEPTON_PORT_OFFSET}"
}

# Debug ports (adb, gdb, lldb) are reachable only from the host's loopback
# interface by default. pasta's "-t auto" forwards every port the container
# listens on in 1-32767 to all host interfaces (and the debug ports carry a
# root adbd shell), so the default loopback ports sit above that range and get
# an explicit 127.0.0.1 rule each. LEPTON_DEBUG_PORTS_EXPOSURE=lan restores the
# old network-wide ports 5555, 1337 and 2337.
LEPTON_PASTA_AUTO_MAX_PORT=32767

# Plain "auto" kept to 1-32767 only up to passt 2026_10. From passt 2026_12 it
# covers every port, so it would forward the debug ports to every interface
# and pasta refuses the loopback rules that overlap it ("Forwarding
# configuration conflict"), which stops every launch. "1-32767,auto" (and the
# same for UDP) keeps the range on every pasta version, but Podman splits the
# options of --network=pasta: at each comma, so these two options come from a
# Podman configuration file instead (CONTAINERS_CONF_OVERRIDE). Podman puts
# them before the options of --network.
function pasta_auto_config()
{
    print "${XDG_RUNTIME_DIR:-${HOME}/.cache}/lepton/pasta-auto-${LEPTON_PASTA_AUTO_MAX_PORT}.conf"
}

# Whether this launch forwards the ports Android listens on (pasta "auto").
# Not when LEPTON_NO_PORT_FORWARDING is set, nor when the user's own
# CONTAINERS_CONF_OVERRIDE leaves no room for Lepton's.
function pasta_auto_forwarding()
{
    [[ "${LEPTON_NO_PORT_FORWARDING:-false}" == "false" ]] || return 1
    [[ -z "${CONTAINERS_CONF_OVERRIDE:-}" || "${CONTAINERS_CONF_OVERRIDE}" == "$(pasta_auto_config)" ]]
}

# Runs in the launcher's own shell, so the podman run that starts pasta gets
# the variable.
function setup_pasta_auto_config()
{
    if ! pasta_auto_forwarding; then
        if [[ "${LEPTON_NO_PORT_FORWARDING:-false}" == "false" ]]; then
            println "WARNING: CONTAINERS_CONF_OVERRIDE is set, so ports opened by Android are not forwarded" \
                "(debug ports still are). Unset it to forward them." >&2
        fi
        return 0
    fi
    local CONFIG TEMPORARY
    CONFIG="$(pasta_auto_config)"
    mkdir -p -m 700 -- "$(dirname -- "${CONFIG}")"
    TEMPORARY="$(mktemp -- "${CONFIG}.XXXXXX")"
    printf '%s\n' "# Written by Lepton for each launch: pasta forwards the ports Android" \
        "# listens on in 1-${LEPTON_PASTA_AUTO_MAX_PORT} only (networking.sh)." "[network]" \
        "pasta_options = [\"-t\", \"1-${LEPTON_PASTA_AUTO_MAX_PORT},auto\", \"-u\", \"1-${LEPTON_PASTA_AUTO_MAX_PORT},auto\"]" \
        > "${TEMPORARY}"
    mv -f -- "${TEMPORARY}" "${CONFIG}"
    export CONTAINERS_CONF_OVERRIDE="${CONFIG}"
}

function debug_ports_exposure()
{
    case "${LEPTON_DEBUG_PORTS_EXPOSURE:-loopback}" in
        loopback|lan)
            print "${LEPTON_DEBUG_PORTS_EXPOSURE:-loopback}"
            ;;
        *)
            die "LEPTON_DEBUG_PORTS_EXPOSURE must be 'loopback' (default) or 'lan', not '${LEPTON_DEBUG_PORTS_EXPOSURE}'"
            ;;
    esac
}

# Base port for adb, gdb or lldb before the per-instance offset
function debug_port_base()
{
    local BASE
    case "${1}" in
        adb) BASE=5555 ;;
        gdb) BASE=1337 ;;
        lldb) BASE=2337 ;;
        *) die "Unknown debug port '${1}'" ;;
    esac
    if [[ "$(debug_ports_exposure)" == loopback ]]; then
        BASE=$((BASE + 40000))
    fi
    print "${BASE}"
}

# Runs in the launcher's own shell (not a command substitution) so that die
# stops the launch.
function validate_debug_ports()
{
    debug_ports_exposure >/dev/null
    if [[ "${LEPTON_DEBUG_PORTS_EXPOSURE:-loopback}" != loopback ]] \
        || [[ "${LEPTON_NO_DEBUG_PORTS:-false}" == true ]] \
        || [[ "${LEPTON_NO_PORT_FORWARDING:-false}" != "false" ]]; then
        return 0
    fi
    local NAME PORT
    for NAME in adb gdb lldb; do
        PORT="$("${NAME}_port")"
        if ! [[ "${PORT}" =~ ^[0-9]+$ ]] || (( PORT <= LEPTON_PASTA_AUTO_MAX_PORT || PORT > 65535 )); then
            die "The ${NAME} port '${PORT}' must be a number above ${LEPTON_PASTA_AUTO_MAX_PORT}: lower ports are forwarded to every network interface. Choose another port, or set LEPTON_DEBUG_PORTS_EXPOSURE=lan to expose the debug ports to the network."
        fi
    done
}

# adbd authenticates clients (ro.adb.secure=1 in current images). The
# launcher's own adb sessions use a per-user Lepton key; the user's own adb
# key (~/.android/adbkey.pub) is authorized too, so their adb works without a
# confirmation dialog, which Lepton cannot show. Only these keys are accepted:
# the list is rebuilt for every launch and mounted read-only at /adb_keys.
function lepton_adb_key()
{
    print "${HOME}/.local/share/lepton/adb/adbkey"
}

function ensure_lepton_adb_key()
{
    local KEY="$(lepton_adb_key)"
    [[ -s "${KEY}" && -s "${KEY}.pub" ]] && return 0
    [[ -x "${ADB:-}" ]] || return 1
    mkdir -p -m 0700 -- "$(dirname "${KEY}")"
    ( umask 077; "${ADB}" keygen "${KEY}" >/dev/null 2>&1 ) && [[ -s "${KEY}.pub" ]]
}

function adb_keys_file()
{
    print "$(prefix)/adb_keys"
}

# Writes the authorized keys for this launch; prints nothing.
function write_adb_keys_file()
{
    local FILE="$(adb_keys_file)" PUB
    : > "${FILE}"
    # Without an adb client there is no key; the adb install route reports it.
    if ensure_lepton_adb_key; then
        cat -- "$(lepton_adb_key).pub" >> "${FILE}"
        printf '\n' >> "${FILE}"
    fi
    PUB="${HOME}/.android/adbkey.pub"
    if [[ -r "${PUB}" ]]; then
        cat -- "${PUB}" >> "${FILE}"
        printf '\n' >> "${FILE}"
    fi
    chmod 0644 -- "${FILE}"
}

# Collect the port offsets of all live instances
function live_port_forwarding_offsets()
{
    for CONTEXT in $(list_live_contexts); do
        local OTHER_OFFSET="$(podman inspect -f '{{ index .Config.Labels "port_offset" }}' "lepton-${CONTEXT}" 2>/dev/null || true)"
        if [[ "${OTHER_OFFSET}" =~ ^[0-9]+$ ]]; then
            println "${OTHER_OFFSET}"
            continue
        fi
        # Instances started before the port_offset label
        local OTHER_ADB_PORT="$(adb_port "${CONTEXT}")"
        if [[ "${OTHER_ADB_PORT}" =~ ^[0-9]+$ ]]; then
            if (( OTHER_ADB_PORT >= 45555 )); then
                println $((OTHER_ADB_PORT - 45555))
            else
                println $((OTHER_ADB_PORT - 5555))
            fi
        fi
    done | sort -n
}

function setup_podman_port_forwards()
{
    local PORT_FORWARDING_OFFSETS=( $(live_port_forwarding_offsets) )
    if [[ "${#PORT_FORWARDING_OFFSETS[@]}" == 0 ]]; then
        export LEPTON_PORT_OFFSET=0
        return
    fi

    for idx in $(seq 0 "$((${PORT_FORWARDING_OFFSETS[-1]} + 1))"); do
        # Have we found a hole in our port forwarding offsets?
        if [[ " ${PORT_FORWARDING_OFFSETS[@]} " != *" ${idx} "* ]]; then
            export LEPTON_PORT_OFFSET=${idx}
            return
        fi
    done

    die "Unable to auto-forward ports!"
}

function podman_network_options()
{
    local PODMAN_NETWORK_OPTIONS=""

    # Using a network type which works without root (pasta)

    # Most of the following options need to match what we have in
    # generate_ipconfig_txt.

    # This is how the network interface will be named inside the container.
    PODMAN_NETWORK_OPTIONS+="-I eth0"

    # For simplicity use IPv4
    PODMAN_NETWORK_OPTIONS+=" --ipv4-only"
    PODMAN_NETWORK_OPTIONS+=" --no-ndp"

    # The address of the network interface inside the container
    PODMAN_NETWORK_OPTIONS+=" -a $(podman_ip)"

    # The gateway that the network inside the container expects
    PODMAN_NETWORK_OPTIONS+=" -g $(podman_subnet).1"

    # MTU
    PODMAN_NETWORK_OPTIONS+=" -m 1500"

    # We use a static ip configuration
    PODMAN_NETWORK_OPTIONS+=" --no-dhcpv6 --no-dhcp"

    # We need to map the gateway otherwise steamclient can't connect.
    PODMAN_NETWORK_OPTIONS+=" --map-gw"

    local AUTO_FORWARDING=true
    if ! pasta_auto_forwarding; then
        AUTO_FORWARDING=false
    fi

    local DEBUG_FORWARDS=""
    if [[ "${LEPTON_NO_DEBUG_PORTS:-false}" != true ]]; then
        local NAME PORT
        for NAME in adb lldb gdb; do
            PORT="$("${NAME}_port")"
            if [[ "$(debug_ports_exposure)" == loopback ]]; then
                # validate_debug_ports has kept these above the auto range
                DEBUG_FORWARDS+=" -t 127.0.0.1/${PORT}"
            elif [[ "${AUTO_FORWARDING}" != true ]]; then
                # lan exposure: the auto range already covers the debug ports
                DEBUG_FORWARDS+=" -t ${PORT}"
            fi
        done
    fi

    if [[ "${AUTO_FORWARDING}" == true ]]; then
        # "-t 1-32767,auto -u 1-32767,auto" come from setup_pasta_auto_config
        PODMAN_NETWORK_OPTIONS+="${DEBUG_FORWARDS}"
    elif [[ -n "${DEBUG_FORWARDS}" ]]; then
        PODMAN_NETWORK_OPTIONS+="${DEBUG_FORWARDS}"
    else
        PODMAN_NETWORK_OPTIONS+=" -t none -u none"
    fi

    PODMAN_NETWORK_OPTIONS+=" --no-splice"

    # Since the dns is configured to this address in generate_ipconfig_txt we
    # need to forward requests on it.
    PODMAN_NETWORK_OPTIONS+=" --dns-forward $(podman_subnet).1"

    print "--network=pasta:${PODMAN_NETWORK_OPTIONS// /,}"
}

function setup_podman_network()
{
    if is_sysbake; then
        podman_cmdline "--network=none"
    else
        setup_podman_port_forwards
        debug_ports_exposure >/dev/null
        export LEPTON_ADB_PORT="${LEPTON_ADB_PORT:-$(($(debug_port_base adb) + $(lepton_port_offset)))}"
        export LEPTON_GDB_PORT="${LEPTON_GDB_PORT:-$(($(debug_port_base gdb) + $(lepton_port_offset)))}"
        export LEPTON_LLDB_PORT="${LEPTON_LLDB_PORT:-$(($(debug_port_base lldb) + $(lepton_port_offset)))}"
        validate_debug_ports
        setup_pasta_auto_config
        podman_cmdline "$(podman_network_options)"
        if [[ "${LEPTON_NETWORK_SYSCTLS:-false}" == true ]]; then
            # Android netd configures IPv6 sysctls even on IPv4-only networks.
            # This applies only to our private pasta network namespace, never
            # sysbake's network=none or a host network namespace.
            podman_cmdline --security-opt unmask=/proc/sys
        fi
        podman_cmdline "--add-host=host.containers.internal:$(podman_subnet).1"
    fi
}

# Note; cannot write strings longer than 255 characters :P
function writeString()
{
    printf "\x00\x$(printf "%x" "${#1}")"
    printf "${1}"
}

function generate_ipconfig_txt()
{
    # File format version 3
    printf "\x00\x00\x00\x03"

    writeString "ipAssignment"
    writeString "STATIC"
    writeString "linkAddress"
    writeString "$(podman_ip)"
    printf "\x00\x00\x00\x$(printf "%x" "24")" # subnet mask /24
    writeString "gateway"
    printf "\x00\x00\x00\x00" # default route
    printf "\x00\x00\x00\x01" # have a gateway
    writeString "$(podman_subnet).1"
    writeString "dns"
    writeString "$(podman_subnet).1"
    writeString "proxySettings"
    writeString "NONE"
    writeString "id"
    writeString "eth0"
    writeString "eos"
}
