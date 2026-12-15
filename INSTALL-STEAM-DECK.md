# Install Leptron on a Steam Deck

This guide gets Android games running from Steam on a Steam Deck with AMD
hardware graphics. Leptron installs the **Lepton** compatibility tool, so
Steam and this guide call the runtime Lepton; the `leptron` command and the
five **Leptron:** desktop utilities manage your Android apps. Leptron is in
beta: the Steam Deck is the main target, and desktop Linux is experimental.
There are two ways to install:

- **[From GitHub Releases](#install-from-github-releases)**: for most people. No
  SSH, Git or developer tools are needed.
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
Restart Steam afterwards. Then continue with
[Check graphics](#4-check-graphics) and [Add a game](#5-add-a-game).

The installer also adds these entries to the application menu and the desktop:

| Entry | Use |
| --- | --- |
| **Leptron: Tool Update** | Later versions, updates and repair (below) |
| **Leptron: Install Game** | Add an APK or APKM to Steam |
| **Leptron: Manage Games** | Reset or remove games and their saves, clean up leftover game data, reset, remove or move the Android Library ([details](#removing-games-android-data-and-the-library)) |
| **Leptron: Check Graphics** | Check the selected graphics driver |
| **Leptron: Manage Installs** | Remove old installs |

### Later versions, updates and repair

Open **Leptron: Tool Update**. It lists the releases published on
GitHub and offers:

- **Update** an installed version when a newer release exists. An installed
  prerelease (alpha or beta) is offered newer prereleases too.
- **Install the latest prerelease** (preselected until the first stable
  release; currently the beta), or **the latest stable release**. If none of
  that kind has been published yet, it says so.
- **Choose from all published versions.** Each version shows its date, whether
  it's a prerelease, its size, and whether it is signed.
- **Repair an existing installation:** reinstall the same version over it.
- **Manage installs:** opens **Leptron: Manage Installs**.

When you install a version, you choose to install it **alongside** the existing
ones (a new Steam tool) or to **replace** one of them. Replacing keeps that
tool's Steam ID, so games set to it keep using it. The manager warns before a
**downgrade**. Nothing is installed or replaced until you confirm.

A new tool also asks **where** to install it: Lepton's folder (as before) or
Steam's compatibility-tool folder (see
[Installing into Steam's compatibility-tool folder](#installing-into-steams-compatibility-tool-folder-optional)).
Updates and repairs keep the folder an install already uses. Releases older
than this choice can still be installed in Lepton's folder, but can't update an
install that is in Steam's folder; the manager says so and changes nothing.

How downloads work:
- Files go to `~/Downloads/lepton-deck-bundles/`. They're downloaded under
  temporary names and only take their real names once their checksums are
  verified.
- Files that are already there and verify are reused. Damaged or incomplete
  files are downloaded again.
- The release's own installer then does the installing, exactly as for a first
  installation.
- GApps, NDK and Widevine add-ons are never downloaded.

After an install, you can remove older installs. You tick which ones in **Leptron:
Manage Installs**, which shows how many Steam shortcuts use each. Nothing is
removed without your confirmation, and game data in Steam's `compatdata` folder
is never deleted.

**Repair** reinstalls the version an install came from, with the same Steam tool
ID, shortcuts and game data. It can't repair:
- damaged Android app data inside a game;
- installs of bundles that were never published (your own builds);
- GApps or NDK installs, because releases only contain the base bundle.

In those cases it explains why and changes nothing.

**Leptron: Tool Update** lives in
`~/.local/share/lepton-release-manager/`, outside the versioned installs, so it
keeps working after every install is removed. Installing a newer release also
updates it; an older release never replaces a newer copy of it.

**Authenticity:**
- **Signed releases:** when the release manager has a Lepton release key (it
  comes with the manager), it checks the release's signature and refuses
  unsigned or wrongly signed releases.
- **Unsigned releases:** the checksums only show that the files were not
  damaged. The manager says so and asks before running the downloaded
  installer.
- **First installation:** you trust the files because you downloaded them over
  HTTPS from the project's GitHub page.

See [RELEASING.md](RELEASING.md#trust-model).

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
installer downloads Google's `adb`. Tool IDs are shown by `~/.local/share/lepton-commands/lepton-manage-installs --list` on
the Deck.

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
3. moves everything to `~/.local/share/<install directory>` (it refuses to
   overwrite unless asked to replace), or with `--steam-compat` to
   `~/.steam/root/compatibilitytools.d/<install directory>` (see
   [below](#installing-into-steams-compatibility-tool-folder-optional));
4. registers the Steam compatibility tool, for example **lepton v0.4.0-beta.1 x86_64 (community)**.
   The version comes first so it shows in Steam's narrow menus; bundles with
   GApps, NDK or Widevine add them after it, for example
   **lepton v0.4.0-beta.1 x86_64 (community, GApps + NDK)**;
5. writes `~/.config/lepton-x86_64/<tool id>.env` and makes it the default;
6. links `leptron` into `~/.local/bin`, the only command it puts on your
   `PATH`, and the tools the menu entries use (`lepton-add-game`,
   `lepton-run-apk`, `lepton-manage-installs` and others) into
   `~/.local/share/lepton-commands/`. It removes the `lepton-*` commands
   earlier versions put in `~/.local/bin` (only links into Lepton installs);
7. adds **Leptron: Install Game**, **Leptron: Manage Games**, **Leptron: Check
   Graphics** and **Leptron: Manage Installs** to the desktop and the
   application menu (Games), with the
   Leptron icon (Install Game, Check Graphics and Manage Installs carry a +,
   display or spanner badge; Leptron: Tool Update an up-and-down arrow); GApps
   bundles also add **Leptron: Add Google Game**, **Leptron: Google Sign-in**,
   **Leptron: Add Google Play to Steam** and **Leptron: Google Play Artwork**,
   each named with the bundle (for example "Leptron: Add Google Game
   (v0.4.0-beta.1-gapps)") and with the Leptron icon carrying a G and the
   tool's badge (see [GAPPS.md](GAPPS.md));
8. GApps bundles only: in a window opened for you, if Google Play is not yet in
   Steam, asks **Would you like to add Google Play to your Steam library?**
   ([Google Play in Steam](GAPPS.md#google-play-in-steam)). Declining changes
   nothing else. Otherwise it prints the command to add it later
   (`compat_tool/tools/lepton-add-game --google-play` in the install).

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

Double-tap **Leptron: Check Graphics**, or run
`~/.local/share/lepton-commands/lepton-run-apk --gpu-check --execute`. This boots Android once
without any app (about a minute) and must end with
`[PASS] Hardware acceleration: ANGLE on Vulkan/RADV`. On a Steam Deck the
graphics line names `RADV VANGOGH`.

### 5. Add a game

Every game you add goes into the **Android Library**, one folder that holds
your sideloaded games (see [Android Library](#android-library-profiles-and-recovery)).
**Leptron: Install Game** and the `leptron` command are two ways to use the
same library: a game added either way is listed by `leptron list` and updated
the same way.

Steam must be closed while a shortcut is added, and its on-screen keyboard
closes with it, so the add-game window needs only taps:

1. Double-tap **Leptron: Install Game** and pick the `.apk` or split-APK
   bundle (`.apkm`). On a base bundle an `.apkm` must include x86_64 code (no
   ARM64 translation) and must not need Google services.
2. **The first time only**, choose where the Android Library goes:
   `~/Android_Library` (preselected), or another folder, for example on an
   ext4 SD card. A folder that already holds other files is never used
   silently: you can create a new `Android_Library` folder inside it, or,
   after a warning, use the folder itself (its files are kept). If you pick
   the top folder of an SD card or another drive, it offers to create an
   `Android_Library` folder there instead; the card's top folder itself is
   never used.
3. The game is checked and copied into the library. Your downloaded file is
   not changed, and once this succeeds the game no longer needs it.
4. Confirm the name shown in Steam (the app's own name is suggested).
5. **If this computer has more than one Steam account**, tap the account the
   game is for. The list shows each account's profile name and account ID,
   which tells apart accounts with the same name; an account whose name Steam
   hasn't recorded is shown by its ID. With one account this step is skipped.
6. When asked, **exit Steam yourself**: Steam menu (top left) > Exit, or
   right-click the Steam taskbar icon > Exit. Wait until both have gone, then
   tap **Steam is closed**.
7. When it reports success, it is **safe to start Steam again**. The game appears
   under Non-Steam games, for the chosen account, with the Lepton tool selected.

Lepton never closes or starts Steam itself. If Steam is still running at step 6,
Steam's shortcuts are not changed; close Steam and try again. If no Steam
account is found, start Steam once and sign in, exit it, and try again.
Cancelling at steps 4 to 6 leaves the game in the library without a Steam
shortcut; use Leptron: Manage Games to add it later.

**Choosing a file that is already in the library.** An identical file reports
already installed; it never opens launcher creation. A **newer version** displays
the existing/proposed versions and asks to update. After confirmation the workflow
finishes, retaining all launchers, Steam AppIDs, tool selections, launch options,
artwork and Steam/standalone app data. Removed launchers stay removed. Android
applies the prepared update when the game next launches. An **older version**,
unsupported format change, or same-version file with different contents is refused.
Use Manage Games to add a Steam/application-menu launcher or another account
explicitly. CLI automation must use `leptron update FILE` or
`leptron install FILE --update`; `install --yes` does not approve an update.

**Adding back a game whose shortcut you deleted.** Steam can take a while to
save a deleted shortcut; until it does, Lepton still sees it and won't add
another. If that happens, restart the Steam Deck (exiting Steam is not always
enough) and add it again. A re-added game uses the current Lepton tool
automatically, and, if you keep the same name, continues with its saved game
data; choose a different name to start fresh.

From a terminal (Konsole), the same steps are:

```bash
leptron install ~/Downloads/my-game.apk     # prints the package name
leptron add-to-steam com.example.game       # with Steam exited
```

`add-to-steam` takes `--name "Title"`, `--dry-run` (works while Steam runs)
and, with several Steam accounts, `--userdata ~/.steam/root/userdata/<account ID>`;
without it the command lists the accounts and stops.

**Touch input**: in the game's controller layout enable
Controller Settings > Edit Layout > Default Action Set > Always-On Command >
System > **Touchscreen Native Support**. Without it, the Deck's touchscreen
does not reach Android.

Controllers present at launch are passed to Android. Live controller hotplug is
experimental (`--hotplug`) and exposes all host input devices to the container.

## What the installer asks

Run from a terminal, the installer asks what the command line has not already
decided. It shows the real paths it will use:

1. **Where to install a new tool:**
   - the **local user folder**, `~/.local/share/<directory>` (recommended); or
   - **Steam's compatibility tools folder**, `~/.steam/root/compatibilitytools.d/<directory>`.

   Steam finds the tool either way. Without a usable Steam the question is
   skipped and the tool goes in the local user folder.
   If this tool is already installed, the installer offers to update it where
   it is, keeping its location, Steam shortcuts and game data.
There is no default tool. Each game is given its Lepton compatibility tool
when you install the game: the only one installed, or the one you choose
(`leptron install` asks; Install Game shows a list). A game keeps that tool,
so installing another tool never changes what your games run on.

At the end the installer shows a summary:
- the tool ID, version, directory and Android build (user or userdebug);
- the ARM64 translator and the optional parts (Google Play services, Widevine);
- its Steam registration, and whether Steam needs restarting to show it;
- the commands to install and run applications.

The same choices as options:

| Question | Options |
|---|---|
| Location | `--local`, `--steam-compat` (also `--replace`, `--into`, `--new`, which keep or decide the location) |
| Everything | `--non-interactive`: ask nothing |

Nothing is asked without a terminal. A script that names no option behaves
as before:
- a new tool goes to the local user folder;
- obsolete dispatcher registrations are retired automatically.

## Installing into Steam's compatibility-tool folder (optional)

By default Lepton installs into `~/.local/share/<install directory>` and
registers itself with a small file,
`~/.steam/root/compatibilitytools.d/<tool id>.vdf`. With `--steam-compat` (or
by choosing **Steam's compatibility-tool folder** in the installer window or
the release manager), it changes the installation location. Both destinations
use the same self-contained compatibility tool layout, like a manually
installed GE-Proton:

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
once. Lepton stops with an explanation, and changes nothing, when:
- `~/.steam/root` and `~/.local/share/Steam` are two **different** Steam
  folders: remove the unused one, or name the right one with
  `LEPTON_STEAM_ROOT=/path/to/Steam` for the installer and
  `lepton-manage-installs`;
- the folder is owned by another user, writable by everyone, or a link to a
  folder outside your home that does not look like Steam;
- only Flatpak Steam is installed (it is not supported);
- there is no Steam at all (Lepton never creates a Steam folder; start Steam
  once first).

**Updating and repairing** (release manager, `--replace` or `--into`) keep an
install where it is: a self-contained install is updated inside Steam's folder,
a `~/.local/share` install stays there. Its tool ID, Steam shortcuts and game
data are kept, and Steam shows the new version's name after a restart. A kept
backup (`--keep-previous`) of a self-contained install has its registration
disabled, so Steam never sees the tool twice.

**Moving** an install from `~/.local/share` into Steam's folder is explicit:

```bash
bash lepton-x86_64-VERSION.install.sh --steam-compat --into TOOL_ID   # or --replace
```

It keeps the tool ID (so game shortcuts keep working), moves saved app profiles
(such as a Google sign-in) into the new copy, removes the old standalone
registration and updates `~/.config/lepton-x86_64/<tool id>.env`, `leptron`
and the menu entries' tools. The old copy stays as
`~/.local/share/<directory>.previous-<date>` until the move has succeeded; if
anything fails, the old copy and its registration are put back.

**Uninstalling** works the same for both: **Leptron: Manage Installs** or
`~/.local/share/lepton-commands/lepton-manage-installs --remove TOOL_ID --execute`
removes the folder with its
registration (and, for `~/.local/share` installs, the standalone `.vdf`).
If two installs ever register the same tool ID, Lepton lists both as
**DUPLICATE TOOL ID**, refuses to replace either, and removes one only when you
name it by its folder. Restart Steam afterwards.

## Several installs side by side, replacing and removing

Each bundle ID installs as its own Steam tool (`lepton_x86_64_<bundle-id>`, or
`lepton_gapps_<bundle-id>` with Google apps), so an older install such as
`~/.local/share/lepton-x86_64-dev` is left alone unless you choose to replace it.
New Steam shortcuts use the most recently installed one; pick another with
`leptron add-to-steam PACKAGE --tool-id <tool id>`.

**Replacing** an install keeps its tool ID and directory, so the games already
added for it keep working; Steam shows the new bundle's name after a restart.
Saved app profiles (for example a Google sign-in) are moved into the new copy,
so nothing is lost; the removal list shows profile counts.

**Removing**: double-tap **Leptron: Manage Installs** and tick what to delete.
It lists every Lepton install in either folder (including older manual ones
registered with Steam), leftover `.previous-*` backups and unregistered Lepton
folders, with the number of Steam shortcuts using each. It never lists or
removes other compatibility tools such as Proton or GE-Proton. In a terminal:

```bash
~/.local/share/lepton-commands/lepton-manage-installs --list
~/.local/share/lepton-commands/lepton-manage-installs --remove TOOL_ID            # shows what would happen
~/.local/share/lepton-commands/lepton-manage-installs --remove TOOL_ID --execute
```

An install that is running a game or test is never replaced or removed. If the
default install is removed, the newest remaining one becomes the default. Steam
shortcuts that used a removed tool stay in Steam; delete them there or select
another compatibility tool for them. The downloaded archives in
`~/Downloads/lepton-deck-bundles/` are not touched; delete them in Dolphin when
no longer needed.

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

The **Google Play (Lepton)** shortcut (GApps installs) works the same way.
Its profile holds every game installed through the Play Store, their saves and
the Google sign-in. Its AppID stays the same across Lepton updates, so the
profile is reused whenever the runtime fingerprint matches. Otherwise the
profile is refused and preserved, never migrated or reset automatically
([details](GAPPS.md#saved-data-and-separate-profiles)).

### Resetting a game's data

There are two ways to start a game afresh. Both delete the same things.

- **In Desktop Mode:** use **Leptron: Manage Games** or `leptron profiles
  reset` ([below](#removing-games-android-data-and-the-library)). It shows
  what will be deleted before it asks.
- **From Steam, in Gaming Mode or Desktop Mode:** quit the game, then add
  `LEPTON_RESET_APP_DATA=true %command%` to its launch options
  (**Properties > General**). Launch it once, and **remove the option
  again**. This works for Android Library games, older APK shortcuts and
  Google Play.

Resetting deletes the game's Android data: the installed copy, saves,
sign-ins, settings and its folder in Android's shared storage
(`Android/data`, `Android/obb`). It keeps your files in the game's shared
storage (Documents, Download…), the game's APK and split APKs in the Android
Library, its OBB files, Container Storage, the Steam shortcut and its
artwork, and the data of other games. The next launch installs the game again
from the library. For Google Play, the reset deletes every game installed
from the Play Store, their saves and the Google sign-in.

**If you leave the option in place,** every launch deletes the game's data
again. After each reset, a message appears when the game closes, reminding
you to remove the option. Saves made in that session are lost at the next
launch until you remove it.

The reset never runs while the game is running or while anything is mounted
in its data folder. It also never runs while Leptron is changing the Android
Library, or while the library's drive is disconnected. It never runs under
`leptron apply` either. In each of these cases nothing is deleted and the
launch stops with a message. A folder where Lepton finds a link or Proton
files is never reset. `LEPTON_KEEP_APP_DATA=false` is ignored with a
warning: inherited launch options cannot authorise deletion. `cleanup_all`
stops and removes containers and keeps profiles. The separate Deck
clean-slate utility is an explicitly confirmed destructive administrative
action; do not use it for persistence tests.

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

Start with [the Android Library quick start](README.md#manage-sideloaded-apps-with-android-library)
in Konsole (Desktop Mode) or a Fedora terminal. It needs nothing beyond the
Lepton bundle: no Java and no Android SDK.

**Where things are.** The library location is remembered in
`~/.config/lepton-x86_64/android-library.json`. Keep the drive mounted at
the same path; Steam shortcuts point to the APK inside it. Choose a location
outside Steam's library folders and Lepton's profile folders. The library
holds the APKs, OBB files, per-app settings and each app's one Android
profile, in `compatdata/<package>`. Steam shortcuts, the desktop menu and
`leptron run` all use that profile; another `--data-root` is refused for a
Library app. Older data, in Steam's `steamapps/compatdata/<AppID>` or in
`~/.local/share/lepton-compat-data/<package>`, is kept where it is. When the
Library's profile is still empty, a launch asks, in Gaming Mode too, whether
to copy the older data into it. After the copy the launch ends; start the
game again. Data made before v0.5.0 cannot be used or copied: the launch
says so, and choosing the Lepton tool that made it keeps it playable. From a
terminal, `leptron profiles import` does the same, and `--keep library`
keeps the Library's when both have data. Nothing is moved or merged
silently.

**Library on an SD card.** The card must use a Linux filesystem: ext4, which
is what SteamOS's own Format SD card uses, or btrfs. A FAT32, exFAT or NTFS
card is refused, and nothing is created on it. The library goes in a folder
on the card, such as `/run/media/deck/MySDCard/Android_Library`, never in
the card's top folder. A library already at the top of a card keeps working,
and `leptron forget` still releases it; nothing is moved.

**SD card removed.** Library apps stop with a message naming the missing
library. Other Lepton games and Google Play keep working, without Container
Storage. Nothing is created at the card's mount point. Put the card back and
launch again. To stop using the library (for example, after moving it), run
`leptron forget`, then `leptron init --path NEW-LOCATION`.
No files are deleted, and a library that already exists at the new location
is used as it is.

**A refused update.** Android checks every update's signature and version.
If it refuses one, that launch stops with the reason, the installed version
and its data are unchanged, and the next launch plays it. `leptron
info PACKAGE` shows the refused update; `leptron discard PACKAGE`
removes it. Lepton never uninstalls an app or resets its data to get past a
refused update. An APK signed with a new key is accepted only with a valid
Android signing-key rotation.

**Interrupted updates.** If an update is interrupted (Stop during the
installation, power loss), the next launch checks what Android actually
installed and either records it or installs again. If the library's own
files were being replaced, the next launch finishes that, or run
`leptron recover PACKAGE`.

**Going back.** `leptron restore-apk PACKAGE --yes` makes the
previous library APK current again. It is kept after each accepted update.
Profiles that haven't installed the newer version yet stay on the restored
one. Profiles that already have the newer version keep it, because Android
doesn't downgrade apps. Rolling an installed app and its private data back
needs a backup of the profile made before the update.

**Games added before the Android Library.** Earlier versions of Leptron:
Install Game (and `lepton-add-game FILE.apk`) made Steam shortcuts that point
straight to the downloaded file. Those shortcuts keep working with their
saves, launching from that file; Lepton never deletes or moves them, their
files or their data. They are not managed by the library, and Lepton no longer
creates new ones. To bring such a game into the library, install the file
again (Install Game, or `leptron install` and `leptron add-to-steam`): it gets
a new shortcut and a new Android profile, separate from the old shortcut's
saves, because a profile can't yet be converted safely. Remove the old
shortcut in Steam once you no longer need it. A profile created by the
library can't be launched from a copy of the APK outside it, and Lepton says
so instead of changing it.

**Steam and standalone launches.** Adding a game to Steam (Install Game, or
`leptron add-to-steam`) and playing it without Steam (`leptron run`) are two
alternatives; neither needs the other. They use the same library APK but
separate Android profiles: Steam's `steamapps/compatdata/<AppID>` and the
library's `compatdata/<package>`. Their saves, settings, installed app data
and Google sign-ins are separate, and adding a game you played with `leptron
run` to Steam starts a new profile rather than moving or sharing the old one.
An update made in the library reaches each profile on its next launch. Both
show in **Leptron: Manage Games** and `leptron profiles list`.

## Removing games, Android data and the library

You never need to delete anything in Steam's `compatdata` by hand. Open
**Leptron: Manage Games** (desktop or Games menu) and choose one of its
three pages:

- **Installed games.** Each library game, with its version, where it is
  installed and the space it uses. Tap a game to view its details, reset its
  data, remove one of its profiles, remove its Steam shortcut, uninstall it
  (keeping its saves) or remove it completely.
- **Android profiles.** Every Lepton Android profile: library games (from
  Steam or `leptron run`), APK shortcuts made before the library, games
  set up with earlier Lepton releases, Steam games, and the shared Google
  Play profile, which is clearly marked. Tap one to open its folder in the
  file manager, see its details, or reset or delete it. **Delete several
  profiles…** lets you tick many at once and confirm them together, for
  example the leftovers of games you tested with earlier versions. "Find
  and clean orphaned profiles" appears when there are any.
- **Android Library.** Its location and the space used by games and
  Container Storage. You can open the folder, clean up orphaned profiles,
  reset or remove the library, forget it, or choose a new location.

Before deleting anything, it shows what will be deleted, what will be kept
and how much space is freed, and it asks. If anything changed in the
meantime, it shows the new list instead. When Steam shortcuts change, it
asks you to exit Steam, and it never closes or starts Steam itself.

### What each choice does

| Choice | Command | Deletes | Keeps |
| --- | --- | --- | --- |
| **Reset game data** | `leptron profiles reset ID` | The installed app and its Android data: saves, sign-ins, settings | The Steam shortcut, the library APK, your files in the profile's shared storage (Documents, Download…). The next launch installs the game again |
| **Remove profile** | `leptron profiles remove ID` | The whole Android profile and its folder | The Steam shortcut (launching it starts a new, empty profile) and the library APK |
| **Remove Steam shortcut** | `leptron remove-from-steam PACKAGE` | The game's Steam shortcuts | The game and its saves |
| **Uninstall** | `leptron uninstall PACKAGE --remove-shortcuts` | The library files (APK, OBB files, staged and previous versions) and the Steam shortcuts | The Android profiles (saves). They then show as orphaned |
| **Remove completely** | `leptron uninstall PACKAGE --purge` | All of the above, every Android profile of the game, and its Steam artwork | Container Storage |
| **Clean orphaned profiles** | `leptron profiles clean` | Profiles whose Steam shortcut was deleted or whose game was uninstalled | Google Play, Steam games, profiles of a library whose drive is not connected, and anything not certainly Lepton's |
| **Forget library** | `leptron forget` | Nothing: Leptron stops using the library | All files |
| **Reset library** | `leptron library reset` | Every game, with its profiles and shortcuts | The empty library, ready for new games, and Container Storage |
| **Remove library** | `leptron library remove` | As reset, then the library's marker and setting | Container Storage, and every file at its location that is not the library's |

`leptron uninstall PACKAGE` with no options still deletes only the library
files and refuses while a Steam shortcut uses them, as before. Container
Storage may hold your own files, so it is deleted only when you choose
**Delete it too** in Manage Games, or add `--delete-container-storage`.

In a terminal, add `--dry-run` to any of these commands to see the list
without changing anything. Without `--yes`, the command asks before going
ahead. `leptron profiles list` shows the profile IDs; profiles of a Steam
shortcut are `steam-<AppID>`, and those of `leptron run` are
`standalone-<package>`, with a short suffix when the same package has
profiles in more than one place (two libraries, or the library and the old
location). Profiles of a library on a removed SD card are not listed and are
never changed.

### Safety

- A running game's profile is never changed. Neither is any profile while a
  game is starting, while something is mounted inside it, or while Lepton
  cannot ask Podman. Quit the game and try again.
- Folders are recognised by what Lepton writes in them, including the
  layout of earlier Lepton releases. A folder Lepton can't be sure about is
  marked **needs your check**, with the reasons. It is never deleted
  automatically. You can open it, check it, then choose **Delete it
  anyway**: after a warning and the usual list, only the folders Lepton
  creates in it are deleted.
- A folder marked **NOT SAFE TO DELETE** holds Proton files, a link where
  Lepton keeps a folder, or can't be read. Nothing in it is ever deleted,
  not even with "Delete it anyway". Manage Games shows why and can open it.
  Proton prefixes and Steam's other `compatdata` folders are never touched.
  Files you put inside a profile folder are kept, and so is the folder.
- If a profile is "in use" because something is still mounted in it after a
  crash, Manage Games removes the game's stopped Android container first,
  and deletes nothing if the mount remains. Restarting the Deck clears
  leftover mounts.
- A library or Steam library on a disconnected SD card is never treated as
  gone. Its games and profiles are kept until the card is back. An empty
  mount point is never taken for the library.
- The shared Google Play profile is never cleaned automatically. Deleting it
  needs an extra confirmation (`--shared`), because it holds every game
  installed from Google Play and your Google sign-in.
- Steam shortcuts are changed only while Steam is closed. The previous
  `shortcuts.vdf` is kept next to it as `shortcuts.vdf.leptron-backup`.
- If a removal is interrupted (power loss, for example), the profile shows
  "removal interrupted". Running the same command again, or **Clean orphaned
  profiles**, finishes it.

### Recovering from a library at the top of an SD card

Earlier versions allowed an Android Library directly at the top of a card,
for example `/run/media/deck/MySDCard`. New libraries can't be made there
any more, but an existing one keeps working. To remove it and start again
without touching the card's Steam games or other files:

1. Quit all games.
2. Open **Leptron: Manage Games** > **Android Library** > **Remove the
   library**, and keep Container Storage unless you are sure it holds
   nothing you need.
3. Check the list it shows. The games, their profiles and shortcuts, and the
   library marker go. The card's `steamapps` folder and anything else that
   isn't the library's are listed under "Will keep". Confirm, after exiting
   Steam if it asks.
4. Choose **Choose a new library location**, or run `leptron init --path
   "/run/media/deck/MySDCard/Android_Library"`, then install the games
   again with **Leptron: Install Game**.

The same in Konsole:

```bash
leptron library remove --dry-run      # what goes and what stays
leptron library remove                # asks, then removes it
leptron init --path "/run/media/deck/MySDCard/Android_Library"
```

If you already used `leptron forget` on that library, name it:
`leptron library remove --path /run/media/deck/MySDCard`. The top folder of
the card itself is never removed.

## Starting again from a clean slate

To remove every Lepton install and trace from a Deck, run from the build
computer (SSH as in step 2; Steam may stay open, no game may be running):

```bash
bash image-14/scripts/deck-clean-slate.sh --deck-ip 192.168.1.50 --check     # list
bash image-14/scripts/deck-clean-slate.sh --deck-ip 192.168.1.50 --execute   # remove
```

It removes installs, backups, Steam tool registrations, settings, command links,
menu/desktop icons, downloaded bundles and stopped Lepton containers. Android app
data (game saves) is kept unless you add `--game-data`. That option recognises
game data as `leptron profiles` does, deletes only the folders Lepton creates,
and lists look-alikes that it keeps. To remove only games and their data, use
[Leptron: Manage Games](#removing-games-android-data-and-the-library)
instead. Delete the game shortcuts
in Steam yourself and restart Steam afterwards. On the Deck itself, use `--local`
instead of `--deck-ip`.

Closing a direct Wayland game window requests Android task removal and launcher
teardown when the image contains patch 0012. It does not guarantee the game saved
its progress. A launcher-only update cannot add that Android fix to an old image.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Installer: no supported GPU, or missing Intel driver | AMD RADV is the established path. Intel Gen9+ needs an Intel-enabled bundle; check for `vendor/lib64/hw/vulkan.intel.so`. Unsupported hardware can try `--allow-non-amd` with `LEPTON_FORCE_SOFTWARE=true`. |
| GPU check reports SwiftShader | `LEPTON_FORCE_SOFTWARE` is set, or `/dev/dri` is not accessible to your user. |
| Game shows no touch input | Touchscreen Native Support (step 5). |
| Game won't start; Lepton says it can't start with this tool | Its data came from another Lepton tool or Android build: select the tool the message names, or reset the game's data (see [Resetting a game's data](#resetting-a-games-data)). |
| Desktop Mode: game too large, or fullscreen when it shouldn't be | Remove `LEPTON_DESKTOP_FULLSCREEN` / `LEPTON_RESOLUTION` from the launch options. Alt+F4 closes a fullscreen game. |
| Lepton missing in Steam's compatibility list | Restart Steam after installing. |
| Logs | `~/.steam/steam/logs/lepton-*.log`; GPU-check logs are listed at the end of its output. |

## Maintenance tool selection

Bash and general desktop utilities follow the latest valid base version, using
semantic version ordering. Custom GApps/NDK installations do not replace it.
Manage Installs refreshes these links and safely handles older manager versions.
New games use the latest base automatically in base-only environments; mixed
runtime variants show a chooser. Scripts can explicitly use `--tool-id`.
Existing Steam assignments stay unchanged. See [management](MAINTENANCE.md).

### Game management and completion

Use **Leptron: Manage Games** for Steam/application-menu launchers, selected app-data
reset and uninstall with or without app data. Retained data has a separate recovery
page; removing a launcher keeps its app data. CLI completion supports Bash, Zsh and
Fish and is installed in user directories without editing shell startup files.
Bash needs bash-completion (or manual sourcing); Zsh may need the installed directory
added to `fpath` before `compinit -i`, which skips insecure completion directories.
Completion includes APK/APKM/XAPK paths and follows the current management CLI;
per-game runtime choices do not pin the management CLI. See the [game-management and completion guide](compat_tool/android-library.md#game-management-and-app-data-v041).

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
`leptron shortcuts set-tool APPID --tool-id TOOL_ID --yes` also changes just the
compatibility assignment, retaining a backup of Steam's config.

Steam's explicit choice is validated against the authoritative profile at
`Android_Library/compatdata/PACKAGE`. A compatible choice is recorded for later
menu and `leptron run` launches. Existing Steam data must first be imported with
`leptron profiles import PACKAGE --from steam`; conflicting profiles require an
explicit choice. Import preserves the source. A disconnected Library stops launch.

A runtime mismatch stops before Android starts. A desktop dialog offers the migration
procedure (`leptron migrate PACKAGE --runtime TOOL_ID`), including its assessment,
warnings and confirmation. Migration retains a backup and validates the new
runtime; incompatible migrations refuse without changing the profile. v0.4.3
import/migration remains supported; v0.5.0 is the launcher baseline.

There is no default application runtime. One eligible installed tool can be
assigned automatically; with several tools or a missing assignment's tool, choose
one. Management utilities' internal tool choice never sets an app's runtime.

See the [investigation and architecture record](compat_tool/steam-tool-investigation.md)
for registration IDs, failure conditions and preserved functionality.
