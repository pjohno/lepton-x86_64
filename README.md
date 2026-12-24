<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="extra/artwork/lepton-x86_64-wordmark-dark.svg">
    <img src="extra/artwork/lepton-x86_64-wordmark-light.svg" alt="Lepton x86_64" width="360">
  </picture>
</h1>

**Run Android games and applications on Linux, from Steam.**

Lepton x86_64 is a Steam compatibility tool that runs Android 14 in a
container on the Steam Deck and other x86_64 Linux PCs. It ports
[Valve's Lepton](https://gitlab.steamos.cloud/frame-public/lepton) and uses
components from [Waydroid](https://waydro.id).

**To install, update and manage your Android apps, use
[Leptron](https://github.com/pjohno/leptron)** (a `leptron` command and the
Leptron Launcher desktop app).

> **Independent community project, in beta.** Not affiliated with, supported
> by, or endorsed by Valve. The Steam Deck is the main target; desktop Linux
> and the optional components are experimental. AI tools have been used to aid
> development; the author maintains responsibility for the code.
>
> **You provide the games.** This repository and its releases contain no apps,
> APKs or Steam binaries.

## Install

Download the newest release from
[GitHub Releases](https://github.com/pjohno/lepton-x86_64/releases):
`lepton-x86_64-VERSION.tar.gz`, `.tar.gz.sha256` and `.install.sh`.

**With the installer** (recommended). It checks the download, fetches Google's
`adb`, and registers the tool with Steam:

```bash
cd ~/Downloads && bash lepton-x86_64-VERSION.install.sh
```

**By hand.** Extract the tool into its own folder in Steam's compatibility tools
folder. Lepton also needs Google's `adb`
([Platform-Tools for Linux](https://developer.android.com/tools/releases/platform-tools)):
either unzip it into the tool as below, or install it yourself so that `adb` is
on `PATH`.

```bash
cd ~/Downloads
sha256sum --ignore-missing -c lepton-x86_64-VERSION.tar.gz.sha256
TOOL=~/.steam/root/compatibilitytools.d/lepton-x86_64-VERSION
mkdir -p "$TOOL"
tar -xzf lepton-x86_64-VERSION.tar.gz -C "$TOOL"
unzip platform-tools-latest-linux.zip -d "$TOOL/tools"   # gives $TOOL/tools/platform-tools/adb
```

Restart Steam. The tool appears as **lepton VERSION x86_64 (community)** in a
game's Properties > Compatibility.

Fedora and other SELinux systems need a one-time
[SELinux setup](compat_tool/LOCAL-DESKTOP.md#one-time-selinux-setup-fedora).
The full guide, with every installer option and troubleshooting, is
[INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md). For a step-by-step Steam Deck
setup with Leptron Launcher, see
[Leptron's guide](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md).

## Documentation

| Guide | For |
| --- | --- |
| [INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md) | The Runtime itself: installing by hand, several installs side by side, display and touch, game data, troubleshooting |
| [USING.md](USING.md) | Requirements, playing games, the Android Library, launch options, what works, limitations |
| [GAMES.md](GAMES.md) | Tested games |
| [BUILDING.md](BUILDING.md) | **How it is built:** from the Android sources to an installable bundle |
| [GAPPS.md](GAPPS.md) | Optional Google Play services and Widevine; Google's ARM64 translation for development comparisons |
| [CUSTOMIZING.md](CUSTOMIZING.md) | Repackaging a downloaded bundle without an Android build |
| [DEVELOPING.md](DEVELOPING.md) | Tests, Python compatibility, Android patches, repository layout |
| [RELEASING.md](RELEASING.md) | Maintainers: publishing a release |
| [compat_tool/README.md](compat_tool/README.md) | Valve's Lepton runtime documentation |

## Licences

The repository is not covered by one licence: see [LICENSE.md](LICENSE.md)
(Valve's licence index) and [LICENSES/](LICENSES/). Patches keep the licence of
the code they modify. Google's `adb` is not included; the installer downloads
it from Google and checks it against a pinned checksum.

Bug reports and patches are welcome: include your hardware, OS, the version,
the game and the relevant `~/.steam/steam/logs/lepton-*.log`, but no game files
or personal data.
