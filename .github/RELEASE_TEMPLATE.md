# Leptron {{VERSION}}

**Run Android games and applications on Linux and Steam Deck.**

**Experimental.** Leptron is an independent community project that runs
Android 14 games and apps (APK and APKM) on x86_64 Linux, from Steam or with
the `leptron` command. It builds on Valve's Lepton, installed as a Steam
compatibility tool, and on Waydroid. It is not affiliated with or endorsed by
Valve.

- Version: `{{VERSION}}`
- Source commit: `{{COMMIT}}`
- Released: {{DATE}}
- Release files: {{AUTHENTICATION}}

## Supported hardware

**Steam Deck** is the main target. Desktop PCs with a Wayland desktop can
install this release; desktop use is experimental (earlier tests on
Fedora GNOME and KDE Plasma, with mouse and keyboard input). **Fedora and other
SELinux-enforcing systems** need a one-time SELinux policy module, or Android
never finishes starting: see
[one-time SELinux setup](https://github.com/pjohno/lepton-x86_64/blob/main/compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).
Steam Deck / AMD RADV is the established hardware-accelerated path. Intel Gen9
(Skylake) and newer have experimental ANV/Iris support **only in bundles containing
`vendor/lib64/hw/vulkan.intel.so`**; published bundles may omit it. The launcher
selects AMD first, then Intel, with `LEPTON_VULKAN_DRIVER=radeon|intel` overrides.
Unsupported GPUs can try slow software rendering: install with `--allow-non-amd`
and launch with `LEPTON_FORCE_SOFTWARE=true %command%`. Hardware support outside
validated configurations remains experimental.

Direct Wayland window-close task removal requires Android patch 0012; AMD
Codec2 BLOB allocation requires patch 0013, and Intel requires 0013 and 0014. Launcher updates alone cannot add
those image fixes. Ordinary game audio is separate from Codec2 media audio;
automatic Codec2 selection depends on the image, GPU and host heap permissions.
AVC/video output still has known problems, and Widevine L3 support does not
guarantee application playback. Consult the release's recorded hardware results.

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

**Later versions:** open **Leptron: Tool Update** from the desktop or
the application menu.

See [INSTALL-STEAM-DECK.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/INSTALL-STEAM-DECK.md)
for details, including installing by double-click.

## What's included

- **Included:** the Android 14 (x86_64) image, the Lepton compatibility tool,
  and the Steam integration.
- **Downloaded during installation:** Google's Android Debug Bridge (adb). The
  installer downloads the official Platform-Tools from Google and checks the
  pinned version and SHA256. adb is not redistributed here.
- **Not included in the base release:** Google apps (GApps), ARM64 NDK
  translation and Widevine DRM. These need Google files that each user prepares
  locally (see GAPPS.md).

## Known limitations

- **Game compatibility varies:** many games work, some don't, and some need
  Google services.
- **Android profile compatibility:** launcher-only releases can reuse data when
  the Android runtime and sysbake are unchanged. Different or unknown runtime
  fingerprints preserve the profile and stop launch; they never reset it
  automatically. Independently generated sysbakes may be incompatible even
  with identical Android sources. Older tools can still contain reset bugs.
- **Steam's Stop button** gives the game a few seconds to save before Android
  shuts down, so Stop takes a few seconds. A game that only saves at certain
  points (for example at checkpoints) can still lose progress since its last
  save; to be safe, close the game from inside the game.
- **Desktop PCs** are experimental: only Fedora GNOME and KDE Plasma on
  Wayland have been tested, and SELinux-enforcing systems need the one-time policy module (see
  Supported hardware).

## Changes since the previous release

- **The Android Library: one place for your sideloaded games.** Both
  **Leptron: Install Game** and the new `leptron` command install APK and
  APKM files into the Android Library (`~/Android_Library`, or a folder you
  choose the first time, such as an ext4 SD card). Android installs each game
  natively and keeps its data when it is updated: choosing a newer file in
  Install Game, or `leptron update`, stages an update, and a refused update or
  an older file changes nothing. Steam shortcuts point to the library's copy,
  so the downloaded file is no longer needed. A game's Steam shortcut and
  `leptron run` use separate Android profiles.
- **Shortcuts from earlier versions keep working.** Steam shortcuts that
  earlier versions of Install Game made straight to a downloaded APK still
  launch, with their saves; Leptron never changes or deletes them, and no
  longer creates new ones. Installing such a game into the library gives it a
  new shortcut and a new Android profile. Steam-distributed Android games and
  Google Play are not affected.
- **Leptron name and shortcuts.** The desktop and menu entries are now
  **Leptron: Install Game**, **Tool Update**, **Check Graphics** and **Manage
  Installs**, with the Leptron icon; upgrading replaces the old entries.
  `leptron` is the only command added to your `PATH`. The Steam compatibility
  tool keeps its name.
- **Library safety.** A folder that already holds other files becomes the
  library only after you confirm, and its files are kept. FAT32, exFAT and
  NTFS drives are refused before anything is created. An update interrupted
  while the library's files were being replaced is finished by the next
  launch.
- **Several Steam accounts on one computer**
  ([#43](https://github.com/pjohno/lepton-x86_64/issues/43)): **Leptron:
  Install Game** no longer fails with "Found 3 Steam users; specify
  --userdata". With more than one Steam account it shows a tap-only list of
  the accounts, by profile name and account ID; with one account it uses it
  without asking. Cancelling the list changes nothing. The Google Play and
  Google game tools use the same list. In a terminal, `leptron add-to-steam`
  without `--userdata` now lists the accounts and the option to choose one.

<!-- Maintainer: add the other changes since the previous release to the list above, and empty it after publishing. -->
