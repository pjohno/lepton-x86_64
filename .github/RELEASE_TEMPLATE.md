# Lepton Runtime {{VERSION}}

**Run Android games and applications on Linux.**

**The Lepton Runtime.** This release is the Steam compatibility tool that
runs Android 14 games and apps on x86_64 Linux: Valve's Lepton, extended, on
Waydroid. It is an independent community project, not affiliated with or
endorsed by Valve. To add, play and remove games, and to install Runtimes
without a terminal, use [Leptron](https://github.com/pjohno/leptron), released
separately. The Steam Deck is the main target; desktop Linux and the features
marked experimental below are still experimental.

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
keeps its Runtime until you choose another, and its saves are kept (see
"Game data" below). Remove older Runtimes with Leptron when no game needs
them.

Then add games with Leptron: see its
[Steam Deck guide](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md).
[INSTALL-STEAM-DECK.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/INSTALL-STEAM-DECK.md)
covers the Runtime itself.

## What's included

- **Included:** the Android 14 (x86_64) image, the Lepton compatibility tool
  and its Steam registration, the Leptronator ARM64 translator, and the
  Runtime's own interface (`lepton-runtime`), which Leptron uses. No
  commands, menu entries or desktop utilities are installed: those are
  Leptron's.
- **Downloaded during installation:** Google's Android Debug Bridge (adb). The
  installer downloads the official Platform-Tools from Google and checks the
  pinned version and SHA256. adb is not redistributed here.
- **Not included:** Google apps (GApps), ARM64 NDK translation and Widevine
  DRM. They need Google files that each user prepares and adds locally
  ([GAPPS.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/GAPPS.md),
  [CUSTOMIZING.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/CUSTOMIZING.md)).
  Such locally customised bundles are not published or supported releases.
  Notes below that mention ARM64 games, Google Play or Widevine apply only to
  them.

## Changes in this release

<!-- Maintainer: list the changes since the previous release here. -->

**Lepton is now the Runtime only.** The `leptron` command, Install Game,
Manage Games, Tool Update, Check Graphics, Manage Installs, the Google
utilities, completions and menu entries are no longer part of Lepton.
[Leptron](https://github.com/pjohno/leptron) replaces them. The installer
removes the ones an earlier version installed, and leaves your games, their
data and Steam shortcuts alone. The **Google Play (Lepton)** shortcut no
longer starts: with a Runtime that has Google apps, add the Play Store's APK
to your Library as an app instead. Leptron can remove the old shortcut and
its data.

## Game data, earlier versions and limitations

- **Earlier shortcuts keep working.** Steam shortcuts that earlier versions
  made straight to a downloaded APK still launch, with their saves. Lepton
  never changes or deletes them, and Leptron doesn't create new ones. There is no
  migration: installing such a game into the library gives it a new
  shortcut and a new, separate Android profile, so its earlier saves stay
  with the old shortcut.
- **Runtime fingerprints.** Each profile records the Android runtime (image
  and sysbake) that created it. A tool with a different runtime stops with a
  message naming the tool that created the data, and never changes or resets
  it. Select that tool in the game's Properties > Compatibility, or reset the
  game's data. Profiles made by v0.3.0-alpha are refused by this release
  unless both use the same Android runtime.
  <!-- Maintainer: replace the last sentence with the result of comparing this bundle's fingerprint with v0.3.0-alpha's (they differ whenever the image was rebuilt). -->
- **Game compatibility varies:** many games work, some don't, and some need
  Google services or ARM64 translation, which this release does not include.
- **Video:** Android's software decoders are the default. Hardware decoding
  is opt-in and experimental:
  - HDR is shown as SDR;
  - 4K60 is not guaranteed on other hardware or while a game loads the GPU;
  - it has been tested with VLC, not with other apps.
  Playback in apps such as YouTube is not established, and Widevine (in
  customised bundles) does not guarantee playback.
- **Steam's Stop button** gives the game a few seconds to save before Android
  shuts down. A game that only saves at certain points can still lose
  progress since its last save; close the game from inside the game.
- **Desktop PCs** are experimental: only Fedora GNOME and KDE Plasma on
  Wayland have been tested. X11 is not supported, and SELinux-enforcing
  systems need the policy module (see Supported hardware).
- **Controller hotplug** (`LEPTON_GAMEPAD_HOTPLUG=true`) is experimental and
  gives Android access to all input devices.

<!-- Maintainer: check the image facts above against the bundle's tools/IMAGE-PROVENANCE.txt (patches 0014-0030 must be in the image for the video and audio notes), record the hardware results in the pull request, and empty "Changes since" after publishing. -->
