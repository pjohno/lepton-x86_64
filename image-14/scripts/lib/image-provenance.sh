#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Image provenance: what the Android images were built from.
#
# build-images-x86_64.sh writes images/BUILD-INFO.txt after each build;
# make-deck-bundle copies it into the bundle as tools/IMAGE-PROVENANCE.txt
# (only when the bundle's rootfs is the one that build produced); the release
# publisher refuses a release whose images were not built from the release
# commit's image inputs.

# Repository paths that determine the Android images. A change to any of them
# needs prepare-x86_64.sh --reset and a new image build.
LEPTON_IMAGE_INPUTS=(
    image-14/android_device_valve_lepton
    image-14/android_hardware_waydroid
    image-14/android_vendor_valve
    image-14/patches
    image-14/.buildscripts
    image-14/scripts/prepare-x86_64.sh
    image-14/leptronator
    image-14/scripts/build-leptronator-x86_64.sh
    image-14/scripts/internal/collect-leptronator-payload.sh
    image-14/scripts/lib/leptronator-product.sh
)

# Folders prepare-x86_64.sh copies into the Android checkout once
# (.buildscripts/copy_vendored_projects.sh): "repository folder|checkout folder".
LEPTON_COPIED_TREES=(
    "image-14/android_device_valve_lepton|device/waydroid/waydroid"
    "image-14/android_hardware_waydroid|hardware/waydroid"
    "image-14/android_vendor_valve|vendor/extra"
)

# Lepton's own patches, applied as uncommitted changes by prepare-x86_64.sh
# (apply_custom): "checkout project|patch file". Keep in step with prepare;
# test-image-provenance.sh checks that both lists agree.
LEPTON_CUSTOM_PATCHES=(
    "external/mesa|0001-mesa-android-sdk34-link-libzstd.patch"
    "external/mesa|0002-radv-android-yv12-hardware-buffers.patch"
    "external/minigbm|0004-minigbm-gbm-mesa-driver.patch"
    "frameworks/native|0007-eventhub-preserve-evdev-axes.patch"
    "frameworks/native|0008-inputreader-separate-steam-input-pads.patch"
    "hardware/waydroid|0009-hwc-local-wayland-fullscreen.patch"
    "frameworks/native|0010-egl-hide-untranslatable-gl-extensions.patch"
    "hardware/waydroid|0011-hwc-present-framebuffer-after-color-layers.patch"
    "hardware/waydroid|0012-hwc-window-close-android14-task-codes.patch"
    "external/minigbm|0013-minigbm-gbm-mesa-no-allocator-map.patch"
    "external/minigbm|0014-minigbm-gbm-mesa-blob-cpu-surface.patch"
    "external/libopus|0015-libopus-float-decode-x86_64.patch"
    "external/minigbm|0016-minigbm-gbm-mesa-blob-direct-map.patch"
    "external/ffmpeg|0017-ffmpeg-x86_64-without-vulkan.patch"
    "external/stagefright-plugins|0018-stagefright-plugins-without-raw-codec-data.patch"
    "external/mesa|0019-mesa-android-gallium-va.patch"
    "external/intel-media-driver|0020-intel-media-driver-android14-clang.patch"
    "external/stagefright-plugins|0021-stagefright-plugins-drm-prime-buffer-id.patch"
    "external/stagefright-plugins|0023-stagefright-plugins-hw-download-native-format.patch"
    "external/stagefright-plugins|0024-stagefright-plugins-va-capabilities-and-diagnostics.patch"
    "external/stagefright-plugins|0025-stagefright-plugins-hevc-main10-profile.patch"
    "external/stagefright-plugins|0026-stagefright-plugins-va-max-picture-size.patch"
    "frameworks/av|0027-frameworks-av-codec2-ffmpeg-size-limits.patch"
    "external/stagefright-plugins|0028-stagefright-plugins-copy-back-step-timing.patch"
    "external/stagefright-plugins|0029-stagefright-plugins-copy-back-download.patch"
    "external/stagefright-plugins|0030-stagefright-plugins-va-direct-output.patch"
    "hardware/waydroid|0031-hwc-clipboard-sharing-opt-out.patch"
    "external/mesa|0033-radv-android-ycbcr-descriptor-pools.patch"
    "frameworks/av|0034-frameworks-av-codec2-sw-decoders-picture-width.patch"
)

# image_source_status REPO AOSP: verify copied source content and every patch.
# The copied project's Git HEAD can differ: vendoring copies pinned source files
# over the manifest project. Content plus applied patches is authoritative.
image_source_status() (
    set -Eeuo pipefail
    local repo="$1" aosp="$2" entry src dst project patch expected custom matching
    local inputs=clean trees=match patches=applied translator_product
    local -a tree_problems=() patch_problems=()
    [[ -z "$(git -C "$repo" status --porcelain -- "${LEPTON_IMAGE_INPUTS[@]}")" ]] || inputs=modified
    for entry in "${LEPTON_COPIED_TREES[@]}"; do
        src="$repo/${entry%%|*}" dst="$aosp/${entry#*|}"
        if [[ -z "$(ls -A -- "$src" 2>/dev/null)" ]]; then
            # An uninitialised submodule (e.g. in a git worktree): cannot compare.
            trees=differ; tree_problems+=("${entry%%|*} not checked out")
        else
            # A copied project can also receive a reviewed custom patch. Compare
            # its expected patched tree, never treat those changes as unexplained.
            matching=()
            for custom in "${LEPTON_CUSTOM_PATCHES[@]}"; do
                [[ "${custom%%|*}" != "${entry#*|}" ]] || matching+=("${custom#*|}")
            done
            expected="$src"
            translator_product=false
            if [[ "${entry#*|}" == device/waydroid/waydroid && -e "$dst/leptronator_x86_64" ]]; then
                translator_product=true
            fi
            if ((${#matching[@]})) || [[ "$translator_product" == true ]]; then
                expected="$(mktemp -d)"
                cp -a -- "$src/." "$expected/"
                rm -rf -- "$expected/.git"
                for patch in "${matching[@]}"; do
                    git -C "$expected" apply --no-index "$repo/image-14/patches/$patch" >/dev/null 2>&1 ||
                        { trees=differ; tree_problems+=("${entry#*|} expected patch failed"); }
                done
                if [[ "$translator_product" == true ]]; then
                    source "$repo/image-14/scripts/lib/leptronator-product.sh"
                    lepton_install_translator_product "$repo/image-14/leptronator/product" "$expected" ||
                        { trees=differ; tree_problems+=("${entry#*|} expected translator product failed"); }
                fi
            fi
            if ! diff -rq --no-dereference --exclude=.git -- "$expected" "$dst" >/dev/null 2>&1; then
                trees=differ; tree_problems+=("${entry#*|}")
            fi
            [[ "$expected" == "$src" ]] || rm -rf -- "$expected"
        fi
    done
    # Patches to one project can build on each other (0013 changes a file 0004
    # creates), so check each project's patches as a stack: reverse them
    # newest first in a scratch copy of only the files they touch.
    local -a projects=() stack_patches=()
    local stack file i
    for entry in "${LEPTON_CUSTOM_PATCHES[@]}"; do
        [[ " ${projects[*]} " == *" ${entry%%|*} "* ]] || projects+=("${entry%%|*}")
    done
    for project in "${projects[@]}"; do
        stack_patches=()
        for entry in "${LEPTON_CUSTOM_PATCHES[@]}"; do
            if [[ "${entry%%|*}" == "$project" ]]; then stack_patches+=("${entry#*|}"); fi
        done
        stack="$(mktemp -d)"
        for patch in "${stack_patches[@]}"; do
            while IFS=$'\t' read -r _ _ file; do
                if [[ -f "$aosp/$project/$file" ]]; then
                    mkdir -p -- "$stack/$(dirname -- "$file")"
                    cp -a -- "$aosp/$project/$file" "$stack/$file"
                fi
            done < <(git apply --numstat "$repo/image-14/patches/$patch" 2>/dev/null)
        done
        for ((i = ${#stack_patches[@]} - 1; i >= 0; i--)); do
            if ! git -C "$stack" apply --no-index --reverse \
                    "$repo/image-14/patches/${stack_patches[i]}" >/dev/null 2>&1; then
                patches=missing; patch_problems+=("${stack_patches[i]}")
            fi
        done
        rm -rf -- "$stack"
    done
    printf 'Image inputs: %s\n' "$inputs"
    printf 'Copied folders: %s%s\n' "$trees" "${tree_problems[*]:+ (${tree_problems[*]})}"
    printf 'Lepton patches: %s%s\n' "$patches" "${patch_problems[*]:+ (${patch_problems[*]})}"
    [[ "$trees" == match && "$patches" == applied ]]
)

# image_provenance_write REPO AOSP ROOTFS OUTPUT
# Records the repository commit, whether the image inputs had uncommitted
# changes, whether the copied folders still match the repository, whether
# each Lepton patch is applied, the resolved AOSP manifest and the rootfs.
image_provenance_write() (
    set -Eeuo pipefail
    local repo="$1" aosp="$2" rootfs="$3" output="$4" status
    status="$(image_source_status "$repo" "$aosp" || true)"
    {
        printf 'Image source commit: %s\n' "$(git -C "$repo" rev-parse HEAD)"
        printf '%s\n' "$status"
        printf 'AOSP manifest SHA256: %s\n' \
            "$(sha256sum "$aosp/.lepton-resolved-manifest.xml" 2>/dev/null | cut -d' ' -f1 || echo unknown)"
        printf 'Rootfs build.prop SHA256: %s\n' "$(sha256sum "$rootfs/system/build.prop" | cut -d' ' -f1)"
        if [[ -f "$rootfs/vendor/lib64/hw/hwcomposer.waydroid.so" ]]; then
            printf 'Rootfs hwcomposer SHA256: %s\n' "$(sha256sum "$rootfs/vendor/lib64/hw/hwcomposer.waydroid.so" | cut -d' ' -f1)"
        fi
        printf 'Built: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    } > "$output"
)

# image_provenance_check FILE REPO RELEASE_COMMIT BUILD_PROP_SHA256
# Prints problems, one per line; succeeds only if there are none.
image_provenance_check() (
    set -Eeuo pipefail
    local file="$1" repo="$2" release="$3" prop="$4" commit
    local -a problems=()
    field() { sed -n "s/^$1: //p" "$file" | head -1; }
    commit="$(field 'Image source commit')"
    [[ "$(field 'Image inputs')" == clean ]] || problems+=('the images were built with uncommitted changes to their inputs')
    [[ "$(field 'Copied folders')" == match ]] ||
        problems+=("folders copied into the Android checkout differ from the repository: $(field 'Copied folders')")
    [[ "$(field 'Lepton patches')" == applied ]] ||
        problems+=("Lepton patches were not applied: $(field 'Lepton patches')")
    [[ "$(field 'Rootfs build.prop SHA256')" == "$prop" ]] ||
        problems+=('the record belongs to a different image build than the bundle')
    if [[ ! "$commit" =~ ^[0-9a-f]{40}$ ]] || ! git -C "$repo" cat-file -e "$commit^{commit}" 2>/dev/null; then
        problems+=("unknown image source commit: ${commit:-none}")
    elif ! git -C "$repo" merge-base --is-ancestor "$commit" "$release"; then
        problems+=("image commit $commit is not an ancestor of the release commit")
    elif ! git -C "$repo" diff --quiet "$commit" "$release" -- "${LEPTON_IMAGE_INPUTS[@]}"; then
        problems+=("image inputs changed between $commit and the release commit (prepare --reset and rebuild)")
    fi
    ((${#problems[@]} == 0)) || { printf '%s\n' "${problems[@]}"; return 1; }
)
