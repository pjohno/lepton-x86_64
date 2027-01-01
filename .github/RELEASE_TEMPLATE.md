# Lepton Runtime {{VERSION}}

**Run Android games and applications on Linux.**

**The Lepton Runtime.** This release is the Steam compatibility tool that
runs Android 14 games and apps on x86_64 Linux: Valve's Lepton, extended, on
Waydroid. It is an independent community project, not affiliated with or
endorsed by Valve. To add, play and remove games, and to install Runtimes
without a terminal, use [Leptron](https://github.com/pjohno/leptron), released
separately. The Steam Deck is the main
target; desktop Linux and the features marked experimental below are still
experimental.

- Version: `{{VERSION}}`
- Source commit: `{{COMMIT}}`
- Released: {{DATE}}
- Release files: {{AUTHENTICATION}}

## Supported hardware

**Steam Deck** (SteamOS) is the main target. **Desktop PCs** with a Wayland
desktop can install this release; desktop use is experimental (tested on
Fedora GNOME and KDE Plasma, with mouse and keyboard input). **Fedora and
other SELinux-enforcing systems** need a one-time SELinux policy module, or
Android never finishes starting: see
[one-time SELinux setup](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).

Steam Deck / AMD RADV is the established hardware-accelerated path. Intel
Gen9 (Skylake) and newer have experimental ANV/Iris support **only in bundles
containing `vendor/lib64/hw/vulkan.intel.so`**. The launcher selects AMD
first, then Intel, with `LEPTON_VULKAN_DRIVER=radeon|intel` overrides.
Unsupported GPUs can try slow software rendering: install with
`--allow-non-amd` and launch with `LEPTON_FORCE_SOFTWARE=true %command%`.

## Install

**First time** (Steam Deck, Desktop Mode):

1. Download these three files into the same folder (for example `Downloads`):
   - `lepton-x86_64-{{VERSION}}.tar.gz`
   - `lepton-x86_64-{{VERSION}}.tar.gz.sha256`
   - `lepton-x86_64-{{VERSION}}.install.sh`
2. Run the installer. In Dolphin, right-click an empty part of that folder,
   choose **Open Terminal Here**, and enter:

   ```
   bash lepton-x86_64-{{VERSION}}.install.sh
   ```

The installer needs an internet connection; it doesn't need root or a password.

**With Leptron:** Leptron Launcher's Runtimes page > **Download official
runtimes** installs this release; so does `leptron runtime install`.

**From an earlier version:** install this release alongside it. Each game
keeps its Runtime until you choose another, and its saves are kept (see "Game
data" below). Remove older Runtimes with Leptron when no game needs them; it uses
the older Runtime's own removal tool.

Then add games with Leptron: see its
[Steam Deck guide](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md).
[INSTALL-STEAM-DECK.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/INSTALL-STEAM-DECK.md)
covers the Runtime itself.

## What's included

- **Included:** the Android 14 (x86_64) image, the Leptronator ARM64
  translator, the Lepton compatibility tool and its Steam registration, and
  the Runtime's own interface (`lepton-runtime`), which Leptron uses. No
  commands, menu entries or desktop utilities are installed: those are
  Leptron's.
- **Downloaded during installation:** Google's Android Debug Bridge (adb). The
  installer downloads the official Platform-Tools from Google and checks the
  pinned version and SHA256. adb is not redistributed here.
- **Not included:** Google apps (GApps) and Widevine DRM. They need Google
  files that each user prepares and adds locally
  ([GAPPS.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/GAPPS.md),
  [CUSTOMIZING.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/CUSTOMIZING.md)).
  Such locally customised bundles are not published or supported releases.
  Notes below that mention Google Play or Widevine apply only to them.

## Changes since v0.5.1

**Smaller migration backups, deleted automatically.** When you move a game to
a newer Runtime, the backup now shares the installed app with the game instead
of copying it. It is deleted once the game has run normally five times and 14
days have passed. Backups you make yourself are kept.

- If a game has 2 GB or more of downloaded data, Lepton asks whether to share
  that with the backup too. This saves space, but files the game changes later
  also change in the backup.
- Leptron 0.1.2 can restore a backup from Leptron Launcher.

**No green bar beside videos.** Games that draw videos themselves, such as
Outsmarted, showed a green bar at the right edge with Android's software
decoders.

**Media keys (off by default).** With `LEPTON_MEDIA_CONTROLS=true` in the launch
options, the desktop's Play/Pause, Next, Previous and Stop keys and its media
controls work with the running Android app. The Android TV Runtime turns this
on by default.

**Stopping a game.** The Home signal that Steam's Stop button sends before
Android shuts down now reaches games started directly, so more of them can
save.

Coming from v0.5.0? The
[v0.5.1 release notes](https://github.com/pjohno/lepton-x86_64/releases/tag/v0.5.1)
cover Android VR games, the Android TV Runtime and the updated ARM64 translator.
From v0.4.x, see also the
[v0.5.0 release notes](https://github.com/pjohno/lepton-x86_64/releases/tag/v0.5.0).

## Game data, earlier versions and limitations

- **Moving v0.5.0 and v0.5.1 games.** This release uses a new Android image.
  When you choose it for a Library app that has data from either version, the
  next start asks whether to migrate the data, and backs it up first.
- **Moving v0.4.x games.** This release uses a new Android image, so data
  made by v0.4.x is not started as it is.
  - A Library app played once with v0.4.4 can be migrated: its first start
    with this release asks whether to migrate its data, and backs it up
    first.
  - Data that exists only in a Steam shortcut's own profile, and data never
    started with v0.4.4, cannot be migrated: keep the v0.4.x Runtime for
    those games, or start them afresh.
  - Moving data into or out of a Runtime with Google apps is not offered.
- **Earlier shortcuts keep working.** Steam shortcuts that earlier versions
  made straight to a downloaded APK still launch with their saves on the
  Runtime that made them. Lepton never changes or deletes them, and Leptron
  doesn't create new ones. Installing such a game into the Library gives it
  a new shortcut and a new, separate Android profile.
- **Game compatibility varies:** many games work, some don't, and some need
  Google services, which this release does not include.
- **Video:** Android's software decoders are the default. Hardware decoding
  (VA-API) is opt-in and experimental:
  - HDR is shown as SDR;
  - 4K60 is not guaranteed on other hardware or while a game loads the GPU;
  - it has been tested with VLC and Fossify Gallery;
  - games that draw videos themselves can still show a green bar.
  Playback in apps such as YouTube is not established, and Widevine (in
  customised bundles) does not guarantee playback.
- **Steam's Stop button** gives the game a few seconds to save before Android
  shuts down. A game that only saves at certain points can still lose
  progress since its last save; close the game from inside the game.
- **Desktop PCs** are experimental: only Fedora GNOME and KDE Plasma on
  Wayland have been tested. X11 is not supported, and SELinux-enforcing
  systems need the policy module (see Supported hardware).
- **VR** is experimental. It has been tested on one Fedora PC with an AMD
  graphics card and a Steam Frame, not on the Steam Deck.
- **Controller hotplug** is experimental and gives Android access to all
  input devices, including the keyboard.
- **Test keys.** As in earlier releases and in Waydroid, Android's system
  components are signed with the public AOSP test keys. An app signed with
  them could gain system privileges inside Android, so install APKs only from
  sources you trust.

<!-- Maintainer: check the image facts above against the bundle's tools/IMAGE-PROVENANCE.txt and record the hardware results in the pull request before publishing. -->
