# Developing Lepton x86_64

**Building.** [BUILDING.md](BUILDING.md) takes you from the Android sources to an
installable bundle in five commands, on an x86_64 Linux computer with about
350 GB of free space. Some build components are Git submodules.

**Tests.** The offline regression suite needs no Android build, Deck or network:

```bash
bash image-14/tests/run-workflow-tests.sh
```

**Fast development checks.** Use the host interpreter and select the relevant
existing tests; no interpreter installation is performed:

```bash
python3 -B tests/run-python-compatibility.py --suite upload --jobs 2 --timings /tmp/lepton-tests.json
python3 -B tests/run-python-compatibility.py --suite retention
```

Use `--test FILE --case CLASS.METHOD` for one regression. Focused runs are clearly
labelled and do not satisfy release gates. The full default matrix, independent
host workflow and verified packaged-runtime tests remain mandatory.
`--timings` records suite and individual test durations, including fixture setup
and cleanup, plus direct child-process counts. `--jobs` defaults to 1; start with
2 workers for isolated suites, and keep packaging or Git-sensitive recovery
checks separate from repository mutations. See [release validation](RELEASING.md#bundle-to-bundle-maintenance-packaging)
for packaged-runtime and platform-preservation checks.

**Python compatibility.** Everything the bundle ships (`compat_tool/`, its
inline `python3` snippets and `tests/runtime/{unpack-apkm,read-gsf-id}.py`) runs
on the host's own Python and must work on **Python 3.9**. Don't use newer APIs
such as `hashlib.file_digest` or `tomllib` (3.11), `match` statements,
`zip(strict=)` or `X | Y` annotations evaluated at run time (3.10). Fedora's
Python may be newer, so run the dedicated compatibility suite with the interpreter
you want to test:

```bash
python3.9 -B tests/run-python-compatibility.py --expected-version 3.9
```

Repeat for every supported minor version. This lightweight suite uses existing
host tests and real subprocess upload/session fixtures; it needs no Android
image, GPU, Steam, Podman or third-party Python packages. Standard Linux shell
utilities and Git are used by the existing fixtures. Temporary ACL/socket tests
need an ordinary Linux filesystem outside restrictive sandboxes. The runner
prints the interpreter, checks its minor version, and routes Python children and
shell shebangs through that same executable, with a guard against silent fallback.

`.github/workflows/python-compatibility.yml` tests Python **3.9–3.15**, with
matrix fail-fast disabled, on pull requests, main pushes, version tags, manual
release validation and release events. Every version must pass the aggregate
**Python compatibility gate** before approving a release. A release event alone
is not a pre-publication gate: run the workflow manually or on the candidate tag
first. Configure that aggregate check as required in repository/release policy.
The full workflow suite above remains independent and is still required.

To check a built image, boot it and run an APK with `tests/runtime/run-apk.sh`
([tests/runtime/README.md](tests/runtime/README.md)). Don't run
`.ci_scripts/run-tests.sh` on a normal desktop: it makes system-wide changes
and resets Podman.

**Android patches.** Source preparation applies Valve's patches, then these:

| Patch (`image-14/patches/`) | Purpose |
| --- | --- |
| `0001-mesa-android-sdk34-link-libzstd.patch` | Links Mesa with `libzstd` on Android 14 |
| `0002-radv-android-yv12-hardware-buffers.patch` | RADV imports YV12 video buffers, so video can be displayed |
| `0033-radv-android-ycbcr-descriptor-pools.patch` | Unity games no longer crash on AMD when they play a video (Outsmarted froze on its loading screen): RADV reserves descriptor pool space for all three planes of a video texture |
| `0034-frameworks-av-codec2-sw-decoders-picture-width.patch` | No green bar beside videos in games that draw video themselves (Unity, e.g. Outsmarted's intro): Android's AVC, HEVC and MPEG-2 software decoders ask for picture-sized buffers, leaving the padding to the buffer stride |
| `0004-minigbm-gbm-mesa-driver.patch` | Real three-plane layout for YV12 buffers, so decoders can write frames |
| `0007-eventhub-preserve-evdev-axes.patch` | Keeps real controllers' axis ranges |
| `0008-inputreader-separate-steam-input-pads.patch` | Steam Input controllers appear as separate Android controllers |
| `0009-hwc-local-wayland-fullscreen.patch` | Native fullscreen and output selection for direct Wayland desktops |
| `0010-egl-hide-untranslatable-gl-extensions.patch` | ARM64 games running through the translator don't see GL extensions whose functions it can't forward (fixes Flutter/Skia games stuck loading). `gl_extension_coverage.py` checks the list against the pinned translator |
| `0011-hwc-present-framebuffer-after-color-layers.patch` | Desktop windows keep updating when the bottom layer is a color layer (some letterboxed games stayed on their splash screen until Alt+Tab) |
| `0012-hwc-window-close-android14-task-codes.patch` | Closing the game's desktop window ends the game: the Waydroid task service used Android 13 binder codes, so on Android 14 the close removed nothing (also fixes per-task close/focus) |
| `0013-minigbm-gbm-mesa-no-allocator-map.patch` | Music and video apps decode audio without host DMA-BUF heap access: the AMD allocator no longer crashes on Codec2 buffers allocated through gralloc (Valve's upstream approach) |
| `0014-minigbm-gbm-mesa-blob-cpu-surface.patch` | The same on Intel: gralloc imports and maps Codec2 BLOB buffers as the 4096-wide surface they were allocated as, which iris accepts (issue #30) |
| `0016-minigbm-gbm-mesa-blob-direct-map.patch` | Media audio no longer drops out every few seconds on Intel: gralloc maps Codec2's byte buffers directly, so the decoder process always reads the bytes the app wrote (Mesa's staging maps delivered them only at unmap) |
| `0015-libopus-float-decode-x86_64.patch` | Loud music decoded by Android's Opus decoder no longer crackles: libopus is built floating-point on x86_64, so peaks above full scale are soft-clipped instead of flattened (apps such as Metrolist fall back to this decoder when their own is ARM-only) |
| `0017`–`0030` (video) | Optional hardware video decoding through VA-API (`LEPTON_VIDEO_HWACCEL=true`, off by default): FFmpeg's Codec2 service with Intel and Mesa VA drivers, HEVC Main10 for profile-checking apps, size limits from the driver, and direct GPU output into Android's buffers (4K60 10-bit on the tested Intel, AMD and Steam Deck GPUs). See [image-14/docs/video-vaapi.md](image-14/docs/video-vaapi.md) |

Patches 0012 (window close), 0013 (AMD allocator), 0014 (Intel BLOB mapping), 0015 (float Opus decoding) and 0016 (direct BLOB mapping) change Android components.
They require images containing those fixes; updating only the launcher cannot
add them to an older rootfs. Patch 0013 does not resolve AVC/video output.

**Where things are:**

| Path | Contents |
| --- | --- |
| `compat_tool/` | The Lepton runtime that Steam runs, with the x86_64 changes |
| `compat_tool/tools/` | Deck tools: installer, add-game, release manager, Gamescope bridge, host check |
| `image-14/` | Android 14 build configuration, device files and patches |
| `image-14/scripts/` | The build, bundle, install and release commands from [BUILDING.md](BUILDING.md) |
| `tests/`, `image-14/tests/` | Regression and runtime tests |

Changes to Valve's code are marked with `x86_64 port:` comments, so they can be
found when merging Valve's updates.

