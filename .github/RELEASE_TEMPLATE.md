# Lepton Runtime {{VERSION}}

**Run Android games and applications on Linux.**

**The Lepton Runtime.** This release is the Steam compatibility tool that
runs Android 14 games and apps on x86_64 Linux: Valve's Lepton, extended, on
Waydroid. It is an independent community project, not affiliated with or
endorsed by Valve. To add, play and remove games, and to install Runtimes
without a terminal, use [Leptron](https://github.com/pjohno/leptron), released
separately (Leptron 0.1.0 is its first release). The Steam Deck is the main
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

**From v0.4.x:** install this release alongside it. Each game keeps its
Runtime until you choose another, and its saves are kept (see "Game data"
below). Remove older Runtimes with Leptron when no game needs them; it uses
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

## Changes since v0.4.x

**ARM64 games in the standard release.** The Android image now includes
Leptronator, an open-source ARM64 translator, so games built only for ARM64
run without a custom bundle, with OpenGL ES and Vulkan graphics.
Compatibility varies from game to game. Google's NDK translation is
deprecated: it remains only in development bundles built with `--with-ndk`,
and its launch options apply only to them.

**Lepton is now the Runtime only.** The `leptron` command, Install Game,
Manage Games, Tool Update, Check Graphics, Manage Installs, the Google
utilities, completions and menu entries are no longer part of Lepton.
[Leptron](https://github.com/pjohno/leptron) replaces them. Installing this
release alongside v0.4.x leaves that version's commands and menu entries
working with it. Replacing a v0.4.x install with this release removes the
ones that pointed into it. Games, their data and Steam shortcuts are never
touched. The **Google Play (Lepton)** shortcut no longer starts: with a
Runtime that has Google apps, add the Play Store's APK to your Library as an
app instead. Leptron can remove the old shortcut and its data.

**Android Library apps.** Apps installed with Leptron live in an Android
Library and have one Android profile each. Steam shortcuts, the desktop
menu and `leptron run` all use it, so saves are the same wherever the app is
started. Steam need not be running to play a Library app from Leptron.

**Each profile belongs to its Android image.** A profile records the image
and base that created it, and is started only on that image: another
Runtime stops and names the one that made it, instead of letting Android
upgrade the data in place. Moving an app to a newer image is a migration
you confirm. Lepton backs the profile up, starts Android once to upgrade it,
checks the app, and restores the backup if anything fails.

**Removing Runtimes.** Leptron can always remove a Runtime. It shows which
apps and Steam shortcuts use it, and what is deleted and kept, then removes
it. Steam may be running. App data outside the Runtime's folder is kept.

**Per-app hardware video and controller hotplug.** Leptron Launcher's
**Hardware video decoding** and **Controller hotplug** switches save the
setting with a Library app; the Runtime applies it at the next start, from
Leptron or Steam. A launch option for the same setting wins.

**Displays and input.**
- On a docked Steam Deck in Gaming Mode, touch input switches automatically
  to left-click mode on the TV or monitor, so a mouse or the trackpads work;
  the built-in screen keeps native multitouch. `LEPTON_GAMING_TOUCH_MODE`
  overrides it.
- Portrait-only apps are letterboxed at 3:4 instead of rotating Android's
  display, so input lands where you touch or click.
  `LEPTON_PORTRAIT_ASPECT` changes the shape per game.
- Text clipboard sharing between Android and direct Wayland desktops (not
  through Gamescope); `LEPTON_CLIPBOARD_SHARING=false` turns it off.
- A status page shows while an app starts, and Android has a Lepton
  wallpaper.

**Fixes.**
- A launch no longer hangs, holding up every later launch, when Podman
  cannot create the container.
- Installing a Library app over a built-in copy of the same app works.
- Launch messages name the log that holds the details.

## Game data, earlier versions and limitations

- **Moving v0.4.x games.** This release uses a new Android image, so data
  made by v0.4.x is not started as it is.
  - A Library app played once with v0.4.4 can be migrated: its first start
    with this release asks whether to migrate its data, and backs it up
    first. Backups can be deleted from Leptron Launcher.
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
  - it has been tested with VLC and Fossify Gallery.
  Playback in apps such as YouTube is not established, and Widevine (in
  customised bundles) does not guarantee playback.
- **Steam's Stop button** gives the game a few seconds to save before Android
  shuts down. A game that only saves at certain points can still lose
  progress since its last save; close the game from inside the game.
- **Desktop PCs** are experimental: only Fedora GNOME and KDE Plasma on
  Wayland have been tested. X11 is not supported, and SELinux-enforcing
  systems need the policy module (see Supported hardware).
- **Controller hotplug** is experimental and gives Android access to all
  input devices, including the keyboard.
- **Test keys.** As in earlier releases and in Waydroid, Android's system
  components are signed with the public AOSP test keys. An app signed with
  them could gain system privileges inside Android, so install APKs only from
  sources you trust.

<!-- Maintainer: check the image facts above against the bundle's tools/IMAGE-PROVENANCE.txt and record the hardware results in the pull request before publishing. -->
