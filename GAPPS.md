# Optional Google services on Android 14

The x86_64 pipeline can assemble Google Play services, Google Services Framework,
Play Store (a dependency of the tested Play Games SDK), and matching
Chrome/Trichrome from locally extracted Android 14 Google Play emulator images.
`--with-gapps` enables this payload; the default image stays Google-free.
`--with-ndk` independently enables ARM64 translation. Native x86_64 apps still run
natively when NDK is installed.

No Google binaries, games, credentials or signed-in profiles are stored in Git.
The scripts do not download Google components. Both GApps and the NDK
translator come from one file you download yourself: the Android SDK system
image *Google Play Intel x86_64 Atom System Image, API 34, revision 14*
(`x86_64-34_r14.zip`). Chrome from that image is version 113 and should be
updated before general browsing. Extraction preserves privileged partition
placement and permission XML, unpacks Chrome/Trichrome, and extracts x86_64
native libraries. Payload and input image SHA256 hashes are recorded under
`compat_tool/provenance/gapps/`.

## Building a GApps + NDK bundle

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

Omit `--with-ndk` for an x86_64-only GApps bundle, or `--with-gapps` for ARM64
translation without Google services. The patch series restores the
LocaleManager and CrossProfileApps services and uses Android-first VIEW
routing, so a freshly built rootfs needs no hand-patched services.jar. The GApps
preflight refuses an older rootfs that lacks these fixes (rebuild it, or, for
testing only, supply a tested `--services-jar FILE`).

## Optional Widevine (protected video)

Add `--with-widevine` to the bundle command to include Widevine, Android's DRM
system for protected video. It comes from the same Google Play image
(`vendor.img`, the `com.google.android.widevine` APEX), nothing is
downloaded, and it is **L3 only**: software decryption, so services that offer
HD only to hardware-backed (L1) devices limit playback to SD.

Tested: Android reports Widevine L3 (CDM 18), and the Widevine test streams on
the Shaka Player demo play in a browser (Firefox or Edge from the Play Store)
on a Steam Deck, so provisioning, licences and decryption work. Individual
services may still refuse Lepton for their own reasons, for example a root or
device-integrity check, since Lepton is a debuggable build that cannot pass
Google Play Integrity. Lepton does not work around such checks.

## Install alongside another Deck bundle

Transfer the archive, `.sha256` and `.install.sh` files together (for example
with `transfer-deck-bundle.sh`, see [BUILDING.md](BUILDING.md#6-send-the-bundles-to-the-deck)), then in Desktop Mode:

```bash
bash ~/Downloads/lepton-deck-bundles/lepton-x86_64-gapps-v1.install.sh
```

The installer verifies the checksum, extracts to a new directory named after the
tool ID, registers the tool and makes it the default for `leptron` and the tools in
`~/.local/share/lepton-commands/`.
Restart Steam afterwards. Each bundle needs its own `--tool-id`; conflicting
registrations and existing destination directories are refused unless you choose
to replace an install (`--replace`, `--into TOOL_ID`, or the choice offered by the
desktop icon); a replaced install holding saved Google profiles is kept as a
`.previous-*` copy. GApps packaging defaults to `lepton_gapps_<bundle-id>`
(dots and hyphens become underscores) and a normal package to
`lepton_x86_64_<bundle-id>`, so neither reuses the legacy `lepton_x86_64_dev`. See
[INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md) for the full flow.

## Google Play in Steam

GApps installs can add one Steam shortcut, **Google Play (Lepton)**, that opens
the Play Store in Android. Install games from the Play Store, play them, return
to Android's home screen and start another one, all in the same Android
session. Nothing else is installed: there is no Lepton game manager or
launcher app, only Android's own Play Store and home screen.

### Adding it

- **While installing a GApps bundle:** when the installer runs in a window
  opened for you (double-tapped installer, or **Leptron: Tool
  Update**), it asks **Would you like to add Google Play to your Steam
  library?** Declining changes nothing else; the bundle is installed either way.
  It asks only if no Google Play shortcut exists yet, so updates don't ask again.
- **Later:** double-tap **Leptron: Add Google Play to Steam**, or in a
  terminal, with Steam exited:

  ```bash
  leptron steam add --google-play --runtime TOOL_ID
  ```

  This uses [Leptron](https://github.com/pjohno/leptron). Add `--dry-run` to
  check first. With several Steam accounts, add `--steam-account ACCOUNT`
  (an account ID or name); without it Leptron asks, or lists the accounts and
  stops. The desktop tools
  (Google Play and **Leptron: Add Google Game**) show a list of the accounts, by
  profile name and account ID, when there is more than one.

Steam must be **fully closed** while its library is changed. Lepton asks you to
exit Steam (Steam menu > Exit), refuses to change anything while Steam still
runs, and never closes or starts Steam itself. Start Steam again when it says
it is safe. A non-interactive install never waits for input: it prints the
command above instead.

The shortcut has a fixed identity. Its target is
`~/.local/share/lepton-google-play/google-play.lepton-launch`, which is not
inside any Lepton install. Its Steam AppID therefore stays the same across
Lepton updates, and so does its Android data in
`steamapps/compatdata/<AppID>`. If Google Play is already in Steam, nothing is
added or changed: not its name, launch options or compatibility tool, even if
you changed them in Steam. Deleting the launch file only breaks launching;
adding Google Play again recreates it without touching the shortcut. The
shortcut uses the GApps tool you add it with. To use a different GApps install,
choose it in the shortcut's **Properties > Compatibility**. A tool without
Google services refuses to start it and says so.

### Playing

1. Launch **Google Play (Lepton)** in Gaming Mode (or Desktop Mode). The first
   launch creates its Android data; sign in to Google there.
2. Install games from the Play Store and open them. Update them the same way,
   from the Play Store (**Manage apps & device**).
3. **Back/Home:** on a Steam Deck, **Steam + D-pad Left** sends **Esc**, which
   Android treats as Back. Press it until Android's home screen shows, then
   open another installed game (or open it from the Play Store's library).
   Leaving a game or the Play Store never ends the session.
4. **Stop:** Steam's **Stop** ends the Android session, as for any Lepton game.
   It gives the open game a few seconds to save first. Save inside the game
   before stopping.
5. Launch it again later: installed games, the Google sign-in and their saves
   are still there.

Touch: enable **Touchscreen Native Support** in the shortcut's controller layout,
as for every Lepton game. Controllers and touch pass through exactly as for
other shortcuts. Lepton adds no controller mappings of its own: a game that
uses Back/Esc for itself (for example, to open its pause menu) can make it hard
to leave that game. Use the game's own menu to exit, or Steam's Stop.

### Saved data and separate profiles

All games installed through Google Play share **one** Android profile: the
Google Play shortcut's `compatdata/<AppID>/baked`. Each Steam shortcut has its
own Android profile. A game added with **Leptron: Install Game** or **Add
Google game** runs in its own separate Android, so it:
- does not see games installed through Google Play, and Google Play does not
  see it;
- has its own Google sign-in.

Reusing the Google Play profile from other shortcuts, such as a Steam shortcut
for a single game installed from the Play Store, is not available yet.

The profile is kept across Lepton updates **that use the same Android image**,
and across other GApps installs with the same image. The usual runtime
fingerprint check applies ([Game data between
launches](INSTALL-STEAM-DECK.md#game-data-between-launches)). A Lepton build
with a different Android image refuses to start Google Play: it keeps the data
and shows which installed tool created it. Select that tool in **Properties >
Compatibility** to continue. Lepton never resets, migrates or repairs the
profile by itself. There is no migration between Android builds yet. The only
way to change images is an explicit reset (`LEPTON_RESET_APP_DATA=true`, see
the [launch options](USING.md#launch-options), or **Leptron: Manage Games**),
which **deletes every game installed through Google Play, their saves and the
sign-in**.

**Leptron: Manage Games** lists this profile as "SHARED: Google Play and every
game installed from it". "Find and clean orphaned profiles" never offers it,
even when its shortcut was deleted. Resetting or deleting it asks a second
time, saying that it holds every game installed from Google Play, their
saves and the Google sign-in (`leptron profiles reset|remove` need
`--shared`). It is never offered in "Delete several profiles".

### Artwork (optional)

Lepton does not download or include artwork. You can download images yourself,
for example from <https://www.steamgriddb.com/game/5451976> (respect each
image's licence), then import them:

- right after adding Google Play (the tool offers it), or later with
  **Leptron: Google Play Artwork**, which does not recreate the
  shortcut.

One file is chosen per kind, and Cancel skips a kind:

| Kind | Steam file (in `userdata/<id>/config/grid/`) | Formats |
| --- | --- | --- |
| Portrait library cover (600 x 900) | `<AppID>p.png` / `.jpg` | PNG, JPEG |
| Horizontal library cover (920 x 430) | `<AppID>.png` / `.jpg` | PNG, JPEG |
| Hero / background (1920 x 620) | `<AppID>_hero.png` / `.jpg` | PNG, JPEG |
| Transparent logo | `<AppID>_logo.png` | PNG |
| Shortcut icon (also set as the shortcut's icon) | `<AppID>_icon.png` / `.ico` | PNG, ICO |

`<AppID>` is the Google Play shortcut's own Steam AppID, never SteamGridDB's
game number. Lepton checks each file's actual contents (not just its
extension) and size, and rejects anything else. Existing artwork, including
an icon you set in Steam, is only replaced after you confirm. Lepton updates
never touch artwork. Steam must be closed for the import.

From a terminal, with Steam exited:

```bash
leptron steam artwork --google-play \
  --artwork portrait=~/Downloads/cover.png --artwork hero=~/Downloads/hero.png
```

Kinds are `portrait`, `horizontal`, `hero`, `logo` and `icon`. Add `--dry-run`
to see what would change; `leptron steam list --google-play` shows the
shortcut.

### Limitations

- That a game is in the Play Store, or installs, does **not** mean it runs.
  ARM-only games need an install with ARM translation (`--with-ndk`), and some
  still fail under translation.
- Lepton is a debuggable build and cannot pass Google Play Integrity. Games or
  services that require it refuse to run or to sign in, and Lepton does not
  work around this.
- If Google reports the device as uncertified, register its GSF ID (see
  **Add Google game** below).
- The game list is Android's home screen. There are no per-game Steam shortcuts
  or per-game Steam playtime for games installed through Google Play.
- Moving to a build with a different Android image needs that image's own data
  (see above). There is no migration yet.

### Steam Deck acceptance test

Run for each GApps candidate bundle. Record the bundle ID, AppID and results.
Automated tests cannot cover these steps; do not report them as passed unless
they were performed on a Deck.

1. Install the GApps bundle (desktop icon or Leptron: Tool Update).
2. Accept **Would you like to add Google Play to your Steam library?**, exit
   Steam when asked, and check the success message.
3. Import downloaded SteamGridDB artwork (some kinds, skip others).
4. Start Steam again. **Google Play (Lepton)** is under Non-Steam games with the
   artwork and the GApps tool selected.
5. In Gaming Mode, launch it. The Android window gets focus, and the Play Store
   opens.
6. Sign in to Google.
7. Install and launch Crossy Road.
8. Return to Android's home screen with Steam + D-pad Left (Esc).
   Steam still shows the game running.
9. Install and launch another game.
10. Switch between the two installed games.
11. Press Stop in Steam. Steam notices that the session has ended, and
    `podman ps` shows no `lepton-steamlaunch-<AppID>` container.
12. Launch Google Play again.
13. Both games, the sign-in and saved progress are still there.
14. An existing individual Lepton game shortcut still launches and plays.
15. Run the installer again (update/repair). It does not ask again, and the
    shortcut, its settings and artwork are unchanged.

## Registration, install/play, then Gaming Mode

**Tap-only (recommended).** GApps installs put four entries on the desktop
and in the menu: **Leptron: Add Google Game**, **Leptron: Google Sign-in**,
**Leptron: Add Google Play to Steam** and **Leptron: Google Play Artwork**.
Their icons are the Leptron icon with a G and the tool's badge (+, a person,
a play triangle, a picture). Bundles made before v0.4.0-beta.1 keep the
generic system icons. Since v0.4.1-beta.1 these are four shared entries, regardless
of how many GApps installations you keep. Launching one automatically uses the
sole eligible GApps installation, or asks which runtime to use when several
are available. The dialogue shows versions and capabilities, including ARM
translation, and suggests the latest version when it can identify one reliably.
Choose an older runtime to access its existing Google profiles and account state.
Cancel leaves everything unchanged. Installing a GApps variant never changes
the base management default or existing Steam assignments.

Installation and removal refresh the shared entries; removing the last eligible
GApps installation removes them. Matching entries from previous installers are
migrated conservatively; user-created or ambiguous shortcuts are retained.
Existing Google Play Steam shortcuts are left unchanged. The two utilities
for Google games:

- **Leptron: Add Google Game**: pick the game (`.apk` or `.apkm`) and
  confirm its name. Step 1 opens Android in a window, installs the game and
  shows the Play Store: sign in to Google and tap **Done**. Step 2 opens the
  game: check it and tap **Done**. Step 3 asks you to exit Steam, then adds a
  normal Steam shortcut. If Google says the device is not certified, the dialog
  shows the GSF ID to register at google.com/android/uncertified.
- **Leptron: Google Sign-in**: sign in again for a Google game.

**Limitation in v0.4.0-beta.1: Add Google Game bypasses the Android Library.**
It installs the game from the file you pick, in the shortcut's own profile,
not in the library, so the library's data-preserving updates and `leptron
update` do not apply to it, and the downloaded file must stay where it is.
To update such a game, use the Play
Store inside it, or add the newer file again with Add Google Game. Leptron:
Manage Games lists these profiles as "Google game (Add Google Game, outside
the library)" and can reset or delete them: reset keeps the game's entry for
Google Sign-in, delete removes it too. A library game that needs Google
services can be played with a GApps tool selected in its Properties >
Compatibility, but its Google sign-in is then done inside the game.

Google games use the **normal Steam launch path**, like every other game. Their
installed app, saved data and Google sign-in live in the shortcut's Steam
compatdata, so in **Properties > Compatibility** they can be switched to another
GApps install and keep the sign-in when the runtime fingerprint matches. A
different Android build stops with a profile-preservation message; select the
original tool or explicitly reset after backup (see
[Game data between launches](INSTALL-STEAM-DECK.md#game-data-between-launches)).
Lepton refuses to start them on a tool without Google services and says so.
Split bundles (`.apkm`) are unpacked once into compatdata; ARM64-only games
need an install with ARM translation (NDK). During sign-in the Play Store may
update Google Play services and restart; the session continues until **Done**.

Nothing closes or starts Steam; start Steam again when told it is safe.

**Saved-profile runner (test tool).** `tests/runtime/run-apk.sh` with
`--profile` runs a separate, isolated Android with its own profile inside the
install. It is kept for diagnostics only: it is not the path Steam uses, and
its audio output does not reach the host. Start from the Deck's Wayland Desktop
Mode, without sudo, for the steps below. Place the
game/APKM outside the installation directory. For the tested native Play Games APKM:

The runner uses the default (most recently installed) bundle and its saved
rendering selection on the desktop (AMD if no selection is saved); pass
`--stage-dir DIR` to select another installation, and `--rendering intel` for
an Intel-enabled bundle on Gen9+ hardware (experimental).

```bash
~/.local/share/lepton-commands/lepton-run-apk --profile playgames-native --setup-only \
  --network-sysctls --seconds 1800 --execute
```

Sign in within Android. Only if Google requests uncertified-device registration,
register the displayed GSF Android ID in your own browser; this is not Play
Integrity or manufacturer certification. Stop setup with Ctrl+C and wait for
cleanup. If the Deck virtual keyboard cannot send Ctrl+C, use another Konsole:

```bash
pkill -INT -f '[/]tests/runtime/run-apk.sh.*--profile playgames-native'
```

Install/play with the same profile; subsequent runs reuse unchanged packages:

```bash
~/.local/share/lepton-commands/lepton-run-apk --profile playgames-native --app --expect-abi x86_64 \
  --apk "$HOME/Downloads/com.google.android.play.games.apkm" \
  --network-sysctls --until-exit --execute
```

The saved-profile runner never adds anything to Steam. To play the same game
from Steam in Gaming Mode, stop the runner session, fully exit Steam, and add a
normal shortcut with [Leptron](https://github.com/pjohno/leptron), choosing the
GApps install as its Lepton Runtime (`leptron runtime list` shows them):

```bash
leptron steam add "$HOME/Downloads/com.google.android.play.games.apkm" \
  --runtime TOOL_ID --name "Google Play Games (Lepton GApps)"
```

Start Steam and launch it from **Non-Steam games**. The shortcut uses the normal
Steam launch path, with its own Android data in Steam (not the runner's saved
profile), so sign in to Google again inside the game. Keep the `.apkm` where it
is: the shortcut points to it. Enable **Touchscreen Native Support** in Steam
Input; for Snake, map D-pad directions to arrow keys. If Google reports an
uncertified device, read this shortcut's GSF Android ID (the AppID is in
`leptron steam add --json` output) and register it as above:

```bash
podman unshare python3 TOOL_DIR/tests/runtime/read-gsf-id.py \
  ~/.steam/root/steamapps/compatdata/APPID/baked/data_overlay/data/com.google.android.gsf/databases/gservices.db
```

When you are done, `leptron steam remove "$HOME/Downloads/com.google.android.play.games.apkm"`
removes the shortcut (Steam closed); its data is kept until you delete it.

Profiles live under `$stage/.runtime-profile.NAME/`. They retain Google identity,
account data, game state and installed splits, and are never packaged. One game
package is pinned to each profile. Runtime fingerprint changes require explicit
`--accept-runtime-update`; ordinary launches need no registration or reinstall.
Profiles are separate from the kept game data of normal APK shortcuts (see
INSTALL-STEAM-DECK.md, "Game data between launches"). Replacing an install moves
its profiles into the new copy, so sign-ins are kept; after an Android image
change the runner asks for `--accept-runtime-update` before reusing them.

## Fixes and evidence

| Change | Why it was needed |
| --- | --- |
| Restore LocaleManagerService | Modern apps call Android's locale API; Valve disabled its startup. |
| Restore CrossProfileAppsService | Its absence caused a repeated GMS crash loop during sign-in. |
| Android-first ACTION_VIEW | Valve returned success while swallowing embedded games, links and callbacks. Android now resolves these normally; `LEPTON_FORWARD_WEB_INTENTS=true` opts into forwarding only implicit HTTP(S) links to Steam. |
| Launcher activity aliases | Play Games launches through an activity-alias; extract the alias and skip disabled aliases. |
| Correct package-manager wrapper | Fix the active-app property typo and avoid treating UID tokens as package names. |
| Persistent test profiles | Preserve registration and sign-in; install unchanged APK/APKM only once. |
| Host-side GSF ID reader | Guest sqlite3 crashes during ICU initialization; use Python SQLite in Podman's user namespace. |
| Fedora SELinux handling | Keep the existing container-only `label=disable` configuration; packaging strips host `security.selinux` xattrs while preserving `user.*`. Host SELinux stays enabled. |
| Private network sysctl opt-in | Fedora netd needed writes under the container's private `/proc/sys` for IPv4; no host-network sysctls are changed. |
| NDK event hints | SEV/SEVL/WFE are handled as nonblocking hints for the reviewed bridge; unsupported instructions still fail. |

User-confirmed: AAAAXY and SuperTuxKart gameplay in earlier native/translated tests;
Google sign-in, Play Games home and Snake keyboard gameplay on Fedora; native
Play Games installed and ran on the Deck using the persistent desktop runner.
The Deck Gaming Mode shortcut was prepared but has not been confirmed working.

Kingdom and Crossy Road are still unresolved ARM64 cases. Google login alone is
not evidence those games work. AVC output still hits a gralloc YCbCr layout
failure; YouTube video playback is not established.

## Media decoder selection

Ordinary game audio that mixes PCM is independent of Android's Codec2 media
decoders (MediaPlayer, ExoPlayer and WebView audio). Since PR #32, Android 14
x86_64 launcher selection is automatic:

| Mode | Automatic selection | Effect |
| --- | --- | --- |
| `blob` | AMD image with patch 0013's marker, Intel image with the markers of patches 0013 and 0014, or software rendering | Enables Codec2 using gralloc BLOB/BUFFERQUEUE pools (`0xfc0000`), without host DMA-BUF heap access |
| `heap` | Older images (AMD without 0013, Intel without 0013/0014), when the user has read/write access to the host DMA-BUF system heap | Enables Codec2 and mounts the host heap device |
| `off` | No safe BLOB path and no usable heap; also non-x86_64 or API below 34 | Disables media decoders; ordinary PCM game audio is unaffected |

Patch 0013 stops the AMD gbm_mesa allocator mapping Codec2 buffers at allocation.
It requires an updated Android image; a launcher-only update cannot add it.
Patch 0014 makes gralloc import and map BLOB buffers with the surface they were
allocated as (4096 bytes wide). Older images imported them as one row wider than
its stride, which Intel's iris driver rejects (`lock(BLOB)` failed for every
Codec2 buffer, issue #30); AMD's radeonsi tolerated it. Intel therefore needs
both 0013 and 0014, and older Intel images keep the heap fallback. Host
permissions vary (often root-only on SteamOS). Missing heap access leaves media
apps silent rather than forcing an unsafe allocator.

Patch 0015 builds Android's libopus in floating point on x86_64. The fixed-point
build that Android uses elsewhere saturates decoded peaks above full scale into
flat tops, heard as crackle on loud music; the float build soft-clips them.
Apps that bundle their own Opus decoder only for ARM (Metrolist ships
`libopusV2JNI.so` for arm64/armv7 only) use Android's decoder on x86_64 unless
the bundle includes an ARM64 translator (Leptronator in the standard bundles;
NDK translation, deprecated, in development comparison bundles).

`LEPTON_CODEC2=false` forces `off`. `LEPTON_CODEC2=true` forces experimental
`blob` on Android 14 x86_64, bypassing the safety probe, and can crash older AMD
allocators or fail on Intel. The diagnostic runner's `--codec2` uses this override;
it is no longer needed for automatic selection. `blob`, `heap` and `off` are
selected modes, not accepted values for `LEPTON_CODEC2`.

Audio decode success does not establish AVC/video output or YouTube playback.
Widevine L3 provisioning/licence/decryption evidence above is separate from
application playback compatibility; service restrictions and decoder/output
failures can still prevent playback.

Validate without Android boot or network:

```bash
bash image-14/tests/run-workflow-tests.sh
cargo test --offline --release --locked \
  --manifest-path compat_tool/liblepton/apk_extractor/Cargo.toml
```

## Milestone artifact, 2 November 2026

The integrated deployer assembled `deck-stage-gapps-milestone-20261102` under the
configured build output using the standard compiled rootfs, the local API 34 r14
Google Play partitions, the reviewed NDK v2 payload and the tested framework
SHA256 `d82f1d0afa895cd849ad035fb7f07aaea1b961d02e46715844b09b87fa49b28e`.
Fresh offline sysbake was generated; no signed-in test profile was reused.

The local bundle is
`$LEPTON_OUTPUT_DIR/deck-bundles/lepton-x86_64-gapps-milestone-20261102.tar.gz`,
with its `.sha256` companion. It uses tool ID and suggested installation directory
`lepton_gapps_milestone_20261102`, displayed as **Lepton Android 14 GApps (milestone)**.
The archive includes `GAPPS.md`, `BUNDLE.json`, exact installation instructions,
updated profile/shortcut tools and payload provenance. Games must be transferred
separately. The existing Deck test installation remains usable alongside it.
