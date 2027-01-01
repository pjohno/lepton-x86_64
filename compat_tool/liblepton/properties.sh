#!/bin/bash

function props_file()
{
    print "$(prefix)/lepton.prop"
}

# x86_64 port: Android 14's only media decoders are Codec2's. Their buffers
# come either from gralloc BLOB allocations (Valve's upstream pool mask, needs
# no host access) or from the host DMA-BUF system heap, which only some users
# may open (root-only on SteamOS, the "video" group on Fedora).
#   blob: AMD with an image whose gbm_mesa allocator never maps buffers
#         itself (patch 0013); allocators without it crash on BLOB buffers
#         on AMD, so the image is checked, overlay first. Intel also needs
#         patch 0014: older gralloc imports BLOB buffers with a row wider
#         than their stride, which iris rejects (lock(BLOB) fails).
#         Software rendering uses gralloc.default, which handles BLOB
#         buffers in every image.
#   heap: older images when the user can open the heap.
#   off:  no media decoders.
# LEPTON_CODEC2=false forces off; LEPTON_CODEC2=true forces blob (testing).
LEPTON_GBM_NO_MAP_MARKER='lepton-gbm-allocator-no-map-probe'
LEPTON_GBM_BLOB_CPU_SURFACE_MARKER='lepton-gbm-blob-cpu-surface'
# lepton_image_has_marker LIB MARKER: the library Android loads (overlay
# first, then the rootfs) contains MARKER.
function lepton_image_has_marker()
{
    local LIB="$1" MARKER="$2" FILE
    for FILE in "${LEPTON_DIR}/../images/rootfs_overlay/${LIB}" \
                "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}/${LIB}"; do
        if [[ -f "${FILE}" ]]; then
            grep -qaF "${MARKER}" -- "${FILE}"
            return
        fi
    done
    return 1
}
function lepton_gralloc_blob_safe()
{
    [[ "${LEPTON_FORCE_SOFTWARE:-}" == "true" ]] && return 0
    local HAL
    HAL="$(lepton_vulkan_hal)"
    [[ "${HAL}" == radeon || "${HAL}" == intel ]] || return 1
    lepton_image_has_marker vendor/lib64/libgbm_mesa_wrapper.so "${LEPTON_GBM_NO_MAP_MARKER}" || return 1
    [[ "${HAL}" == radeon ]] && return 0
    lepton_image_has_marker vendor/lib64/libminigbm_gralloc_gbm_mesa.so "${LEPTON_GBM_BLOB_CPU_SURFACE_MARKER}"
}
function lepton_codec2_mode()
{
    if [[ "$(uname -m)" != "x86_64" || "$(android_sdk_version)" -lt 34 || "${LEPTON_CODEC2:-auto}" == false ]]; then
        print off
    elif [[ "${LEPTON_CODEC2:-auto}" == true ]] || lepton_gralloc_blob_safe; then
        print blob
    elif lepton_dma_heap_usable; then
        print heap
    else
        print off
    fi
}

# Host DMA-BUF system heap (older images only). Overridable for tests.
function lepton_dma_heap_device() { print "${LEPTON_DMA_HEAP_DEVICE:-/dev/dma_heap/system}"; }
function lepton_dma_heap_usable()
{
    local DEVICE="$(lepton_dma_heap_device)"
    [[ "$(uname -m)" == "x86_64" && -c "${DEVICE}" && -r "${DEVICE}" && -w "${DEVICE}" ]]
}
# Diagnostics only: why the heap is unusable. Without it Codec2 stays off and
# Android 14 x86_64 has no media decoders, so apps that play music or video
# (MediaPlayer, ExoPlayer, WebView) are silent, while games that mix their own
# PCM are not. Says which, so a silent media app can be traced to the host.
function lepton_dma_heap_problem()
{
    local DEVICE
    DEVICE="$(lepton_dma_heap_device)"
    if [[ ! -e "${DEVICE}" ]]; then
        print "${DEVICE} does not exist on this host"
    elif [[ ! -c "${DEVICE}" ]]; then
        print "${DEVICE} is not a character device"
    elif [[ ! -r "${DEVICE}" || ! -w "${DEVICE}" ]]; then
        print "${DEVICE} is not readable and writable by $(id -un) ($(stat -c '%U:%G %A' -- "${DEVICE}" 2>/dev/null || print 'owner unknown'))"
    fi
}

# Android TV images (lepton-customize tv) have this feature list; the same
# path as TV_MARKER in lepton_bundle_lib.py.
LEPTON_TV_MARKER=vendor/etc/permissions/tv_core_hardware.xml
# Whether this account can read a keyboard's raw events, and so every key
# press in any window. The container keeps the account's groups. Members of
# "input" can also read a keyboard connected later.
function lepton_keyboard_readable()
{
    local INPUT="${1:-/dev/input}" SYSFS="${2:-/sys/class/input}" EVENT KEYS
    [[ " $(id -nG 2>/dev/null) " != *" input "* ]] || return 0
    for EVENT in "${INPUT}"/event*; do
        [[ -r "${EVENT}" ]] || continue
        KEYS=
        read -r KEYS 2>/dev/null < "${SYSFS}/${EVENT##*/}/device/capabilities/key" || true
        KEYS="${KEYS##* }"  # the lowest 64 keys
        # Keys 1 to 31 (Esc, digits, letters): udev's own test for a keyboard.
        [[ "${KEYS}" =~ ^[0-9a-f]{1,16}$ ]] || continue
        (( (16#${KEYS} & 0xfffffffe) != 0xfffffffe )) || return 0
    done
    return 1
}
function lepton_is_tv_image()
{
    [[ -f "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}/${LEPTON_TV_MARKER}" ]]
}
# What a TV image turns on by itself. A launch option or the Library app's
# saved switch, on or off, is already set here and wins.
function lepton_tv_defaults()
{
    lepton_is_tv_image || return 0
    if [[ ! -v LEPTON_MEDIA_CONTROLS ]]; then
        # Desktops send media keys to MPRIS players, not to the focused window.
        LEPTON_MEDIA_CONTROLS=true
        println "Lepton TV: desktop media controls are on by default (LEPTON_MEDIA_CONTROLS=false turns them off)"
    fi
    if [[ ! -v LEPTON_VIDEO_HWACCEL ]]; then
        LEPTON_VIDEO_HWACCEL=true
        println "Lepton TV: hardware video decoding is on by default (LEPTON_VIDEO_HWACCEL=false turns it off)"
    fi
    if [[ ! -v LEPTON_GAMEPAD_HOTPLUG && "${LEPTON_GAMEPAD_PASSTHROUGH:-true}" == true ]]; then
        # Hotplug shows Android all of /dev/input.
        if lepton_keyboard_readable; then
            println "Lepton TV: controller hotplug stays off, because this user account can read keyboards directly" \
                "(often through the 'input' group) and Android apps could then see everything typed on this computer." \
                "LEPTON_GAMEPAD_HOTPLUG=true turns it on anyway"
        else
            LEPTON_GAMEPAD_HOTPLUG=true
            println "Lepton TV: controller hotplug is on by default (LEPTON_GAMEPAD_HOTPLUG=false turns it off)"
        fi
    fi
}

# Hardware video decoding (experimental): the image's Codec2 FFmpeg service
# decodes video with VA-API on the GPU gralloc uses (gralloc.gbm.device).
# Off by default: the service then lists no components and Android's own
# codecs are unchanged. LEPTON_VIDEO_HWACCEL=true ranks FFmpeg's video
# decoders (256) ahead of Android's software ones (512); FFmpeg's audio
# decoders stay off. Needs hardware rendering and Codec2 (not mode off).
LEPTON_FFMPEG_RANK_DISABLED=4294967295
# lepton_video_va_driver: the image's VA-API drivers for the selected GPU, in
# the order libva tries them (vendor/lib64, overlay first), or nothing.
# Intel: iHD (Gen 8 and newer), then i965 (Gen 4 to 9.5). AMD: Mesa links its
# VA driver into libgallium_dri.so when built with VA (__vaDriverInit_*).
LEPTON_MESA_VA_MARKER='__vaDriverInit_'
function lepton_video_va_driver()
{
    local LIB FILE FOUND=()
    case "$(lepton_vulkan_hal)" in
        intel)
            for LIB in iHD_drv_video.so i965_drv_video.so; do
                for FILE in "${LEPTON_DIR}/../images/rootfs_overlay/vendor/lib64/${LIB}" \
                            "${LEPTON_TEST_ROOTFS:-${LEPTON_DIR}/../images/rootfs}/vendor/lib64/${LIB}"; do
                    [[ -f "${FILE}" ]] && { FOUND+=("${LIB}"); break; }
                done
            done ;;
        radeon)
            lepton_image_has_marker vendor/lib64/libgallium_dri.so "${LEPTON_MESA_VA_MARKER}" &&
                FOUND+=("Mesa (libgallium_dri.so)") ;;
        *) return 1 ;;
    esac
    ((${#FOUND[@]})) || return 1
    print "${FOUND[*]}"
}
function lepton_video_hwaccel_mode()
{
    if [[ "${LEPTON_VIDEO_HWACCEL:-false}" != true ]]; then
        print off
    elif [[ "$(uname -m)" != x86_64 || "$(android_sdk_version)" -lt 34 ]]; then
        print unsupported
    elif [[ "${LEPTON_FORCE_SOFTWARE:-}" == true ]]; then
        print no-gpu
    elif [[ "$(lepton_codec2_mode)" == off ]]; then
        print no-codec2
    elif ! lepton_video_va_driver >/dev/null; then
        # FFmpeg would decode in software instead of Android's decoders.
        print no-driver
    else
        print vaapi
    fi
}
# How hardware-decoded frames reach Android: LEPTON_VIDEO_HWACCEL_OUTPUT=direct
# (default) or copyback. Direct output needs the image's FFmpeg Codec2 service
# to have it (patch 0030); older images use copyback.
LEPTON_FFMPEG_SERVICE=vendor/bin/hw/android.hardware.media.c2-ffmpeg-service
function lepton_video_hwaccel_output()
{
    case "${LEPTON_VIDEO_HWACCEL_OUTPUT:-direct}" in
        copyback) print copyback ;;
        direct) if lepton_image_has_marker "${LEPTON_FFMPEG_SERVICE}" 'LEPTON_VA_DIRECT_END'; then
                    print direct
                else
                    print copyback
                fi ;;
        *) print copyback ;;
    esac
}
function lepton_video_hwaccel_props()
{
    local MODE
    MODE="$(lepton_video_hwaccel_mode)"
    if [[ "${MODE}" == vaapi ]]; then
        props_echo "debug.ffmpeg-codec2.rank=256"
        props_echo "debug.ffmpeg-codec2.rank.video=256"
        props_echo "debug.ffmpeg-codec2.rank.audio=${LEPTON_FFMPEG_RANK_DISABLED}"
        props_echo "media.sf.hwaccel=1"
        # List only the video codecs the VA-API driver can decode (the service
        # queries the driver); the others stay on Android's software decoders.
        props_echo "debug.ffmpeg-codec2.hwaccel.force=true"
        # How decoded frames reach Android's buffers (FFmpeg always decodes
        # into its own VA surfaces):
        #   direct    the GPU converts each frame into Android's buffer itself
        #             (the service's DRM PRIME "VPP mode", YV12; no readback).
        #             The service falls back to copyback per session if the
        #             driver cannot (logged as LEPTON_VA_DIRECT fallback=).
        #   copyback  the CPU downloads and converts each frame.
        local OUTPUT REQUESTED="${LEPTON_VIDEO_HWACCEL_OUTPUT:-direct}"
        OUTPUT="$(lepton_video_hwaccel_output)"
        if [[ "${REQUESTED}" != direct && "${REQUESTED}" != copyback ]]; then
            println "Hardware video decoding: LEPTON_VIDEO_HWACCEL_OUTPUT=${REQUESTED} is not direct or copyback; using copyback"
        elif [[ "${OUTPUT}" != "${REQUESTED}" ]]; then
            println "Hardware video decoding: this image has no direct output; using copyback"
        fi
        props_echo "debug.ffmpeg-codec2.hwaccel.drm=$([[ "${OUTPUT}" == direct ]] && print true || print false)"
        props_echo "debug.ffmpeg-codec2.pixel_format=$([[ "${OUTPUT}" == direct ]] && print YUV_420_PLANER || print YUV_420)"
        println "Hardware video decoding (VA-API, experimental): on, $(lepton_video_va_driver) using $(lepton_gpu_render_node 2>/dev/null || print 'the default render node'); output ${OUTPUT}"
    else
        props_echo "debug.ffmpeg-codec2.rank=${LEPTON_FFMPEG_RANK_DISABLED}"
        props_echo "media.sf.hwaccel=0"
        case "${MODE}" in
            unsupported) println "Hardware video decoding: LEPTON_VIDEO_HWACCEL needs Android 14 x86_64; off" ;;
            no-gpu) println "Hardware video decoding: off with software rendering (LEPTON_FORCE_SOFTWARE)" ;;
            no-codec2) println "Hardware video decoding: off because Android's media decoders (Codec2) are off" ;;
            no-driver) println "Hardware video decoding: off; this image has no VA-API driver for the $(lepton_vulkan_hal) GPU" ;;
        esac
    fi
}

# LEPTON_CLIPBOARD_SHARING: true (default) or false. Anything else stops the
# launch rather than guessing which way a privacy setting was meant.
function lepton_clipboard_sharing()
{
    case "${LEPTON_CLIPBOARD_SHARING:-true}" in
        true|1|yes|on) print true ;;
        false|0|no|off) print false ;;
        *) return 1 ;;
    esac
}

# LEPTON_PORTRAIT_ASPECT: the shape of the letterboxed window of a
# portrait-only game, as long side to short side. Unset keeps the image's
# default (4:3); "W:H" in either order or a number above 1 sets another;
# "screen" makes the window as tall as the screen and as narrow as its shape
# gives. Prints the ratio for Android ("0" for screen), nothing when unset;
# fails on anything else.
function lepton_portrait_aspect()
{
    local value="${LEPTON_PORTRAIT_ASPECT:-}"
    local number='([0-9]+([.][0-9]+)?)'
    [[ -n "$value" ]] || return 0
    if [[ "$value" == screen ]]; then
        print 0
    elif [[ "$value" =~ ^${number}:${number}$ ]]; then
        awk -v a="${BASH_REMATCH[1]}" -v b="${BASH_REMATCH[3]}" \
            'BEGIN { if (a < b) { t = a; a = b; b = t }
                     if (b <= 0 || a / b <= 1) exit 1
                     printf "%.4f\n", a / b }'
    elif [[ "$value" =~ ^${number}$ ]]; then
        awk -v a="$value" 'BEGIN { if (a <= 1) exit 1; printf "%.4f\n", a }'
    else
        return 1
    fi
}

# The launch rc line that sets LEPTON_PORTRAIT_ASPECT; Android keeps it until
# the container stops. Nothing when unset (setup_props has refused bad values).
function lepton_portrait_aspect_rc()
{
    local ratio
    ratio="$(lepton_portrait_aspect)" || return 0
    [[ -z "$ratio" ]] || println "    exec -- /system/bin/cmd window set-letterbox-style --aspectRatio ${ratio}"
}

function setup_props()
{
    local CONTEXT="${1:-${LEPTON_CONTEXT}}"
    PROPS_FILE="$(props_file)"
    lepton_clipboard_sharing >/dev/null ||
        die "LEPTON_CLIPBOARD_SHARING must be true or false, not '${LEPTON_CLIPBOARD_SHARING}'"
    lepton_portrait_aspect >/dev/null ||
        die "LEPTON_PORTRAIT_ASPECT must be a shape such as 4:3 or 16:9, a number above 1, or screen, not '${LEPTON_PORTRAIT_ASPECT}'"
    PROPERTIES=""
    SOREPLACEMENTS_FILE="${LEPTON_DIR}/soreplacements.txt"
    function props_echo()
    {
        PROPERTIES+="$@"$'\n'
    }
    rm -f "${PROPS_FILE}"

    # Parse the list of so file replacements based on their buildid
    while read -r BUILDID SONAME; do
        [[ "${BUILDID}" == \#* ]] && continue
        props_echo "ro.lepton.soreplace.${BUILDID}=${SONAME}"
    done < "${SOREPLACEMENTS_FILE}"

    # If we don't have `ashmem`, tell android to use `memfd` instead.
    if [[ ! -e /dev/ashmem ]]; then
        props_echo "sys.use_memfd=true"
    fi

    if steamos_devmode_enabled; then
        props_echo "ro.lepton.devmode=true"
    else
        props_echo "ro.lepton.devmode=false"
    fi

    local VAR
    for VAR in $(compgen -A variable LEPTON_GFXRECON_); do
        local OPTION="${VAR#LEPTON_GFXRECON_}"
        local VALUE="${!VAR}"
        props_echo "debug.gfxrecon.${OPTION,,}=${VALUE}"
    done

    # Unpriv single user mode
    # bpfloader is disabled
    props_echo "bpf.progs_loaded=1"
    # ueventd is disabled
    props_echo "ro.cold_boot_done=true"

    # We have to use dex2oat64 as we are 64-bit only.
    props_echo "dalvik.vm.dex2oat64.enabled=true"
    props_echo "dalvik.vm.usejit=true"

    # Android handles browser/app-link flows by default. Steam forwarding is
    # an explicit option and never captures targeted or non-web VIEW intents.
    props_echo "persist.lepton.forward_web_intents=${LEPTON_FORWARD_WEB_INTENTS:-false}"

    # Host desktop clipboard sharing, both directions (default on). Off keeps
    # Android's own clipboard and never reads the host clipboard into Android.
    props_echo "ro.lepton.clipboard_sharing=$(lepton_clipboard_sharing)"

    # Video/Rendering props
    # Android 14 x86_64 exposes the Codec2 software store without an OMX HAL.
    # Disabling Codec2 there leaves MediaCodecList empty (including audio), so
    # games using SoundPool/MediaPlayer/WebView audio are silent.
    local CODEC2_MODE
    CODEC2_MODE="$(lepton_codec2_mode)"
    case "${CODEC2_MODE}" in
        blob)
            # Valve's upstream mask: BUFFERQUEUE, BLOB and newer allocators,
            # never ION/DMA-BUF heap, so no host device is needed.
            props_echo "debug.stagefright.ccodec=4"
            props_echo "debug.stagefright.c2-poolmask=0xfc0000"
            ;;
        heap)
            # Linear buffers from the host DMA-BUF heap (mounted in setup).
            props_echo "debug.stagefright.ccodec=4"
            ;;
        *)
            props_echo "debug.stagefright.ccodec=0"
            if [[ "$(uname -m)" == "x86_64" && "$(android_sdk_version)" -ge 34 ]]; then
                if [[ "${LEPTON_CODEC2:-auto}" == false ]]; then
                    println "Android media decoders (Codec2): off (LEPTON_CODEC2=false); music and video apps will be silent"
                elif [[ "$(lepton_vulkan_hal)" == intel ]]; then
                    println "Android media decoders (Codec2): off: on Intel graphics this Android image needs host heap access for them, and $(lepton_dma_heap_problem); music and video apps will be silent, games' own audio is unaffected. Images with patches 0013 and 0014 need no host access."
                else
                    println "Android media decoders (Codec2): off: this Android image needs host heap access for them, and $(lepton_dma_heap_problem); music and video apps will be silent, games' own audio is unaffected. Images with patch 0013 need no host access."
                fi
            fi
            ;;
    esac
    lepton_video_hwaccel_props

    props_echo "ro.opengles.version=196609"
    props_echo "ro.hardware.camera=v4l2"

    if [[ "${LEPTON_FORCE_SOFTWARE:-}" == "true" ]]; then
        # sysbake on gitlab
        if [[ "$(android_sdk_version)" == "30" ]]; then
            props_echo "ro.hardware.egl=swiftshader"
        else
            props_echo "ro.hardware.egl=angle"
            props_echo "ro.hardware.vulkan=pastel"
        fi
        props_echo "ro.hardware.gralloc=default"
        # tests on gitlab
        props_echo "ro.hardware.vulkan=pastel"
    else
        if [[ "$(uname -m)" == "x86_64" ]]; then
            # x86_64: ANGLE for EGL/GLES, RADV (AMD) or ANV (Intel) for
            # Vulkan, generic minigbm.
            props_echo "ro.hardware.egl=angle"
            props_echo "ro.hardware.vulkan=$(lepton_vulkan_hal)"
            props_echo "ro.hardware.gralloc=minigbm_gbm_mesa"
            # minigbm otherwise opens the first render node it finds.
            local render_node
            render_node="$(lepton_gpu_render_node)"
            [[ -z "${render_node}" ]] || props_echo "gralloc.gbm.device=${render_node}"
            props_echo "debug.angle.feature_overrides_disabled=supportsSwapchainMaintenance1"
        else
            # Default to using turnip as our driver, but allow using the qcom driver
            if [[ "${LEPTON_USE_QCOM_DRIVER:-false}" == "true" ]]; then
                props_echo "ro.hardware.egl=angle"
                props_echo "ro.hardware.vulkan=adreno"
                props_echo "ro.hardware.gralloc=qti-display"
                props_echo "vendor.gralloc.disable_ubwc=1"
            else
                props_echo "ro.hardware.egl=mesa"
                props_echo "ro.hardware.vulkan=freedreno"
                props_echo "ro.hardware.gralloc=minigbm_msm"

                # Zink + disable kopper to work with mesa
                props_echo "mesa.loader.driver.override=zink"
                props_echo "mesa.libgl.kopper.disable=true"
            fi
        fi

        # Tell Fossilize to write out shaders to this directory
        if is_app && [[ -n "${STEAM_FOSSILIZE_DUMP_PATH:-}" ]]; then
            local DUMP_SUBPATH="${STEAM_FOSSILIZE_DUMP_PATH#"${STEAM_COMPAT_SHADER_PATH}"/}"
            props_echo "debug.fossilize.dump_path=/data/shaders/${DUMP_SUBPATH}"
            props_echo "mesa.shader.cache.disable=false"
            props_echo "mesa.shader.cache.dir=/data/shaders"
        fi
    fi

    props_echo "ro.vndk.lite=true"
    props_echo "ro.product.model=Lepton"
    props_echo "ro.product.manufacturer=Valve"

    props_echo "ro.steam.running_in_app_container=true"

    # Set logcat to use a specific buffer size (useful when debugging)
    props_echo "ro.logd.size=${LEPTON_LOGCAT_BUFFER_SIZE:-256K}"
    props_echo "ro.logd.filter=disable"

    # Perhaps someday enable iorapd for I/O prefetching on apps
    # NOTE: In my testing, iorapd is so slow to start, we have to wait an extra 400ms
    # for it to be ready, which is a non-starter for us, as we always start from boot!
    #props_echo "ro.iorapd.enable=true"
    #props_echo "ro.iorapd.dexopt.enable=true"
    #props_echo "ro.iorapd.perfetto.enable=true"
    #props_echo "ro.iorapd.readahead.enable=true"

    # This is queried by the Android Vulkan loader at startup time
    # and is set by SurfaceFlinger. Our SurfaceFlinger is run using Zink.
    # Thus, set this ourselves to avoid a deadlock.
    props_echo "service.sf.present_timestamp=0"

    # Disable services we don't actually need
    # android/frameworks/base/services/java/com/android/server/SystemServer.java
    # prevents "connecting to camera service" spam
    props_echo "config.disable_cameraservice=true"
    props_echo "config.disable_otadexopt=true"
    props_echo "config.disable_systemtextclassifier=true"
    props_echo "config.disable_networktime=true"

    # Disable boot animation
    props_echo "debug.sf.nobootanimation=1"

    props_echo "waydroid.host.user=$(id -u -n)"
    props_echo "waydroid.host.uid=1000"
    props_echo "waydroid.host.gid=1000"
    props_echo "waydroid.xdg_runtime_dir=/waydroid/xdg"
    props_echo "waydroid.pulse_runtime_path=/waydroid/xdg/pulse"
    props_echo "waydroid.stub_sensors_hal=1"

    # Only show the 2d screen if we're not baking and our app requests it.
    if ! is_sysbake && app_wants_flatscreen; then
        # /vendor/waydroid.prop is mounted by Podman and imported by Android
        # init. Exported host variables alone cannot configure SurfaceFlinger.
        if [[ "${LEPTON_LOCAL_DISPLAY_ACTIVE:-0}" == 1 ]]; then
            props_echo "ro.lepton.local_display=true"
            props_echo "ro.lepton.local_fullscreen=${LEPTON_LOCAL_FULLSCREEN:-1}"
            props_echo "ro.lepton.local_output=${LEPTON_LOCAL_OUTPUT:-}"
        fi
        props_echo "waydroid.wayland_display=wayland-0"
        props_echo "waydroid.background_start=false"
        props_echo "lepton.headless=false"
    else
        props_echo "lepton.headless=true"
    fi

    props_echo "lepton.active_app_launch_timeout=${LEPTON_APP_LAUNCH_TIMEOUT:-60}"

    # Tell `libsteam_api.so` where to find `libsteamclient.so`
    props_echo "lepton.steamclient.path=/system/lib64/libsteamclient.so"

    # Tell renderdoc to flip certain behavioral switches for us:
    props_echo "debug.renderdoc.autograntpermissions=1"

    # Enable traced
    props_echo "persist.traced.enable=1"
    if is_app; then
        props_echo "debug.atrace.app_0=$(get_app_id)"
    fi

    # We have a system service that watches for a process exit matching
    # this package name, and then shuts down the container.
    if is_app; then
        # x86_64 port: in Google sign-in mode the session follows the Play Store.
        props_echo "lepton.app_id=$(lepton_observed_app_id)"

        # This one isn't watched by the process observer, but it is
        # used by other tools like the perfetto and renderdoc integrations
        props_echo "lepton.active_app_id=$(get_app_id)"
    fi

    if is_app_baked && ! google_services_wait_pending; then
        props_echo "ro.lepton.app_baked=1"
    fi

    # Set correct timezone
    local TIMEZONE_STR="$(readlink /etc/localtime)"
    TIMEZONE_STR="${TIMEZONE_STR#/usr/share/zoneinfo/}"
    props_echo "persist.sys.timezone=${TIMEZONE_STR}"

    if [[ -n "${LEPTON_ADB_PORT:-}" ]]; then
        props_echo "service.adb.tcp.port=${LEPTON_ADB_PORT}"
    fi

    println "${PROPERTIES}" >"${PROPS_FILE}"

    # Android `init` refuses to load a file with group-writable permissions
    chmod 0644 "${PROPS_FILE}"
}
