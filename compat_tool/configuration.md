# Environment variables

* `LEPTON_VR=auto` (default) connects apps whose manifest declares VR to the PC's SteamVR. `on` does so for any app, `off` for none. The bridge's log is `$XDG_RUNTIME_DIR/lepton-openxr/<launch>/bridge.log`.
* `LEPTON_NDK_COMPAT=auto` (default) automatically enables the CPU/timer shim for the reviewed Google API 34 r14 NDK bridge. Other rootfs versions are left unchanged. Use `false` for comparisons; `true` requires a supported bridge. New NDK deployments and bundles include the compiled shim. See [NDK compatibility](liblepton/ndk_auxv/README.md).

* `LEPTON_DESKTOP_TOUCH_MODE` selects nested Desktop Mode's Gamescope touch mode: `0` hover (pointer-only compatibility), `1` touch as left mouse click (default: mouse and single-touch emulation, no native multitouch), or `4` native touch passthrough (known mouse-motion issue). Only `0`, `1` and `4` are accepted; invalid or empty values stop launch. Gaming Mode ignores this setting. The selected mode is logged. See [Desktop Mode](../INSTALL-STEAM-DECK.md#desktop-mode-and-gaming-mode).
* `LEPTON_GAMING_TOUCH_MODE` selects Gaming Mode's Gamescope touch mode: `0`, `1` or `4`, for the whole launch. Without it the mode is automatic: native multitouch passthrough (`4`) on the built-in screen, left-click (`1`) on an external display (where mode 4 would drop all mouse input), switching live on docking and undocking. Invalid or empty values stop launch. Desktop Mode (including direct Wayland) ignores this setting. The selected mode is logged. Set either override per game through Steam Launch Options, e.g. `LEPTON_GAMING_TOUCH_MODE=1 %command%`. See [touch-mode test results](../INSTALL-STEAM-DECK.md#gaming-mode-touch-experiments).
* `LEPTON_LOCAL_FULLSCREEN=0` requests the original maximized/windowed direct path for a local-desktop installation. The default is `1` (native fullscreen); only `0` and `1` are accepted. This requires the Phase 2 hwcomposer component and does not change normal Deck geometry.
* `LEPTON_LOCAL_USE_GAMESCOPE=1` selects the windowed Gamescope fallback for an installed `local-desktop` tool. Local installs otherwise use direct Wayland by default. The profile is installation-specific data in `compat_tool/install-profile`, not a global environment setting. See [local desktop routing](LOCAL-DESKTOP.md).
* `LEPTON_DESKTOP_DIRECT=1` remains an experimental opt-in to bypass nested Gamescope on the desktop. The desktop touch-mode setting is ignored on this path.

* ```LEPTON_KEEP_CONTEXT=true``` to keep a context after the container has exited, debug option.
* ```LEPTON_STRACE=true``` to strace the application launched by the container.
* ```LEPTON_DEBUG_LAUNCH=true``` to wait e.g. for gdb before continuing execution after forking, but before launching the app.
* `LEPTON_ADB_PORT`, `LEPTON_GDB_PORT` and `LEPTON_LLDB_PORT` choose the ports for adb, gdb and lldb. By default they are 45555, 41337 and 42337 (plus one for each further running instance), reachable from this computer only (127.0.0.1). With automatic port forwarding they must stay above 32767: lower ports are forwarded to every network interface, so a lower port stops the launch.
* `LEPTON_DEBUG_PORTS_EXPOSURE=lan` makes adb, gdb and lldb reachable from the network on the old ports 5555, 1337 and 2337. adbd in the container has root access to the game's files and the Steam folders the container mounts. Images with `ro.adb.secure=1` accept only the keys described in [Debugging](debugging.md); gdb and lldb have no authentication. Use it only on a trusted network. The default is `loopback`.
* `LEPTON_ADB_MDNS=true` advertises the adb port over mDNS (`_adb._tcp`) so that an adb server with mDNS auto-connect finds the instance. It is off by default and takes effect only with `LEPTON_DEBUG_PORTS_EXPOSURE=lan`.
* `LEPTON_CLIPBOARD_SHARING=false` turns off text sharing between Android and the desktop clipboard in both directions; Android keeps its own clipboard. The default is `true`; other values stop the launch. Text that an app marks as sensitive is never sent to the desktop. See [Clipboard](LOCAL-DESKTOP.md#clipboard).
* `LEPTON_PORTRAIT_ASPECT` sets the shape of a portrait-only game's window. Android 14 images keep the screen in landscape and show such games in a 3:4 window with black bars at the sides; a game that turns itself to landscape (in its own settings, for example) fills the screen without bars. Give a shape as `W:H` in either order (`16:9` and `9:16` are the same narrow window), or a number above 1 for long side over short side; `screen` makes the window as tall as the screen and as narrow as the screen's shape gives (very narrow on an ultrawide monitor). Leave it unset for 3:4. Other values stop the launch. Set it per game through Steam Launch Options, e.g. `LEPTON_PORTRAIT_ASPECT=16:9 %command%`, or in front of `leptron run` (`LEPTON_PORTRAIT_ASPECT=16:9 leptron run com.example.game`).
* `LEPTON_STEAM_MOUNTS=rw` makes the Steam client folder and Steam library folders writable inside Android again. By default they are read-only: Android installs APKs from them but every Android process runs as root in the container, and these folders hold programs the host runs (Steam, other games, Proton prefixes). The game's own external storage stays writable either way. Use `rw` only to diagnose a game that fails because of this; other values stop the launch.
* `LEPTON_KERNEL_TRACING=true` mounts the host's debugfs and tracefs (`/sys/kernel/debug`, `/sys/kernel/tracing`) into the container for kernel tracing with [perfetto](perfetto.md). They are mounted by default only in SteamOS devkit mode, which also starts perfetto's probes.
* ```WAYLAND_DISPLAY``` wayland display socket, used only in 2D app mode.
* ```XDG_RUNTIME_DIR``` used to determine the pulseaudio socket and the per-user launcher lock.
* ```ENABLE_VULKAN_VALIDATION_LAYER```, ```ENABLE_VULKAN_FDM_INJECTION_LAYER```, ```ENABLE_VULKAN_GFXRECONSTRUCT_LAYER```, ```ENABLE_VULKAN_RPO_LAYER```, ```ENABLE_VULKAN_RENDERDOC_CAPTURE``` can be used to enable the corresponding vulkan layers.  ```ENABLE_VULKAN_VALIDATION_LAYER_LATE``` will perform validation on the application and any other enabled layers, as opposed to only the output from the application itself.
* ```LEPTON_GFXRECON_*``` envvars are translated to their corresponding ```debug.gfxrecon.*``` Android system properties when the gfxreconstruct layer is enabled. Unprefixed ```GFXRECON_*``` envvars are not considered.
* ```VK_INSTANCE_LAYERS``` can be a colon separated list containing vulkan layer names which should be enabled.
* `LEPTON_FORCE_SOFTWARE=true` selects slow software rendering (SwiftShader), including on unsupported GPUs; the default uses hardware graphics.
* `LEPTON_VULKAN_DRIVER=radeon|intel` overrides AMD-first, then Intel selection. The matching render node and image Vulkan HAL must exist. Intel Gen9+ ANV/Iris is experimental; older bundles may contain only AMD.
* `LEPTON_SKIP_GPU_CHECK=true` bypasses host GPU validation for diagnostics; it does not add a driver or make unsupported hardware compatible. Leave unset for safe validation.
* `LEPTON_CODEC2` defaults to automatic selection on Android 14 x86_64: `blob` for software rendering, AMD images with patch 0013 or Intel images with patches 0013 and 0014, otherwise `heap` when the host DMA-BUF system heap is readable/writable, otherwise `off`. `false` disables Codec2; `true` forces experimental BLOB allocation and can crash older AMD allocators or fail on Intel images without patch 0014. Mode names are outputs, not values for this variable. Ordinary PCM game audio is independent; AVC/video output remains unresolved. See [media decoder selection](../GAPPS.md#media-decoder-selection).
* `LEPTON_VIDEO_HWACCEL=true` enables experimental hardware video decoding (VA-API) on Android 14 x86_64 images that contain the Codec2 FFmpeg service: FFmpeg's video decoders are ranked ahead of Android's software ones, and decode on the GPU gralloc uses. Off by default, except in TV bundles; refused under software rendering or with Codec2 off. Audio keeps Android's decoders. A Library app can also save it (Leptron's Launcher: **Hardware video decoding**); a launch option set here wins. See [video-vaapi.md](../image-14/docs/video-vaapi.md).
* `LEPTON_VIDEO_HWACCEL_OUTPUT=direct|copyback` (with `LEPTON_VIDEO_HWACCEL=true`) chooses how hardware-decoded frames reach Android: `direct` (default) has the GPU convert each frame straight into Android's buffer, which played 4K60 10-bit at full rate on the tested Intel, AMD and Steam Deck GPUs; `copyback` downloads and converts each frame on the CPU. Images without direct output use `copyback`, and the service switches a session to `copyback` by itself if direct output fails.
* `LEPTON_MEDIA_CONTROLS=true` offers the running app to the desktop as a media player (MPRIS, the D-Bus interface KDE, GNOME and SteamOS desktop mode use for media keys and player widgets). KDE and GNOME take the Play/Pause, Next, Previous and Stop keys for themselves and hand them only to such players, so without this option those keys never reach Android. Play/Pause, Next, Previous and Stop become Android media key presses; the title and playing or paused state come from Android's active media session. On by default in TV bundles, off otherwise; `false` turns it off. Needs PyGObject (`python3-gi`) and a session bus on the host, and says so in the launch log and does nothing when either is missing.
* `LEPTON_RESET_APP_DATA=true` permanently deletes the game's Android data (installed app, saves, sign-ins, settings, its `Android/` folder in shared storage) when it launches, then continues with a fresh profile: the same reset as `leptron reset APP --all`, for Android Library games too. Older data that would block the launch (Steam's own profile for the shortcut, the old `leptron run` folder) is deleted too. The library's files, the Steam shortcut and your other shared files are kept. Remove it after one launch: while it is set, every launch resets the game again, and a message when the game closes says so. It is refused, deleting nothing, while the game runs or its library is not available. See [Resetting a game's data](../INSTALL-STEAM-DECK.md#resetting-a-games-data).
* `LEPTON_SHARED_FOLDERS` chooses which host folders appear in the game's Android shared storage: none unless you name them; each read-only unless it ends in `:rw`. Documents, Downloads, Videos, Music and Pictures appear as `Shared` inside Android's own folder of that kind. See [Shared folders](#shared-folders).
* `LEPTON_DMA_HEAP_DEVICE` overrides `/dev/dma_heap/system` for diagnostics/tests. Automatic heap selection requires a readable/writable character device; leave unset normally.
* `LEPTON_PREFIX` supplies an external scratch directory. The launcher never owns or deletes a supplied prefix, including `/tmp/lepton-context.*`. Internally created prefixes always use `/tmp` regardless of `TMPDIR`; containers using the prefix or uncertain inspection/mount state prevent deletion. Persistent Android profiles are separate and retained by ordinary cleanup.
* ```LEPTON_LOCK_TIMEOUT``` maximum time in seconds to wait for the per-user `lepton.lock` (default 10). Initial acquisition and later re-acquisitions stop the command on failure; a timeout of 0 makes acquisition nonblocking. See [lock paths and launcher-only deployment](../FEDORA-DEBUGGING.md#per-user-launcher-lock).
* ```LEPTON_APP_LAUNCH_TIMEOUT``` maximum time to wait until an app is considered as failed to start.
* ```LEPTON_APP_INSTALL_TIMEOUT``` maximum time in seconds to wait for app installation. Defaults to 600.
* ```LEPTON_NO_PORT_FORWARDING``` disable automatic port forwarding. This is mostly a debugging/test option. Automatic forwarding covers ports 1-32767 that Android listens on (pasta `-t 1-32767,auto` and the same for UDP; plain `auto` covers every port from passt 2026_12). Lepton gives those two options to Podman in a file it writes for each launch, `$XDG_RUNTIME_DIR/lepton/pasta-auto-32767.conf`, through `CONTAINERS_CONF_OVERRIDE`; if you set `CONTAINERS_CONF_OVERRIDE` yourself, Lepton keeps yours, warns and forwards only the debug ports. The debug ports are still forwarded, on loopback only unless `LEPTON_DEBUG_PORTS_EXPOSURE=lan`; `LEPTON_NO_DEBUG_PORTS=true` drops them too.

* Various other environment variables like ```SteamAppId```, ```STEAM_COMPAT_DATA_PATH```, etc. are used to configure the launch of a game via steam.
* Even more environment variables like, ```EnableFrameEndMarkers```, ```DisableTimelineSemaphoreWait```, ```HTTP_PROXY``` etc. are passed through to the container/app.

# Shared folders

Android apps see shared storage as `/storage/emulated/0` (the "internal
storage" a file manager shows). It belongs to the game's Android profile:
Android's own `Documents`, `Download`, `Movies`, `Music`, `Pictures`, `DCIM`
and other folders are kept in the profile, like on a phone.

**Lepton shares none of your folders unless you ask.** `LEPTON_SHARED_FOLDERS`
chooses which host folders appear in shared storage, and each one is
**read-only unless you add `:rw`**. Put it in the shortcut's Properties >
Launch Options, before `%command%`, or use `leptron config` for a library
app.

Five of your folders can be shared by name. Each appears as a folder called
`Shared` inside Android's own folder of the same kind, so what apps save
there stays in the profile beside it:

| Name to give | Your folder | In Android |
| --- | --- | --- |
| `Documents` | Documents | `Documents/Shared` |
| `Downloads` (or `Download`) | Downloads | `Download/Shared` |
| `Videos` (or `Movies`) | Videos | `Movies/Shared` |
| `Music` | Music | `Music/Shared` |
| `Pictures` | Pictures | `Pictures/Shared` |

"Your folder" is the one your desktop uses, from `~/.config/user-dirs.dirs`
(the XDG user directories), so translated names such as `~/Musik` and
folders moved to another drive are used. Without that file, or a line in it,
Lepton uses `~/Documents`, `~/Downloads`, `~/Videos`, `~/Music` and
`~/Pictures`. Lepton never creates these folders. A folder set to your home
folder itself (which is how XDG turns a folder off) can't be shared.

Any other folder appears in shared storage under its own name.

| Value | What Android sees |
| --- | --- |
| *(unset)*, empty or `none` | None of your folders |
| `Pictures` | Your Pictures folder, read-only, as `Pictures/Shared` |
| `Pictures:rw` | The same, read-write |
| `"Music,Videos:rw"` | `Music/Shared` read-only, `Movies/Shared` read-write |
| `Books` or `"~/Books"` | `~/Books`, read-only, as `Books` |
| `"/run/media/deck/SD/Films"` | That folder, read-only, as `Films` |
| `"Library=/run/media/deck/SD/Books:rw"` | That folder, read-write, as `Library` |
| `"Music=/run/media/deck/SD/Music"` | That folder, read-only, as `Music/Shared` |
| `"Downloads,Books,/mnt/media/Films"` | `Download/Shared`, `Books` and `Films`, all read-only |

Examples, as Steam launch options:

```bash
LEPTON_SHARED_FOLDERS=Pictures %command%
LEPTON_SHARED_FOLDERS="Documents:rw,Pictures" %command%
LEPTON_SHARED_FOLDERS="Films=/run/media/deck/SD/Films" %command%
LEPTON_SHARED_FOLDERS=none %command%
```

and for a library app's saved settings, which apply from Leptron and from
Steam:

```bash
leptron config media com.example.game on                       # Music, Pictures and Videos, read-only
leptron config share com.example.game Books ~/Books            # read-only
leptron config share com.example.game Saves ~/Saves --writable
leptron config unshare com.example.game Saves
leptron config show com.example.game
```

Writing the value:

* Separate items with commas; spaces around them are ignored. Use quotes when
  a path has spaces; the spaces are part of the path. The five names may also
  be separated by spaces (`"Documents Videos"`), but paths always need
  commas. Paths cannot contain commas or `"`.
* End an item with `:rw` to let Android change, add and delete files in it.
  Without it (or with `:ro`) Android can open the files but not change them.
* A name alone that isn't one of the five (`Books`, `My Comics`) is that
  folder in your home. It must exist: if it doesn't, perhaps a misspelt
  name, the launch stops and says so. For a folder anywhere else, give its
  path.
* `~/` means your home folder. Lepton expands it itself, so it works inside
  quotes.
* Any folder you can open works: inside or outside your home folder, on an
  internal drive, a USB drive or an SD card (`/run/media/<user>/<drive>/...`),
  or under `/mnt`.
* Android's folder name must be a plain name: at most 64 characters, not
  starting with `.` or `-`, without `/ \ : * ? " < > |`. If a folder's own
  name doesn't fit, or two folders end in the same name, give one a name with
  `Name=/path`. Names are compared without regard to case, as Android does.
* `Android` can't be used: it holds app data and OBB files. One of the five
  names can be given to a path (`Music=/x`), which is then shared as
  `Music/Shared` in place of your Music folder; listing both (`Music,Music=/x`)
  is a mistake. Giving one of your folders by its path (`~/Downloads`) shares
  it under that folder's own name (`Downloads`), not inside `Download`.
* `none` with folders (`"none,Books"`) is the same as the folders alone.
* When a launch is stopped because of the setting, the popup lists each
  problem and the value that was used; nothing has been changed.

Earlier Lepton versions shared the five folders read-write by default. A
shortcut with no setting now shares nothing; add the folders you want, with
`:rw` where a game must write to them.

## What can't be shared

Lepton refuses, and checks again at every launch, after following the path
if it is a link:

* `/`, your whole home folder, and folders that hold it (`/home`,
  `/var/home`);
* folders that list whole drives (`/mnt`, `/media`, `/run/media`,
  `/run/media/<user>`); share a folder on the drive, or the drive itself
  (`/run/media/<user>/<drive>`);
* system folders: `/etc`, `/usr`, `/bin`, `/sbin`, `/lib*`, `/boot`, `/efi`,
  `/root`, `/proc`, `/sys`, `/dev`, `/run` (other than drives) and `/var`
  (other than `/var/home` and `/var/mnt`, used by Fedora Atomic and SteamOS-like
  systems);
* hidden folders in your home (`~/.ssh`, `~/.config`, `~/.local`, ...), which
  hold settings and keys, and through them Steam's own folders and Lepton's
  installation;
* folders that hold, or are inside, Lepton's own data: this game's Android
  profile (and so a Steam library folder holding its `compatdata`), the
  standalone (`leptron run`) profiles, and the Lepton tool itself;
* the same folder twice.

A path you give that is a symlink is followed to the real folder, which is
what is checked and mounted; it is named after the link. Links inside a
shared folder are not followed or mounted: inside Android they lead to the
container's own files, not your host's. Lepton never changes a shared
folder's permissions, owners, ACLs or SELinux labels. Android uses your own
user's access: if you can read and write a folder, so can the game, when it
is shared with `:rw`. A read-only folder is mounted read-only: Android, and
its media scanner, can't write to it.

Not a security boundary: this setting decides what appears in Android's
shared storage, nothing more. Lepton also mounts the Steam install and Steam
library folders, and the folder of a shortcut's APK and OBB files, so games
can be installed and load their data. Those mounts are not part of shared
storage, are not shown in Android's file manager, and are not changed by
`LEPTON_SHARED_FOLDERS`. So a file in a Steam library is still reachable
inside the container with sharing set to `none`, and a folder shared
read-only can still be written through such a mount if it is also inside
one.

## When the setting is checked and what happens

* The whole value is checked before anything changes. A mistake (an unknown
  name, a file instead of a folder, a folder you can't open, a clash of
  names, a folder that can't be shared) stops the launch with every problem
  listed. On the Deck this shows as a popup. Nothing is changed.
* A folder that doesn't exist at launch, such as one on a drive that isn't
  plugged in, doesn't stop the game; the log says so. Its place in Android
  stays, empty, and the files come back once the drive is.
* Removing a folder from the setting, or renaming it, removes Lepton's empty
  mount point for it at the next launch. The host folder and its files are
  not touched, and nor are Android's own folders and the files apps saved in
  them.
* If Android already has a folder with files where a shared folder goes (a
  `Shared` folder a game made while sharing was off, or a `Books` folder
  holding a game's files), the host folder isn't shared there: the launch
  continues, the log says so, and Android's files are kept. Move them out to
  share the host folder. An empty folder, or one holding only Android's
  `.thumbnails` markers, is used.
* A link or a file where a shared folder goes, which Lepton didn't make,
  stops the launch; nothing is changed.
* Repeated launches with the same setting change nothing.

## How it works

The profile's shared storage (`external/` in the profile) is mounted as
Android's `/data/media/0`, and each shared folder is mounted inside it, at
`Name/Shared` for the five folders and at `Name` for the others. Lepton keeps
the list of its mount points in `.lepton-shared-mounts` next to `external/`,
to remove them, if empty, when a folder is no longer shared. Android's
storage service serves shared storage to apps, with Android's own
permission checks, and its media scanner indexes it.

Profiles from earlier versions held links to `/lepton/shared/<Name>` or to
your folders; Lepton removes those links (never the folders behind them) at
the next launch, and Android's own empty folders take their place. Files in
the profile are not changed.

## Shared Android profiles

The setting belongs to the shortcut that starts Android, and applies to
everything installed in that profile: all apps in one Android share its
mounts. For the Play Store as a Library app, every game installed through it
sees the same folders. Launching the same profile with a
different setting changes the folders for every app in it.

## Media apps, file pickers and indexing

Gallery, music and video apps, and the "Images", "Audio", "Videos" and
"Recent" views of Android's file picker, use Android's media index
(MediaStore). Android scans shared storage, shared folders included, when it
starts, and adds what it finds to the index, with the right type for each
file. Apps that open files by path, and the file picker's folder view, don't
need the index.

The scan has a cost that follows the number of files shared, not their size
(measured on a desktop, with 20,000 and 60,000 small files):

* The first launch with a new or newly shared folder indexes every file:
  about 70 seconds for 20,000 files, during which the game starts more
  slowly (24 s instead of 9 s in the test).
* Later launches walk every file again but re-use what is already indexed:
  2 to 6 seconds for 20,000 to 60,000 unchanged files, plus a few seconds of
  slower start. New files are added in the same walk.
* The index takes about 1 KB of the profile per file (20 MB for 20,000
  files), and thumbnails apps ask for are kept in the profile too, in
  Android's own `.thumbnails` folders, never in a read-only shared folder.

Share the folders a game needs rather than a whole collection: a large photo
or music library shared with every game is scanned by every game.

# Marker files:
* ```lepton-show-flatscreen``` inside the application depot can be used to configure an application for 2D launch mode.

Environment variables of the form:
```LEPTON_ENV_VARNAME=value``` are passed through to the app as ```VARNAME=value```.
