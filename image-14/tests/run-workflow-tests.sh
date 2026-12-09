#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Local regression suite: synthetic stages, no Android build/boot or network.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
# Keep launcher locks and runtime sockets away from the developer's session.
workflow_runtime="$(mktemp -d /tmp/lepton-workflow-runtime.XXXXXXXX)"
trap 'rm -rf -- "$workflow_runtime"' EXIT
export XDG_RUNTIME_DIR="$workflow_runtime"
# Fail closed for host Podman commands; fixture tests supply their own mocks.
mkdir "$workflow_runtime/bin"
printf '#!/bin/sh\n[ "$1" = unshare ] || exit 1\nshift\n[ "$1" = cat ] || exit 1\nexec "$@"\n' > "$workflow_runtime/bin/podman"
chmod +x "$workflow_runtime/bin/podman"
export PATH="$workflow_runtime/bin:$PATH"
bash "$repo/tests/test-shell-assertions.sh"
python3 -B "$repo/tests/test-session-recovery.py" -v
python3 -B "$repo/tests/test-signal-teardown.py" -v
python3 -B "$repo/tests/test-container-shutdown.py" -v
python3 -B "$repo/tests/test-v042.py" -v
python3 -B "$repo/tests/test-compat-maintenance.py" -v
python3 -B "$repo/tests/test-maintenance-packaging.py" -v
python3 -B "$repo/tests/test-maintenance-safety.py" -v
python3 -B "$repo/tests/test-usability-maintenance.py" -v
python3 -B "$repo/tests/test-cli-version.py" -v
python3 -B "$repo/tests/test-python-compatibility.py" -v
python3 -B "$repo/tests/test-test-runner.py" -v
python3 -B "$repo/tests/test-android-upload.py" -v
python3 -B "$repo/tests/test-progress-subprocess.py" -v
for test_name in test-build-pipeline-cli test-deploy-compat-rootfs-source test-deploy-packaging test-installer-adb test-install-local test-release-install test-publish-release test-inject-ndk-translation-odm test-workspace-and-inputs test-image-provenance; do
    bash "$repo/image-14/tests/$test_name.sh"
done
bash "$repo/image-14/tests/test-build-recovery.sh"
bash "$repo/image-14/tests/test-incremental-build.sh"
bash "$repo/image-14/tests/test-preflight-tools.sh"
python3 -B "$repo/tests/test-build-preflight.py" -v
python3 -B "$repo/tests/test-rootfs-packaging.py" -v
bash "$repo/image-14/tests/test-steam-compat-install.sh"
python3 -B "$repo/tests/test-steam-compat.py" -v
python3 -B "$repo/image-14/tests/test-source-reset.py" -v
python3 -B "$repo/tests/test-prepare-sources.py" -v
python3 -B "$repo/tests/test-classify-apk.py" -v
python3 -B "$repo/tests/test-gl-extension-coverage.py" -v
bash "$repo/compat_tool/liblepton/ndk_auxv/test.sh"
python3 -B "$repo/tests/test-customize.py" -v
python3 -B "$repo/tests/test-customize-inject.py" -v
python3 -B "$repo/tests/test-customize-package.py" -v
python3 -B "$repo/tests/test-compare-bundles.py" -v
python3 -B "$repo/tests/test-build-integration.py" -v
python3 -B "$repo/tests/test-add-game-tool-selection.py" -v
python3 -B "$repo/tests/test-release-manager.py" -v
bash "$repo/tests/test-steam-account-choice.sh"
python3 -B "$repo/tests/test-install-game-gui.py" -v
bash "$repo/tests/test-manage-installs-gui.sh"
bash "$repo/tests/test-tool-entry.sh"
bash "$repo/tests/test-direct-wayland.sh"
bash "$repo/tests/test-gamescope-bridge.sh"
bash "$repo/tests/test-player-messages.sh"
bash "$repo/tests/test-version-paths.sh"
bash "$repo/tests/test-debug-port-exposure.sh"
bash "$repo/tests/test-adb-keys.sh"
bash "$repo/tests/test-steam-mounts-readonly.sh"
bash "$repo/tests/test-launcher-prefix-cleanup.sh"
bash "$repo/tests/test-host-check.sh"
bash "$repo/tests/test-gpu-selection.sh"
bash "$repo/tests/test-deck-clean-slate.sh"
bash "$repo/tests/test-steamlaunch-install-route.sh"
bash "$repo/tests/test-keep-app-data.sh"
bash "$repo/tests/test-shared-folders.sh"
python3 -B "$repo/tests/test-android-library.py" -v
python3 -B "$repo/tests/test-install-existing.py" -v
python3 -B "$repo/tests/test-profile-management.py" -v
python3 -B "$repo/tests/test-retained-data.py" -v
python3 -B "$repo/tests/test-game-management.py" -v
python3 -B "$repo/tests/test-leptron-completion.py" -v
python3 -B "$repo/tests/test-manage-games-gui.py" -v
bash "$repo/tests/test-library-launch.sh"
bash "$repo/tests/test-launch-reset.sh"
bash "$repo/tests/test-portrait-aspect.sh"
bash "$repo/tests/test-podman-attach-env.sh"
bash "$repo/tests/test-podman-create-failure.sh"
bash "$repo/tests/test-log-binary-logcat.sh"
bash "$repo/tests/test-apk-set-identity.sh"
bash "$repo/tests/test-graceful-stop.sh"
bash "$repo/tests/test-shutdown-diagnostics.sh"
bash "$repo/tests/test-google-game-gui.sh"
python3 -B "$repo/tests/test-google-play-shortcut.py" -v
bash "$repo/tests/test-google-play-launch.sh"
bash "$repo/tests/test-status-screen.sh"
bash "$repo/tests/test-google-play-gui.sh"
python3 -B "$repo/tests/test-register-tool.py" -v
python3 -B "$repo/tests/test-probe-binderfs.py" -v
python3 -B "$repo/tests/test-private-storage.py" -v
python3 -B "$repo/tests/runtime/test-apkm.py" -v
python3 -B "$repo/tests/runtime/test-locale-build.py" -v
python3 -B "$repo/tests/runtime/test-view-intents.py" -v
python3 -B "$repo/tests/runtime/test-framework-patches.py" -v
python3 -B "$repo/tests/runtime/test-clipboard-patches.py" -v
python3 -B "$repo/tests/runtime/test-google-services.py" -v
bash "$repo/tests/runtime/test-network-sysctls.sh"
bash "$repo/tests/runtime/test-runtime-properties.sh"
bash "$repo/tests/runtime/test-run-apk-session.sh"
python3 -B "$repo/tests/runtime/test-video-vaapi-config.py" -v
python3 -B "$repo/tests/runtime/test-local-display.py" -v
python3 -B "$repo/tests/runtime/test-hwc-window-close.py" -v
python3 -B "$repo/tests/runtime/test-minigbm-no-allocator-map.py" -v
python3 -B "$repo/tests/runtime/test-minigbm-blob-cpu-surface.py" -v
python3 -B "$repo/tests/runtime/test-libopus-float-x86_64.py" -v
python3 -B "$repo/image-14/tests/test-add-projects.py" -v
python3 -B "$repo/tests/runtime/test-minigbm-blob-direct-map.py" -v
python3 -B "$repo/tests/runtime/test-profile-lifecycle.py" -v
for script in "$repo/image-14/do_build_x86_64.sh" \
              "$repo/image-14/scripts/"*.sh \
              "$repo/image-14/scripts/internal/"*.sh \
              "$repo/image-14/scripts/lib/"*.sh \
              "$repo/tests/runtime/"*.sh; do
    bash -n "$script"
done
if [[ -n "$(find "$repo" -maxdepth 1 -type f -name '*.sh' -print -quit)" ]]; then
    echo 'FAIL: standalone shell script found at repository root' >&2
    exit 1
fi
echo 'PASS: workflow regression suite; no Android images, host services or remote installations modified'
