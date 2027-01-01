# Lepton TV Runtime {{VERSION}}

**Run Android TV apps on Linux with a controller or keyboard.**

This is the Android TV version of
[Lepton Runtime {{VERSION}}](https://github.com/pjohno/lepton-x86_64/releases/tag/{{VERSION}}),
for apps made for a television, such as SmartTube. For Android games and phone
apps, use the standard Runtime. Both can be installed side by side. It is an
independent community project, not affiliated with or endorsed by Valve or
Google, and it is experimental.

- Version: `{{VERSION}}` (Leptron calls it `{{TAG}}`)
- Source commit: `{{COMMIT}}`
- Released: {{DATE}}
- Release files: {{AUTHENTICATION}}

## Install

**With Leptron** (0.1.1 or later): Leptron Launcher's Runtimes page
> **Download official runtimes**, then choose **Android TV** as the type; or run
`leptron runtime install {{TAG}}`.

**Without Leptron:** download these three files into the same folder:

- `lepton-tv-x86_64-{{VERSION}}.tar.gz`
- `lepton-tv-x86_64-{{VERSION}}.tar.gz.sha256`
- `lepton-tv-x86_64-{{VERSION}}.install.sh`

Then open a terminal in that folder and run:

```
bash lepton-tv-x86_64-{{VERSION}}.install.sh
```

The installer needs an internet connection; it doesn't need root or a password.
Supported hardware and the one-time SELinux setup on Fedora are the same as for
the standard Runtime: see
[INSTALL-STEAM-DECK.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/INSTALL-STEAM-DECK.md) and
[LOCAL-DESKTOP.md](https://github.com/pjohno/lepton-x86_64/blob/{{COMMIT}}/compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).

## What differs from the standard Runtime

- Apps see a television without a touchscreen. The phone's status and
  navigation bars are gone, and text and buttons are sized for a TV.
- Esc on a keyboard is Back.
- **Hardware video decoding** is on where the graphics driver supports it.
- **Controller hotplug** is on, so controllers can disconnect and reconnect while
  an app runs. This gives Android access to all input devices. It stays off if
  your user account can read keyboards directly, because apps could then see
  everything you type.

Leptron's switches for each app turn the last two on or off.

## Changes since v0.5.1

- **Media keys and desktop media controls** work with the running app:
  Play/Pause, Next, Previous and Stop, from a keyboard, a headset or the
  desktop's own controls. Set `LEPTON_MEDIA_CONTROLS=false` to turn this off.
- **VLC no longer closes** when a video is paused or stopped. Android's TV
  channel database was missing, which apps that list channels or "watch next"
  videos need.
- Migration backups are smaller and are deleted automatically, as in the
  [standard release](https://github.com/pjohno/lepton-x86_64/releases/tag/{{VERSION}}).

## Limitations

- In the Steam Deck's Gaming Mode, a keyboard's Play/Pause key does not reach the
  app. Next and Previous do.
- VLC's video player ignores the Next and Previous keys. Its on-screen buttons
  work.
- Games that draw videos themselves can show a green bar when hardware video
  decoding is on.

- Google apps cannot be added. Apps that need Google services may not work.
- It is not a certified Android TV device. Streaming services that check for one
  may refuse to run or to play. TiviMate closes itself at start.
- There is no live TV or TV tuner support.
- An app's data cannot be moved between the standard and TV Runtimes. Set the
  app up separately in each.
- Android's system components are signed with the public AOSP test keys, as in
  the standard Runtime. Install APKs only from sources you trust.

<!-- Maintainer: before publishing, list the apps and devices tested with this bundle, the changes since the last TV release, and check that the standard release linked above is published. -->
