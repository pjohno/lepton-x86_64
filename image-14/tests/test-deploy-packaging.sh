#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Exercise the real deployment packaging entrypoint with a tiny synthetic stage.
set -Eeuo pipefail
not() { if "$@"; then echo "FAIL: unexpectedly succeeded: $*" >&2; exit 1; fi; }
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
deploy="$repo/image-14/scripts/internal/deploy-compat-x86_64.sh"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir -m 700 "$work/runtime"
export XDG_RUNTIME_DIR="$work/runtime"
mkdir "$work/isolated-bin"
printf '#!/bin/sh\n[ "$1" = unshare ] || exit 1\nshift\n[ "$1" = cat ] || exit 1\nexec "$@"\n' > "$work/isolated-bin/podman"
chmod +x "$work/isolated-bin/podman"
export PATH="$work/isolated-bin:$PATH"
# Installs below use a synthetic home; this host's Podman/Binder/Steam are
# irrelevant (test-host-check.sh covers the check; one case below runs it).
export LEPTON_SKIP_HOST_CHECK=1
stage="$work/stage"; out="$work/bundles"
mkdir -p "$stage/compat_tool/liblepton" "$stage/compat_tool/tools" \
    "$stage/compat_tool/sysbake/system" "$stage/compat_tool/images/rootfs/system/etc/init/hw" \
    "$stage/compat_tool/images/rootfs/vendor/lib64/hw" \
    "$stage/compat_tool/images/rootfs_overlay/system/bin" "$stage/tools/platform-tools" "$stage/tools/bin"
for file in lepton toolmanifest.vdf liblepton/liblepton.sh liblepton/app_metadata.sh liblepton/mounting.sh liblepton/baking.sh; do
    printf '#!/bin/sh\n' > "$stage/compat_tool/$file"
done
printf 'binderfs-ensure\n' > "$stage/compat_tool/images/rootfs/system/etc/init/hw/init.rc"
printf 'ro.build.version.sdk=34\nro.dalvik.vm.native.bridge=0\n' > "$stage/compat_tool/images/rootfs/system/build.prop"
mkdir -p "$stage/compat_tool/images/rootfs/vendor" "$stage/compat_tool/images/rootfs/system/framework"
printf 'fixture-vendor\n' > "$stage/compat_tool/images/rootfs/vendor/build.prop"
printf 'fixture-services\n' > "$stage/compat_tool/images/rootfs/system/framework/services.jar"
printf '# validated overlay, deliberately different from checkout\n' > "$stage/compat_tool/images/rootfs_overlay/system/bin/cmd"
printf 'test-radv\n' > "$stage/compat_tool/images/rootfs/vendor/lib64/hw/vulkan.radeon.so"
printf '#!/bin/sh\n' > "$stage/compat_tool/images/rootfs_overlay/system/bin/binderfs-ensure"
chmod +x "$stage/compat_tool/images/rootfs_overlay/system/bin/binderfs-ensure"
printf '# stale networking from an older stage\n' > "$stage/compat_tool/liblepton/networking.sh"
printf '# retired development dispatcher\n' > "$stage/compat_tool/tools/lepton_dispatch.py"
printf '<packages/>\n' > "$stage/compat_tool/sysbake/system/packages.xml"
printf '# file: sysbake/system/packages.xml\nuser.fake=0x31\nsecurity.selinux=0x32\n' > "$stage/compat_tool/sysbake.xattrs"
mkdir -p "$stage/compat_tool/liblepton/apk_extractor/target" "$stage/compat_tool/images/rootfs/system/target"
printf 'host build cache' > "$stage/compat_tool/liblepton/apk_extractor/target/host-cache"
printf 'required Android asset' > "$stage/compat_tool/images/rootfs/system/target/required"
printf '#!/bin/sh\n' > "$stage/tools/platform-tools/adb"
mkdir -p "$stage/tools/licenses"
printf 'Google notice\n' > "$stage/tools/licenses/google-platform-tools-NOTICE.txt"
printf 'inotify notice\n' > "$stage/tools/licenses/COPYING"
printf 'Google Android Platform-Tools: 37.0.1-15733141\nGoogle download URL (mutable): x\nInotify-tools: 4.23.9.0\n' > "$stage/tools/PROVENANCE.txt"
printf '#!/bin/sh\n' > "$stage/tools/bin/inotifywait"
cp "$stage/compat_tool/sysbake.xattrs" "$work/original-xattrs"
run() { bash "$deploy" "$@"; }
reject() { if run "$@" > "$work/rejected.log" 2>&1; then echo "FAIL: unexpectedly accepted $*"; exit 1; fi; }
export TRACE="$work/remote.log"
mkdir "$work/bin"
for command in ssh rsync; do
    if [[ "$command" == rsync ]]; then
        # Allow local staging, but mock any remote transfer.
        real_rsync="$(command -v rsync)"
        printf '#!/bin/bash\nfor arg in "$@"; do if [[ "$arg" == deck@* ]]; then echo rsync >> "$TRACE"; exit 0; fi; done\nexec %q "$@"\n' "$real_rsync" > "$work/bin/rsync"
    else
        # Keep the desktop entry the transfer writes on the Deck for validation.
        printf '#!/bin/sh\necho ssh >> "$TRACE"\necho "$*" >> "$TRACE.args"\ncase "$*" in *Desktop*) cat > "$TRACE.desktop";; esac\n' > "$work/bin/ssh"
    fi
    chmod +x "$work/bin/$command"
done
export PATH="$work/bin:$PATH"
# The Deck installer's ADB download: fake curl + fixture ZIP (no network).
source "$repo/image-14/tests/lib/fake-google-adb.sh"
fake_sha="$(fake_adb_zip "$work/fake-adb")"
install_fake_curl "$work/bin"
export FAKE_ADB_ZIP="$work/fake-adb/platform-tools.zip" FAKE_CURL_LOG="$work/curl.log"
# Dependency-free ELF fixture, distinct from any checkout binary. No AOSP.
shim="$stage/compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so"
mkdir -p "$(dirname "$shim")"
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id missing-shim
grep -q 'missing or invalid.*NDK shim' "$work/rejected.log"
printf invalid > "$shim"
reject --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id invalid-shim
[[ ! -e "$out/lepton-x86_64-invalid-shim.tar.gz" ]]
printf 'void fixture(void) {}\n' | cc -x c -shared -nostdlib -fPIC -Wl,-soname,liblepton_ndk_auxv.so -o "$shim" -
# Package-only never calls Clang, even when the stage came from another host.
export LEPTON_AOSP_DIR="$work/no-aosp"
run --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id fixture --deck-ip 192.0.2.1 > "$work/check.log"
[[ ! -e "$out" && ! -e "$TRACE" ]]
# A checkout with no compiled shim also packages successfully. Link source
# files into a disposable checkout, giving ndk_auxv its own directory.
checkout="$work/checkout"
mkdir -p "$checkout/compat_tool/liblepton/ndk_auxv"
for source in "$repo/compat_tool/"*; do
    [[ "${source##*/}" == liblepton ]] || ln -s "$source" "$checkout/compat_tool/"
done
for source in "$repo/compat_tool/liblepton/"*; do
    [[ "${source##*/}" == ndk_auxv ]] || ln -s "$source" "$checkout/compat_tool/liblepton/"
done
for source in "$repo/compat_tool/liblepton/ndk_auxv/"*; do
    [[ "${source##*/}" == bin ]] || ln -s "$source" "$checkout/compat_tool/liblepton/ndk_auxv/"
done
for source in "$repo/"* "$repo/.git"; do
    [[ "${source##*/}" == compat_tool ]] || ln -s "$source" "$checkout/"
done
(
    source "$repo/image-14/scripts/lib/deck-bundle.sh"
    package_deck_bundle "$checkout" "$stage" "$out" no-checkout-shim '' false --execute
) > "$work/no-checkout-shim.log"
tar -xOf "$out/lepton-x86_64-no-checkout-shim.tar.gz" ./compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so | cmp "$shim" -

# Leptronator stages can carry old staging tools, but the resulting archive
# must carry only its own bridge and launcher.
bridge_root="$stage/compat_tool/images/rootfs"
cp "$bridge_root/system/build.prop" "$work/base-build.prop"
printf 'ro.build.version.sdk=34\nro.dalvik.vm.native.bridge=libberberis_arm64.so\n' > "$bridge_root/system/build.prop"
mkdir -p "$bridge_root/system/lib64"
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id missing-berberis
touch "$bridge_root/system/lib64/libberberis_arm64.so" "$bridge_root/system/lib64/libndk_translation.so"
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id mixed-bridge
rm "$bridge_root/system/lib64/libndk_translation.so"
run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id leptronator-fixture > "$work/leptronator-package.log"
tar -tzf "$out/lepton-x86_64-leptronator-fixture.tar.gz" > "$work/leptronator-contents"
grep -qx './compat_tool/images/rootfs/system/lib64/libberberis_arm64.so' "$work/leptronator-contents"
not grep -E '/ndk_auxv/|/libndk_translation\.so$' "$work/leptronator-contents"
rm "$bridge_root/system/lib64/libberberis_arm64.so"
cp "$work/base-build.prop" "$bridge_root/system/build.prop"

reject --package-only --check --stage-dir "$stage" --bundle-dir "$stage/recursive" --bundle-id fixture
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id '../wrong'
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id fixture --with-ndk
reject --bundle-id fixture
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id fixture --deck-ip 999.0.0.1
run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id fixture > "$work/package.log"
archive="$out/lepton-x86_64-fixture.tar.gz"
(cd "$out" && sha256sum -c "$(basename "$archive").sha256")
# Inspect and execute the real archive, isolated from source checkout imports.
mkdir "$work/packaged-runtime"
tar -xzf "$archive" -C "$work/packaged-runtime"
for document in MAINTENANCE.md compat_tool/android-library.md compat_tool/app-profile-recovery.md compat_tool/configuration.md compat_tool/container-recovery.md compat_tool/lepton-runtime.md; do
    cmp "$repo/$document" "$work/packaged-runtime/$document"
done
"${PACKAGED_PYTHON:-python3}" -I -B "$repo/tests/fixtures/check-packaged-host.py" "$work/packaged-runtime" "$repo"
tar -xOf "$archive" ./compat_tool/sysbake.xattrs > "$work/packaged-xattrs"
not grep -q '^security.selinux=' "$work/packaged-xattrs"
grep -qx 'user.fake=0x31' "$work/packaged-xattrs"
cmp "$work/original-xattrs" "$stage/compat_tool/sysbake.xattrs"
tar -tzf "$archive" > "$work/contents"
not grep -qx './compat_tool/tools/lepton_dispatch.py' "$work/contents"
grep -qx './compat_tool/liblepton/ndk_auxv/runtime.sh' "$work/contents"
for file in compat_tool/tools/lepton-customize compat_tool/tools/lepton_customize_inject.py compat_tool/tools/lepton_customize_package.py compat_tool/tools/lepton_bundle_lib.py compat_tool/tools/lepton-compare-bundles tools/customize/internal/sysbake-isolated-x86_64.sh tools/customize/internal/private_storage.py tools/customize/internal/inject-ndk-translation.sh tools/customize/internal/extract-ndk-translation.sh tools/customize/lib/google-services.sh tools/customize/lib/workspace.sh tools/customize/prepare-google-inputs.sh CUSTOMIZING.md; do
    grep -Fxq "./$file" "$work/contents"
done

tar -xOf "$archive" ./tools/customize/internal/private_storage.py | cmp - "$repo/image-14/scripts/internal/private_storage.py"
# The Leptron icon the installer gives the desktop and menu entries.
tar -xOf "$archive" ./compat_tool/artwork/leptron-icon.svg | cmp - "$repo/extra/artwork/leptron-icon-dark.svg"
# Every bundle carries the Google tools' icons too, so a GApps bundle
# customised from the base bundle has them; the base installer never uses them.
for badge in add update manage check google-add google-signin google-play google-artwork; do
    tar -xOf "$archive" "./compat_tool/artwork/leptron-$badge.svg" | cmp - "$repo/extra/artwork/utilities/leptron-$badge-dark.svg"
done
# The Steam account choice the add-game and Google GUIs source.
tar -xOf "$archive" ./compat_tool/tools/lepton-steam-account.sh | cmp - "$repo/compat_tool/tools/lepton-steam-account.sh"

tar -xOf "$archive" ./compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so > "$work/packaged-shim.so"
cmp "$shim" "$work/packaged-shim.so"
bash "$repo/compat_tool/liblepton/ndk_auxv/validate.sh" "$work/packaged-shim.so"
not grep -Eq '^\./compat_tool/images/rootfs/.*/liblepton_ndk_auxv.so$' "$work/contents"
grep -qx './compat_tool/images/rootfs/system/target/required' "$work/contents"
# Google's adb and its notice stay in the stage; the archive never has them.
not grep -Eq '(^|/)adb$|platform-tools|google-platform-tools' "$work/contents"
grep -qx './tools/bin/inotifywait' "$work/contents"
grep -qx './tools/licenses/COPYING' "$work/contents"
[[ -f "$stage/tools/platform-tools/adb" && -f "$stage/tools/licenses/google-platform-tools-NOTICE.txt" ]]
tar -xOf "$archive" ./tools/PROVENANCE.txt > "$work/PROVENANCE.txt"
not grep -q '^Google Android Platform-Tools: ' "$work/PROVENANCE.txt"
grep -q 'Inotify-tools: 4.23.9.0' "$work/PROVENANCE.txt"
grep -q 'adb: NOT included in this archive' "$work/PROVENANCE.txt"
tar -xOf "$archive" ./STEAM-DECK-INSTALL.txt | grep -q 'installer needs an internet connection'
not grep -q 'apk_extractor/target/' "$work/contents"
tar -xOf "$archive" ./compat_tool/toolmanifest.vdf | grep -Fq '"commandline" "/lepton-x86_64-entry %verb% --"'
grep -qx './compat_tool/lepton-x86_64-entry' "$work/contents"
for file in compat_tool/liblepton/properties.sh compat_tool/liblepton/networking.sh tests/runtime/run-apk.sh tests/runtime/unpack-apkm.py tests/runtime/read-gsf-id.py; do
    tar -xOf "$archive" "./$file" > "$work/packaged-source"
    cmp "$repo/$file" "$work/packaged-source"
done
tar -xOf "$archive" ./compat_tool/images/rootfs_overlay/system/bin/cmd | cmp - "$stage/compat_tool/images/rootfs_overlay/system/bin/cmd"
not rg -q 'runtime-profile|podman-storage|apks/' "$work/contents"
tar -xOf "$archive" ./BUNDLE.json > "$work/BUNDLE.json"
python3 - "$work/BUNDLE.json" <<'PYMETA'
import json, sys
metadata = json.load(open(sys.argv[1]))
assert metadata['gapps'] is False and metadata['ndk'] is False and metadata['widevine'] is False
assert metadata['tool_id'] == 'lepton_x86_64_fixture'
assert metadata['install_directory'] == 'lepton_x86_64_fixture'
PYMETA
# Deck installer, run against a throwaway home (no real Steam/user files).
installer="$out/lepton-x86_64-fixture.install.sh"
[[ -x "$installer" ]]
pinned="$out/fixture-pinned.install.sh"
pin_installer "$installer" "$pinned" "$fake_sha"
grep -Fq ' lepton-x86_64-fixture.install.sh' "$archive.sha256"
deck_home="$work/deck-home"
mkdir -p "$deck_home/.local/share/Steam"   # a native Steam install
# LEPTON_INSTALL_IN_TERMINAL stops the installer reopening itself in Konsole.
deck() { env -u XDG_DATA_HOME -u XDG_CONFIG_HOME LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_NO_DIALOGS=1 HOME="$deck_home" bash "$pinned" --allow-non-amd "$@"; }
manage() { env -u XDG_DATA_HOME -u XDG_CONFIG_HOME HOME="$deck_home" python3 "$deck_home/.local/share/lepton-commands/lepton-manage-installs" "$@"; }
mkdir -p "$deck_home/Desktop"
deck --check > "$work/install-check.log"
not grep -q 'Press Enter' "$work/install-check.log"
# --pause ends with the close prompt, on success and on failure (stdin at EOF
# makes the prompt return at once).
deck --check --pause < /dev/null > "$work/install-pause.log"
grep -q '^\[DONE\] Finished successfully' "$work/install-pause.log"
grep -q 'Press Enter to close this window (it closes by itself in 60 seconds)' "$work/install-pause.log"
if deck --pause --bogus < /dev/null > "$work/install-fail.log" 2>&1; then echo 'FAIL: bad option accepted'; exit 1; fi
grep -q 'closes by itself in 600 seconds' "$work/install-fail.log"
dest="$deck_home/.local/share/lepton/compatibilitytools.d/lepton_x86_64_fixture"
[[ ! -e "$dest" && ! -e "$deck_home/.config" ]]
deck --local > "$work/install.log"
[[ -x "$dest/compat_tool/lepton" && -f "$dest/BUNDLE.json" ]]
# The installed tool has a working ADB at the expected path (downloaded once).
[[ -x "$dest/tools/platform-tools/adb" && -f "$dest/tools/licenses/google-platform-tools-NOTICE.txt" ]]
"$dest/tools/platform-tools/adb" version | grep -x 'Version 37.0.1-15733141' > /dev/null
[[ $(wc -l < "$work/curl.log") == 1 ]]
grep -Fq 'https://dl.google.com/android/repository/platform-tools_r37.0.1-linux.zip' "$work/curl.log"
vdf="$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_fixture.vdf"
grep -Fq "\"$dest\"" "$vdf"
grep -Fq '"lepton fixture x86_64 (community)"' "$vdf"
grep -Fq '"from_oslist" "android"' "$vdf"
[[ "$(readlink "$deck_home/.config/lepton-x86_64/default.env")" == lepton_x86_64_fixture.env ]]
( source "$deck_home/.config/lepton-x86_64/lepton_x86_64_fixture.env"; [[ "$LEPTON_X86_INSTALL_DIR" == "$dest" ]] )
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-add-game")" == "$dest/compat_tool/tools/lepton-add-game" ]]
[[ "$(readlink -f "$deck_home/.local/bin/leptron")" == "$dest/compat_tool/tools/leptron" ]]
[[ -x "$dest/compat_tool/tools/android-library-runtime" && -f "$dest/compat_tool/tools/android_library.py" && -f "$dest/compat_tool/tools/lepton_steam.py" ]]
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-run-apk")" == "$dest/tests/runtime/run-apk.sh" ]]
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-add-game-gui")" == "$dest/compat_tool/tools/lepton-add-game-gui" ]]
[[ -f "$dest/compat_tool/tools/lepton-steam-account.sh" ]]
grep -Fqx "Exec=\"$deck_home/.local/share/lepton-commands/lepton-desktop-launch\" \"$deck_home/.local/share/lepton-commands/lepton-add-game-gui\"" "$deck_home/.local/share/applications/lepton-x86_64-add-game.desktop"
grep -Fqx "Exec=\"$deck_home/.local/share/lepton-commands/lepton-desktop-launch\" \"$deck_home/.local/share/lepton-commands/lepton-manage-games\"" "$deck_home/.local/share/applications/lepton-x86_64-manage-games.desktop"
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-manage-games")" == "$dest/compat_tool/tools/lepton-manage-games" ]]
[[ -f "$dest/compat_tool/tools/android_profiles.py" ]]
for entry in add-game:add:'Install Game' gpu-check:check:'Check Graphics' manage-installs:manage:'Manage Installs' \
             manage-games:icon:'Manage Games'; do
    IFS=: read -r name icon title <<< "$entry"
    file="$deck_home/.local/share/applications/lepton-x86_64-$name.desktop"
    grep -Fqx "Name=Leptron: $title" "$file"
    grep -Fqx "Icon=$deck_home/.local/share/lepton-release-manager/leptron-$icon.svg" "$file"
done
cmp -s "$repo/extra/artwork/leptron-icon-dark.svg" "$deck_home/.local/share/lepton-release-manager/leptron-icon.svg"
for badge in add update manage check google-add google-signin google-play google-artwork; do
    cmp -s "$repo/extra/artwork/utilities/leptron-$badge-dark.svg" "$deck_home/.local/share/lepton-release-manager/leptron-$badge.svg"
done
grep -Fq -- '--gpu-check --execute' "$deck_home/.local/share/applications/lepton-x86_64-gpu-check.desktop"
grep -Fq "lepton-in-terminal\" \"$deck_home/.local/share/lepton-commands/lepton-run-apk\"" "$deck_home/.local/share/applications/lepton-x86_64-gpu-check.desktop"
not grep -q -- '--hold' "$deck_home/.local/share/applications/lepton-x86_64-gpu-check.desktop"
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-in-terminal")" == "$dest/compat_tool/tools/lepton-in-terminal" ]]
[[ -x "$deck_home/Desktop/lepton-x86_64-add-game.desktop" && -x "$deck_home/Desktop/lepton-x86_64-gpu-check.desktop" ]]
# Clean install: leptron is the only command on PATH, and the only one tab
# completion offers (bash, PATH = ~/.local/bin only).
completions() { env -i HOME="$deck_home" PATH="$deck_home/.local/bin" /bin/bash --norc --noprofile -c 'compgen -c lept' | sort -u; }
[[ "$(ls -A "$deck_home/.local/bin")" == leptron ]]
[[ "$(completions)" == leptron ]]
env -i HOME="$deck_home" PATH="$deck_home/.local/bin:/usr/bin:/bin" leptron --help | grep -q '^usage: leptron '
if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate "$deck_home/.local/share/applications/"lepton-x86_64-*.desktop
fi
# The linked helper resolves its own install without flags.
HOME="$deck_home" python3 - "$deck_home/.local/share/lepton-commands/lepton-add-game" "$dest" <<'PYADD'
import importlib.machinery, importlib.util, sys
loader = importlib.machinery.SourceFileLoader('add_game', sys.argv[1])
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
assert (module.TOOL, str(module.INSTALL)) == ('lepton_x86_64_fixture', sys.argv[2]), (module.TOOL, module.INSTALL)
PYADD
if deck > "$work/reinstall.log" 2>&1; then echo 'FAIL: installer overwrote an existing install'; exit 1; fi
grep -q -- '--replace' "$work/reinstall.log"
# --replace overwrites in place and removes the old copy unless --keep-previous.
deck --replace > "$work/replace.log"
not compgen -G "$dest.previous-*" > /dev/null
# Saved app profiles move into the new copy; the old copy is then removed.
mkdir -p "$dest/.runtime-profile.playgames"
echo signed-in > "$dest/.runtime-profile.playgames/profile-fingerprint"
manage --list | grep -q '1 saved app profile(s)'
deck --replace > "$work/replace-profile.log"
grep -q 'Moved 1 saved app profile(s) into the new install' "$work/replace-profile.log"
[[ "$(cat "$dest/.runtime-profile.playgames/profile-fingerprint")" == signed-in ]]
not compgen -G "$dest.previous-*" > /dev/null
# A profile left in an old copy (e.g. a name clash) still keeps that copy.
backup_dir="$dest.previous-20260101-000000"
mk_backup() { mkdir -p "$backup_dir/compat_tool/liblepton" "$backup_dir/.runtime-profile.orphan"; printf '#!/bin/sh\n' > "$backup_dir/compat_tool/lepton"; }
mk_backup
manage --remove "$(basename "$backup_dir")" | grep -q 'deletes 1 saved app profile(s)'
manage --remove "$(basename "$backup_dir")" --execute > /dev/null
[[ ! -e "$backup_dir" ]]
[[ -x "$dest/compat_tool/lepton" ]]
deck --replace --keep-previous > "$work/replace-keep.log"
compgen -G "$dest.previous-*" > /dev/null
manage --list > "$work/list.log"
grep -q '^\* lepton_x86_64_fixture$' "$work/list.log"
grep -q 'Backup of lepton_x86_64_fixture' "$work/list.log"
backup="$(basename "$(compgen -G "$dest.previous-*")")"
manage --remove "$backup" > "$work/remove-check.log"
grep -q 'Nothing was changed' "$work/remove-check.log"
compgen -G "$dest.previous-*" > /dev/null
manage --remove "$backup" --execute > "$work/remove.log"
not compgen -G "$dest.previous-*" > /dev/null
[[ -x "$dest/compat_tool/lepton" ]]

# A Steam shortcut mapped to the fixture tool (as lepton-add-game writes it).
mkdir -p "$deck_home/.local/share/Steam/config"
printf '"CompatToolMapping"\n{\n"1"\n{\n"name"\t\t"lepton_x86_64_fixture"\n}\n}\n' > "$deck_home/.local/share/Steam/config/config.vdf"
manage --list | grep -q '1 Steam shortcut(s)'

# A legacy, manually installed lepton-x86_64-dev registered with Steam.
legacy="$deck_home/.local/share/lepton-x86_64-dev"
mkdir -p "$legacy/compat_tool/liblepton"
printf '#!/bin/sh\n' > "$legacy/compat_tool/lepton"
printf '"compatibilitytools"\n{\n  "compat_tools"\n  {\n    "lepton_x86_64_dev"\n    {\n      "install_path" "%s/compat_tool"\n      "display_name" "Lepton x86_64 dev"\n    }\n  }\n}\n' "$legacy" \
    > "$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_dev.vdf"
manage --list | grep -q '^  lepton_x86_64_dev$'
# A running process inside an install blocks overwriting/removing it.
(cd "$legacy" && exec sleep 30) &
busy=$!
if deck --into lepton_x86_64_dev > "$work/into-busy.log" 2>&1; then echo 'FAIL: overwrote a running install'; exit 1; fi
grep -q 'is running' "$work/into-busy.log"
if manage --remove lepton_x86_64_dev --execute > "$work/remove-busy.log" 2>&1; then echo 'FAIL: removed a running install'; exit 1; fi
kill "$busy"; wait "$busy" 2>/dev/null || true
# Upgrade over an older version's commands in ~/.local/bin: its links into
# Lepton installs (even dangling ones) go; other programs' files stay.
bin="$deck_home/.local/bin"
ln -sfn "$legacy/compat_tool/tools/lepton-add-game" "$bin/lepton-add-game"
ln -sfn "$dest/compat_tool/tools/lepton-play" "$bin/lepton-play"
ln -sfn "$deck_home/.local/share/gone/compat_tool/tools/lepton-library" "$bin/lepton-library"
ln -sfn "$deck_home/.local/share/lepton-release-manager/lepton-release-manager" "$bin/lepton-release-manager"
ln -sfn /usr/bin/true "$bin/lepton-run-apk"                 # someone else's program
printf '#!/bin/sh\n' > "$bin/lepton-manage-installs"; chmod +x "$bin/lepton-manage-installs"   # a real file
printf '#!/bin/sh\n' > "$bin/other-tool"; chmod +x "$bin/other-tool"
# Overwrite the legacy install: same tool ID and directory, new contents and name.
deck --into lepton_x86_64_dev > "$work/into.log"
[[ "$(ls -A "$bin" | sort | tr '\n' ' ')" == "lepton-manage-installs lepton-run-apk leptron other-tool " ]]
[[ "$(readlink "$bin/lepton-run-apk")" == /usr/bin/true ]]
grep -Fq "Removed old command: $bin/lepton-library" "$work/into.log"
rm -f "$bin/lepton-run-apk" "$bin/lepton-manage-installs" "$bin/other-tool"
[[ "$(completions)" == leptron ]]
[[ -f "$legacy/BUNDLE.json" && ! -e "$deck_home/.local/share/lepton_x86_64_dev" ]]
python3 - "$legacy/BUNDLE.json" <<'PYINTO'
import json, sys
m = json.load(open(sys.argv[1]))
assert (m['tool_id'], m['install_directory'], m['packaged_tool_id']) == ('lepton_x86_64_dev', 'lepton-x86_64-dev', 'lepton_x86_64_fixture'), m
PYINTO
grep -Fq "\"$legacy\"" "$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_dev.vdf"
grep -Fq '"lepton fixture x86_64 (community)"' "$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_dev.vdf"
not compgen -G "$legacy.previous-*" > /dev/null
[[ "$(readlink "$deck_home/.config/lepton-x86_64/default.env")" == lepton_x86_64_fixture.env ]]
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-add-game")" == "$dest/compat_tool/tools/lepton-add-game" ]]
# --into requires an existing install.
if deck --into lepton_missing > "$work/into-missing.log" 2>&1; then echo 'FAIL: --into missing accepted'; exit 1; fi
# Explicit selection is preserved on install; removal selects a valid survivor.
manage --set-default lepton_x86_64_dev
# Remove the default install: default moves to the remaining install.
manage --remove lepton_x86_64_dev --execute > "$work/remove-default.log"
[[ ! -e "$legacy" && ! -e "$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_dev.vdf" ]]
[[ "$(readlink "$deck_home/.config/lepton-x86_64/default.env")" == lepton_x86_64_fixture.env ]]
[[ "$(readlink -f "$deck_home/.local/share/lepton-commands/lepton-add-game")" == "$dest/compat_tool/tools/lepton-add-game" ]]
[[ "$(readlink -f "$deck_home/.local/bin/leptron")" == "$dest/compat_tool/tools/leptron" ]]
[[ -x "$dest/compat_tool/tools/android-library-runtime" && -f "$dest/compat_tool/tools/android_library.py" && -f "$dest/compat_tool/tools/lepton_steam.py" ]]
grep -q 'Default install: lepton fixture x86_64 (community)' "$work/remove-default.log"
# Installer --remove: validated before any change, applied after success.
mkdir -p "$legacy/compat_tool/liblepton" && printf '#!/bin/sh\n' > "$legacy/compat_tool/lepton"
manage --list | grep -q 'Unregistered lepton-x86_64-dev'
if deck --replace --remove lepton_unknown > "$work/remove-unknown.log" 2>&1; then echo 'FAIL: unknown --remove accepted'; exit 1; fi
if deck --replace --remove lepton_x86_64_fixture > "$work/remove-self.log" 2>&1; then echo 'FAIL: removed itself'; exit 1; fi
grep -q 'would remove the install being created' "$work/remove-self.log"
deck --replace --remove "$(basename "$legacy")" > "$work/replace-remove.log"
[[ ! -e "$legacy" && -x "$dest/compat_tool/lepton" ]]
# Desktop-icon install (--pause + display): scripted zenity chooses to replace
# a registered legacy install, then ticks the fixture install for removal.
mkdir -p "$legacy/compat_tool/liblepton" && printf '#!/bin/sh\n' > "$legacy/compat_tool/lepton"
printf '"compatibilitytools"\n{\n "compat_tools"\n {\n  "lepton_x86_64_dev"\n  {\n   "install_path" "%s/compat_tool"\n   "display_name" "Lepton dev"\n  }\n }\n}\n' "$legacy" \
    > "$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_dev.vdf"
mkdir -p "$work/gui-bin"
cat > "$work/gui-bin/zenity" <<'SH'
#!/bin/bash
echo "zenity $*" >> "$UI_LOG"
case "$1" in
  --list) if [[ " $* " == *" --radiolist "* ]]; then echo lepton_x86_64_dev; else echo lepton_x86_64_fixture; fi ;;
  --question) exit 0 ;;
esac
SH
chmod +x "$work/gui-bin/zenity"
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME -u LEPTON_NO_DIALOGS LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_DIALOG=zenity \
    WAYLAND_DISPLAY=test-display UI_LOG="$work/gui-install.log" PATH="$work/gui-bin:$PATH" HOME="$deck_home" \
    bash "$pinned" --allow-non-amd --pause < /dev/null > "$work/gui-install.out"
grep -q 'zenity --list --radiolist' "$work/gui-install.log"
grep -q 'zenity --list --checklist' "$work/gui-install.log"
[[ -f "$legacy/BUNDLE.json" && ! -e "$dest" ]]
[[ ! -e "$deck_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_fixture.vdf" ]]
[[ "$(readlink "$deck_home/.config/lepton-x86_64/default.env")" == lepton_x86_64_dev.env ]]
grep -q 'Press Enter to close' "$work/gui-install.out"
# Double-clicking the installer of a bundle that is already installed offers
# "Reinstall" (preselected) and replaces it in place; other installs stay.
deck --local > "$work/fixture-again.log"
touch "$dest/stale-marker"
cat > "$work/gui-bin/zenity" <<'SH'
#!/bin/bash
echo "zenity $*" >> "$UI_LOG"
case "$1" in
  --list) if [[ " $* " == *" --radiolist "* ]]; then echo lepton_x86_64_fixture; fi ;;
  --question) exit 0 ;;
esac
SH
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME -u LEPTON_NO_DIALOGS LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_DIALOG=zenity \
    WAYLAND_DISPLAY=test-display UI_LOG="$work/gui-reinstall.log" PATH="$work/gui-bin:$PATH" HOME="$deck_home" \
    bash "$pinned" --allow-non-amd --pause < /dev/null > "$work/gui-reinstall.out" 2>&1 ||
    { cat "$work/gui-reinstall.out"; echo 'FAIL: double-click reinstall'; exit 1; }
grep -q 'Reinstall lepton fixture x86_64 (community) over the existing copy' "$work/gui-reinstall.log"
not grep -q 'Install as a new tool' "$work/gui-reinstall.log"
[[ -x "$dest/compat_tool/lepton" && ! -e "$dest/stale-marker" && -f "$legacy/BUNDLE.json" ]]
not compgen -G "$dest.previous-*" > /dev/null
# --new (used by the release manager) never asks "new or replace", and refuses
# when this bundle is already installed; it cannot be combined with --replace.
if env -u XDG_DATA_HOME -u XDG_CONFIG_HOME -u LEPTON_NO_DIALOGS LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_DIALOG=zenity \
        WAYLAND_DISPLAY=test-display UI_LOG="$work/gui-new.log" PATH="$work/gui-bin:$PATH" HOME="$deck_home" \
        bash "$pinned" --allow-non-amd --pause --new < /dev/null > "$work/gui-new.out" 2>&1; then
    echo 'FAIL: --new replaced an existing install'; exit 1
fi
grep -q 'Steam tool ID lepton_x86_64_fixture is already installed at' "$work/gui-new.out"
[[ ! -e "$work/gui-new.log" ]] || not grep -q -- --radiolist "$work/gui-new.log"   # no dialog at all
[[ -x "$dest/compat_tool/lepton" ]]
if deck --new --replace > "$work/new-replace.log" 2>&1; then echo 'FAIL: --new --replace accepted'; exit 1; fi
grep -q -- '--new cannot be combined' "$work/new-replace.log"
mkdir -p "$stage/compat_tool/images/rootfs/system/product/priv-app/PrebuiltGmsCore"
printf 'synthetic' > "$stage/compat_tool/images/rootfs/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk"
mkdir -p "$stage/compat_tool/images/rootfs/system/framework"
python3 - "$stage/compat_tool/images/rootfs/system/framework/services.jar" <<'PYJAR'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], 'w') as jar:
    jar.writestr('classes.dex', b'StartLocaleManagerService StartCrossProfileAppsService persist.lepton.forward_web_intents')
PYJAR
run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id gapps-fixture > "$work/gapps-package.log"
tar -xOf "$out/lepton-x86_64-gapps-fixture.tar.gz" ./BUNDLE.json > "$work/gapps.json"
python3 - "$work/gapps.json" <<'PYMETA'
import json, sys
metadata = json.load(open(sys.argv[1]))
assert metadata['tool_id'] == 'lepton_gapps_gapps_fixture'
assert metadata['install_directory'] == metadata['tool_id']
assert metadata['gapps'] is True and metadata['ndk'] is False and metadata['widevine'] is False
PYMETA
# GApps installs get shared Google utilities that resolve a runtime at launch.
g_home="$work/gapps-home"; mkdir -p "$g_home/Desktop" "$g_home/.local/share/Steam"
pin_installer "$out/lepton-x86_64-gapps-fixture.install.sh" "$out/gapps-pinned.install.sh" "$fake_sha"
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_NO_DIALOGS=1 HOME="$g_home" \
    bash "$out/gapps-pinned.install.sh" --allow-non-amd > "$work/gapps-install.log"
g_dest="$g_home/.local/share/Steam/compatibilitytools.d/lepton_gapps_gapps_fixture"
for kind in add sign-in; do
    icon="$g_home/.local/share/applications/lepton-x86_64-google-$kind.desktop"
    grep -Fq "Exec=\"$g_home/.local/share/lepton-commands/lepton-desktop-launch\" --google $kind" "$icon"
    [[ -x "$g_home/Desktop/${icon##*/}" ]]
    if command -v desktop-file-validate >/dev/null; then desktop-file-validate "$icon"; fi
done
# Shared Leptron names, and the Leptron icon with a G and
# the tool's badge (installed beside Tool Update, outside every install).
g_icons="$g_home/.local/share/lepton-release-manager"
g_apps="$g_home/.local/share/applications"
for entry in google-add:google-add:'Add Google Game' google-sign-in:google-signin:'Google Sign-in' \
             google-play:google-play:'Add Google Play to Steam' google-play-artwork:google-artwork:'Google Play Artwork'; do
    IFS=: read -r name icon title <<< "$entry"
    file="$g_apps/lepton-x86_64-$name.desktop"
    grep -Fqx "Name=Leptron: $title" "$file"
    grep -Fqx "Icon=$g_icons/leptron-$icon.svg" "$file"
    cmp -s "$repo/extra/artwork/utilities/leptron-$icon-dark.svg" "$g_icons/leptron-$icon.svg"
done
not grep -q 'Name=Lepton: ' "$g_apps"/lepton-x86_64-google-*.desktop
[[ -x "$g_dest/compat_tool/tools/lepton-google-game-gui" ]]
# Google Play shared launchers resolve a runtime later; a non-interactive
# installer never waits, it prints the explicit command.
[[ -x "$g_dest/compat_tool/tools/lepton-google-play-gui" ]]
play_icon="$g_home/.local/share/applications/lepton-x86_64-google-play.desktop"
art_icon="$g_home/.local/share/applications/lepton-x86_64-google-play-artwork.desktop"
grep -Fqx "Exec=\"$g_home/.local/share/lepton-commands/lepton-desktop-launch\" --google play" "$play_icon"
grep -Fqx "Exec=\"$g_home/.local/share/lepton-commands/lepton-desktop-launch\" --google play-artwork" "$art_icon"
grep -q 'Name=Leptron: Add Google Play to Steam' "$play_icon"
[[ -x "$g_home/Desktop/${play_icon##*/}" && -x "$g_home/Desktop/${art_icon##*/}" ]]
if command -v desktop-file-validate >/dev/null; then desktop-file-validate "$play_icon" "$art_icon"; fi
grep -Fq 'lepton-add-game --google-play --tool-id lepton_gapps_gapps_fixture' "$work/gapps-install.log"
not grep -q 'Google Play' "$work/install.log"
not compgen -G "$deck_home/.local/share/applications/lepton-x86_64-google-*" > /dev/null
# In a window opened for the user (also from Leptron: Tool Update, which
# sets LEPTON_NO_DIALOGS), a GApps update offers it; declining changes nothing.
mkdir -p "$work/play-bin"
cat > "$work/play-bin/zenity" <<'SH'
#!/bin/bash
echo "zenity $*" >> "$UI_LOG"
[[ "$*" != *'Would you like to add Google Play to your Steam library?'* ]] || exit 1
exit 0
SH
chmod +x "$work/play-bin/zenity"
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_NO_DIALOGS=1 LEPTON_DIALOG=zenity \
    WAYLAND_DISPLAY=test-display UI_LOG="$work/play-offer.log" PATH="$work/play-bin:$PATH" HOME="$g_home" \
    bash "$out/gapps-pinned.install.sh" --allow-non-amd --replace --pause < /dev/null > "$work/gapps-offer.out" 2>&1 ||
    { cat "$work/gapps-offer.out"; echo 'FAIL: GApps update with Google Play offer'; exit 1; }
[[ "$(grep -c 'Would you like to add Google Play' "$work/play-offer.log")" == 1 ]]
grep -q '^\[DONE\] Finished successfully' "$work/gapps-offer.out"
grep -Fq 'lepton-add-game --google-play' "$work/gapps-offer.out"
"$g_dest/tools/platform-tools/adb" version | grep -x 'Version 37.0.1-15733141' > /dev/null
# Upgrading (reinstalling) a GApps bundle replaces its entries: four in the
# menu and four on the desktop, never duplicated.
[[ "$(compgen -G "$g_apps/lepton-x86_64-google-*" | wc -l)" == 4 ]]
[[ "$(compgen -G "$g_home/Desktop/lepton-x86_64-google-*" | wc -l)" == 4 ]]
# A second GApps bundle keeps the four shared entries; removing one retains
# the shared utilities and artwork while another eligible runtime remains.
run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id gapps-second > "$work/gapps-second.log"
pin_installer "$out/lepton-x86_64-gapps-second.install.sh" "$out/gapps-second-pinned.install.sh" "$fake_sha"
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_NO_DIALOGS=1 HOME="$g_home" \
    bash "$out/gapps-second-pinned.install.sh" --allow-non-amd > "$work/gapps-second-install.log"
[[ "$(compgen -G "$g_apps/lepton-x86_64-google-*" | wc -l)" == 4 ]]
grep -Fqx 'Name=Leptron: Add Google Game' "$g_apps/lepton-x86_64-google-add.desktop"
# The base bundle installs beside both: its own entries, the Google ones kept.
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_NO_DIALOGS=1 HOME="$g_home" \
    bash "$pinned" --allow-non-amd > "$work/gapps-base-install.log"
[[ -x "$g_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_fixture/compat_tool/lepton" ]]
grep -Fqx 'Name=Leptron: Install Game' "$g_apps/lepton-x86_64-add-game.desktop"
[[ "$(compgen -G "$g_apps/lepton-x86_64-google-*" | wc -l)" == 4 ]]
grep -Fq "Exec=\"$g_home/.local/share/lepton-commands/lepton-desktop-launch\" --google add" \
    "$g_apps/lepton-x86_64-google-add.desktop"
tar -tzf "$out/lepton-x86_64-gapps-fixture.tar.gz" > "$work/gapps-contents"
not grep -Eq '(^|/)adb$|platform-tools' "$work/gapps-contents"
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME HOME="$g_home" python3 "$g_home/.local/share/lepton-commands/lepton-manage-installs" \
    --remove lepton_gapps_gapps_fixture --execute > /dev/null
not compgen -G "$g_apps/lepton-x86_64-google-*-lepton_gapps_gapps_fixture.desktop" > /dev/null
not compgen -G "$g_home/Desktop/lepton-x86_64-google-*-lepton_gapps_gapps_fixture.desktop" > /dev/null
[[ "$(compgen -G "$g_apps/lepton-x86_64-google-*.desktop" | wc -l)" == 4 ]]
[[ "$(compgen -G "$g_home/Desktop/lepton-x86_64-google-*.desktop" | wc -l)" == 4 ]]
for icon in google-add google-signin google-play google-artwork; do [[ -f "$g_icons/leptron-$icon.svg" ]]; done
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME HOME="$g_home" python3 "$g_home/.local/share/lepton-commands/lepton-manage-installs" \
    --remove lepton_gapps_gapps_second --execute > /dev/null
not compgen -G "$g_apps/lepton-x86_64-google-*" > /dev/null
not compgen -G "$g_home/Desktop/lepton-x86_64-google-*" > /dev/null
# The base install and its entries stay.
[[ -x "$g_home/.local/share/Steam/compatibilitytools.d/lepton_x86_64_fixture/compat_tool/lepton" && -f "$g_apps/lepton-x86_64-add-game.desktop" ]]
reject --package-only --check --stage-dir "$stage" --bundle-dir "$out" --bundle-id invalid-tool --tool-id ../bad
# The installer runs the bundled host check first: a computer without Binder
# is refused before anything is installed (or downloaded).
grep -qx './compat_tool/tools/lepton-host-check' "$work/contents"
h_home="$work/host-check-home"; mkdir -p "$h_home/.local/share/Steam"
printf 'nodev\tproc\n' > "$work/no-binder"
: > "$FAKE_CURL_LOG"
if env -u XDG_DATA_HOME -u XDG_CONFIG_HOME -u LEPTON_SKIP_HOST_CHECK LEPTON_INSTALL_IN_TERMINAL=1 LEPTON_NO_DIALOGS=1 \
        LEPTON_HOST_FILESYSTEMS="$work/no-binder" HOME="$h_home" bash "$pinned" --allow-non-amd > "$work/host-check.log" 2>&1; then
    echo 'FAIL: installed without Binder'; exit 1
fi
grep -q 'Android Binder (BinderFS) kernel support is not available' "$work/host-check.log"
grep -q 'nothing was changed' "$work/host-check.log"
[[ ! -e "$h_home/.local/share/lepton_x86_64_fixture" && ! -e "$h_home/.local/share/lepton" && ! -e "$h_home/.config" && ! -s "$FAKE_CURL_LOG" ]]
not compgen -G "$h_home/.local/share/.lepton-*" > /dev/null
cp "$stage/tools/platform-tools/adb" "$stage/tools/bin/adb"
reject --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id stray-adb
grep -q 'would redistribute Google Platform-Tools' "$work/rejected.log"
[[ ! -e "$out/lepton-x86_64-stray-adb.tar.gz" ]]
rm -f "$stage/tools/bin/adb"
# Packaging no longer needs ADB in the stage at all.
mv "$stage/tools/platform-tools" "$work/staged-platform-tools"
run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id no-adb > "$work/no-adb.log"
mv "$work/staged-platform-tools" "$stage/tools/platform-tools"
[[ ! -e "$TRACE" ]]
reject --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id fixture
run --transfer-only --check --bundle-dir "$out" --bundle-id fixture --deck-ip 192.0.2.1 > "$work/transfer-check.log"
[[ ! -e "$TRACE" ]]
run --transfer-only --execute --bundle-dir "$out" --bundle-id fixture --deck-ip 192.0.2.1 > "$work/transfer.log"
[[ $(wc -l < "$TRACE") == 4 ]]  # ssh mkdir, rsync, ssh verify, ssh desktop icon
sed "s|@HOME@|/home/deck|g" "$TRACE.desktop" > "$work/lepton-install-fixture.desktop"
grep -Fqx 'Exec=konsole -e bash "/home/deck/Downloads/lepton-deck-bundles/lepton-x86_64-fixture.install.sh" --pause' "$work/lepton-install-fixture.desktop"
if command -v desktop-file-validate >/dev/null; then desktop-file-validate "$work/lepton-install-fixture.desktop"; fi
# --deck-replace: after transfer, install over SSH into an existing tool.
reject --transfer-only --execute --bundle-dir "$out" --bundle-id fixture --deck-replace lepton_x
reject --transfer-only --execute --bundle-dir "$out" --bundle-id fixture --deck-ip 192.0.2.1 --deck-replace '../bad'
rm -f "$TRACE" "$TRACE.args"
run --transfer-only --execute --bundle-dir "$out" --bundle-id fixture --deck-ip 192.0.2.1 --deck-replace lepton_x86_64_old > "$work/transfer-replace.log"
[[ $(wc -l < "$TRACE") == 5 ]]
grep -q 'LEPTON_NO_DIALOGS=1 bash "$HOME/Downloads/lepton-deck-bundles/lepton-x86_64-fixture.install.sh" --into lepton_x86_64_old$' "$TRACE.args"
grep -q 'Deck install lepton_x86_64_old overwritten' "$work/transfer-replace.log"
printf 'broken' >> "$archive"
reject --transfer-only --check --bundle-dir "$out" --bundle-id fixture --deck-ip 192.0.2.1
# Image provenance: carried only when it describes this bundle's rootfs.
images="$work/images"; mkdir -p "$images"
prop="$(sha256sum "$stage/compat_tool/images/rootfs/system/build.prop" | cut -d' ' -f1)"
printf 'Image source commit: %s\nRootfs build.prop SHA256: %s\n' "$(printf 'b%.0s' {1..40})" "$prop" > "$images/BUILD-INFO.txt"
LEPTON_IMAGES_DIR="$images" run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id prov-match > /dev/null
tar -xOf "$out/lepton-x86_64-prov-match.tar.gz" ./tools/IMAGE-PROVENANCE.txt | cmp - "$images/BUILD-INFO.txt"
tar -xOf "$out/lepton-x86_64-prov-match.tar.gz" ./tools/BUNDLE-PROVENANCE.txt |
    grep -qx 'Image provenance: tools/IMAGE-PROVENANCE.txt'
sed -i "s/^Rootfs build.prop SHA256: .*/Rootfs build.prop SHA256: $(printf '0%.0s' {1..64})/" "$images/BUILD-INFO.txt"
LEPTON_IMAGES_DIR="$images" run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id prov-other > /dev/null
not grep -qx './tools/IMAGE-PROVENANCE.txt' <(tar -tzf "$out/lepton-x86_64-prov-other.tar.gz")
tar -xOf "$out/lepton-x86_64-prov-other.tar.gz" ./tools/BUNDLE-PROVENANCE.txt |
    grep -q '^Image provenance: not recorded'
echo 'PASS: read-only packaging/transfer checks, real archive without Google adb, installer ADB download, xattr preservation, overwrite guards, mocked transfer and image provenance'

# A rootfs-specific record takes precedence over an unrelated workspace build.
hwc="$stage/compat_tool/images/rootfs/vendor/lib64/hw/hwcomposer.waydroid.so"
printf 'new HAL' > "$hwc"
hwc_sha="$(sha256sum "$hwc" | cut -d' ' -f1)"
root_info="$stage/compat_tool/images/rootfs/.lepton-image-provenance"
printf 'Image source commit: %s\nRootfs build.prop SHA256: %s\nRootfs hwcomposer SHA256: %s\n' \
    "$(printf 'c%.0s' {1..40})" "$prop" "$hwc_sha" > "$root_info"
LEPTON_IMAGES_DIR="$images" run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id prov-rootfs > /dev/null
tar -xOf "$out/lepton-x86_64-prov-rootfs.tar.gz" ./tools/IMAGE-PROVENANCE.txt | cmp - "$root_info"
# Identical build.prop must not authenticate a changed/stale hwcomposer.
printf stale > "$hwc"
LEPTON_IMAGES_DIR="$images" run --package-only --execute --stage-dir "$stage" --bundle-dir "$out" --bundle-id prov-hwc-mismatch > /dev/null
not grep -qx './tools/IMAGE-PROVENANCE.txt' <(tar -tzf "$out/lepton-x86_64-prov-hwc-mismatch.tar.gz")
echo 'PASS: rootfs-specific image provenance wins over workspace defaults; hwcomposer hash mismatch refused'
