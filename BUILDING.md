# Build Leptron from source

This guide goes from a fresh clone to Steam Deck bundles: a **base** bundle,
which runs x86_64 and ARM64 Android apps (ARM64 through the source-built
Leptronator translator), and, optionally, bundles with **GApps** (Google Play
services) or **Widevine**. The base bundle needs no Google files. Installing a bundle on the Deck is covered in
[INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md).

Nothing here downloads Google apps or games: you supply those files. The one
exception is Google's Android Debug Bridge (`adb`), see
[Google ADB](#google-adb-is-not-in-the-bundle) below.

## Which command should I use?

| You want to... | Use | Needs AOSP? | Sysbake |
| --- | --- | --- | --- |
| **Change Android itself** (sources, patches, framework, images) | The full or incremental AOSP image build below (`do_build_x86_64.sh`, `build-images-x86_64.sh`, `build-incremental-bundle-x86_64.sh`); `make-deck-bundle-x86_64.sh` then stages, bakes and packages | Yes | New sysbake (automatic) |
| **Add or remove optional NDK/GApps/Widevine** | From the downloaded base bundle: `lepton-customize --execute` (prepared stage) → `lepton-customize inject` → `lepton-customize sysbake` → `lepton-customize package` ([CUSTOMIZING.md](CUSTOMIZING.md)) | No | New sysbake (required) |
| **Repackage a compatible bundle, host files only** (new bundle/tool ID, unchanged Android) | `lepton-customize restore` (keeps the archive's sysbake) → `lepton-customize package` ([CUSTOMIZING.md](CUSTOMIZING.md#repackage-an-existing-bundle-without-sysbake)); from a build workspace stage, [repackage an existing stage](#repackage-an-existing-stage-without-rebuilding-android) | No | Original sysbake retained |

Check what actually changed between an old and a new archive, without
installing or extracting either:

```bash
compat_tool/tools/lepton-compare-bundles \
  lepton-x86_64-old.tar.gz lepton-x86_64-new.tar.gz [--json report.json]
```

It reports the Android rootfs, sysbake, `sysbake.xattrs`, runtime fingerprint
inputs, `BUNDLE.json` component flags/provenance and all other files
separately, and exits 0 only when the Android rootfs, sysbake, xattrs and
fingerprint inputs are identical. Identical content is evidence, not a
guarantee that saved game profiles are compatible.

## The workspace

Everything the build makes goes into one folder, the **workspace**, set by
`LEPTON_OUTPUT_DIR` in `.build-env`. Deleting that folder removes it all; the
build never writes elsewhere in your home folder (except Podman's builder
image).

| Folder             | What it holds                                                                                                                                               |
| ------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `aosp/`          | The **checkout**: the Android 14 (AOSP) sources and their build output (`aosp/out/`).                                                               |
| `images/`        | `system.img` and `vendor.img` from the latest build, with checksums and `BUILD-INFO.txt` (what they were built from).                                 |
| `rootfs/`        | The **rootfs**: those images unpacked into one folder, ready for bundling.                                                                            |
| `stages/<ID>/`   | One **stage** per bundle: the working folder in which `make-deck-bundle` assembles it. You never edit it, and can delete it once the bundle exists. |
| `bundles/`       | Finished **bundles**: `.tar.gz`, `.sha256` checksum and `.install.sh` installer. This is what goes to the Deck.                                 |
| `logs/`          | Logs of every step.                                                                                                                                         |
| `google-inputs/` | Optional GApps, NDK and Widevine inputs, made from your Google zip.                                                                                         |

You only run the scripts in `image-14/scripts/` itself. The ones in
`image-14/scripts/internal/` are building blocks those scripts call; you only
need them when debugging a failed step or
[repackaging an existing stage](#repackage-an-existing-stage-without-rebuilding-android).

## Requirements

- x86_64 Linux (tested on Fedora 44) with rootless Podman, and AMD or Intel Gen9+ hardware with the matching image driver if you want hardware graphics tests locally (Intel remains experimental).
- About **350 GB** free for the workspace (sources about 265 GB, build output
  about 70 GB) plus a few GB for each bundle. `LEPTON_MIN_FREE_GIB` (default 200)
  is checked before each step.
- 24 GB RAM works with `LEPTON_BUILD_JOBS=6`. The first build takes many hours;
  later builds are incremental.
- Host commands, all checked by the preflight in step 2: `git podman rsync python3 simg2img sqfs2tar fuse2fs fusermount fusermount3 unzip`, plus `lpunpack sfdisk debugfs` for the Google inputs. On Fedora they come from the `android-tools`,
  `squashfs-tools-ng`, `e2fsprogs`/`fuse2fs`, `fuse3`, `util-linux` and `unzip`
  packages.

**Fedora and other SELinux-enforcing hosts** also need Lepton's small policy
module once. Without it, Android's service managers are denied
`binder { set_context_mgr }` inside the container (an `AVC denied` in
`journalctl`), and Android never finishes booting. The module keeps SELinux
enforcing and only adds Binder permissions for the container type:

```bash
sudo dnf install checkpolicy semodule-utils
checkmodule -M -m -o /tmp/lepton_binder.mod fedora/lepton_binder.te   # or the stage's tools/customize/selinux/lepton_binder.te
semodule_package -o /tmp/lepton_binder.pp -m /tmp/lepton_binder.mod
sudo semodule -i /tmp/lepton_binder.pp
```

### Complete bundle versus image-only prerequisites

By default, preflight checks the **complete installable-bundle host**, including
native tool compilation, Android sysbake and packaging. This applies to both
`--check` and `--execute` in `do_build_x86_64.sh`, to the incremental bundle
wrapper, and to `make-deck-bundle-x86_64.sh`. The complete wrappers refuse to
start Android compilation/source preparation when mandatory host capabilities
are unavailable, even if the builder image or checkout does not exist yet.

Host capability and build-state checks are separate:

| Invocation | Host capabilities | Required generated state |
| --- | --- | --- |
| `preflight-x86_64.sh fresh` (default) | Complete build and bundle | Fresh checkout path; no compiled images |
| `preflight-x86_64.sh existing` | Complete build and bundle | Prepared checkout/checkpoints; no compiled images |
| `preflight-x86_64.sh full` | Complete build and bundle | Legacy full-state check: prepared checkout and compiled images |
| `preflight-x86_64.sh --host-only` | Complete build and bundle | No checkout, builder image or generated Android assets |
| `preflight-x86_64.sh fresh --workflow images` | Compilation and rootfs packaging | Fresh checkout path; no BinderFS/sysbake session required |
| `preflight-x86_64.sh --host-only --workflow packaging` | Rootfs extraction/packaging | No checkout, BinderFS, user systemd manager or Podman store required by this host check |
| `make-deck-bundle-x86_64.sh --check --bundle-id ID` | Native tool compilation and isolated sysbake/bundling | Existing packaged rootfs; stage assets are checked after creation |

`--host-only` still reads your trusted `.build-env` for the workspace and
resource settings. Existing `fresh`, `existing` and `full` invocations retain
their build-state meanings; `full` is **not** the mode to use before a clean
build. Use `--workflow images` explicitly for an image-only preflight.

The report collects missing commands and failed probes together and prints
separate readiness lines for compilation, rootfs packaging and a full bundle.
Unselected stages say **NOT CHECKED**, rather than claiming they are ready.
Required tools include Cargo, rustc, cc, g++ with the Vulkan development files
(for the [VR bridge](#the-vr-bridge)), make/binutils, attr (`getfattr` and
`setfattr`), headless Weston, `ip`, rootless Podman and its UID/GID helpers,
`fuse-overlayfs`, the appropriate FUSE helpers, and the core shell utilities
used by provisioning/sysbake. Optional Google, NDK and transfer options add
applicable extraction/ELF/SSH checks. Missing-tool reports name Fedora and
Ubuntu packages; kernel/session errors are reported separately.

The probes compile tiny C/Rust programs, exercise workspace `user.*` xattrs,
start/stop a disposable headless Weston, test rootless Podman with private
storage and subordinate-ID mappings, and mount/unmount temporary FUSE
filesystems. They use no downloaded container image, do not touch the normal
Podman store, do not start/stop user services, and do not modify existing build
outputs. Rust toolchain auto-install is disabled during these probes.
A matching render node and staged Vulkan HAL are required for
`--sysbake-rendering amd` (RADV) or `--sysbake-rendering intel` (ANV, Gen9+,
experimental); the default software sysbake does not require a GPU.

### BinderFS and WSL/systemd

A complete bundle needs the running kernel to expose `binder` in
`/proc/filesystems`. An installed `binder_linux` module file or a kernel config
setting alone is insufficient. If BinderFS is registered, preflight tests a
private rootless mount namespace and allocates/opens its own `binder`,
`hwbinder` and `vndbinder` devices through `binder-control`. It never loads a
kernel module or mounts/changes the host's `/dev/binderfs`. See the
[Linux BinderFS documentation](https://kernel.org/doc/html/v6.16/admin-guide/binderfs.html)
for namespace and device-allocation behavior. No sudo is used for preflight.
A registered filesystem that cannot be used under the rootless kernel/security
policy is a blocking failure for bundling, as is absent kernel support.

Standard WSL kernels, including the reported
`6.6.87.2-microsoft-standard-WSL2` configuration, may lack BinderFS. Userspace
package installation cannot add a missing kernel capability. A Binder-enabled
custom WSL kernel or native Linux host may be required for sysbake; preflight
never installs/builds modules or changes the kernel automatically.

Isolated sysbake also requires systemd as PID 1, a working `systemctl --user`,
an idle sysbake slice, and a private, user-owned mode-0700 runtime directory at
`/run/user/$(id -u)`. WSLg's `/mnt/wslg/runtime-dir` is incompatible with this
isolated workflow. If WSL runs `init(DISTRO)` instead of systemd, configure
systemd manually in `/etc/wsl.conf` and restart the distribution from Windows.
After systemd starts and the user session/runtime directory exists, use a build
terminal with the correct runtime, verifying it before starting a long build:

```bash
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
stat -c '%U %a %n' "$XDG_RUNTIME_DIR"
systemctl --user show-environment >/dev/null
bash image-14/scripts/preflight-x86_64.sh --host-only
```

If that shell inherited a WSLg D-Bus address, verify the systemd user bus exists
at `$XDG_RUNTIME_DIR/bus` and set `DBUS_SESSION_BUS_ADDRESS` to
`unix:path=$XDG_RUNTIME_DIR/bus` in the build terminal. Do not create a fake
runtime directory or change kernel/device permissions to bypass a failed
check. These instructions do not change WSLg's global environment.

### Deliberately split compilation and bundling across hosts

BinderFS and the sysbake systemd session are **not** prerequisites for preparing
AOSP, compiling Android, or packaging its images. To build images under WSL
and finish sysbake on native Linux, use the individual commands explicitly:

```bash
# On the compilation host, from the repository root:
bash image-14/scripts/preflight-x86_64.sh fresh --workflow images
bash image-14/scripts/prepare-x86_64.sh --execute
bash image-14/scripts/build-images-x86_64.sh --execute
# If only rootfs packaging needs recovery:
bash image-14/scripts/build-images-x86_64.sh --package-only
```

For an existing prepared checkout, select `existing --workflow images` and
skip preparation/reset when no source re-preparation is needed. Transfer the
packaged rootfs **including its `.lepton-image-provenance`** to the bundle
host, then use a matching source checkout there:

```bash
bash image-14/scripts/preflight-x86_64.sh --host-only --workflow bundle
bash image-14/scripts/make-deck-bundle-x86_64.sh --check \
  --bundle-id split-test --rootfs-source /path/to/transferred/rootfs
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute \
  --bundle-id split-test --rootfs-source /path/to/transferred/rootfs
```

#### Two computers: compile on a build host, test on another

This keeps the build host's checkout and `aosp/out/` intermediates, and its
default `images/`, `rootfs/`, `stages/` and `bundles/`. Only the bundle is copied
to the test computer. Run these on the build host, from the repository root, with
a checkout already prepared for this branch (no `prepare --reset`):

```bash
source .build-env; W="$LEPTON_OUTPUT_DIR"; TAG=intel-test   # new name each time
bash image-14/scripts/preflight-x86_64.sh existing --workflow images
bash image-14/scripts/build-images-x86_64.sh --check \
  --images-dir "$W/images-$TAG" --rootfs-dir "$W/rootfs-$TAG"
# Detached, so a dropped SSH connection does not stop it (needs lingering:
# loginctl enable-linger). Progress: the images-*.log in $W/logs.
systemd-run --user --unit=lepton-build-$TAG --collect --working-directory="$PWD" \
  bash image-14/scripts/build-images-x86_64.sh --execute \
  --images-dir "$W/images-$TAG" --rootfs-dir "$W/rootfs-$TAG"
# Bundle with software sysbake (needs BinderFS, cargo and a systemd session).
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id "$TAG" \
  --rootfs-source "$W/rootfs-$TAG" --stage-dir "$W/$TAG/stage" \
  --bundle-dir "$W/$TAG/bundles" --from-stage "$W/stages/EXISTING_STAGE"
```

Soong's analysis step needs about 14 GB of memory. On a desktop with 24 GB,
systemd-oomd may kill the build (exit 137, `Killed ... due to memory pressure`
in `journalctl`) while other sessions use memory. That is not a build error:
close large programs and run the same `--execute` again; it continues
incrementally.

On the test computer, copy the three bundle files, check them, and install the
bundle as a separate tool (`--new` refuses to replace an existing one):

```bash
rsync -a -e 'ssh -p PORT' 'USER@BUILD_HOST:WORKSPACE/TAG/bundles/lepton-x86_64-TAG.*' ./
sha256sum -c lepton-x86_64-TAG.tar.gz.sha256
bash lepton-x86_64-TAG.install.sh --check --new && bash lepton-x86_64-TAG.install.sh --new
bash ~/.local/share/lepton/compatibilitytools.d/lepton_x86_64_TAG/tests/runtime/run-apk.sh --gpu-check --execute
```

The new install is a separate Steam tool (and a Runtime Leptron lists);
other installs and their game data are not changed. Copy a packaged rootfs instead only to bundle on the test
computer. Use `rsync -a` without `-X`: the rootfs extended attributes are the
build host's SELinux labels, not Android metadata.

These scope choices do not bypass ownership, path-safety, locking, image
validation or overwrite protections. Complete wrappers always require the
complete host; there is no blanket `--force` switch. Network downloads,
optional payload integrity, generated stage assets and actual Android boot are
still checked at their appropriate phases; no preflight can prove an Android
boot before its images exist. Restricted namespace/PID visibility or security
policy may prevent functional probes, which then fail with diagnostics rather
than claiming full readiness.

Host-only regression tests (temporary fixtures; no Android build or root):

```bash
python3 tests/test-build-preflight.py -v
python3 tests/test-build-integration.py
python3 tests/test-rootfs-packaging.py
```

### FUSE packaging requirements (including Fedora under WSL)

Complete/image preflight scopes check rootfs packaging tools and read/write access to
`/dev/fuse` before a long compile. They also create a small disposable ext4
image and test an unprivileged `fuse2fs` mount and unmount. This verifies helper
execution and mount permission, beyond checking that the device exists. No
Android image or existing output is mounted by this smoke test.

Both `fusermount` (FUSE 2) and `fusermount3` (FUSE 3) are checked. The helper
matching the installed `fuse2fs` library dependency is required; unknown/static
implementations conservatively require both. They are not interchangeable.
The installed `fuse2fs` may invoke the legacy helper even when FUSE 3 is already
installed. On Fedora, including Fedora under WSL, fix the
missing FUSE 2 helper with:

```bash
sudo dnf install fuse fuse-libs
```

Other Fedora packaging tools come from `fuse3`, `e2fsprogs`/`fuse2fs`,
`squashfs-tools-ng`, `android-tools`, `rsync`, `unzip`, `util-linux`, `coreutils`
and `python3`. On Ubuntu, install `fuse2fs`, `e2fsprogs`, `squashfs-tools-ng`,
`android-sdk-libsparse-utils`, `rsync`, `unzip`, `util-linux`, `coreutils` and
`python3`, plus `fuse` for a FUSE 2 implementation or `fuse3` for FUSE 3.
Ubuntu releases differ: check `ldd "$(command -v fuse2fs)"`,
`command -v fusermount fusermount3` and package dependencies before installing `fuse`/`fuse3`; some releases make those packages conflict. Do not
work around this by symlinking the two executables.

WSL needs a kernel/environment supporting FUSE (normally WSL2), an exposed
`/dev/fuse`, and permission for the build user to read/write it and mount FUSE
filesystems. A container also needs the device and suitable mount policy.
Installing utilities alone cannot fix a missing device or kernel restriction.
The preflight distinguishes missing tools, device access, mount failures and
unmount failures. It does not use sudo for mounting or compilation. If an
unmount fails, its temporary directory is retained and reported; inspect the
mount/processes before unmounting it with the matching helper. Do not delete a
still-mounted temporary tree.

## 0. One-time setup

```bash
git clone --recurse-submodules https://github.com/pjohno/lepton-x86_64
cd lepton-x86_64
cp .build-env.example .build-env    # then edit it, see below
podman build -t lepton-builder-ubuntu26:latest \
    -f image-14/.buildscripts_x86_64/Containerfile.ubuntu26 image-14/.buildscripts_x86_64
```

In `.build-env`, set:

- `LEPTON_OUTPUT_DIR`: the workspace folder, on a large, fast disk. It is
  created by step 2 and must not be inside this repository;
- `LEPTON_BUILD_JOBS`: parallel compile jobs (6 suits 24 GB of RAM).

Optional settings, for special cases only:

- `LEPTON_BUILD_CONFIG`: an environment variable, not a `.build-env` line.
  It names a different configuration file to use instead of this
  checkout's `.build-env`, for example to keep a second workspace with its
  own settings.
- `LEPTON_LEPTRONATOR_PAYLOAD`: where the translator step writes, and the
  bundle step reads, the translator payload. The default is
  `$LEPTON_OUTPUT_DIR/leptronator-payload`.
- `LEPTON_SOURCE_OBJECT_CACHE`: the absolute path of a Git object cache. If
  your AOSP checkout borrows objects from such a cache through Git
  alternates, the build containers mount it read-only at the same path.
  Leave it unset if you don't know that you need it.

**Translator sources.** The base bundle runs ARM64 Android apps through
Leptronator, compiled from source during the build. Its two repositories are
pinned to exact commits in
[`image-14/leptronator/sources.lock`](image-14/leptronator/sources.lock):

- `https://github.com/pjohno/leptronator.git` (the translator)
- `https://github.com/pjohno/platform_frameworks_libs_native_bridge_support.git`
  (guest libraries)

The build fetches exactly those commits into the AOSP projects
`frameworks/libs/binary_translation` and `frameworks/libs/native_bridge_support`.
Nothing else needs to be downloaded or copied by hand.

- **Public repositories (the normal case):** nothing to configure. The build
  fetches the pinned commits anonymously over HTTPS.
- **While the repositories are private** (pre-release development only):
  your account needs GitHub read access to both. Use either:
  - HTTPS through Git's credential helper, for example
    `gh auth login` then `gh auth setup-git`; or
  - SSH, by adding to `.build-env`:

    ```bash
    LEPTRONATOR_BT_SOURCE="git@github.com:pjohno/leptronator.git"
    LEPTRONATOR_NBS_SOURCE="git@github.com:pjohno/platform_frameworks_libs_native_bridge_support.git"
    ```

`LEPTRONATOR_BT_SOURCE` and `LEPTRONATOR_NBS_SOURCE` only change where the
pinned commits are fetched from. Any remote or local clone that contains them
works, for example a local clone for offline builds. The commits themselves
always come from `sources.lock`, and the build checks the result.

Check access before starting (it fetches only the two pinned commits into a
temporary directory and never prompts for a password):

```bash
bash image-14/scripts/build-leptronator-x86_64.sh --check-sources
```

`do_build_x86_64.sh` runs the same check before any expensive step.

**Optional Google inputs (for the GApps + NDK bundle).** Download the Android
SDK system image *Google Play Intel x86_64 Atom System Image, API 34,
revision 14* (`x86_64-34_r14.zip`), for example with Android Studio's SDK
Manager. Then:

```bash
bash image-14/scripts/prepare-google-inputs.sh --zip /path/to/x86_64-34_r14.zip
```

This writes `google-inputs/` in the workspace, where the bundle step finds it.
Keep the zip itself outside the workspace. See [GAPPS.md](GAPPS.md) for what
this adds.

The preparer checks the ZIP's SDK `source.properties` before extracting: it must
be revision 14, API 34, `x86_64`, `google_apis_playstore`. Other revisions are
refused rather than only warned about. It also records provenance
(`SOURCE.properties`, `BUILD.prop`, `SOURCE-IMAGES.sha256`). Builds keep working
with an older `google-inputs/` that lacks these files, but `lepton-customize
inject` needs them, so prepare once more for that. Inputs prepared with commit
`5588b21` lack `libc++.so` and two other ARM64 libraries: prepare them again
(see [CUSTOMIZING.md](CUSTOMIZING.md#prepare-and-reuse-google-inputs)).

## The build: five commands

**Tip for long steps.** Steps 2 and 3 can take hours. To keep them running after
you log out (Fedora otherwise stops your processes and Podman containers),
start a terminal session that survives logout, and run the commands in it:

```bash
loginctl enable-linger                      # once per user
systemd-run --user --scope tmux new-session -s lepton
```

Detach with `Ctrl-b` then `d`; reattach later with `tmux attach -t lepton`.

Run these from the repository root. Each stops with `[FAIL]` and a log path if
something is wrong; nothing is ever copied to the Deck by these steps.

```bash
# 1. Check the computer, configuration and translator source access
bash image-14/scripts/preflight-x86_64.sh fresh        # 'existing' if the checkout already exists
bash image-14/scripts/build-leptronator-x86_64.sh --check-sources

# 2. Download and prepare the Android sources (patched for Lepton)
bash image-14/scripts/prepare-x86_64.sh --execute      # '--reset' if the checkout already exists

# 3. Compile Android and package its rootfs
bash image-14/scripts/build-images-x86_64.sh --execute

# 3b. Compile the pinned ARM64 translator (writes leptronator-payload/ in the workspace)
bash image-14/scripts/build-leptronator-x86_64.sh --execute

# 4. Base bundle: native x86_64 and ARM64 apps, no Google components
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id base-20261104

# 5. Optional GApps bundle (needs the optional Google inputs)
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id gapps-20261104 \
    --with-gapps
```

Step 5 also accepts `--with-widevine`, alone or with `--with-gapps` (software
Widevine L3 from the same Google image; see [GAPPS.md](GAPPS.md)). Both keep
the built-in translator. Steps 1 to 5 in one command:
`bash image-14/do_build_x86_64.sh --execute --bundle-id ID [--with-gapps] [--with-widevine]`.

For Android TV, add `--tv` to step 4, or to the one command. It uses the same
images, changed for a TV after the build, and writes
`lepton-tv-x86_64-ID.tar.gz` beside the standard bundle. The bundle ID can be the
same as the standard one: file names, Steam tool ID and `BUNDLE.json`
(`"form_factor": "tv"`) differ. `--tv` cannot be combined with `--with-gapps`,
`--with-widevine` or `--with-ndk`. See
[CUSTOMIZING.md](CUSTOMIZING.md#make-an-android-tv-bundle-experimental) for what
the TV image changes.

Steps 4 and 5 use the payload from step 3b. If it is missing, they stop and
say so. `--with-ndk` (Google's proprietary translator from the Google inputs) and
`--native-only` remain only for development comparison bundles and cannot be
combined with the built-in translator.

What each step does:

1. **Preflight** checks host tools, disk space, the builder image and the
   repository's submodules. It changes nothing.
2. **Prepare** downloads AOSP (Android 14, about 150 GB, several hours the
   first time) and applies Lepton's changes: Valve's projects and patches, then
   the x86_64 patches in `image-14/patches/`.
   - If the download is interrupted, rerun with `--resume`.
   - `--reset` restores an existing checkout, installs the current local
     manifests and synchronizes their pinned projects, then patches it again.
     New or changed projects are downloaded automatically. It also removes
     previously installed build outputs. Use it when the checkout needs to be
     re-prepared for changed Android sources or patches, or when you want a
     build that is known to come only from this repository. For an already
     prepared checkout, use the [incremental workflow](#incremental-test-bundle-without-replacing-packaged-outputs)
     below instead.
3. **Build images** compiles `system.img` and `vendor.img` inside the builder
   container, copies them to `images/` and unpacks them to `rootfs/`,
   replacing those from any earlier build.
   **3b. Build the translator** checks out the pinned Leptronator and
   native_bridge_support commits, compiles them with the same Android 14
   toolchain in the builder container (product `aosp_leptronator_x86_64`),
   collects the allowlisted ARM64 payload with its source record and
   `SHA256SUMS`, and audits its C++ ABI. It refuses to overwrite an existing
   `leptronator-payload/`: move or remove that folder to rebuild it.
4. **and 5. Make bundle** each create a stage, add the Deck tools
   (inotify-tools, plus ADB for local testing only), boot Android once to bake its first-boot data (private
   Podman storage, no GPU needed) in `stages/<ID>/`, then write the bundle to
   `bundles/`. Bundle IDs must be new each time (a date works well). Each one becomes its own Steam compatibility tool, named
   **lepton *bundle ID* x86_64 (community)** (GApps, NDK or Widevine are added
   after the version: **lepton *bundle ID* x86_64 (community, GApps + NDK)**).

Add `--check` instead of `--execute` to steps 2 to 5 to see what would happen
without changing anything.

### Google ADB is not in the bundle

Lepton uses Google's `adb` from Android Platform-Tools 37.0.1
(`37.0.1-15733141`) to install games into Android. The bundles do **not**
contain it, and this project does not redistribute it:

- On the build computer, making a stage downloads the official
  [`platform-tools_r37.0.1-linux.zip`](https://dl.google.com/android/repository/platform-tools_r37.0.1-linux.zip)
  (or uses `--adb-zip FILE`) and puts the verified `adb` in
  `stages/<ID>/tools/platform-tools/` for local testing only.
- Packaging leaves `tools/platform-tools/` and Google's notice out of the
  archive, and refuses to write an archive that contains a host `adb`.
- On the Deck, the installer downloads the same ZIP directly from Google,
  extracts only `adb` and `NOTICE.txt`, and accepts `adb` only if its SHA256 is
  `a902be8f45c6c62e76c9efaf6947a0fa747c9cabd89a2ac8e0d16ecb30b3ed01` and it
  reports version `37.0.1-15733141`. The pin is in
  `compat_tool/tools/lepton-install-bundle` and must match
  `image-14/scripts/internal/provision-deck-tools.sh` (a test checks this).

## 6. Send the bundles to the Deck

Enable SSH on the Deck once (see [INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md#2-copy-it-to-the-deck)), then:

```bash
bash image-14/scripts/transfer-deck-bundle.sh --bundle-id base-20261104 --deck-ip 192.168.1.50
bash image-14/scripts/transfer-deck-bundle.sh --bundle-id gapps-ndk-20261104 --deck-ip 192.168.1.50
```

Each puts an **Install Lepton *ID*** icon on the Deck's desktop; continue with
[INSTALL-STEAM-DECK.md, step 3](INSTALL-STEAM-DECK.md#3-install-steam-deck-desktop-mode).
To update an existing install in place instead (its games keep working), add
`--replace TOOL_ID`; `leptron runtime list` on the Deck shows the IDs.

## Or install on this computer (experimental)

A bundle can also be installed on the build computer itself. The local wrapper
uses the Deck installer with a persistent `local-desktop` installation profile: it registers the Steam compatibility tool. Add games with Leptron.

Local installs now launch directly through host Wayland by default, without
nested Gamescope. Phase 2 requests native fullscreen and negotiates physical buffer dimensions
through the local hwcomposer patch; runtime verification is required. Use `LEPTON_LOCAL_USE_GAMESCOPE=1 %command%`
for the existing windowed Gamescope fallback. Normal Deck installs keep their
existing paths. See [local desktop routing](compat_tool/LOCAL-DESKTOP.md) for
profile persistence, upgrades, limitations and launcher-only deployment.

**Lepton targets the Steam Deck.** Desktop PCs remain experimental. Fedora KDE
Wayland testing confirmed mouse and keyboard input with the desktop touch-mode
fix; older bundles may still have the nested Gamescope mouse failure. Physical
Fedora mode-1 testing confirmed mouse, keyboard, focus and game interaction; Steam Deck tests confirm mouse
and single-touch compatibility in mode 1, with native multitouch requiring mode 4. See
[testing a bridge change](FEDORA-DEBUGGING.md#testing-the-steam-gamescope-bridge)
to use updated launcher code without rebuilding Android.

```bash
bash image-14/scripts/install-local.sh --check --bundle-id base-20261104
bash image-14/scripts/install-local.sh --execute --bundle-id base-20261104
```

It first checks this computer (`compat_tool/tools/lepton-host-check`, which
only reads and never installs anything) and stops if something is missing:

- **Podman** (rootless), **Gamescope**, **setfattr** (package `attr`),
  **Python 3** (3.9 or newer), and **zenity** or **kdialog**;
- **Android Binder (BinderFS)** support in the kernel. Lepton never loads
  kernel modules; check with `grep binder /proc/filesystems`;
- the **native Steam** package, started once. Flatpak Steam cannot start
  Lepton's containers and is not supported.

Graphics: an **AMD GPU** gets hardware graphics. **Intel** GPUs (Gen9,
Skylake, or newer) get hardware graphics only from a bundle built with Intel
drivers (`vendor/lib64/hw/vulkan.intel.so`; experimental), which the
installer checks for. Lepton picks one GPU per launch (AMD first, then Intel;
`LEPTON_VULKAN_DRIVER=radeon|intel` overrides) and gives Android only that
GPU's render node. On other GPUs, `--allow-non-amd` installs anyway; launch
games with `LEPTON_FORCE_SOFTWARE=true` for slow software rendering. Desktops: KDE Plasma on Wayland is tested (it is what the
Deck's Desktop Mode uses). Other desktops, such as GNOME, are **untested**:
the check warns but allows them.

If the bundle does not exist yet but its stage does, the stage is packaged
first. Installing again needs `--replace` (or `--into TOOL_ID`), as on the
Deck. Restart Steam afterwards to see the new tool.

## Publishing a release (maintainers)

A public release is a base bundle made with the release version as its bundle
ID, then checked and uploaded by `publish-release.sh`:

```bash
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id v0.1.0-alpha
bash image-14/scripts/publish-release.sh --check --version v0.1.0-alpha
```

Make the bundle from a clean commit on `main`. **[RELEASING.md](RELEASING.md)**
has the whole workflow, from testing and signing to drafting, reviewing and
publishing. The publisher never builds anything; it only uploads bundles that
have already been made and tested.

## Rebuilding later

Choose the workflow according to what changed. Run commands from the repository
root, keeping `.build-env` pointed at the existing workspace and AOSP checkout.

| Change | Workflow |
| --- | --- |
| Android source changes already applied to a prepared checkout | [Incremental build](#incremental-test-bundle-without-replacing-packaged-outputs): reuse `aosp/` and `aosp/out/`, create new images, rootfs, stage and bundle |
| Installer, launcher or host script changes; existing Android runtime is suitable | [Repackage the existing stage](#repackage-an-existing-stage-without-rebuilding-android): no compilation or sysbake regeneration |
| Android patches or vendored sources changed and the checkout needs re-preparation | [Reset and re-prepare](#reset-and-re-prepare-the-existing-checkout) before building |

Pulling host-only changes does not require an Android reset or rebuild.
`image-14/do_build_x86_64.sh` is for a fresh checkout and refuses an existing
one; use the incremental wrapper below to reuse the checkout.

### Compile, package, check or repair

| `build-images-x86_64.sh` option | Purpose |
| --- | --- |
| `--execute` | Compile Android, then copy images, package rootfs and write provenance |
| `--package-only` | Package existing compiled AOSP images; no Podman build, Soong, Ninja or compilation |
| `--repair` | Detect and remove damaged compiled outputs; follow with a successful `--execute` |
| `--check` | Validate build and packaging prerequisites without changing output artifacts; the FUSE probe uses disposable temporary files |

If compilation finished but packaging failed (for example, missing
`fusermount`), fix the reported host dependency and run:

```bash
bash image-14/scripts/build-images-x86_64.sh --package-only
```

This reads **only** `system.img` and `vendor.img` from the configured AOSP
checkout's `out/target/product/lepton_x86_64/`, validates their sparse/SquashFS
structure, copies them, writes SHA256 checksums and `BUILD-INFO.txt`, and
packages the rootfs with its matching `.lepton-image-provenance`. It never
falls back to old workspace images. Keep the prepared sources matching the
compiled products so source attribution is meaningful; an older build without
workflow markers cannot reveal every possible out-of-band source/image change.

Both commands use the same packaging transaction. New images, rootfs and
metadata are staged beside their destinations, preserving existing valid
outputs until packaging and validation succeed. Each directory is promoted by
rename; failures and handled signals roll back the pair. Renaming two separate
directories is not one atomic operation: SIGKILL/power loss during promotion
can leave previous outputs in the reported `.lepton-image-package.*` and
`.lepton-rootfs-package.*` backup directories. Inspect `RECOVERY.txt`, hashes
and mount state before manually restoring backups. Stale temporary trees are
reported and never automatically deleted, because they may still be mounted
or hold the previous valid outputs. Successful repeated `--package-only` calls
replace the default outputs consistently and clean their own temporary trees.

The checkout's build lock covers compilation, packaging and repair. Packaging
also refuses visible Ninja/Soong/Kati processes conservatively, and rejects
interrupted/failed compilation markers. Finish a successful build in that
case; do not delete markers to force packaging. A compiler outside the managed
workflow can race process inspection; source-image hashes are rechecked before
publishing, but do not start external builds concurrently. Restricted PID
visibility can limit detection of external container processes.

For isolated output recovery, preserve both original overrides:

```bash
source .build-env
bash image-14/scripts/build-images-x86_64.sh --package-only \
  --images-dir "$LEPTON_OUTPUT_DIR/fullscreen-test/images" \
  --rootfs-dir "$LEPTON_OUTPUT_DIR/fullscreen-test/rootfs"
```

Explicit destinations must still be new. A failed transaction leaves them
absent; if they already contain a successful build, choose new override paths.
Omitting the overrides selects the normal workspace outputs. `--repair` is
not a remedy for a missing packaging executable, failed FUSE mount or failed
unmount, and does not package images.

Host-only workflow regression tests use tiny image fixtures and mocked FUSE;
they do not compile Android or require root:

```bash
python3 tests/test-rootfs-packaging.py -v
python3 tests/test-build-integration.py
```

### Reset and re-prepare the existing checkout

Use this when the prepared Android sources no longer match the required
patches/vendor content. `--reset` discards checkout edits and runs
`m installclean`; it keeps the downloaded checkout and compiled intermediates,
but removes installed build outputs. It then installs the repository's current
local manifests and synchronizes sources before vendoring and patching, so
new projects such as FFmpeg are downloaded automatically. Network access is
required; you do not need to run `--add-projects` first. If synchronization is
interrupted, rerun `--reset` to retry it. This also recovers a previous reset
that failed during patching with `No Git project`. It is not the ordinary
incremental path.

Reset selects `LEPTON_BUILD_TARGET` from `.build-env` for `m installclean`,
just as the image build does. Source preparation supplies `hardware/waydroid`
from a local Git mirror of the verified, pinned
`image-14/android_hardware_waydroid` submodule. The historical GitLab project
name and branch remain in the manifest for compatibility with existing repo
stores, but preparation redirects that fetch to the local mirror; it does not
require access to that GitLab endpoint. An uninitialized hardware submodule
still needs to be downloaded from its configured source.

```bash
bash image-14/scripts/preflight-x86_64.sh existing
bash image-14/scripts/prepare-x86_64.sh --reset
bash image-14/scripts/build-images-x86_64.sh --execute
mv "$LEPTON_OUTPUT_DIR/leptronator-payload" "$LEPTON_OUTPUT_DIR/leptronator-payload.old"  # if one exists
bash image-14/scripts/build-leptronator-x86_64.sh --execute
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id base-YYYYMMDD
```

**Required once after the clipboard change (`c1028af`).** It moves the
`image-14/android_hardware_waydroid` submodule to `cee3709`, adds framework
patches 0029 and 0030 and changes build/soong patch 0003. Every checkout
prepared before it, including the release build machine, needs
`git submodule update image-14/android_hardware_waydroid` in the repository and
then `--reset` before its next image build. An old checkout would otherwise
build images without the clipboard framework changes.

`--reset` returns the two translator projects to the Android manifest's
revisions. The translator step checks out the pinned commits again and
recompiles only what changed.

Native-only and NDK comparison stages (`--native-only`, `--with-ndk`) build the
open-source NDK compatibility shim with AOSP Clang for Android x86_64. Stages
with the built-in translator do not need it and leave it out. It ships outside the rootfs at
`compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so` and is validated with
`readelf` before staging and packaging. It is not Google's translator: base
metadata remains `gapps: false`, `ndk: false`, and it stays inactive until the
existing runtime checks recognize a compatible translator (BUNDLE.json records
`widevine` as well; all three are detected from the rootfs). Each stage compiles
its own copy directly into the stage; a shim built in the checkout for local
testing is never copied into a stage or bundle. Client-side customisation
reuses the bundled binary without AOSP ([CUSTOMIZING.md](CUSTOMIZING.md)). See
[shim details](compat_tool/liblepton/ndk_auxv/README.md).

### The VR bridge

Every stage gets the OpenXR bridge, which lets Android VR apps use the PC's
SteamVR. `deploy-compat-x86_64.sh` builds it from `openxr-bridge/` with the host
`g++` and AOSP Clang, so all routes include it: `do_build_x86_64.sh`,
`make-deck-bundle-x86_64.sh` and `build-incremental-bundle-x86_64.sh`. It ships
at `compat_tool/liblepton/openxr/`, outside the Android image, so adding or
changing it needs no image build. If it cannot be built, no stage is made.

To leave it out on purpose, for example without an AOSP checkout, set
`LEPTON_BUILD_VR=false` in the environment or `.build-env`. Bundles packaged
from an older stage have no bridge either; packaging prints a warning.

Apps that sign in to Steam also need Valve's Android Steam library, which is
not part of Lepton: Lepton uses `androidarm64/` in the player's Steam folder if
it is there.

### Create a customisation stage from a downloaded base bundle

The bundled `compat_tool/tools/lepton-customize` works from a downloaded bundle
without AOSP, `.build-env`, a compiler or Cargo: it creates a prepared stage
(sysbake discarded), injects local NDK/GApps/Widevine inputs, provisions a
stage-only ADB, runs the isolated sysbake and packages an installable bundle.
`lepton-customize restore` instead keeps a complete bundle's sysbake for
host-only repackaging. Custom bundles are local builds: they are unsigned,
record `origin: lepton-customize`, and the release publisher refuses them. See
[CUSTOMIZING.md](CUSTOMIZING.md) for the commands, trust model and stage layout.

### Repackage an existing stage without rebuilding Android

For installer or host-script changes, reuse a complete stage, including its
existing rootfs and sysbake. For example, refresh the fullscreen test bundle:

```bash
source .build-env

bash image-14/scripts/internal/deploy-compat-x86_64.sh \
  --package-only --check \
  --stage-dir "$LEPTON_OUTPUT_DIR/fullscreen-test/stage" \
  --bundle-dir "$LEPTON_OUTPUT_DIR/fullscreen-test/bundles" \
  --bundle-id fullscreen-test-r2

bash image-14/scripts/internal/deploy-compat-x86_64.sh \
  --package-only --execute \
  --stage-dir "$LEPTON_OUTPUT_DIR/fullscreen-test/stage" \
  --bundle-dir "$LEPTON_OUTPUT_DIR/fullscreen-test/bundles" \
  --bundle-id fullscreen-test-r2
```

Replace the stage path with your existing complete stage. Choose a new bundle
ID each time: packaging refuses to overwrite existing archives, checksums or
installers. It copies the stage and refreshes the bundled host scripts from
this repository, leaving the source stage unchanged. It neither compiles
Android nor regenerates sysbake, and it does not transfer or install anything.
Android changes must already be present in the stage to appear in this bundle.
Packaging preserves the validated staged shim and needs no AOSP Clang/compiler.
Older stages without the shim must be regenerated through normal staging;
missing/invalid binaries are rejected rather than taken from the checkout.
Afterwards, `lepton-compare-bundles OLD.tar.gz NEW.tar.gz` confirms that only
launcher/tooling/metadata changed.

## Incremental test bundle without replacing packaged outputs

When the checkout is already prepared for this branch, use a new output folder
instead of the fresh-checkout `do_build_x86_64.sh` workflow. The wrapper reuses
the checkout at `LEPTON_AOSP_DIR` (default `$LEPTON_OUTPUT_DIR/aosp`) and its
existing `out/` intermediates; Android rebuilds the affected targets. It does
not download another checkout. Do not run `prepare --reset`, `installclean`,
or a clean build for this case. If `fullscreen-test` already exists, choose a
new output folder and bundle ID, such as `fullscreen-test-r2`, in both commands.

```bash
source .build-env
TEST_OUT="$LEPTON_OUTPUT_DIR/fullscreen-test"
bash image-14/scripts/build-incremental-bundle-x86_64.sh \
  --check --bundle-id fullscreen-test --output-dir "$TEST_OUT"
bash image-14/scripts/build-incremental-bundle-x86_64.sh \
  --execute --bundle-id fullscreen-test --output-dir "$TEST_OUT" \
  --from-stage "$LEPTON_OUTPUT_DIR/stages/v0.1.0-alpha"
```

`--from-stage` is optional and reuses only verified ADB/inotify tools from an
existing stage; it never reuses that stage's sysbake. Omit it to provision tools
normally. ADB is not redistributed in the archive. Forward `--with-gapps`,
`--with-widevine`, their input options, tool identity and sysbake options as
needed; these features remain opt-in. The wrapper also compiles the pinned
translator into the new folder. `--leptronator-payload DIR` reuses an existing
payload instead; `--native-only` and `--with-ndk` build comparison bundles
without it. No files are transferred or installed by this wrapper.

The new folder must not exist. It will contain:

| Path | Contents |
| --- | --- |
| `images/` | New system/vendor images, `SHA256SUMS`, `BUILD-INFO.txt` |
| `rootfs/` | New flattened rootfs, including its own image-provenance record |
| `leptronator-payload/` | ARM64 translator payload compiled from the pinned sources |
| `stage/` | New compatibility tool and fresh sysbake for those images |
| `bundles/` | `lepton-x86_64-fullscreen-test.tar.gz`, its `.sha256` and `.install.sh` |

The original workspace `images/`, `rootfs/`, `stages/` and `bundles/` are
preserved. **The existing checkout's `aosp/out/` is shared and updated by
incremental compilation.** Source files are not reset. Logs and the build lock
are also updated. An interrupted earlier build is refused in isolated mode;
inspect or repair it separately, rather than silently deleting intermediates.
Partial new outputs are kept for inspection and are never silently overwritten.

The same operations can be run separately:

```bash
bash image-14/scripts/build-images-x86_64.sh --execute \
  --images-dir "$TEST_OUT/images" --rootfs-dir "$TEST_OUT/rootfs"
bash image-14/scripts/build-leptronator-x86_64.sh --execute \
  --output "$TEST_OUT/leptronator-payload"
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute \
  --bundle-id fullscreen-test --rootfs-source "$TEST_OUT/rootfs" \
  --leptronator-payload "$TEST_OUT/leptronator-payload" \
  --stage-dir "$TEST_OUT/stage" --bundle-dir "$TEST_OUT/bundles" \
  --from-stage "$LEPTON_OUTPUT_DIR/stages/v0.1.0-alpha"
```

Both explicit image/rootfs destinations must be new, outside the original
artifact directories, disjoint from sources/each other, and contain no symlink
ancestors. Supply both overrides to preserve both defaults. `.build-env` is
never edited. Omitting overrides retains the original replacement behavior.

Before compilation, the local hwcomposer patch must already be applied and
vendored source contents must match this branch's pinned trees plus its reviewed
patches. The copied tree's underlying Git HEAD need not equal the vendored
submodule HEAD: vendoring overlays source files. Content checks are authoritative.
A missing patch is reported with a safe apply command; it is not applied twice
or reset automatically. Conflicting/stale source content stops the build.

The compiler explicitly builds `hwcomposer.waydroid` before generating images.
The extracted vendor library must match that artifact byte-for-byte and contain
the new local-display code before the output is marked ready. New rootfs builds
carry `.lepton-image-provenance`, which packaging prefers over the workspace's
old `BUILD-INFO.txt`. Both build.prop and hwcomposer hashes must match, avoiding
false provenance when only the native library changed.

After reviewing the resulting bundle, transfer it (replace `DECK_IP`):

```bash
bash image-14/scripts/transfer-deck-bundle.sh --check \
  --bundle-id fullscreen-test --bundle-dir "$TEST_OUT/bundles"
bash image-14/scripts/transfer-deck-bundle.sh \
  --bundle-id fullscreen-test --bundle-dir "$TEST_OUT/bundles" --deck-ip DECK_IP
```

On the Deck, install alongside existing tools:

```bash
bash ~/Downloads/lepton-deck-bundles/lepton-x86_64-fullscreen-test.install.sh --new
```

Restart Steam and manually select `lepton fullscreen-test x86_64 (community)`
for a test shortcut. The tool ID is `lepton_x86_64_fullscreen_test`; do not use
`--replace`, `--into` or a transfer `--replace` option. The bundle carries no
local-desktop profile, so Deck Desktop Mode stays windowed with touch mode 1,
and Gaming Mode retains fullscreen SDL/X11 Gamescope with touch mode 4.

Existing saves/prefixes are not reset. A different Android runtime may be refused
for an existing game profile by fingerprint protection; keep the original tool
for that game or add a separately named test shortcut with its own prefix.
Never bypass that refusal by resetting valuable data. These commands do not
publish a release, merge the branch or change GitHub issue state.

## Check Binder transaction compatibility without building Android

Patch 0012's raw Binder offsets must match the AOSP interface used for the image.
Before changing Android versions, check an existing checkout (read-only):

```bash
LEPTON_AOSP_DIR=/path/to/aosp python3 -B tests/runtime/test-hwc-window-close.py
```

This applies the HWC patches only to temporary copies and compares both client
and server offsets with `frameworks/base/core/java/android/app/IActivityTaskManager.aidl`.
It downloads nothing. The offline workflow suite checks the Android 14 offsets
and parser fixtures even without AOSP, and also uses a checkout found via
`.build-env` when available. An explicitly supplied missing checkout fails;
a missing automatically discovered checkout skips that comparison. This is a
source compatibility check, not hardware validation.

## When something fails

- Every step prints the path of its log. Logs live in the workspace's `logs/`
  and stay after failures.
- A **rootfs packaging** failure after successful compilation can be retried
  with `build-images-x86_64.sh --package-only` after fixing the reported host
  tool, FUSE permission or unmount error. No Android compilation is needed.
- A failed or stopped **build** can simply be run again; it continues where
  it stopped.
- **Power cut, crash or forced shutdown during a build.** Avoid these if you
  can: the build is long and writes a great many files, and files written in
  the last seconds before the power went may be empty or garbage even though
  the build had recorded them as finished. Just run the build again: it
  notices that the previous run did not finish ("The previous image build did
  not finish"), deletes the damaged files it finds and rebuilds only those.
  If a build still fails with errors such as `neither ET_REL nor LLVM bitcode`, `file format not recognized` or `file truncated` (the build then
  prints a hint), check the whole output and continue:

  ```bash
  bash image-14/scripts/build-images-x86_64.sh --repair
  bash image-14/scripts/build-images-x86_64.sh --execute
  ```

  Use `--repair` only when `--execute` will not complete. It deletes every
  compiled file (objects, libraries, jars, APKs) that does not look like a
  valid one, and lists them in `logs/`. It errs on the side of caution: on a
  healthy build it also deletes a few dozen good files that Android writes in
  another format (text or JSON with a `.o` or `.a` name). Those are simply
  rebuilt by the next `--execute`, which takes minutes, not hours. If the
  build still fails the same way afterwards, delete `aosp/out/` for a full
  rebuild (no new download; several hours).
- A failed **prepare** during patching refuses to continue automatically, so
  that a half-patched tree is never built. Run `prepare-x86_64.sh --reset` to
  start the patching from clean sources. An interrupted **reset** must also
  be retried with `--reset`; resume and build refuse its `reset.started`
  checkpoint. Existing vendor/patch checkpoints remain as evidence until
  project reset and `m installclean` both succeed. Reset then synchronizes
  the current local manifests before vendoring and patching again. It downloads new or changed projects while reusing the
  checkout and compiled intermediates. An interrupted sync is retried by
  `--reset` without repeating the completed source reset.
- **Git index locks after an interrupted prepare.** `--reset` inventories
  managed projects using `.repo/project.list` and resolves their actual
  `index.lock` locations through Git, including gitfiles and repo worktrees.
  It also checks the manifest/repo Git checkouts when present. Host Python 3
  inspects Linux `/proc` before the builder starts, so host and rootless
  container processes are visible. Only regular, user-owned index locks
  with one hard link, at least 60 seconds old, with no detected operation or
  open file holder, qualify for automatic removal. Every candidate is
  validated before any removal; process activity and file identity are
  checked again immediately before removing each exact file.

  Recovery deliberately refuses **any** visible Git/repo operation, even in
  another checkout: working directories alone cannot identify operations
  using `git -C`, `GIT_DIR`, shared stores or child editors. It also refuses
  fresh, changing, symlinked or externally located locks and inaccessible
  process information. No Git/repo process is killed and no other lock type
  is removed. Keep all Git/repo work stopped throughout reset: inspection
  cannot prevent an independently started command from racing it. Concurrent
  preparation through this workflow is serialized with `flock`.

  If recovery stops, the log identifies the project, revision, operation and
  lock path. Inspect `ps -ef` on the host and `podman top CONTAINER` for any
  remaining builder; let verified operations finish, or stop only the exact
  operation yourself. For a fresh lock, wait at least 60 seconds and retry.
  Restore host `/proc` visibility if restricted; do not run recovery from
  inside a PID-isolated container. Git directories outside the managed tree
  require manual inspection. To inspect the reported project manually:

  ```bash
  source .build-env
  PROJECT="${LEPTON_AOSP_DIR:-$LEPTON_OUTPUT_DIR/aosp}/prebuilts/clang/host/linux-x86"
  git -C "$PROJECT" rev-parse --path-format=absolute --git-path index.lock
  # Only after confirming all operations have stopped and this exact lock is stale:
  rm -- /exact/verified/path/to/index.lock
  bash image-14/scripts/prepare-x86_64.sh --reset
  ```

  Never delete `*.lock` or use `pkill`/`killall`. Do not delete preparation
  checkpoints to bypass recovery. A Git error during reset now retains Git's
  stderr and prints the precise failing operation, project, manifest revision
  and index lock path. Other lock types or repository corruption need manual
  repair; this recovery does not diagnose Soong module errors.
- A failed **make-deck-bundle** leaves its stage behind. Delete it, or simply
  use a new bundle ID.

## Cleaning up

Stages contain files owned by Podman's user namespace, so delete them (or the
whole workspace) with `podman unshare`, not `sudo`:

```bash
source .build-env
podman unshare rm -rf "$LEPTON_OUTPUT_DIR/stages/base-20261104"   # one stage
podman unshare rm -rf "$LEPTON_OUTPUT_DIR"                         # everything
```

## Advanced

- `image-14/do_build_x86_64.sh` runs steps 1 to 4 in one go for a brand-new
  checkout (see [image-14/docs/BUILD-x86_64.md](image-14/docs/BUILD-x86_64.md)).
- How a stage is assembled: [image-14/docs/DECK-STAGING.md](image-14/docs/DECK-STAGING.md);
  first-boot baking: [image-14/docs/isolated-sysbake.md](image-14/docs/isolated-sysbake.md).
- The built-in ARM64 translator: [image-14/docs/leptronator.md](image-14/docs/leptronator.md);
  its licence and notice texts: [image-14/docs/leptronator-notices.md](image-14/docs/leptronator-notices.md).
- Testing APKs locally on the build computer: [FEDORA-DEBUGGING.md](FEDORA-DEBUGGING.md).
