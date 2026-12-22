# Optional Google services on Android 14

A Lepton Runtime can be built with Google Play services, Google Services
Framework, the Play Store and Chrome/Trichrome, taken from an Android 14 Google
Play emulator image you download yourself. This is a **GApps Runtime**. The
default Runtime, and every Runtime published on GitHub Releases, has no Google
apps.

Apps are added, played and given Steam shortcuts with
[Leptron](https://github.com/pjohno/leptron). This page covers what is
different with Google apps: building the Runtime, signing in to Google, the
Google Play shortcut, and the limits.

No Google binaries, games, credentials or signed-in profiles are stored in Git,
and the scripts download no Google components.

## Building a GApps Runtime

Both Google apps and the optional NDK ARM64 translator come from one file:
the Android SDK system image *Google Play Intel x86_64 Atom System Image, API
34, revision 14* (`x86_64-34_r14.zip`). Chrome in that image is version 113;
update it from the Play Store before general browsing. Extraction keeps the
privileged partition placement and permission XML, unpacks Chrome/Trichrome
and extracts x86_64 native libraries. The SHA256 hashes of the payload and
the input image are recorded under `compat_tool/provenance/gapps/`.

1. Turn the zip into the two inputs and add the printed lines to `.build-env`:

   ```bash
   bash image-14/scripts/prepare-google-inputs.sh --zip /path/to/x86_64-34_r14.zip \
       --output /path/to/lepton-inputs/google-play-api34-r14
   ```

2. Build Android as in [BUILDING.md](BUILDING.md), then make the bundle:

   ```bash
   bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id gapps-ndk-20261104 \
       --with-gapps --with-ndk
   ```

Leave out `--with-ndk` for an x86_64-only GApps Runtime. `--with-ndk` without
`--with-gapps` gives ARM64 translation without Google services. Native x86_64
apps still run natively when the NDK translator is included.

The patch series restores the LocaleManager and CrossProfileApps services and
uses Android-first VIEW routing, so a freshly built rootfs needs no
hand-patched `services.jar`. The GApps preflight refuses an older rootfs
without these fixes: rebuild it, or, for testing only, supply a tested
`--services-jar FILE`.

### Optional Widevine (protected video)

Add `--with-widevine` to include Widevine, Android's DRM system for protected
video. It comes from the same image (`vendor.img`, the
`com.google.android.widevine` APEX), and it is **L3 only**: software
decryption, so services that offer HD only to hardware-backed (L1) devices
play in SD.

Tested: Android reports Widevine L3 (CDM 18), and the Widevine test streams on
the Shaka Player demo play in a browser (Firefox or Edge from the Play Store)
on a Steam Deck, so provisioning, licences and decryption work. Services may
still refuse Lepton for their own reasons, for example a root or
device-integrity check: Lepton is a debuggable build that cannot pass Google
Play Integrity, and it does not work around such checks.

## Installing it

Copy the bundle's `.tar.gz`, `.tar.gz.sha256` and `.install.sh` together (for
example with `transfer-deck-bundle.sh`, see
[BUILDING.md](BUILDING.md#6-send-the-bundles-to-the-deck)). Then install it
with Leptron. A bundle you build yourself has no release signature, so
Leptron needs `--accept-unsigned`, after you have checked that it is your own
file:

```bash
leptron runtime install ~/Downloads/lepton-x86_64-gapps-ndk-20261104.tar.gz --steam --accept-unsigned
```

or run its installer directly, as in [INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md):

```bash
bash ~/Downloads/lepton-x86_64-gapps-ndk-20261104.install.sh
```

Either way the Runtime is installed beside any others, under its own tool ID.
GApps bundles default to `lepton_gapps_<bundle-id>` (dots and hyphens become
underscores). Restart Steam afterwards. `leptron runtime list` marks Runtimes
with Google apps.

## Library apps that need Google

Each Library app has its own App Profile, its own Android data, so **each app
signs in to Google separately**. The sign-in stays with that app: Leptron and
Steam launch the same App Profile.

### Choosing the Runtime

The first time an app runs, it may use any Runtime. Its App Profile is then
made with that Runtime, with or without Google apps, and **stays with that
kind**:

- Leptron no longer offers Runtimes of the other kind for that app. The
  Launcher shows them greyed out as **other Google apps**; `leptron run` and
  `leptron runtime use R --app APP` refuse them.
- To switch kind, delete the app's App Profile first (this deletes its data and
  sign-in): `leptron profile remove APP canonical`.
- If a Steam shortcut is set to a Runtime of the other kind (in **Properties >
  Compatibility**), the Runtime refuses to start the app and keeps its data.

Google sign-ins, Google data and Play-installed updates can't move between the
two kinds. Moving between them has not been tested, so Lepton refuses it.

### Signing in

In the Launcher, select the app and a Runtime marked **Google apps**, then
press **Sign in to Google**:

1. Android starts in a window, installs the app if needed, and opens the Play
   Store instead of the app.
2. Sign in to Google. The Play Store may update Google Play services and
   restart a few times; the session stays open.
3. If Google says the device is not certified, the Launcher shows the
   **device ID**. Register it in your own browser at
   <https://www.google.com/android/uncertified>, wait a few minutes, then sign
   in again. This is Google's registration of an uncertified device, not Play
   Integrity.
4. Press **Stop** when you have finished, then **▶ Play**.

From a terminal:

```bash
leptron run APP --runtime R --google-sign-in   # stop it with: leptron stop APP
leptron profile google-id APP                   # the device ID, once Android made one
```

A sign-in saves its Runtime as the app's Runtime, as a first launch does. Sign
in again the same way at any time. `leptron steam add APP` then adds a normal
Steam shortcut that uses the same App Profile, so the game is signed in from
Steam too.

## Google Play in Steam

A GApps Runtime can also run the Play Store itself from one Steam shortcut,
**Google Play (Lepton)**. Install games from the Play Store, play them, return
to Android's home screen and start another, all in one Android session. There
is no game manager or launcher app, only Android's own Play Store and home
screen.

### Adding it

With Steam fully closed (Steam menu > Exit):

```bash
leptron steam add --google-play --runtime TOOL_ID
```

Add `--dry-run` to check first. With several Steam accounts, add
`--steam-account ACCOUNT` (an account ID or name); without it Leptron asks, or
lists the accounts and stops. Leptron refuses to change Steam while it runs and
never closes or starts Steam itself.

The shortcut has a fixed identity. Its target is
`~/.local/share/lepton-google-play/google-play.lepton-launch`, outside every
Lepton install, so its Steam AppID, and its Android data in
`steamapps/compatdata/<AppID>`, stay the same across Lepton updates. If Google
Play is already in Steam, nothing is added or changed: not its name, launch
options or compatibility tool. Deleting the launch file only breaks launching;
adding Google Play again recreates it without touching the shortcut.

The shortcut uses the GApps Runtime you add it with. To use another GApps
Runtime, choose it in the shortcut's **Properties > Compatibility**. A Runtime
without Google services refuses to start it and says so.

### Playing

1. Launch **Google Play (Lepton)** in Gaming Mode or Desktop Mode. The first
   launch creates its Android data; sign in to Google there.
2. Install games from the Play Store and open them. Update them the same way
   (**Manage apps & device**).
3. **Back/Home:** on a Steam Deck, **Steam + D-pad Left** sends **Esc**, which
   Android treats as Back. Press it until Android's home screen shows, then
   open another game. Leaving a game or the Play Store never ends the session.
4. **Stop:** Steam's **Stop** ends the Android session, as for any Lepton
   game. It gives the open game a few seconds to save first; save inside the
   game before stopping.
5. Launch it again later: the games, the sign-in and their saves are still
   there.

Touch: turn on **Touchscreen Native Support** in the shortcut's controller
layout, as for every Lepton game. Lepton adds no controller mappings of its
own: a game that uses Back/Esc itself (for example, for its pause menu) can be
hard to leave. Use the game's own menu to exit, or Steam's Stop.

If Google says the device is not certified, read this profile's device ID with
the Runtime it uses (the AppID is in `leptron steam list --google-play
--json`), then register it as above:

```bash
TOOL_DIR/lepton-runtime google-device-id --profile ~/.steam/root/steamapps/compatdata/APPID
```

### Saved data and separate profiles

Every game installed through Google Play shares **one** Android profile: the
Google Play shortcut's `compatdata/<AppID>`. A Library app runs in its own
App Profile, so it doesn't see games installed through Google Play, Google Play
doesn't see it, and it has its own sign-in. A Steam shortcut for a single
game installed from the Play Store, sharing the Google Play profile, is not
available.

The profile works with Runtimes that use the same Android image. A Runtime with
a different image refuses to start Google Play, keeps the data and names the
Runtime that made it: select that Runtime in **Properties > Compatibility** to
continue. Lepton never resets, migrates or repairs this profile by itself. The
only way to change image is an explicit reset with the
[launch option](USING.md#launch-options) `LEPTON_RESET_APP_DATA=true`, which
**deletes every game installed through Google Play, their saves and the
sign-in**.

### Artwork (optional)

Lepton and Leptron download no artwork. Download images yourself, for example
from <https://www.steamgriddb.com/game/5451976> (respect each image's
licence), then, with Steam closed:

```bash
leptron steam artwork --google-play \
  --artwork portrait=~/Downloads/cover.png --artwork hero=~/Downloads/hero.png
```

| Kind | Steam file (in `userdata/<id>/config/grid/`) | Formats |
| --- | --- | --- |
| `portrait` (600 x 900) | `<AppID>p.png` / `.jpg` | PNG, JPEG |
| `horizontal` (920 x 430) | `<AppID>.png` / `.jpg` | PNG, JPEG |
| `hero` (1920 x 620) | `<AppID>_hero.png` / `.jpg` | PNG, JPEG |
| `logo` (transparent) | `<AppID>_logo.png` | PNG |
| `icon` (also the shortcut's icon) | `<AppID>_icon.png` / `.ico` | PNG, ICO |

`<AppID>` is the Google Play shortcut's own Steam AppID, not SteamGridDB's
game number. Each file's contents and size are checked, not just its
extension. Existing artwork, including an icon you set in Steam, is replaced
only after you confirm, and Lepton updates never touch artwork. Add
`--dry-run` to see what would change.

## Limitations

- A game being in the Play Store, or installing, does **not** mean it runs.
  ARM-only games need a Runtime with ARM translation, and some still fail
  under translation.
- Lepton is a debuggable build and cannot pass Google Play Integrity. Games or
  services that require it refuse to run or to sign in. Lepton does not work
  around this.
- Games installed through Google Play have no Steam shortcuts or Steam
  playtime of their own: the game list is Android's home screen.
- There is no migration between a GApps Runtime and one without Google apps,
  or between different Android images for the Google Play profile.

## Steam Deck acceptance test

Run for each GApps candidate. Record the bundle ID, the AppIDs and the
results. Automated tests can't cover these steps: don't report them as passed
unless they were done on a Deck.

Google Play shortcut:

1. Install the GApps Runtime (`leptron runtime install FILE --steam
   --accept-unsigned`, or its installer). Restart Steam.
2. Exit Steam, run `leptron steam add --google-play --runtime TOOL_ID`, and
   import some downloaded artwork with `leptron steam artwork --google-play`.
3. Start Steam. **Google Play (Lepton)** is under Non-Steam games, with the
   artwork and the GApps Runtime selected.
4. In Gaming Mode, launch it. The Android window gets focus and the Play Store
   opens.
5. Sign in to Google.
6. Install and launch Crossy Road.
7. Return to Android's home screen with Steam + D-pad Left (Esc). Steam still
   shows the game running.
8. Install and launch another game, then switch between the two.
9. Press Stop in Steam. Steam notices that the session has ended, and
   `podman ps` shows no `lepton-steamlaunch-<AppID>` container.
10. Launch Google Play again. Both games, the sign-in and saved progress are
    still there.
11. Install the Runtime again (update or repair). The shortcut, its settings and
    artwork are unchanged.

Library app sign-in:

12. Install a game that needs Google into the Library. In the Launcher, select
    the GApps Runtime and press **Sign in to Google**. The Play Store opens;
    sign in, then press Stop.
13. Press **▶ Play**. The game starts signed in.
14. A Runtime without Google apps is shown as **other Google apps** and can't
    be selected for that game.
15. Add the game to Steam and launch it in Gaming Mode. It is still signed in.
16. An existing Lepton game shortcut still launches and plays.

## Diagnostics: the saved-profile runner

`tests/runtime/run-apk.sh` with `--profile` runs a separate, isolated Android
with its own profile inside an install, for diagnostics only. It is not the
path Leptron or Steam use, adds nothing to Steam, and its audio does not reach
the host. Run it from the install folder in a Wayland desktop session, without
sudo, with the game outside the install folder:

```bash
bash TOOL_DIR/tests/runtime/run-apk.sh --profile playgames-native --setup-only \
  --network-sysctls --seconds 1800 --execute
```

Sign in within Android, then stop it with Ctrl+C and wait for cleanup. To
install and play with the same profile:

```bash
bash TOOL_DIR/tests/runtime/run-apk.sh --profile playgames-native --app --expect-abi x86_64 \
  --apk "$HOME/Downloads/com.google.android.play.games.apkm" \
  --network-sysctls --until-exit --execute
```

Its profiles live in `TOOL_DIR/.runtime-profile.NAME/` and are never packaged.
They keep the Google identity, account data, game state and installed splits;
a changed runtime fingerprint needs `--accept-runtime-update`. See
[tests/runtime/README.md](tests/runtime/README.md) for its other options.

## Fixes and evidence

| Change | Why it was needed |
| --- | --- |
| Restore LocaleManagerService | Modern apps call Android's locale API; Valve disabled its startup. |
| Restore CrossProfileAppsService | Its absence caused a repeated GMS crash loop during sign-in. |
| Android-first ACTION_VIEW | Valve returned success while swallowing embedded games, links and callbacks. Android now resolves these normally; `LEPTON_FORWARD_WEB_INTENTS=true` opts into forwarding only implicit HTTP(S) links to Steam. |
| Launcher activity aliases | Play Games launches through an activity-alias; extract the alias and skip disabled aliases. |
| Correct package-manager wrapper | Fix the active-app property typo and avoid treating UID tokens as package names. |
| Persistent test profiles | Preserve registration and sign-in; install unchanged APK/APKM only once. |
| Host-side GSF ID reader | Guest sqlite3 crashes during ICU initialization; the Runtime reads the ID with Python SQLite in Podman's user namespace. |
| Fedora SELinux handling | Keep the existing container-only `label=disable` configuration; packaging strips host `security.selinux` xattrs while preserving `user.*`. Host SELinux stays enabled. |
| Private network sysctl opt-in | Fedora netd needed writes under the container's private `/proc/sys` for IPv4; no host-network sysctls are changed. |
| NDK event hints | SEV/SEVL/WFE are handled as nonblocking hints for the reviewed bridge; unsupported instructions still fail. |

User-confirmed: AAAAXY and SuperTuxKart gameplay in earlier native and
translated tests; Google sign-in, Play Games home and Snake keyboard gameplay
on Fedora; native Play Games installed and ran on the Deck with the
saved-profile runner.

Kingdom and Crossy Road are still unresolved ARM64 cases. A Google sign-in
alone is not evidence that those games work. AVC output still hits a gralloc
YCbCr layout failure; YouTube video playback is not established.

## Media decoder selection

Ordinary game audio that mixes PCM is independent of Android's Codec2 media
decoders (MediaPlayer, ExoPlayer and WebView audio). Since PR #32, Android 14
x86_64 launcher selection is automatic:

| Mode | Automatic selection | Effect |
| --- | --- | --- |
| `blob` | AMD image with patch 0013's marker, Intel image with the markers of patches 0013 and 0014, or software rendering | Enables Codec2 using gralloc BLOB/BUFFERQUEUE pools (`0xfc0000`), without host DMA-BUF heap access |
| `heap` | Older images (AMD without 0013, Intel without 0013/0014), when the user has read/write access to the host DMA-BUF system heap | Enables Codec2 and mounts the host heap device |
| `off` | No safe BLOB path and no usable heap; also non-x86_64 or API below 34 | Disables media decoders; ordinary PCM game audio is unaffected |

Patch 0013 stops the AMD gbm_mesa allocator mapping Codec2 buffers at
allocation. It requires an updated Android image; a launcher-only update
cannot add it. Patch 0014 makes gralloc import and map BLOB buffers with the
surface they were allocated as (4096 bytes wide). Older images imported them
as one row wider than its stride, which Intel's iris driver rejects
(`lock(BLOB)` failed for every Codec2 buffer, issue #30); AMD's radeonsi
tolerated it. Intel therefore needs both 0013 and 0014, and older Intel images
keep the heap fallback. Host permissions vary (often root-only on SteamOS).
Missing heap access leaves media apps silent rather than forcing an unsafe
allocator.

Patch 0015 builds Android's libopus in floating point on x86_64. The
fixed-point build that Android uses elsewhere saturates decoded peaks above
full scale into flat tops, heard as crackle on loud music; the float build
soft-clips them. Apps that bundle their own Opus decoder only for ARM
(Metrolist ships `libopusV2JNI.so` for arm64/armv7 only) use Android's decoder
on x86_64 unless the bundle includes an ARM64 translator (Leptronator in the
standard bundles; NDK translation, deprecated, in development comparison
bundles).

`LEPTON_CODEC2=false` forces `off`. `LEPTON_CODEC2=true` forces experimental
`blob` on Android 14 x86_64, bypassing the safety probe, and can crash older
AMD allocators or fail on Intel. The diagnostic runner's `--codec2` uses this
override; automatic selection doesn't need it. `blob`, `heap` and `off` are
selected modes, not accepted values for `LEPTON_CODEC2`.

Audio decode success does not establish AVC/video output or YouTube playback.
The Widevine L3 evidence above is separate from app playback: service
restrictions and decoder or output failures can still prevent playback.

Validate without an Android boot or network:

```bash
bash image-14/tests/run-workflow-tests.sh
cargo test --offline --release --locked \
  --manifest-path compat_tool/liblepton/apk_extractor/Cargo.toml
```
