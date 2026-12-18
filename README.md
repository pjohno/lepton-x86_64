<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="extra/artwork/leptron-logo-dark.svg">
    <img src="extra/artwork/leptron-logo-light.svg" alt="Leptron" width="360">
  </picture>
</h1>

**Run Android games and applications on Linux.**

Leptron runs Android 14 in a container on your computer. Each app can be a
normal Steam shortcut: you press Play, and Android starts, shows the game
(full screen in Gaming Mode, in a window in Desktop Mode) with the Deck's
controls and touchscreen, and keeps its saves between launches. Apps update
without losing their data, and you don't need Java or the Android SDK.

Without a terminal, the **Leptron: Install Game** desktop shortcut installs
into the same place, the
[Android Library](#manage-sideloaded-apps-with-android-library), and adds the
game to Steam (option 1 [below](#two-ways-to-play-a-game)).

Leptron builds upon [Valve's Lepton](https://gitlab.steamos.cloud/frame-public/lepton)
and the [Waydroid](https://waydro.id) project. It ports Lepton to x86_64 PCs
and the Steam Deck and adds the `leptron` command for managing your Android
apps. Lepton is still the compatibility tool that runs them, so Steam's
list of compatibility tools shows the name **Lepton**.

> **Independent community project, in beta.** Leptron is not affiliated
> with, supported by, or endorsed by Valve. It targets the Steam Deck;
> desktop Linux, hardware video decoding and the optional components you
> build yourself (Google Play, ARM64 translation, Widevine) are experimental.
>
> **AI Assistance Disclosure.** AI tools have been used to aid development
> in this repo. I (as author) maintain responsibility for the code, and
> have reviewed as much as possible. 
>
> **You provide the games.** This repository contains source code and build
> recipes only: no Android images, Steam binaries, apps or APKs. Releases
> contain a ready-built base bundle (see [Install](#install-on-a-steam-deck)).

## Two ways to play a game

Install the game's file into the [Android Library](#manage-sideloaded-apps-with-android-library),
then choose **either** option. `leptron install` prints the game's Android
package name (here `com.example.game`), which the other commands use; the
file name doesn't matter.

In a terminal, `leptron install` then offers the rest of the setup. It
offers the Lepton compatibility tool, a Steam shortcut (if Steam is installed), a
desktop menu entry, and launching the game. Answer no to any of them and use
the commands below instead. Scripts can choose with options such as
`--steam-shortcut` or `--no-guide` (see `leptron install --help`).

### Option 1: play through Steam

```bash
leptron install ~/Downloads/my-game.apk
leptron add-to-steam com.example.game
```

Exit Steam before `add-to-steam`, then start Steam again and play the game
from your library under **Non-Steam games**, in Gaming Mode or Desktop Mode.

### Option 2: play directly, without Steam

```bash
leptron install ~/Downloads/my-game.apk
leptron run com.example.game
```

This starts the game straight away; Steam isn't needed, and the game doesn't
have to be added to Steam first.

### Game data and saves

Both options use the same game, with the same saves. A game in the Android
Library has **one** Android profile (the folder holding the installed app,
saves, settings and sign-ins), in the library:
`<Android Library>/compatdata/<package>/`, for example
`~/Android_Library/compatdata/com.example.game/`.

Steam shortcuts (in Gaming Mode or Desktop Mode), the desktop menu entry and
`leptron run` all start the game with that profile, so you can switch between
them freely. Adding a game you play with `leptron run` to Steam keeps its
saves, and so does more than one Steam shortcut to the same game. Removing a
shortcut or menu entry never deletes the profile. Only one of them can run
the game at a time: a second start while it is running is refused, and
nothing is changed.

An update (`leptron update`) is made once in the library and installed the
next time the game starts, whichever way you start it.

Saves made by older versions in another place, such as a Steam shortcut's own
`compatdata/<AppID>` or `~/.local/share/lepton-compat-data/`, are never
mixed in or deleted. Lepton stops and asks you to choose
([details](#steam-standalone-launches-and-older-shortcuts)).

## What you need

- A **Steam Deck** running SteamOS, signed in to Steam at least once.
- About **3 GiB free** in your home directory.
- An **internet connection** while installing. The installer downloads Google's
  `adb` tool directly from Google; it is not shipped in the bundle.
- The **Android games** you want to play, as `.apk` files or split-APK bundles
  (`.apkm`).

**Desktop PCs** with a **Wayland** desktop can install Leptron too. On Fedora
GNOME and KDE Plasma, games run full screen with mouse and keyboard input.
Leptron's tools need the system's **Python 3.9 or newer** (SteamOS 3 already
has it; so do Debian 11, Ubuntu 22.04, RHEL 9 and later). No newer Python is needed.

Steam Deck / AMD RADV is the established hardware-accelerated path. Intel Gen9
(Skylake) and newer have experimental ANV/Iris support **only in bundles containing
`vendor/lib64/hw/vulkan.intel.so`**; published bundles may omit it. The launcher
selects AMD first, then Intel, with `LEPTON_VULKAN_DRIVER=radeon|intel` overrides.
Unsupported GPUs can try slow software rendering: install with `--allow-non-amd`
and launch with `LEPTON_FORCE_SOFTWARE=true %command%`. Hardware support outside
validated configurations remains experimental. **Fedora and other
SELinux-enforcing systems** need a small SELinux policy module installed once,
or Android never finishes starting: see
[desktop setup](compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).

## Install on a Steam Deck

The full guide, with every step and troubleshooting, is **[INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md)**. In short:

1. **Switch to Desktop Mode** and open
   [GitHub Releases](https://github.com/pjohno/lepton-x86_64/releases).
2. **Download the three files** of the newest release into `Downloads`, keeping
   their names: the `.tar.gz`, the `.tar.gz.sha256` and the `.install.sh`.
3. **Run the installer** from a terminal (Konsole):
   ```bash
   cd ~/Downloads && bash lepton-x86_64-VERSION.install.sh
   ```
   After the checks, press **Enter** for Steam's compatibility tools folder
   (`~/.steam/root/compatibilitytools.d/`). Choose **1** for Lepton's
   standalone folder (`~/.local/share/lepton/compatibilitytools.d/`).
   Without supported Steam the installer uses the standalone folder
   automatically. [See the installer options](INSTALL-STEAM-DECK.md#what-the-installer-asks).

   Select a versioned Lepton tool in each game’s Properties > Compatibility.
   A validated selection is recorded in the Android Library for desktop and CLI
   launches. Runtime changes may require a confirmed migration with a backup;
   incompatible choices preserve existing data. There is no default app runtime.

   The installer retires obsolete development dispatcher registrations, preserving
   shortcuts and data. See [cleanup and reassignment](INSTALL-STEAM-DECK.md#retiring-development-dispatcher-tools).

   It registers the Lepton compatibility tool with Steam, named with its version
   first (**lepton VERSION x86_64 (community)**), and ends with a summary. If
   anything fails, nothing is changed. Options such as `--local`,
   `--steam-compat` or `--non-interactive` answer the questions in advance.
4. **Check graphics:** double-tap **Leptron: Check Graphics** on the desktop. It
   should report the AMD (RADV) driver.

Later versions, updates and repairs: double-tap
**Leptron: Tool Update**
([details](INSTALL-STEAM-DECK.md#later-versions-updates-and-repair)).
**Leptron: Manage Installs** removes older installs; game data is never
deleted with them.
From the terminal, `leptron tools remove TOOL_ID` previews removal;
add `--execute` to remove it. Multiple IDs or backup directory names are accepted.
Removing the management default selects the newest remaining valid base tool.

The installer adds five desktop and menu entries: **Leptron: Install Game**
(add a game), **Leptron: Manage Games** (games, their data and the library),
**Leptron: Tool Update**, **Leptron: Check Graphics** and **Leptron: Manage
Installs**.

## Add and play a game

**Leptron: Install Game** and the [`leptron`](#manage-sideloaded-apps-with-android-library)
command ([two ways to play](#two-ways-to-play-a-game)) are two ways into the
same Android Library. Install Game adds the game to Steam (option 1); to play
a game without Steam, use `leptron run` (option 2). Without a terminal:

1. Double-tap **Leptron: Install Game** and pick the game's `.apk` or
   `.apkm`. The first time, choose where the Android Library goes:
   `~/Android_Library`, or another folder such as an ext4 SD card.
2. The game is copied into the library; your downloaded file is left as it
   is and is no longer needed. Confirm the name, and if the computer has
   several Steam accounts, tap the one the game is for.
3. When asked, **exit Steam** (Steam menu > Exit) and tap **Steam is closed**.
   Lepton never closes or starts Steam itself.
4. Start Steam again. The game is under **Non-Steam games**, with Lepton already
   selected as its compatibility tool.
5. **Turn on touch:** in the game's controller layout, enable
   Controller Settings > Edit Layout > Default Action Set > Always-On Command >
   System > **Touchscreen Native Support**.

Then play it from Gaming Mode like any other game. The first launch installs
the game into Android and takes longer. Choosing a newer version of the game
in Install Game asks to update it, then finishes without changing launchers.
The same file reports already installed. Use Manage Games to add launchers or
another Steam account explicitly. For CLI automation, use `leptron update FILE`
or `leptron install FILE --update`.

**Saves.** A game's Android data is kept between launches, in Steam's
compatdata folder for that shortcut. When you press **Stop** in Steam, Lepton
sends the game to the background and gives it a few seconds to save before
shutting Android down, so Stop takes a few seconds. Save inside the game
before pressing Stop: Lepton gives the game time to save, but can't make it
save. Switching a game to a different Lepton version keeps its Android data
when that version uses the same Android image. If the image differs, or the
installed APK no longer matches the game's file, Lepton stops with a message
and keeps the data. It never resets data on its own
([details](INSTALL-STEAM-DECK.md#game-data-between-launches)).

**Google Play (GApps bundles you build yourself).** A GApps install can add
one Steam shortcut, **Google Play (Lepton)**. The installer offers it, and
**Leptron: Add Google Play to Steam** adds it later. It opens the Play Store:
install games there, play them, go back to Android's home screen with
Steam + D-pad Left (Esc), and start another game. Steam's Stop ends the
session. All games installed this way share that one shortcut's Android data,
which keeps them, the Google sign-in and their saves between launches.
Shortcuts added with **Leptron: Install Game** keep their own separate
Android. You can import Steam artwork you have downloaded. A game being in the
Play Store doesn't mean it runs: ARM translation and Play Integrity limit many
games ([details](GAPPS.md#google-play-in-steam)).

With patch 0012 in the Android image, closing the game's direct Wayland desktop
window requests Android task removal and launcher teardown. Save in the game
first: window closing does not guarantee unsaved progress has been written.

## Manage sideloaded apps with Android Library

Every APK or APKM you install, with **Leptron: Install Game** or with the
`leptron` command, goes into one folder, the Android Library, which updates
games without losing their saves. Android installs each app natively, checks
its signature and keeps its data. You don't need Java or the Android SDK.

### Quick start

In Konsole (Steam Deck Desktop Mode) or a Fedora terminal:

```bash
leptron install ~/Downloads/my-game.apk   # prints the package name, e.g. com.example.game
leptron add-to-steam com.example.game     # option 1: play through Steam
leptron run com.example.game              # option 2: play without Steam
leptron list
leptron info com.example.game
```

`add-to-steam` and `run` are alternatives, not steps: use either or both. They
share the game's saves ([two ways to play](#two-ways-to-play-a-game)).

The first install creates the library at `~/Android_Library`. To use another
place, such as an SD card, run this once before installing:

```bash
leptron init --path "/run/media/deck/MySDCard/Android_Library"
```

An existing library there is used as it is. A folder that already holds other
files is used only after you confirm (or with `--yes`); its files are kept.
The library needs a Linux filesystem such as ext4 (how SteamOS formats SD
cards) or btrfs; FAT32, exFAT and NTFS drives are refused. It needs a folder
of its own: the top folder of a drive (`/run/media/deck/MySDCard`) is refused,
even with `--yes`.

`install` prints the app's package name (here `com.example.game`); `list`
shows every app in the library. Exit Steam
before `add-to-steam`, then start Steam again: the game is under
**Non-Steam games**. With several Steam accounts, add `--userdata
~/.steam/root/userdata/<account ID>`; without it `add-to-steam` lists the
accounts and stops. To play without Steam instead, run `leptron run
com.example.game`; nothing has to be added to Steam first. APKM bundles work
the same way. Add OBB files with
`--obb main.123.com.example.game.obb`.

### Updating an app

```bash
leptron update ~/Downloads/my-game-v2.apk
```

The update is staged. Android installs it the next time the game starts,
from Steam, the menu or `run`, or straight away with
`leptron apply com.example.game`. Saves, settings and
sign-ins are kept. The Steam shortcut, its AppID, artwork, controller layout
and launch options don't change, because the library APK keeps its path.

The library keeps the version you already had until Android accepts the
update. If Android refuses it (for example, an APK signed by someone else),
the game says so once and keeps the installed version and its data. `update`
itself refuses damaged files, older versions and apps that need a newer
Android. Remove a refused update with `discard`:

```bash
leptron inspect ~/Downloads/my-game-v2.apk  # what a file is, and newer/older/same as the library
leptron info com.example.game      # what is installed, staged or refused
leptron discard com.example.game   # drop a staged or refused update
```

Downgrades, and switching between APK and APKM, are refused. Android never
downgrades an installed app. `restore-apk` puts the previous library APK
back for profiles that haven't updated yet; it can't roll back an installed
app or its data. If a library file change was interrupted (power loss), the
next launch finishes it, or run `leptron recover com.example.game`.

APK updates are separate from Lepton updates. A new Lepton version can come
with a different Android image, and profiles then need that image's
compatibility checks ([game data](INSTALL-STEAM-DECK.md#game-data-between-launches)).
Your library apps and their updates don't change that.

### Container Storage

Earlier versions shared `Android_Library/Container Storage` with every
Lepton game automatically. They no longer do: no folder is shared unless
named, and new libraries don't have one. An existing
Container Storage folder and its files are kept. To go on using it, share it
like any folder, for example in a game's launch options:

    LEPTON_SHARED_FOLDERS="Container Storage=~/Android_Library/Container Storage" %command%

If a library's drive is missing, its games stop with a message asking you to
reconnect it; other games and Google Play start as usual.

### Shared folders per app

```bash
leptron config com.example.game defaults Music Pictures:rw   # Music read-only, Pictures read-write
leptron config com.example.game share-add --name Books --path ~/Books      # read-only
leptron config com.example.game share-add --name Saves --path ~/Saves --read-write
leptron config com.example.game show
```

Steam launch options (`LEPTON_SHARED_FOLDERS=... %command%`) and
`run --shared-folders` take precedence over these saved settings.
`leptron info` shows the saved settings and any Steam launch option
that overrides them.

### Steam, standalone launches and older shortcuts

A game's Steam shortcuts, its menu entry, `leptron run` and `leptron apply`
all use the game's one Android profile, in the library at
`compatdata/<package>`, so it moves with the library to an SD card
([two ways to play](#two-ways-to-play-a-game)).

Earlier development versions kept a library game's Steam saves in the
shortcut's own `compatdata/<AppID>`, and `leptron run` saves in
`~/.local/share/lepton-compat-data`. Lepton never merges, overwrites or
deletes such saves, and never chooses between them. If only the older place
holds data, starting the game asks whether to copy it into the library's
profile (also in Gaming Mode). Copying keeps the original, and the launch
then ends: start the game again to play. Data made before v0.5.0 (without a
`profile.json`) cannot be used or copied; the launch says so and keeps it.
From a terminal:
- `leptron profiles import com.example.game --from steam` (or
  `--from standalone`) copies the older saves into the library's profile and
  keeps the original;
- `leptron profiles import com.example.game --keep library` keeps the
  library's profile and sets the older one aside, unchanged.

With more than one Lepton tool installed, the first `leptron run` of a game
asks which tool to use and remembers the answer for that game. Change it with
`leptron config PACKAGE tool set TOOL_ID` (see `leptron tools list`), or use
`--tool-id TOOL_ID` for one launch without changing it. If the remembered tool
is removed, the next run asks again; the game's data is kept.

Steam-distributed Android games and apps installed from Google Play are not
part of the library and work as before. Steam shortcuts that earlier versions
of Install Game made straight to a downloaded APK keep working with their
saves; Lepton never deletes them, and no longer creates new ones. Installing
such an APK into the library gives it a new shortcut and a new, separate
profile. `leptron status`
shows the library, its apps and pending updates. `leptron forget`
stops using the library without deleting anything. `leptron --help` lists
every command. How the library works:
[compat_tool/android-library.md](compat_tool/android-library.md).

### Removing games, their data and the library

**Leptron: Manage Games** (desktop and menu) does all of this by touch. In a
terminal, every command below shows what it would delete and keep with
`--dry-run`, and asks before deleting anything. Nothing is ever deleted
automatically.

| To… | Run | What goes | What stays |
| --- | --- | --- | --- |
| Start a game afresh | `leptron profiles reset ID` | The game's Android data: installed app, saves, sign-ins | Steam shortcut, library APK, your files in the profile's shared storage |
| Delete one Android profile | `leptron profiles remove ID` | The profile and its folder | Steam shortcut, library APK |
| Uninstall an app | `leptron uninstall com.example.game` | Library files: APK, OBBs, staged and previous versions | Profiles (saves), Container Storage; refused while a Steam shortcut uses it, unless `--remove-shortcuts` |
| Remove an app completely | `leptron uninstall com.example.game --purge` | Library files, every profile of it, its Steam shortcuts and their artwork | Container Storage |
| Remove only its Steam shortcut | `leptron remove-from-steam com.example.game` | The shortcut | The app and its saves |
| Clean up orphaned profiles | `leptron profiles clean` | Profiles whose shortcut was deleted or whose app was uninstalled | Google Play, Steam games, anything not certainly Lepton's |
| Stop using the library | `leptron forget` | Nothing (only the setting) | Everything |
| Empty the library | `leptron library reset` | Every app, with its profiles and shortcuts | The empty library, Container Storage |
| Remove the library | `leptron library remove` | As reset, then the library itself and its setting | Container Storage, and everything at its location that is not the library's |

`leptron profiles list` shows every Lepton Android profile, its game, type,
size and state, and `leptron profiles info ID` shows where it is. Add
`--delete-container-storage` to the library commands to delete Container
Storage too. The shared Google Play profile (every game installed from Google
Play and the sign-in) is changed only with `--shared`. Changing Steam
shortcuts needs Steam to be closed. A running game's profile is never
changed.

**A library made at the top of an SD card** by an earlier version can be
removed without touching the rest of the card:

```bash
leptron library remove --dry-run           # check what goes and what stays
leptron library remove                     # asks, then removes it
leptron init --path "/run/media/deck/MySDCard/Android_Library"   # a new one
```

If you already ran `leptron forget`, add `--path /run/media/deck/MySDCard`.
Only the library's own apps, profiles, shortcuts and marker are removed:
the card's Steam games and other files stay, and so does Container Storage
unless you ask. More in
[the installation guide](INSTALL-STEAM-DECK.md#removing-games-android-data-and-the-library).

## Launch options

Games need no launch options. These optional ones go in the shortcut's
Properties > Launch Options, followed by `%command%`:

| Option | Effect |
| --- | --- |
| `LEPTON_RESET_APP_DATA=true` | Start the game afresh: permanently delete its Android data (installed copy, saves, sign-ins, settings) when it launches, in Gaming Mode or Desktop Mode, Android Library games included. The library APK, Steam shortcut, artwork and your shared files are kept. **Remove the option after one launch**: while it is set, every launch resets the game again ([details](INSTALL-STEAM-DECK.md#resetting-a-games-data)) |
| `LEPTON_SHARED_FOLDERS=Pictures` | Share host folders with the game's Android shared storage; none are shared unless named. Each is read-only unless it ends in `:rw`. `Documents`, `Downloads`, `Videos`, `Music` and `Pictures` appear as `Shared` inside Android's own folder (`Pictures/Shared`); `Books` is `~/Books`, `"Films=/run/media/deck/SD/Films"` any folder. Android indexes shared files for gallery and music apps at each launch, so share what the game needs rather than a whole collection ([details](compat_tool/configuration.md#shared-folders)) |
| `LEPTON_GAMEPAD_HOTPLUG=true` | Experimental: connect and disconnect controllers while the game runs (see [limitations](#known-limitations)) |
| `LEPTON_GAMEPAD_PASSTHROUGH=false` | Don't pass controllers to Android |
| `LEPTON_STOP_SAVE_WAIT=<s>`, `LEPTON_STOP_SHUTDOWN_WAIT=<s>` | Time given to the game to save at Stop (default 3 s) and to Android to shut down (default 5 s); `0` and `0` stop instantly |
| `LEPTON_NDK_TRANSLATION_MODE=light-translate-or-interpret` | Deprecated: only for development bundles built with Google's NDK translation (`--with-ndk`); slower, most compatible translation. Standard bundles use Leptronator and ignore it |
| `LEPTON_DESKTOP_FULLSCREEN=1` | Desktop Mode: fill the screen instead of a movable window ([Desktop Mode](INSTALL-STEAM-DECK.md#desktop-mode-and-gaming-mode)) |
| `LEPTON_DESKTOP_TOUCH_MODE=1` | Desktop Mode: `1` mouse and single-touch emulation (default, no native multitouch), `0` pointer-only compatibility, `4` native multitouch with a known mouse-motion issue ([modes and caveats](INSTALL-STEAM-DECK.md#desktop-mode-and-gaming-mode)) |
| `LEPTON_GAMING_TOUCH_MODE=1` | Gaming Mode touch override: `0` hover, `1` touch as left-click, `4` passthrough. Default is automatic: `4` on the built-in screen, `1` on an external display (TV or monitor), so a mouse or trackpad works there; [hardware testing and caveats](INSTALL-STEAM-DECK.md#gaming-mode-touch-experiments) |
| `LEPTON_DESKTOP_DIRECT=1` | Experimental direct Wayland opt-in for unmarked tools; [local desktop installs](compat_tool/LOCAL-DESKTOP.md) use it by default |
| `LEPTON_LOCAL_FULLSCREEN=0` | Local desktop direct Wayland: disable the native fullscreen default (requires Phase 2 hwcomposer) |
| `LEPTON_LOCAL_USE_GAMESCOPE=1` | Local desktop installations: use the existing windowed Gamescope fallback |
| `LEPTON_RESOLUTION=WIDTHxHEIGHT` | Android's screen size; in Desktop Mode also the window's size |

## What works

- Android 14 games launched from Steam in Gaming Mode and Desktop Mode on the
  Steam Deck, with AMD hardware graphics (ANGLE on Vulkan, Mesa RADV).
- The Deck's touchscreen in Gaming Mode, its built-in controls, and Bluetooth
  controllers connected before the game starts, each as a separate Android
  controller.
- Saves kept between launches.
- Ordinary game audio (games that mix their own PCM). Android media-decoder
  audio through Codec2 is selected automatically: AMD images with patch 0013
  and Intel images with patches 0013 and 0014 use gralloc BLOB buffers without
  host heap access; older images require accessible host DMA-BUF heap access,
  otherwise Codec2 stays off.
  Software rendering can use BLOB buffers
  ([media details](GAPPS.md#media-decoder-selection)). Video uses Android's
  software decoders by default; playback in apps such as YouTube is not
  established.
- Optional hardware video decoding (VA-API), off by default:
  `LEPTON_VIDEO_HWACCEL=true` in an app's launch options decodes H.264, HEVC
  (including Main10), VP9 and, on AMD, AV1 on the GPU
  ([video-vaapi.md](image-14/docs/video-vaapi.md)). HDR video is shown as SDR.
- Optional, in bundles you build yourself: Google Play services, ARM64
  translation for ARM-only games, and Widevine L3 DRM support
  ([GAPPS.md](GAPPS.md)).

Widevine provisioning and decryption support do not guarantee application playback
compatibility; decoder, video output and service restrictions still apply.

Compatibility varies from game to game: see the [tested games](GAMES.md).

**Online games with anti-cheat can ban your account.** Such games may suspend
accounts used on emulators or containers. Leptron does not test or support
them; if you try one, use an account you can afford to lose
([details](GAMES.md)).

## Known limitations

- **Release bundles are base bundles:** no Google Play services and no ARM64
  translation. Games that need either must be built with
  [GApps and NDK](GAPPS.md) yourself.
- **Desktop input:** Fedora KDE Wayland testing confirmed mouse and keyboard
  input with the desktop touch-mode fix; older bundles may still leave mouse
  coordinates at `(0,0)`. Desktop Mode now defaults to mode 1 for mouse and
  single-touch emulation; native multitouch requires mode 4, which has a known
  mouse-motion issue. Fedora mode-1 testing confirmed mouse, keyboard, focus and game interaction.
- **Controller hotplug** (`LEPTON_GAMEPAD_HOTPLUG=true`) gives Android read
  access to *all* the computer's input devices, not just controllers. Leave it
  off unless you need it.
- **Desktops other than GNOME and KDE Plasma on Wayland** are untested; X11
  is not supported. With several monitors or
  fractional scaling, Android may get the wrong screen size; set
  `LEPTON_RESOLUTION`.
- **No migration of earlier games.** Shortcuts made by earlier versions
  straight to a downloaded APK keep working with their saves, but are not
  moved into the Android Library. Installing the same game into the library
  starts a new, separate profile ([details](#steam-standalone-launches-and-older-shortcuts)).
- **Android data belongs to one Android runtime.** A game's data records the
  Android image and sysbake that created it (its runtime fingerprint). A
  Lepton tool with a different runtime refuses to start the game and keeps
  the data; select the tool that created it, or reset the game's data
  ([details](INSTALL-STEAM-DECK.md#game-data-between-launches)).
- **Hardware video decoding** (`LEPTON_VIDEO_HWACCEL=true`) is experimental
  and tested with VLC; HDR is shown as SDR.
- **Clipboard** (v0.5.0 images): text only, and only on direct Wayland
  desktops, not through Gamescope (Steam Deck). Text copied before a game starts
  may need copying again. Text an app marks as sensitive stays in Android;
  other Android text reaches the shared desktop clipboard.
  `LEPTON_CLIPBOARD_SHARING=false` turns synchronisation off
  ([details](compat_tool/LOCAL-DESKTOP.md#clipboard)).

## Documentation

| Guide | For |
| --- | --- |
| [INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md) | Installing, updating, several installs side by side, game data, troubleshooting |
| [compat_tool/android-library.md](compat_tool/android-library.md) | How the Android Library installs, updates and recovers apps |
| [GAMES.md](GAMES.md) | Games tested with Leptron, and how to report one |
| [BUILDING.md](BUILDING.md) | Building Android and the Deck bundles from source |
| [GAPPS.md](GAPPS.md) | Optional Google Play services, ARM64 translation and Widevine bundles |
| [CUSTOMIZING.md](CUSTOMIZING.md) | Customizing and repackaging bundles without an AOSP build |
| [RELEASING.md](RELEASING.md) | Maintainers: publishing a GitHub release |
| [FEDORA-DEBUGGING.md](FEDORA-DEBUGGING.md) | Testing APKs and debugging crashes on a Fedora build computer |
| [compat_tool/README.md](compat_tool/README.md) | Valve's Lepton runtime documentation |

## For developers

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

The v0.4.0 installation failure came from closing a subprocess's stdin and then
calling `communicate()`, which could flush the closed stream on older Python
versions. The corrected upload uses bounded nonblocking pipe I/O and transaction
journals so failed or interrupted uploads can recover without sweeping unrelated
Android install sessions. The real-process coverage is in
[the upload regression suite](tests/test-android-upload.py).

To check a built image, boot it and run an APK with `tests/runtime/run-apk.sh`
([tests/runtime/README.md](tests/runtime/README.md)). Don't run
`.ci_scripts/run-tests.sh` on a normal desktop: it makes system-wide changes
and resets Podman.

**Android patches.** Source preparation applies Valve's patches, then these:

| Patch (`image-14/patches/`) | Purpose |
| --- | --- |
| `0001-mesa-android-sdk34-link-libzstd.patch` | Links Mesa with `libzstd` on Android 14 |
| `0002-radv-android-yv12-hardware-buffers.patch` | RADV imports YV12 video buffers, so video can be displayed |
| `0004-minigbm-gbm-mesa-driver.patch` | Real three-plane layout for YV12 buffers, so decoders can write frames |
| `0007-eventhub-preserve-evdev-axes.patch` | Keeps real controllers' axis ranges |
| `0008-inputreader-separate-steam-input-pads.patch` | Steam Input controllers appear as separate Android controllers |
| `0009-hwc-local-wayland-fullscreen.patch` | Native fullscreen and output selection for direct Wayland desktops |
| `0010-egl-hide-untranslatable-gl-extensions.patch` | ARM64 games running through the translator don't see GL extensions whose functions it can't forward (fixes Flutter/Skia games stuck loading). `gl_extension_coverage.py` checks the list against the pinned translator |
| `0011-hwc-present-framebuffer-after-color-layers.patch` | Desktop windows keep updating when the bottom layer is a color layer (letterboxed games such as Roblox stayed on their splash screen until Alt+Tab) |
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

## Upstream, attribution and licences

Leptron is an independent community modification of
[Valve's public Lepton project](https://gitlab.steamos.cloud/frame-public/lepton),
which remains the authoritative upstream for the Lepton runtime. Its Android
image uses components from the [Waydroid](https://github.com/waydroid) project.
Leptron is not affiliated with or endorsed by Valve. Keep Valve's copyright notices,
third-party attribution and licence headers in files taken from upstream.

**The repository is not covered by one licence.** See:

- [`LICENSE.md`](LICENSE.md): Valve's licence index.
- [`LICENSES/compat_tool.md`](LICENSES/compat_tool.md): MIT terms for the top
  level and the compatibility tool, with Valve's notice.
- [`LICENSES/image.md`](LICENSES/image.md): the Android image. The combined
  image has a GPL-3.0 declaration; its component projects keep their own
  licences.
- [`LICENSES/x86_64-contributions.md`](LICENSES/x86_64-contributions.md):
  original material written for this port. It does not relicense Valve,
  Android, Waydroid, Mesa or other third-party code.

Patches keep the licence of the code they modify. Google's `adb` is not in this
repository or in the bundles; the installer downloads the official
Platform-Tools from Google and checks it against a pinned checksum
([details](INSTALL-STEAM-DECK.md#google-adb)).

## Contributing

Bug reports and patches are welcome. Please include your hardware and OS, the
Leptron version, the game, how you launched it, and the relevant part of
`~/.steam/steam/logs/lepton-*.log`. Don't upload game files, Android images,
Steam binaries, credentials or personal data.

## v0.4.x maintenance

See [tool and profile management](MAINTENANCE.md) for default selection, explicit
per-game tool choice, stale shortcuts and safe container cleanup. v0.n.0 changes
the Android platform; v0.n.m preserves that platform and its corresponding
profiles while updating host tools. beta.N stabilises the release.

**Game management and shell completion (v0.4.1).** Manage Games separates launchers
from Steam/standalone app data, supports application-menu launchers and explicit
reset/uninstall choices, and exposes protected retained-data recovery. Bash, Zsh
and Fish definitions install per-user; dynamic package completion uses the configured
Android Library. See [commands, recovery and shell setup](compat_tool/android-library.md#game-management-and-app-data-v041).


The v0.4.2 CLI adds compact `leptron list` (`-v` for expanded details, `-s` for package
IDs), XAPK imports, shared standalone runtime assignments and central game
container controls. See [maintenance commands](MAINTENANCE.md) for usage.
The Android platform and runtime fingerprints stay on the v0.4.x baseline.

The v0.4.2-beta.3 local test bundle has been rebuilt with the container shutdown
fix and grouped application details. Packaged Python 3.9 regressions and real
Podman shutdown tests passed; Android artifacts and runtime fingerprint inputs
are unchanged. Manual container shutdown and abandoned stopped-container cleanup
have also been successfully tested on Steam Deck. See
[shutdown behaviour, recovery and validation](compat_tool/container-recovery.md).
Detailed investigation logs and machine-specific validation records stay local
in the ignored development tracker; release requirements are documented in
[RELEASING.md](RELEASING.md).
