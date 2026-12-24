# Install the Lepton Runtime on a Steam Deck

The Lepton Runtime is the Steam compatibility tool that runs Android games on
a Steam Deck with AMD hardware graphics. **Most people don't need this guide:**
[Leptron](https://github.com/pjohno/leptron) installs Runtimes for you, and
adds, plays and removes games. Start with its
[Steam Deck guide](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md).

This guide is about the Runtime itself: installing a bundle by hand, where it
goes, how games are started, display and touch settings, game data, and
troubleshooting. There are two ways to install a bundle by hand:

- **[From GitHub Releases](#install-from-github-releases)**: no SSH, Git or
  developer tools are needed.
- **[Your own bundle](#developer-install-your-own-bundle)**: for developers who
  build bundles with **[BUILDING.md](BUILDING.md)** and copy them to the Deck
  over SSH or USB.

Nothing here downloads Android images, Google apps or games for you. You provide
your own APK files.

**Installing needs an internet connection.** Google's Android Debug Bridge
(`adb`), which Lepton uses to install games into Android, is not part of the
bundle. The installer downloads Google's official Android Platform-Tools
37.0.1 directly from `dl.google.com` on the Deck and keeps only `adb` and
Google's `NOTICE.txt` (see [Google ADB](#google-adb)).

## What you need

**Steam Deck**: SteamOS in Desktop Mode, signed in to Steam at least once, and
about 3 GiB free in your home directory per install.

SteamOS installations automatically use the existing Gamescope bridge, with
fullscreen Gaming Mode and windowed Desktop Mode. The same bundle installer
also detects conventional Linux hosts and selects direct Wayland with native
fullscreen. Fedora GNOME and KDE Plasma Wayland are supported launch
environments; desktop game compatibility remains experimental. X11 is
unsupported for the direct profile. AMD hardware uses RADV/radeonsi. Intel Gen9 (Skylake) or newer can use
ANV/Iris with an Intel-enabled bundle (experimental); the installer checks
for its Intel driver. Other GPUs require explicit `--allow-non-amd` software
testing. On Fedora and other
SELinux-enforcing systems, install Lepton's SELinux policy module once before
the first game launch:
[one-time SELinux setup](compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).

Both installers accept `--install-profile local-desktop` or
`--install-profile steamos` to override OS detection. Replacement installs
reselect the profile for the current host instead of preserving the old one.
See [desktop installation and test commands](compat_tool/LOCAL-DESKTOP.md)
for Fedora, host requirements and the Gamescope debugging override.

## Install from GitHub Releases

The easiest way is Leptron's **Runtimes** page: **Download official runtimes**
lists the releases, checks the files and installs the one you pick. To install
by hand instead, follow the steps below.


Releases are published at <https://github.com/pjohno/lepton-x86_64/releases>.
Each release of version `VERSION` (for example `v0.4.0-beta.1`) has these files:

| File | Purpose |
| --- | --- |
| `lepton-x86_64-VERSION.tar.gz` | The bundle |
| `lepton-x86_64-VERSION.tar.gz.sha256` | Checksums of the bundle and the installer |
| `lepton-x86_64-VERSION.install.sh` | The installer |
| `lepton-x86_64-VERSION.tar.gz.sha256.sig` | Signature (signed releases only) |

### First installation

1. **Download the files.** In Desktop Mode, open the release page in a web
   browser and download the `.tar.gz`, `.tar.gz.sha256` and `.install.sh` files
   of the **same version** into one folder. The browser's `Downloads` folder is
   fine. Keep the file names exactly as they are: the installer finds the bundle
   by name next to itself. If your browser added ` (1)` to a name, delete the
   copies and download again.
2. **Run the installer.** Browsers don't keep the "executable" permission on
   downloaded files, so a plain double-click on the `.install.sh` file opens it
   in a text editor instead of running it. Use one of these methods:
   - **Terminal (dependable):** in Dolphin, open the folder with the three files,
     right-click an empty area, choose **Open Terminal Here**, and run (Tab
     completes the file name):

     ```bash
     bash lepton-x86_64-VERSION.install.sh
     ```
   - **Double-click:** in Dolphin, right-click the `.install.sh` file and choose
     **Properties > Permissions**. Tick **Is executable** (called **Allow
     executing file as program** on some versions), then **OK**. Double-click the
     file. When Dolphin asks whether to **Launch this program as an executable**,
     choose **Launch** (or **Yes**). A Konsole window opens and shows the
     progress.

The installer:
- needs an internet connection, but no password and no `sudo`;
- checks the bundle against the `.sha256` file before unpacking anything;
- checks that the Deck can run Lepton games;
- downloads Google's `adb` and checks it (see [Google ADB](#google-adb));
- installs into `~/.local/share` and registers the Steam compatibility tool.

If anything fails, nothing is installed and existing installs are unchanged.
Restart Steam afterwards. Check the closing summary for the runtime location
and registration. The installer leaves existing commands, completions,
menu entries and release managers alone.

### Later versions, updates and repair

- **With Leptron:** the Runtimes page (or `leptron runtime available` and
  `leptron runtime install`) installs newer versions alongside the ones you
  have. Each game keeps its own Runtime until you change it.
- **By hand:** run a newer version's installer to install it alongside, or
  run an installer again with `--replace` to reinstall the same version over
  itself (to undo local changes; its Steam shortcuts and game data are kept).
  `--into TOOL_ID` replaces another install, keeping its tool ID.

If you still have **Leptron: Tool Update** from an older Lepton, it keeps
working, and current installers leave it unchanged. Leptron replaces it.
Downloads are checked against the release's checksums, and against its
signature when the release is signed. See [RELEASING.md](RELEASING.md#trust-model).

### Game data when you change versions

Launcher-only updates can reuse the same validated Android image and sysbake.
Changing the Lepton release version or tool name does not reset game data.
Existing profiles remain under the same Steam AppID's compatdata directory.

Independently built Android images or sysbakes can have incompatible system
and credential state, even when built from the same source. If the recorded
runtime fingerprint differs or is unknown, the fixed launcher preserves the
profile and stops with a diagnostic. Select its original runtime to reuse it;
do not force a different image to boot against it. Invalid installations and
changed APK contents also preserve data and stop for diagnosis.

Older Lepton tools may still reset profiles automatically. Use a fixed tool
when testing reuse, and see [Game data between launches](#game-data-between-launches)
for explicit reset scope and compatibility checks.

Separately, Steam's **Stop** button gives the game a few seconds to save before
Android shuts down (see [Game data between launches](#game-data-between-launches)). A game that only
saves at certain points, such as checkpoints, can still lose progress since its
last save; to be safe, close the game from inside the game.

## Developer install: your own bundle

### 1. The bundle

A bundle is three files in the workspace's `bundles/` folder on the build computer, for
example for the bundle ID `base-20261104`:

| File | Purpose |
| --- | --- |
| `lepton-x86_64-base-20261104.tar.gz` | The bundle |
| `lepton-x86_64-base-20261104.tar.gz.sha256` | Checksums |
| `lepton-x86_64-base-20261104.install.sh` | One-command installer |

### 2. Copy it to the Deck

**Over the network (SSH).** On the Deck, once: open Konsole in Desktop Mode, set
a password with `passwd`, and run `sudo systemctl enable --now sshd`. Find the
Deck's IP address in Settings > Internet. Then on the build computer:

```bash
bash image-14/scripts/transfer-deck-bundle.sh --bundle-id base-20261104 --deck-ip 192.168.1.50
```

This copies all three files to `~/Downloads/lepton-deck-bundles/` on the Deck,
verifies the checksum there, and puts an **Install Lepton base-20261104** icon
on the Deck's desktop.

**Updating an existing install over SSH.** Add `--replace TOOL_ID` to install
straight away, overwriting that install (its games keep working; no game from
it may be running). The Deck needs internet access for this, because the
installer downloads Google's `adb`. The installation summary shows the tool ID.

**By USB drive.** Copy the three files into one folder on the Deck.

### 3. Install (Steam Deck, Desktop Mode)

Double-tap **Install Lepton base-20261104** on the desktop. (After a USB copy,
double-tap the `.install.sh` file in Dolphin instead.) A Konsole window shows
progress. From a terminal, the same is:

```bash
bash ~/Downloads/lepton-deck-bundles/lepton-x86_64-base-20261104.install.sh
```

The installer:

1. verifies the checksum and checks for AMD or supported Intel hardware and the
   bundle's matching driver (software testing requires explicit `--allow-non-amd`);
2. downloads Google's `adb` and checks its SHA256 and version (see below);
3. installs in Steam's compatibility tools folder by default, or in
   `~/.local/share/lepton/compatibilitytools.d/` without supported Steam.
   [Destination options](#installation-folders) let you choose either folder.
   The installer asks before replacing an existing tool.
4. registers the tool when Steam is available, for example **lepton v0.4.0-beta.1 x86_64 (community)**.
   The version comes first so it shows in Steam's narrow menus; bundles with
   GApps, NDK or Widevine add them after it, for example
   **lepton v0.4.0-beta.1 x86_64 (community, GApps + NDK)**;
5. records the runtime settings in `settings.json` under the tool directory
   and writes `~/.config/lepton-x86_64/<tool id>.env` for compatibility.
   It leaves management setup to the separate Leptron installer.

When started from the desktop icon and other Lepton installs exist, the
installer first asks whether to **install as a new tool** or **replace** one of
them, and afterwards offers a tick-list of older installs to remove. If this
bundle is already installed, the first choice is **reinstall** it over the
existing copy instead (to undo local changes; its Steam shortcuts and game data
are kept). A new tool also asks whether it goes into Lepton's folder or Steam's
compatibility-tool folder. Steam does
not need to be closed for installing, replacing or removing (only for adding
games); restart Steam afterwards so it shows the new tool.

#### Google ADB

The installer downloads
`https://dl.google.com/android/repository/platform-tools_r37.0.1-linux.zip`
over HTTPS, extracts only `platform-tools/adb` and `platform-tools/NOTICE.txt`,
and accepts `adb` only if its SHA256 is
`a902be8f45c6c62e76c9efaf6947a0fa747c9cabd89a2ac8e0d16ecb30b3ed01` and
`adb version` reports `37.0.1-15733141`. It is installed as
`tools/platform-tools/adb` in the install directory, with Google's notice in
`tools/licenses/google-platform-tools-NOTICE.txt` and the download details in
`tools/platform-tools/SOURCE.txt`. This all happens before the new copy is
moved into place: if the download or a check fails, the installer stops and
nothing (including an install you are replacing) is changed. Run it again
once the Deck is online. No `sudo` is needed.

**Without internet on the Deck**, download that same ZIP elsewhere, copy it to
the Deck and pass it in; it is checked in exactly the same way:

```bash
bash ~/Downloads/lepton-deck-bundles/lepton-x86_64-base-20261104.install.sh \
    --adb-zip ~/Downloads/platform-tools_r37.0.1-linux.zip
```

Terminal options: `--check` verifies without installing; `--into TOOL_ID`
replaces an existing install; `--replace` replaces this bundle's own earlier
install; `--remove TOOL_ID` (repeatable) removes others after installing;
`--keep-previous` keeps the replaced copy as `<directory>.previous-<date>`;
`--steam-compat` installs into Steam's compatibility-tool folder (with
`--replace` or `--into`, it moves that install there).

### 4. Check graphics

From a terminal, run the check that comes with the install (its folder is in
the installer's summary):

```bash
bash ~/.steam/root/compatibilitytools.d/<directory>/tests/runtime/run-apk.sh --gpu-check --execute
```

This boots Android once without any app (about a minute) and must end with
`[PASS] Hardware acceleration: ANGLE on Vulkan/RADV`. On a Steam Deck the
graphics line names `RADV VANGOGH`.

### 5. Add a game

Add games with [Leptron](https://github.com/pjohno/leptron): its Launcher's
**Import application** and **Add to Steam**, or `leptron install FILE` and,
with Steam exited, `leptron steam add APP`. Every game goes into the
**Android Library**, one folder that holds your sideloaded games (see
[Android Library](#android-library-profiles-and-recovery)). The Steam
shortcut uses the Runtime you chose for the game. Lepton never closes or
starts Steam itself.

**Touch input**: in the game's controller layout enable
Controller Settings > Edit Layout > Action Sets > Default >
Add Always On Command > System > **Touchscreen Native Support**. Without it,
the Deck's touchscreen does not reach Android.

Controllers present at launch are passed to Android. Live controller hotplug is
experimental (`LEPTON_GAMEPAD_HOTPLUG=true %command%`) and exposes all host
input devices to the container.

## What the installer asks

For a new tool the terminal installer shows the folders it can use.
When supported native Steam is available, press **Enter** to accept
**2**, Steam's compatibility tools folder. Choose **1** for Lepton's
standalone folder. The graphical installer preselects Steam too.

Without supported Steam, including when only Flatpak Steam is installed,
the installer uses Lepton's standalone folder automatically. If the tool
is already installed, the installer offers to update it in place, keeping
its Steam shortcuts and game data.

There is no default tool. Each game is given its Lepton Runtime when you add
it with Leptron: the only one installed, or the one you choose. A game keeps
that Runtime, so installing another one never changes what your games run on.

At the end the installer shows a summary:
- the tool ID, version, directory and Android build (user or userdebug);
- the ARM64 translator and the optional parts (Google Play services, Widevine);
- its Steam registration, and whether Steam needs restarting to show it.

## Installation folders

| Option for a new install | Destination |
|---|---|
| `--steam-compat` or `--dest steam` | `~/.steam/root/compatibilitytools.d/<directory>`. Requires supported native Steam. |
| `--local` or `--dest standalone` | `~/.local/share/lepton/compatibilitytools.d/<directory>`. Steam can also find it through a separate `<tool id>.vdf` registration. |

Without a terminal, or with `--non-interactive`, a new installation uses
the same default as `--runtime-only`. It goes into Steam's folder when
available and into Lepton's standalone folder otherwise. Direct installs also write
the per-tool settings file under `~/.config/lepton-x86_64/`. The
`--runtime-only` option skips that file and runs without prompts.
Neither mode sets up management integrations.

Both destinations use the same self-contained tool layout. For example,

```text
~/.steam/root/compatibilitytools.d/
└── lepton_x86_64_v0_4_0_beta_1/
    ├── compatibilitytool.vdf      # registers the tool ("install_path" ".")
    ├── toolmanifest.vdf           # starts ./lepton-x86_64-entry %verb%
    ├── lepton-x86_64-entry        # forwards to compat_tool/lepton-x86_64-entry
    ├── BUNDLE.json
    ├── compat_tool/               # the same runtime as in Lepton's folder
    ├── tools/platform-tools/adb   # Google's ADB, downloaded and verified
    └── tests/runtime/
```

```bash
bash lepton-x86_64-VERSION.install.sh --steam-compat
```

Both kinds of install work the same way in games: the same launcher chooses
the Gamescope bridge (Steam Deck) or direct Wayland (desktop), and Android data
stays in Steam's `compatdata`. Both can be installed side by side, but one tool
ID is only ever in one of them.

Outside Steam's folder, `compatibilitytool.vdf`, `toolmanifest.vdf` and
`lepton-x86_64-entry` are present at the tool root too. If Steam is available,
the external `<tool id>.vdf` points at that root. Without Steam the tool is
still complete and discoverable; its intrinsic Steam files are unused.
Older external registrations pointing at `compat_tool/` remain supported
and an explicit reinstall updates them without changing the tool ID or data.
The installer's historical `legacy` and `steam-compat` labels describe
location/registration; discovery's `tool_layout` reports the internal layout.

**Which Steam folder.** `~/.steam/root` is the path Valve documents; on native
Steam it is a link that usually resolves to `~/.local/share/Steam`. Lepton
follows it and uses the folder it points to; `~/.local/share/Steam` is used when
`~/.steam/root` is missing. The same folder reached through both paths counts
once. Lepton refuses to guess the destination when:
- `~/.steam/root` and `~/.local/share/Steam` are two **different** Steam
  folders: remove the unused one, or name the right one with
  `LEPTON_STEAM_ROOT=/path/to/Steam` for the installer and
  `lepton-manage-installs`;
- the folder is owned by another user, writable by everyone, or a link to a
  folder outside your home that does not look like Steam.

Lepton never creates a Steam installation. If you want to install into
Steam, start native Steam once first.

**Updating and repairing** (release manager, `--replace` or `--into`) keep an
install where it is: a self-contained install is updated inside Steam's folder,
a standalone install stays in its own folder. Its tool ID, Steam shortcuts and game
data are kept, and Steam shows the new version's name after a restart. A kept
backup (`--keep-previous`) of a self-contained install has its registration
disabled, so Steam never sees the tool twice.

**Moving** a standalone install into Steam's folder is explicit:

```bash
bash lepton-x86_64-VERSION.install.sh --steam-compat --into TOOL_ID   # or --replace
```

It keeps the tool ID (so game shortcuts keep working), moves saved app profiles
(such as a Google sign-in) into the new copy, removes the old standalone
registration and updates `~/.config/lepton-x86_64/<tool id>.env`. The old copy stays as
`<directory>.previous-<date>` beside the original until the move has succeeded; if
anything fails, the old copy and its registration are put back.

**Uninstalling** works the same for both: Leptron's Runtimes page or
`leptron runtime remove TOOL_ID` (see
[below](#several-installs-side-by-side-replacing-and-removing)) removes the
folder with its registration (and, for `~/.local/share` installs, the standalone `.vdf`).
If two installs ever register the same tool ID, Lepton lists both as
**DUPLICATE TOOL ID**, refuses to replace either, and removes one only when you
name it by its folder. Restart Steam afterwards.

## Several installs side by side, replacing and removing

Each bundle ID installs as its own Steam tool (`lepton_x86_64_<bundle-id>`, or
`lepton_gapps_<bundle-id>` with Google apps), so an older install is left
alone unless you choose to replace it. Each game uses the Runtime chosen for
it in Leptron, or under **Properties > Compatibility** in Steam.

**Replacing** an install keeps its tool ID and directory, so the games already
added for it keep working; Steam shows the new bundle's name after a restart.
Saved app profiles (for example a Google sign-in) are moved into the new copy,
so nothing is lost.

**Removing**: use **Remove** on Leptron's Runtimes page, or
`leptron runtime remove TOOL_ID`. It checks that no game, App Profile or
running app still needs the Runtime, shows what it will delete and asks.
A Runtime too old to remove itself is removed by a newer one. Without
Leptron, each install has the same check in a terminal:

```bash
TOOL=~/.steam/root/compatibilitytools.d/<directory>
$TOOL/compat_tool/tools/lepton-manage-installs --list
$TOOL/compat_tool/tools/lepton-manage-installs --remove TOOL_ID            # shows what would happen
$TOOL/compat_tool/tools/lepton-manage-installs --remove TOOL_ID --execute
```

It lists every Lepton install in either folder (including older manual ones
registered with Steam), leftover `.previous-*` backups and unregistered Lepton
folders. It never lists or removes other compatibility tools such as Proton
or GE-Proton. An install that is running a game is never replaced or removed.
Steam shortcuts that used a removed tool stay in Steam; delete them there or
select another compatibility tool for them. Restart Steam afterwards.

## How games are started

Each installed tool is self-contained: Steam starts the tool's own
`lepton-x86_64-entry`, which uses that install's Gamescope bridge and ADB. Game
shortcuts therefore have **empty launch options**, and changing a game's
compatibility tool in Steam (Properties > Compatibility) switches everything at
once. Optional per-game settings still go in the launch options, for example
`LEPTON_GAMEPAD_HOTPLUG=true %command%`. `LEPTON_NO_BRIDGE=true %command%`
starts without the nested Gamescope (for debugging).

### Desktop Mode and Gaming Mode

Both modes run the game inside a nested Gamescope.

- **Gaming Mode:** the game fills the screen, as before.
- **Desktop Mode:** the game opens in a normal window with Plasma's title bar,
  so you can move, minimise and close it, and the desktop and panel stay
  reachable. The Steam button doesn't work as an escape in Desktop Mode, so a
  fullscreen game could leave the Deck looking stuck. The window is 80% of the
  desktop at 16:10: 1024×640 on a Steam Deck.

Desktop Mode's Wayland Gamescope backend defaults to **touch mode 1
(left-click emulation)** on all platforms. It supports mouse movement and
single-touch taps/drags, without native multitouch. Mode 4 has a known
mouse-motion problem: Fedora testing found mouse buttons reached Android
while coordinates stayed at `(0,0)`. Mode 0 restored mouse movement; subsequent
Steam Deck testing confirmed mode 1 also supports mouse and single-touch input.
Manual Fedora testing of the mode-1 desktop default confirmed mouse movement,
clicking, keyboard input, window focus and 2048 interaction without failures.
This validates physical mouse and keyboard input, not a physical Fedora touchscreen.

Gaming Mode picks its touch mode from the screen Steam is showing, which
Steam's Gamescope publishes as `GAMESCOPE_DISPLAY_IS_EXTERNAL`:

- **Built-in touchscreen: mode 4 (native touch passthrough)**, for native
  multitouch. Mode 4 drops all mouse input, including the trackpads and
  Steam Input's mouse emulation (see the table below).
- **External display (TV, monitor, dock, Steam Machine): mode 1 (touch as
  left-click)**, so a mouse, the trackpads or Steam Input's mouse emulation
  can operate apps without gamepad support. The screen cannot be touched
  there, so nothing is lost.
- **Unknown** (Gamescope does not say): mode 4, as before.

Docking or undocking while a game runs switches the mode within about a
second; the launch log records each change (`Lepton Gaming Mode touch mode: 1
(automatic: now on the external display)`). Steam's own touch setting is not
changed. Setting `LEPTON_GAMING_TOUCH_MODE` turns this off: that mode is used
for the whole launch. The SDL/X11 backend and other launch behavior are
unchanged.

Set either touch override per game through Steam Launch Options. Mode 0 remains
available for pointer-only compatibility, mode 1 trades native multitouch for
mouse and single-touch emulation, and mode 4 preserves native multitouch with
the known mouse-motion issue. Gamescope builds lacking upstream
[nested Wayland touch support](https://github.com/ValveSoftware/gamescope/pull/2104)
can also drop physical touch. Keep
[issue #9](https://github.com/pjohno/lepton-x86_64/issues/9) open during validation.

Launch options for Desktop Mode:

| Option | Effect |
| --- | --- |
| `LEPTON_DESKTOP_FULLSCREEN=1` | Fill the main screen instead. Close the game with Alt+F4 or from Steam. |
| `LEPTON_DESKTOP_TOUCH_MODE=1` | Nested Desktop Mode only: `0` hover, `1` left-click (default), `4` passthrough. Invalid or empty values stop launch with an error. Gaming Mode ignores this setting. |
| `LEPTON_DESKTOP_DIRECT=1` | Experimental: bypass nested Gamescope on the desktop and connect Android directly to Wayland. The desktop touch-mode setting does not apply. |
| `LEPTON_RESOLUTION=WIDTHxHEIGHT` | Android's screen size: the window's size, or the size scaled to fill the screen with `LEPTON_DESKTOP_FULLSCREEN=1`. In Gaming Mode it sets Android's size and the game still fills the screen. |
| `LEPTON_DISPLAY_MODE=desktop` or `gaming` | Override detection (see below). |

Lepton treats a session as Gaming Mode only when Steam's Gamescope session is
detected. If it can't tell which mode it's in and a Wayland desktop is
available, it opens a window and logs a warning. `LEPTON_DESKTOP_WINDOWED=1`
is accepted but no longer needed.

Direct Wayland remains an experimental opt-in. It worked for mouse, keyboard
and refocusing in the Fedora 2048 test, but window sizing, fractional scaling
and physical touch need further testing before making it the desktop default.
See [testing a bridge change](FEDORA-DEBUGGING.md#testing-the-steam-gamescope-bridge)
to try repository code with an existing installed Android runtime.

ARM64-only games run through Leptronator, the open-source translator in the
standard bundle from v0.5.0. Google's NDK translation is deprecated: it remains
only in development comparison bundles built with `--with-ndk`, and will be
removed once Leptronator has replaced it ([details](image-14/docs/leptronator.md#ndk-translation-is-deprecated)).
In such a bundle, ARM64-only games are prepared for the translator's faster
mode from their second launch; if one misbehaves,
`LEPTON_NDK_TRANSLATION_MODE=light-translate-or-interpret %command%` forces the
slower, most compatible mode (see `compat_tool/liblepton/ndk_auxv/README.md`).

Closing a direct Wayland game window requests Android task removal and launcher
teardown when the image contains patch 0012. It does not guarantee the game saved
its progress. A launcher-only update cannot add that Android fix to an old image.

#### Gaming Mode touch experiments

`LEPTON_GAMING_TOUCH_MODE` changes only Gaming Mode's nested Gamescope touch
argument. Its SDL/X11 backend, fullscreen sizing and Steam window tagging are
unchanged. Desktop Mode ignores this variable and keeps its separate default
and override. Only `0`, `1` and `4` are accepted; invalid or empty values stop
launch before Gamescope starts. The selected mode appears in the launch log as
`Lepton Gaming Mode touch mode: N`.

Steam Deck hardware testing produced these results:

| Input | Mode 0 | Mode 1 | Mode 4 |
| --- | --- | --- | --- |
| Physical mouse | Works | Works | Fails |
| Steam Input mouse emulation | Works | Works | Fails |
| Touchscreen taps | Fails | Works | Works |
| Touchscreen dragging | Fails | Works | Works |
| Native multitouch | Fails | Fails | Works |

These are observed Deck results, not a guarantee for every Gamescope version
or game. Fedora mode-1 mouse, keyboard and focus testing also passed.
On an external display Gaming Mode already uses mode 1; on the built-in screen
it keeps mode 4 for native multitouch. Select mode 1 per game when
mouse/single-touch compatibility is preferred on the Deck's own screen too.

In the game's Steam Properties → Launch Options, compare these settings:

**Mode 0 — Hover**

```ini
LEPTON_GAMING_TOUCH_MODE=0 %command%
```

**Mode 1 — Touch as left mouse click**

```ini
LEPTON_GAMING_TOUCH_MODE=1 %command%
```

**Mode 4 — Native touchscreen passthrough (default)**

```ini
LEPTON_GAMING_TOUCH_MODE=4 %command%
```

Removing the override restores the automatic choice (mode 4 on the built-in
screen, mode 1 on an external display). Mode 1 does not
provide native multitouch; mode 0 does not provide touchscreen taps/drags in
the Deck tests. Keep the game, resolution, scaling and controller layout
unchanged when comparing physical mouse, Steam Input mouse emulation,
keyboard, finger taps/drags, multitouch and focus on your hardware.

For a bridge-only update with backup and rollback, see
[deploying the bridge on Steam Deck](FEDORA-DEBUGGING.md#replacing-only-the-installed-steam-deck-bridge).

## Game data between launches

A game's Android data (the installed app and everything it saves internally) is
kept between launches, so the APK is not reinstalled each time and progress
stays. It lives in Steam's compatdata folder for that shortcut, not in the
Lepton install, so it survives updating or replacing an install when Android
and sysbake are identical. Launcher version changes and APK timestamps do not
invalidate it. Short exits, crashes and failed installations never reset it.

A missing or different runtime fingerprint stops launch and preserves the
profile. Use the original Android image and sysbake. An incomplete installation
or changed APK also stops launch with a diagnostic; automatic in-place repair
is pending validation of Lepton's APK overlay. Back up the profile before
investigating metadata or installing an update. Do not reset to resolve an error
unless you intend to discard the Android profile. When Lepton refuses a profile, a
popup says why, in Gaming Mode and Desktop Mode. If the profile was created by
another installed Lepton tool, the message names that tool. It also explains
how to reset ([below](#resetting-a-games-data)), and that resetting deletes
the game's Android data.

The Play Store as a Library app (GApps Runtimes) works the same way. Its App
Profile holds every game installed through it, their saves and the Google
sign-in ([details](GAPPS.md#saved-data)). The **Google Play (Lepton)** shortcut
earlier versions added no longer starts, and its data is kept
([details](GAPPS.md#the-old-google-play-lepton-shortcut)).

### Resetting a game's data

There are two ways to start a game afresh. Both delete the same things.

- **With Leptron:** `leptron reset APP`. It shows what will be deleted
  before it asks.
- **From Steam, in Gaming Mode or Desktop Mode:** quit the game, then add
  `LEPTON_RESET_APP_DATA=true %command%` to its launch options
  (**Properties > General**). Launch it once, and **remove the option
  again**. This works for Android Library games and older APK shortcuts.

Resetting deletes the game's Android data: the installed copy, saves,
sign-ins, settings and its folder in Android's shared storage
(`Android/data`, `Android/obb`). It keeps your files in the game's shared
storage (Documents, Download…), the game's APK and split APKs in the Android
Library, its OBB files, Container Storage, the Steam shortcut and its
artwork, and the data of other games. The next launch installs the game again
from the library. For the Play Store as a Library app, the reset deletes every
game installed from the Play Store, their saves and the Google sign-in.

**If you leave the option in place,** every launch deletes the game's data
again. After each reset, a message appears when the game closes, reminding
you to remove the option. Saves made in that session are lost at the next
launch until you remove it.

The reset never runs while the game is running or while anything is mounted
in its data folder. It also never runs while Leptron is changing the Android
Library, or while the library's drive is disconnected. In each of these
cases nothing is deleted and the launch stops with a message. A folder where Lepton finds a link or Proton
files is never reset. `LEPTON_KEEP_APP_DATA=false` is ignored with a
warning: inherited launch options cannot authorise deletion. `cleanup_all`
stops and removes containers and keeps profiles.

When you press Stop in Steam, Lepton first sends the game to the background
(as if you pressed Home) and waits 3 seconds so it can save, then lets Android
shut down for up to 5 seconds before stopping it. Stop therefore takes a few
seconds. This gives games a chance to save; it cannot make a game write
progress. **Save through the game before using Steam Stop.** In 2048, use the
game's own Exit function to save the latest board. Going back through previous
moves also triggers a save. Deck testing found that Steam Stop retained the
previous saved board but did not save the latest moves by itself.
The waits can be changed with
`LEPTON_STOP_SAVE_WAIT=<seconds>` and `LEPTON_STOP_SHUTDOWN_WAIT=<seconds>`;
setting both to `0` gives the old instant stop.

## Android Library profiles and recovery

The Android Library is managed with [Leptron](https://github.com/pjohno/leptron):
importing, updating and removing apps, App Profiles, backups and migration are
described in its [command reference](https://github.com/pjohno/leptron/blob/main/docs/cli.md).
This section is what the Runtime does with a Library when a game starts.

**Where things are.** Steam shortcuts point to the APK inside the Library, so
keep its drive mounted at the same path. The library holds the APKs, OBB
files, per-app settings and each app's one Android profile, in
`compatdata/<package>`. Steam shortcuts, the desktop menu and `leptron run`
all use that profile. Older data, in Steam's `steamapps/compatdata/<AppID>`
or in `~/.local/share/lepton-compat-data/<package>`, is kept where it is.
When the Library's profile is still empty, a launch asks, in Gaming Mode
too, whether to copy the older data into it. After the copy the launch ends;
start the game again. Data made before v0.5.0 cannot be used or copied: the
launch says so, and choosing the Lepton tool that made it keeps it playable.
Nothing is moved or merged silently.

**Library on an SD card.** The card must use a Linux filesystem: ext4, which
is what SteamOS's own Format SD card uses, or btrfs. The library goes in a
folder on the card, such as `/run/media/deck/MySDCard/Android_Library`, never
in the card's top folder.

**SD card removed.** Library apps stop with a message naming the missing
library. Nothing is created at the card's mount point. Put the card back and
launch again. A library or Steam library on a disconnected card is never
treated as gone.

**A refused update.** Android checks every update's signature and version.
If it refuses one, that launch stops with the reason, the installed version
and its data are unchanged, and the next launch plays it. `leptron info APP`
shows the refused update and `leptron update APP --cancel` removes it.
Lepton never uninstalls an app or resets its data to get past a refused
update. An APK signed with a new key is accepted only with a valid Android
signing-key rotation.

**Interrupted updates.** If an update is interrupted (Stop during the
installation, power loss), the next launch checks what Android actually
installed and either records it or installs again. If the library's own
files were being replaced, the next launch finishes that, or run
`leptron library repair`.

**Going back.** `leptron update APP --restore-apk` makes the previous
library APK current again. Profiles that haven't installed the newer version
yet stay on the restored one. Profiles that already have the newer version
keep it, because Android doesn't downgrade apps. Rolling an installed app and
its private data back needs a backup of the profile made before the update.

**Games added before the Android Library.** Earlier versions of Lepton made
Steam shortcuts that point straight to the downloaded file. Those shortcuts
keep working with their saves, launching from that file; Lepton never deletes
or moves them, their files or their data. To bring such a game into the
library, import the file with Leptron and add it to Steam again: it gets a
new shortcut and a new Android profile, separate from the old shortcut's
saves. A profile created by the library can't be launched from a copy of the
APK outside it, and Lepton says so instead of changing it.

## Removing games, Android data and the library

Leptron removes games, App Profiles, Libraries and Runtimes. Each removal
shows what it deletes and what it keeps, and asks first. See its
[command reference](https://github.com/pjohno/leptron/blob/main/docs/cli.md)
and, for removing everything, its
[clean-slate steps](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md#starting-again-from-a-clean-slate).
You never need to delete anything in Steam's `compatdata` by hand.

The Runtime protects your data whichever tool asks it to delete something:

- A running game's profile is never changed, nor any profile while a game is
  starting, while something is mounted inside it, or while Lepton cannot ask
  Podman. Quit the game and try again. Restarting the Deck clears leftover
  mounts after a crash.
- Folders are recognised by what Lepton writes in them. A folder holding
  Proton files, a link where Lepton keeps a folder, or one that can't be read
  is never deleted. Proton prefixes and Steam's other `compatdata` folders
  are never touched. Files you put inside a profile folder are kept.
- Steam shortcuts are changed only while Steam is closed.

## Starting again from a clean slate

Lepton has no clean-slate script any more. Use Leptron's
[clean-slate steps](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md#starting-again-from-a-clean-slate):
they remove the Steam shortcuts, the apps and their data, the Library and
the Runtimes, each after showing what goes.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Installer: no supported GPU, or missing Intel driver | AMD RADV is the established path. Intel Gen9+ needs an Intel-enabled bundle; check for `vendor/lib64/hw/vulkan.intel.so`. Unsupported hardware can try `--allow-non-amd` with `LEPTON_FORCE_SOFTWARE=true`. |
| GPU check reports SwiftShader | `LEPTON_FORCE_SOFTWARE` is set, or `/dev/dri` is not accessible to your user. |
| Game shows no touch input | Touchscreen Native Support ([step 5](#5-add-a-game)). |
| Game won't start; Lepton says it can't start with this tool | Its data came from another Lepton tool or Android build: select the tool the message names, or reset the game's data (see [Resetting a game's data](#resetting-a-games-data)). |
| Desktop Mode: game too large, or fullscreen when it shouldn't be | Remove `LEPTON_DESKTOP_FULLSCREEN` / `LEPTON_RESOLUTION` from the launch options. Alt+F4 closes a fullscreen game. |
| Lepton missing in Steam's compatibility list | Restart Steam after installing. |
| Logs | `~/.steam/steam/logs/lepton-*.log`; GPU-check logs are listed at the end of its output. |

## Retiring development dispatcher tools

v0.5.0 registers only versioned Lepton tools. Updated bundle installation retires
all positively identified `lepton_leptron` registrations, including duplicate
folder copies and standalone VDF registrations. The historical unversioned
`lepton_x86_64_dev` checkout registration is also retired, unless it points to a
genuine bundle. It renames their registration
files to `.vdf.retired` (adding a number if necessary). Steam no longer reads
them after restarting. Code and unknown files are retained; genuine bundles,
symlinks, desktop launchers, profiles, saves and shortcuts are preserved.

For an existing shortcut assigned to **Leptron (each game's own Android runtime)**,
keep the shortcut and select a versioned tool under **Properties > Compatibility**.
This preserves its AppID, artwork and controller settings. With Steam exited,
`leptron steam update APP --runtime TOOL_ID` also changes just the
compatibility assignment.

Steam's explicit choice is validated against the authoritative profile at
`Android_Library/compatdata/PACKAGE`. A compatible choice is recorded for later
menu and `leptron run` launches. Existing Steam data must first be copied into
the Library with `leptron profile copy APP --from SOURCE`; conflicting profiles
require an explicit choice. Copying preserves the source. A disconnected
Library stops launch.

A runtime mismatch stops before Android starts. A desktop dialog explains the
migration (`leptron profile migrate APP --runtime TOOL_ID`), including its
assessment, warnings and confirmation. Migration retains a backup and validates
the new runtime; incompatible migrations refuse without changing the profile.

There is no default application runtime. One eligible installed tool can be
assigned automatically; with several tools or a missing assignment's tool, choose
one.

See the [investigation and architecture record](compat_tool/steam-tool-investigation.md)
for registration IDs, failure conditions and preserved functionality.
