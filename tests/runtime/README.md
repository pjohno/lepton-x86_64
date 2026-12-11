# Local Android runtime tests

These tests are separate from the legacy CI-only `tests/test-*.sh` harness,
which expects a disposable CI host. The local runner uses private Podman storage
and copied sysbake data, retaining logs beneath the selected stage.

Build a JNI fixture from an existing AOSP checkout:

```bash
bash tests/runtime/build-jni-smoke.sh --aosp /path/to/aosp \
  --abi arm64-v8a --output /path/to/new-smoke.apk
```

Preflight and execute a native/JNI test:

```bash
bash tests/runtime/run-apk.sh --stage-dir /path/to/stage \
  --runtime-dir compat_tool --apk /path/to/new-smoke.apk \
  --expect-abi arm64-v8a --check
# Replace --check with --execute to boot Android and verify the JNI result.
```

For a real game, add `--app --rendering amd --display desktop --seconds 90`.
Use `--until-exit` in app mode to keep a session open until the app exits or the
runner is stopped; this replaces the observation time limit.
The runner forces and verifies the requested ABI for universal APKs. See
[the Fedora guide](../../FEDORA-DEBUGGING.md) and `--help` for all options.

`--apk` also accepts APKMirror `.apkm` bundles in app mode. It installs the base,
selected conventional ABI split, and feature/asset splits in one package-manager
session. Preflight temporarily extracts only base and ABI metadata; execution
retains the full selected APK set beneath the test workspace. APKs must be at
the archive root with safe, unique filenames. `.xapk` and `.apks` formats are not
supported by this path.

## Choosing test games

`classify-apk.py FILE...` describes APKs and `.apkm`/`.xapk`/`.apks` envelopes
without installing them: how Lepton runs each app (natively on x86_64, through
the ARM64 translator, or not at all, including apps whose x86_64 copy lacks some
ARM64 libraries), the engine recognised from its native libraries, the graphics,
audio and media libraries the native code links or mentions, and notable SDKs
such as Steamworks, crash reporters and anti-tamper. Use it to pick ARM64-only
games that cover different engines and system paths. `--json` prints machine-
readable reports. Package names and versions need the bundled
`apk-info-extractor` (built by `make -C compat_tool/liblepton/apk_extractor
install-native`, or set `LEPTON_APK_EXTRACTOR`).

## Locale-service framework experiment

`build-locale-services.sh --aosp DIR --output-dir NEW_DIR --execute` incrementally
builds only `services.jar` using an exact, read-only override of SystemServer.java.
It restores the previously disabled LocaleManagerService in that override, saves
baseline and experimental jars, then rebuilds the original source to restore the
shared build cache. The original source, packaged images and runtime stages are
not edited. Use `--check` for preflight. A prepared, previously built Android 14
checkout and local Ubuntu builder are required; this does not download anything.
If interrupted, recover using the same arguments plus `--restore-build --execute`.
`--with-google-services` also restores CrossProfileAppsService, required by the
tested GMS version. This remains a local framework experiment, not a default
change to the Android patch set.

`stage-services-test.sh --source-stage DIR --stage-dir NEW_DIR --services-jar FILE
--baseline-jar FILE --execute` uses the main deployment script to create a new
stage, checks that the source jar matches the experiment baseline, replaces only
services.jar, discards its stale preoptimized artifacts and copies the existing
host tools. Generate fresh sysbake with the normal isolated sysbake script before
using `run-apk.sh`. The runner records Android's registered services in
`services.txt`. See the Fedora guide for observed Kingdom results.

## Optional Google services and network experiment

`stage-google-services.sh --source-stage DIR --stage-dir NEW_DIR --google-images
LOGICAL_PARTITIONS_DIR --execute` adds only Google Play services, Google Services
Framework, their x86_64 native libraries and supporting permission configuration
from a local Android 14 Google image. It uses the main deploy script, leaves
source stages unchanged and requires fresh isolated sysbake. Play Store is
excluded unless `--with-play-store` is supplied with matching Google Play image
partitions. Neither mode downloads files or certifies the resulting environment.

The app runner records `connectivity.txt` and `ip-address.txt`. On the tested
Fedora Podman configuration, Android netd cannot provision Ethernet while
`/proc/sys` is read-only. `--network-sysctls` enables the experimental
`LEPTON_NETWORK_SYSCTLS=true` runtime option, allowing netd sysctl writes only
along the private pasta network path. Sysbake still has no network. The default
runtime configuration is unchanged. This option produced an IPv4 address and a
validated default network in the Fedora test. Do not infer Google certification
or game compatibility from network validation.

For the isolated Deck test, see [Steam Deck instructions](STEAM-DECK-GAPPS.md).
The main deployment packager includes the runtime runner and its APKM/GSF helpers;
no test profiles or game downloads are copied.

## Persistent setup, then install/play

The default runner remains disposable. Add `--profile NAME` to opt into a private
profile under the stage, preserving Android data, Google identity, account state,
external storage and installed APKs. Normal Valve cleanup behavior is unchanged
unless this explicit profile override is used. The separate
`fix/apk-install-persistence` branch has not been merged by this experiment.

First open setup without installing a game (run from a Wayland desktop):

```bash
source .build-env
stage="$LEPTON_OUTPUT_DIR/stages/gapps-test"
bash tests/runtime/run-apk.sh --stage-dir "$stage" --runtime-dir compat_tool \
  --profile kingdom --setup-only --expect-abi arm64-v8a \
  --network-sysctls --rendering amd --display desktop --seconds 900 --execute
```

The Store opens for account setup. If necessary, register the displayed GSF
Android ID at Google's uncertified-device page, then sign in manually. This is
not manufacturer certification or a guarantee of Play Integrity. Stop setup
with Ctrl+C when finished; the profile is retained. ID lookup uses host SQLite
inside Podman's user namespace, never the guest sqlite3 utility.

Install and launch a local APK/APKM with the **same** stage and profile:

```bash
bash tests/runtime/run-apk.sh --stage-dir "$stage" --runtime-dir compat_tool \
  --profile kingdom --app --apk "$PWD/apks/Kingdom.apkm" --expect-abi arm64-v8a \
  --network-sysctls --rendering amd --display desktop --seconds 600 --execute
```

Repeat this command for later launches. The runner hashes the APK set and checks
package presence; unchanged installed packages are reused. Changed APKs are
installed as updates while retaining Android data. The first game pins its
package name to that profile. Profiles are locked against concurrent use and
retain a stable Podman graphroot/runroot configuration. Host debug ports are not
forwarded, allowing independent test profiles without ADB-port collisions.

A changed framework/payload fingerprint requires explicit
`--accept-runtime-update` after review; this retains the existing Google identity
and account data. Do not delete the profile to test an ordinary restart.
Profiles contain personal data: they stay outside Git and are separate from the
compatibility tool's distributable rootfs/sysbake. Keep experimental runtime
profiles local; this is not yet a production Steam registration workflow.

For fast host-side regression tests without booting Android or using the network:

```bash
bash image-14/tests/run-workflow-tests.sh
```

The runner uses the complete selection in `image-14/tests/workflow-tests.txt`.
It gives each suite a separate session, stdin from `/dev/null` and a temporary directory;
terminal-specific tests create private PTYs. It continues after failures and
returns non-zero if any suite fails, times out, stops or is interrupted. The
final summary counts passed, failed and skipped suites, skipped unittest cases,
and suites not run after interruption. Real Podman/user-service cases remain a
separate opt-in test run; this offline runner clears `LEPTON_REAL_PODMAN` and
blocks host Podman except the read-only `unshare cat` fixture operation.

Full output (including expected negative-test diagnostics) is saved per suite.
A passing suite's diagnostics are not presented as workflow failures; failed
suite output is printed in full with its filename and status. Logs and
`summary.json` remain in the printed `/tmp/lepton-workflow-logs-*` directory.
Choose a persistent location with `--logs /path/to/logs`; `--timeout 600` sets
the per-suite limit in seconds. Fixture resources and descendant processes,
including children that create new sessions, are cleaned on completion,
failure, timeout, SIGINT, SIGTERM or SIGHUP. Retained logs can be removed after
review. Run `python3 -B tests/test-workflow-runner.py -v` to exercise these
failure and terminal-handling paths directly.

## Internal browser and app-link launches

Lepton now leaves Android VIEW intents inside Android by default. The legacy
Steam browser route requires `LEPTON_FORWARD_WEB_INTENTS=true`; even then, only
untargeted HTTP/HTTPS intents are forwarded. Explicit activities, package-targeted
intents, relative asset paths and callback/content schemes stay in Android.

The framework experiment builder accepts `--fix-view-intents` alongside
`--with-google-services`. It overlays both reviewed source files read-only,
builds services.jar and restores the original build artifact. Android's ProtoLog
tool deliberately chooses random generated class names, so regenerated baseline
DEX can differ. The helper hash-checks original sources, rebuilds them, verifies
the saved baseline JAR hash and reinstates that exact packaged artifact.
Android source files remain untouched.

Use `run-apk.sh --services-jar FILE` to test the compiled framework without
changing the source stage. It requires a stage with stale services dexpreopt
removed. The override hash is part of the persistent profile fingerprint;
`--accept-runtime-update` deliberately retains its identity/account across the
change. Repeat `--services-jar FILE` on subsequent launches. Omitting it rolls
back to the stage framework and requires accepting that change as well.

`stage-google-services.sh --with-browser` optionally includes matching Chrome
and TrichromeLibrary from the downloaded Google image, with x86_64 native
libraries. Browser support is separate from WebView. This is useful for external
OAuth/Custom Tabs; Google binaries remain outside Git.

## Host clipboard

`clipboard-probe/` checks host <-> Android text clipboard sync (framework
patches 0029/0030 with the hwcomposer clipboard HAL) inside a private nested
KWin (`kwin_wayland --virtual`, own D-Bus session), so the desktop clipboard is
not touched. It needs `kwin_wayland` and `wl-clipboard` on the host and a
prepared Android checkout to build the probe APK from its prebuilts:

```bash
bash tests/runtime/clipboard-probe/build.sh "$LEPTON_AOSP_DIR" /tmp/clipboard-probe.apk
bash tests/runtime/clipboard-probe/run.sh STAGE_DIR /tmp/clipboard-probe.apk OUT_DIR --rendering amd
```

It prints `CLIPBOARD android_to_host=… host_to_android=… prelaunch=…` and
fails unless both directions pass; images without the clipboard patches fail
both. The nested compositor gets no input, so the selection serial is never
refreshed and only orderings a user also produces are asserted. `prelaunch`
(host text copied before the container started, seen on first focus) is
informational: it is `missed` on current images; copying again, or moving the
focus away and back, makes the text available.

`run.sh STAGE APK OUT --sensitive-first [run-apk options]` makes the app's only
copy a clip marked `EXTRA_IS_SENSITIVE` (Android's first copy is the one the
nested compositor accepts, so a leak shows). It prints `sensitive=kept` when
the host kept its own text and Android pastes the secret (images with
framework patch 0031), `leaked` when the host received it. With
`LEPTON_CLIPBOARD_SHARING=false EXPECT_SHARING=false`, success means nothing
crossed in either direction.

## Offline media diagnostics

```bash
source .build-env
bash tests/runtime/build-jni-smoke.sh --aosp "$LEPTON_OUTPUT_DIR/aosp" \
  --abi x86_64 --media-smoke --output /tmp/lepton-media-smoke.apk
bash tests/runtime/run-apk.sh --stage-dir "$stage" --runtime-dir compat_tool \
  --apk /tmp/lepton-media-smoke.apk --expect-abi x86_64 \
  --media-smoke --codec2 --rendering amd --display headless --seconds 35 --execute
```

The build additionally needs host ffmpeg (libx264/libvorbis). It generates original
local test patterns and tones, with no downloads. The run requires actual AVC
and Vorbis decoded output plus a video-surface rendering marker; process survival
alone cannot pass. Images with patch 0013 enable Codec2 with Valve's gralloc pool
mask by default; `--codec2` (`LEPTON_CODEC2=true`) forces that mode on older
images too, where it crashes the AMD allocator at boot. Video output (AVC) is a
separate, still open graphics-buffer problem. This runner's own audio output
does not reach PipeWire for any app, so judge decoding here and listen in a
normal `lepton-play` or Steam launch.

The probe shows where silent media audio stops (logcat tag `LeptonMediaSmoke`;
the launcher log also says when media decoders are off):

| Marker | Meaning |
| --- | --- |
| `LEPTON_MEDIA_DECODERS count=0` | Codec2 is off (`debug.stagefright.ccodec=0`): an image without patch 0013 (Intel: 0013 and 0014) and a user who cannot open `/dev/dma_heap/system` |
| `LEPTON_MEDIA_PCM_TRACK_PASS ... played_frames>0` | Android's audio output reaches the host; no codec involved (games' own PCM) |
| `LEPTON_MEDIA_WAV_PLAYBACK_FAIL` | Even PCM WAV through MediaPlayer fails: it needs Codec2's raw decoder |
| `CodecException` / `NO_MEMORY` with `DMABUFHEAPS: Unable to allocate` | Codec2 is on but tried the DMA-BUF heap (heap mode, or no BLOB pool) |
| `allocatorID 19` in `CCodecBufferChannel` | Buffers from gralloc BLOB (patch 0013 mode); no host heap involved |
| `LEPTON_MEDIA_DECODERS count=N hardware=M` | Decoders Android lists, and how many it reports as hardware-accelerated (0 on current images) |
| `LEPTON_MEDIA_AVC_CANDIDATE rank=R name=...` | H.264 decoders in the order `createDecoderByType` tries them, with `hw`, `sw_only`, `vendor` and canonical name |
| `LEPTON_MEDIA_HEVC_PROFILES name=... main10=` / `LEPTON_MEDIA_HEVC_MAIN10 decoder=` | HEVC profiles each decoder lists (Android's numbers; Main10 is 2), and what `findDecoderForFormat` picks for a 1080p Main10 stream, as profile-checking players do. With patch 0025, `c2.ffmpeg.hevc.decoder` lists Main10 only when hardware decoding is on and VA reports `HEVC10` |
| `LEPTON_MEDIA_SIZE_LIMIT name=... width=... height=... 8k24=` / `LEPTON_MEDIA_8K mime=... decoder=` | Size ranges Android lists for each H.264/HEVC/VP9/AV1 decoder, whether 7680×4320 at 24 fps fits, and which decoder `findDecoderForFormat` picks for it. With patches 0026/0027 the `c2.ffmpeg.*` limits follow VA (`LEPTON_VA_CAPS max=`) when hardware decoding is on |
| `LEPTON_MEDIA_AVC_DECODE mode=buffer\|surface decoder=... fps=...` | 5 s 720p H.264 High decoded by the selected decoder to CPU buffers or to an ImageReader Surface; diagnostic only, never fails the probe |
| `LEPTON_MEDIA_CODEC clip=... selected=... reference=... crc_match=... result=...` | Codec matrix (H.264 1080p, HEVC Main/Main10, VP9, AV1, H.264 resolution change, H.264 4:4:4; HEVC Main10 1080p; H.264, HEVC Main/Main10, VP9 and AV1 at 4K): per-frame luma CRCs of the selected decoder against Android's `c2.android.*` decoder, then Surface output. `result=PASS`, `MISMATCH` (with `differing_frames` and `LEPTON_MEDIA_CODEC_CRCS`), `INCOMPLETE` (stalled), `UNSUPPORTED`, `NO_REFERENCE`, `NOT_COMPARED` (10-bit) or `SURFACE_FAIL`; diagnostic only |
| `LEPTON_MEDIA_REPEAT ... result=` / `LEPTON_MEDIA_SEEK ... result=` | H.264 1080p decoded three times, and with a flush and seek to the 1 s key frame, compared with the reference |
| `LEPTON_VA_CAPS` / `LEPTON_VA_SESSION` / `LEPTON_VA_SESSION_END` | From the FFmpeg Codec2 service with `LEPTON_VIDEO_HWACCEL=true`: VA driver and decodable codecs; per decoder session `decode=vaapi` or `software` with the reason; frame counts (see `image-14/docs/video-vaapi.md`) |
| `LEPTON_MEDIA_THROUGHPUT clip=... mode=buffer\|surface decoder=... fps=...` | The 1080p and 4K clips decoded as fast as possible (no CRCs) by the selected decoder, to ByteBuffers and to a Surface; diagnostic only. Started with the intent extra `--ez lepton.throughput true`, the probe runs only this and ends with `LEPTON_MEDIA_THROUGHPUT_DONE` |
| `LEPTON_VA_COPYBACK` / `LEPTON_VA_TIMING` | From the FFmpeg service (patches 0028/0029): copy-back mode per hardware session (`derive` on Mesa, `map` otherwise), and average microseconds per frame for each step when a session ends |
| `LEPTON_VA_DIRECT` / `LEPTON_VA_DIRECT_END` / `LEPTON_VA_DIRECT_PIXELS` | Direct output (patch 0030, the default with `--video-hwaccel`): first converted frame, per-session totals (`copyback_frames=0` means no CPU readback), and with `setprop debug.ffmpeg-codec2.direct-validation pixels` before playback, per-plane differences between the Android buffer and the decoded surface |
| `C2AllocatorGralloc: failed transaction: lock(BLOB)` after `GBM-MESA-WRAPPER: Failed to map the buffer` | Intel image without patch 0014: gralloc imports BLOB buffers with a row wider than their stride, which iris rejects |

`gbm-blob-probe.c` checks the host's Mesa driver directly, without Android: it
allocates BLOB-sized buffers the way gralloc does, then imports and maps them
with the pre-0014 and the 0014 geometry. It needs only a C compiler and
`libgbm.so.1` (no headers):

```bash
cc -O1 -o /tmp/gbm-blob-probe tests/runtime/gbm-blob-probe.c /usr/lib64/libgbm.so.1
/tmp/gbm-blob-probe /dev/dri/renderD128
```

On Intel (iris) the `current` rows report `IMPORT FAILED` above 4 KiB; on AMD
(radeonsi) both geometries map. `fixed` rows must map on every driver.

`va-vpp-import-probe.c` checks, without Android, whether the host's VA-API
driver can do direct output: convert a P010 or NV12 surface into an imported
linear buffer laid out like Android's YV12, exactly. Build and usage are in the
file's header; `i420` is the description the service uses:

```bash
cc -O2 -o /tmp/va-vpp-import-probe tests/runtime/va-vpp-import-probe.c -lva -lva-drm -lgbm
/tmp/va-vpp-import-probe i420 1024
```

### Opus clipping (patch 0015)

Crackle on loud music with no lost time, from apps that decode Opus through
Android (`c2.android.opus.decoder` in logcat), is the fixed-point libopus
flattening peaks above full scale. Record the sink monitor and count runs of
identical samples at the recording's maximum: flat tops mean saturation.
`test-libopus-float-x86_64.py` checks the mechanism without booting Android:
with `LEPTON_LIBOPUS_TEST_AOSP` set to a prepared checkout, it builds that libopus
fixed and float (with 0015) around `opus-clip/opusclip.c`, decodes the same
loud packets with `opus_multistream_decode` and requires no flat tops from
the float build.

### Media dropouts (patch 0016)

Short dropouts (audio collapses within 5 ms and recovers over ~100 ms, a few
times per 10 s) are corrupt frames reaching the decoder: Codec2 keeps the
writer's mapping of a BLOB block open while the codec process reads it, and a
Mesa map (gbm_bo_map) only writes back at unmap. To confirm on a capture,
find the stream the app played (Metrolist keeps it in
`cache/playback-tee/*.part` under the profile's data), decode it on the host,
align it with the sink-monitor recording and fit a gain per 5 ms block:
dropouts show as gains near 0 recovering towards 1.

`gbm-blob-coherence.c` checks a host driver directly (no Android):

```bash
cc -O1 -o /tmp/gbm-blob-coherence tests/runtime/gbm-blob-coherence.c /usr/lib64/libgbm.so.1
/tmp/gbm-blob-coherence            # gbm_bo_map: stale reads expected (20/20)
DIRECT=1 /tmp/gbm-blob-coherence   # dma-buf mmap, as 0016 maps BLOBs: 0/20
```

### Proving hardware video decoding

A decoder's name, Android's `hw` flag or a playback that works prove nothing
about the GPU being used: software fallbacks succeed silently (Fedora's
`ffmpeg -hwaccel vaapi` decodes H.264 in software, for example). Measure the
video engine instead. The kernel reports per-process engine time in DRM
fdinfo (`drm-engine-video` on i915); sum it over a process's DRM fds while it
decodes. On the Intel test host, GStreamer `vah264dec` kept the video engine
46% busy while `openh264dec` left it at 0. Android's codec processes are host
processes in Lepton, so the same counters apply to `media.swcodec` or a vendor
Codec2 service. With hardware decoding off, every media process shows 0 ns
during the probe. `sample-video-engine.sh` samples the counters and CPU of the
media processes during a run and totals them (`--summary`); see
`image-14/docs/video-vaapi.md` for the full validation procedure.

## Security probe and audit

`security-probe/` is an ordinary app (only the INTERNET permission) that
reports, one logcat line each, what an app can reach in the container: its
kernel uid and capabilities, other apps' data, `/data/system`, system
partitions, system properties, `su`, host-mounted directories (writable or
not), device nodes, kernel debug filesystems, other processes, and whether
adbd answers without authentication. `build.sh AOSP_DIR OUT_APK` builds it
from a prepared checkout's prebuilts; `run.sh STAGE PROBE_APK OUT [run-apk
options]` runs it through `run-apk.sh` and writes `OUT/secprobe.txt` (EXPOSED,
BLOCKED or INFO per check; OK/FAIL for the external-storage check that must
keep working). It writes and removes one file in each host directory it can
write, so run it only through `run-apk.sh`'s isolated test homes. On hosts
where the stage lies under `/mnt` or `/var/tmp`, Android's own mounts hide
the test home from apps; use a stage under `/home` to see host mounts.

`security-audit/audit-host.sh STAGE APK OUT [run-apk options]` records the
container configuration from the host and, as container root, the build
properties, identity, mounts, listeners and device nodes
(`audit-inside.sh`), which bind-mounted host directories root can write, the
debug ports' reachability on loopback and the LAN address, and adb with and
without the launcher's key. Add `--default-network` to keep the launcher's
port forwarding and `--network-sysctls` where Android needs it for an IPv4
address.
