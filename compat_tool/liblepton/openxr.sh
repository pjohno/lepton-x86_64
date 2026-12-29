# SPDX-License-Identifier: MIT
# VR apps on a PC: gives Android an OpenXR runtime that forwards to the PC's
# SteamVR (source: openxr-bridge/). Steam Frame has Valve's own Android client
# instead, which generate_mounts keeps using where a "steamvr" command exists.

LEPTON_OPENXR_DIR="${LEPTON_DIR}/openxr"
LEPTON_OPENXR_GUEST=/data/lepton_vr

# LEPTON_VR: auto (default; apps whose manifest declares VR), on, off.
function app_wants_vr()
{
    case "${LEPTON_VR:-auto}" in
        on|1|true) return 0 ;;
        off|0|false) return 1 ;;
        auto) ;;
        *) println "WARNING: LEPTON_VR=${LEPTON_VR} is not auto, on or off; using auto" ;;
    esac
    local APK="$(get_apk_path)"
    [[ -f "${APK}" ]] || return 1
    python3 -I - "${APK}" <<'PY'
import sys, zipfile
try:
    data = zipfile.ZipFile(sys.argv[1]).read("AndroidManifest.xml").replace(b"\0", b"")
except (OSError, KeyError, zipfile.BadZipFile):
    sys.exit(1)
sys.exit(not any(mark in data for mark in (
    b"com.oculus.intent.category.VR", b"org.khronos.openxr.intent.category.IMMERSIVE_HMD",
    b"android.hardware.vr.headtracking")))
PY
}

# Adds the mounts and starts the PC helper, which ends with this launcher.
function setup_openxr_bridge()
{
    is_sysbake && return 0
    [[ -x "${LEPTON_OPENXR_DIR}/lepton-openxr-bridge" ]] || return 0
    command -v steamvr >/dev/null 2>&1 && return 0
    app_wants_vr || return 0

    local DIR="${XDG_RUNTIME_DIR}/lepton-openxr/${LEPTON_CONTEXT}"
    rm -rf "${DIR}"
    mkdir -p "${DIR}"
    chmod 700 "${DIR}"
    # The image's active_runtime.json already names Valve's client at this path.
    local CLIENT=/data/steamvr/runtime/bin/androidarm64/vrclient.so
    mkdir -p "$(data_mount_path)/lepton_vr" "$(data_mount_path)$(dirname "${CLIENT#/data}")"
    podman_mount_entry "${DIR}" "${LEPTON_OPENXR_GUEST}" rw
    # Absent in bundles without an ARM64 translator.
    [[ ! -f "${LEPTON_OPENXR_DIR}/libopenxr_lepton.so" ]] ||
        podman_mount_entry "${LEPTON_OPENXR_DIR}/libopenxr_lepton.so" "${CLIENT}" ro
    # Native x86_64 apps: current OpenXR loaders try this per-ABI manifest first.
    println '{"file_format_version": "1.0.0", "runtime": {"name": "steamvr", "library_path": "'"${LEPTON_OPENXR_GUEST}"'/libopenxr_lepton_x86_64.so"}}' >"${DIR}/active_runtime.x86_64.json"
    cp "${LEPTON_OPENXR_DIR}/libopenxr_lepton_x86_64.so" "${DIR}/"
    podman_mount_entry "${DIR}/active_runtime.x86_64.json" "/vendor/etc/openxr/1/active_runtime.x86_64.json" ro

    # Steam's overlay and runtime libraries must not reach SteamVR's client.
    (
        uninherit_lepton_lock
        exec env -u LD_PRELOAD -u LD_LIBRARY_PATH "${LEPTON_OPENXR_DIR}/lepton-openxr-bridge" "${DIR}/bridge.sock"
    ) >"${DIR}/bridge.log" 2>&1 </dev/null &
    println "VR: OpenXR bridge to the PC's SteamVR started (log: ${DIR}/bridge.log)"
}

# Meta's OS library, declared by Quest-style apps with uses-native-library:
# without it Android refuses to install them. Apps cope when it cannot be
# loaded. PackageManager reads only per-company lists, not public.libraries.txt.
function mount_vr_public_libraries()
{
    println "libossdk.oculus.so nopreload" >"${PREFIX}/mounts/public.libraries-oculus.txt"
    podman_mount_entry "${PREFIX}/mounts/public.libraries-oculus.txt" "/system/etc/public.libraries-oculus.txt" ro,U
}
