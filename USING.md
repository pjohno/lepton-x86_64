# Using Lepton x86_64

Requirements, launch options, what works and known limitations of the Lepton
x86_64 compatibility tool. To install, update and manage Android apps, and to
add them to Steam, use [Leptron](https://github.com/pjohno/leptron).

## What you need

- A **Steam Deck** running SteamOS, signed in to Steam at least once.
- About **3 GiB free** in your home directory.
- An **internet connection** while installing. The installer downloads Google's
  `adb` tool directly from Google; it is not shipped in the bundle.
- The **Android games** you want to play, as `.apk` files or split-APK bundles
  (`.apkm`).

**Desktop PCs** with a **Wayland** desktop can install Lepton too. On Fedora
GNOME and KDE Plasma, games run full screen with mouse and keyboard input.
Lepton's tools need the system's **Python 3.9 or newer** (SteamOS 3 already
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

## Launch options

Games need no launch options. These optional ones go in the shortcut's
Properties > Launch Options, followed by `%command%`:

| Option | Effect |
| --- | --- |
| `LEPTON_RESET_APP_DATA=true` | Start the game afresh: permanently delete its Android data (installed copy, saves, sign-ins, settings) when it launches, in Gaming Mode or Desktop Mode, Android Library games included. The library APK, Steam shortcut, artwork and your shared files are kept. **Remove the option after one launch**: while it is set, every launch resets the game again ([details](INSTALL-STEAM-DECK.md#resetting-a-games-data)) |
| `LEPTON_SHARED_FOLDERS=Pictures` | Share host folders with the game's Android shared storage; none are shared unless named. Each is read-only unless it ends in `:rw`. `Documents`, `Downloads`, `Videos`, `Music` and `Pictures` appear as `Shared` inside Android's own folder (`Pictures/Shared`); `Books` is `~/Books`, `"Films=/run/media/deck/SD/Films"` any folder. Android indexes shared files for gallery and music apps at each launch, so share what the game needs rather than a whole collection ([details](compat_tool/configuration.md#shared-folders)) |
| `LEPTON_GAMEPAD_HOTPLUG=true` | Experimental: connect and disconnect controllers while the game runs; on by default in TV bundles (see [limitations](#known-limitations)) |
| `LEPTON_MEDIA_CONTROLS=true` | Let the desktop's media keys (Play/Pause, Next, Previous, Stop) and media player controls reach the app playing in Android. KDE and GNOME keep those keys for media players, so apps don't see them otherwise. On by default in TV bundles ([details](compat_tool/configuration.md)) |
| `LEPTON_VR=on`, `LEPTON_VR=off` | Experimental: connect an app to SteamVR, or never do so. Without it, Lepton connects apps that say they are for VR ([VR games](#vr-games-experimental)) |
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
- Android TV apps, with the separate Android TV Runtime (`lepton-tv-x86_64`), used
  with a controller or keyboard.
- ARM64-only games, through the included Leptronator translator, with
  OpenGL ES and Vulkan graphics.
- Optional, in bundles you build yourself: Google Play services and
  Widevine L3 DRM support ([GAPPS.md](GAPPS.md)).

Widevine provisioning and decryption support do not guarantee application playback
compatibility; decoder, video output and service restrictions still apply.

Compatibility varies from game to game: see the [tested games](GAMES.md).

**Online games with anti-cheat can ban your account.** Such games may suspend
accounts used on emulators or containers. Lepton x86_64 does not test or support
them; if you try one, use an account you can afford to lose
([details](GAMES.md)).

## VR games (experimental)

Android VR games can run through SteamVR on a Linux PC, with head tracking and
controllers. Lepton recognises an app made for VR and connects it.

**You need:**
- SteamVR running, with the headset connected, before you start the game.
- For games that sign in to Steam: Valve's Android Steam libraries. They come
  with a Steam Frame, not with Steam on a PC, and Lepton does not include them.
  Copy the `androidarm64` folder from your own Steam Frame's Steam folder into
  Steam's folder on the PC (usually `~/.local/share/Steam`). Without them, such
  a game may show a black or wrong picture.

**Limits:**
- Tested on one Fedora PC with an AMD graphics card and a Steam Frame. Other
  headsets, graphics cards and the Steam Deck have not been tested.
- Only games that draw with Vulkan work. OpenGL ES games do not.
- Passthrough, foveated rendering and depth layers are not supported.
- Some surfaces in one tested game were bright pink.

If a game does not appear in the headset, the bridge's log is
`$XDG_RUNTIME_DIR/lepton-openxr/<launch>/bridge.log`. `LEPTON_VR=off %command%`
starts a game without VR.

## Known limitations

- **Release bundles have no Google Play services.** Games that need them
  need a [GApps bundle](GAPPS.md) you build yourself. ARM64 translation
  (Leptronator) is included; compatibility varies from game to game.
- **Desktop input:** Desktop Mode defaults to touch mode 1 (mouse and
  single-touch emulation). Native multitouch needs mode 4, which has a known
  mouse-motion issue.
- **Controller hotplug** (`LEPTON_GAMEPAD_HOTPLUG=true`) gives Android read
  access to *all* the computer's input devices, not just controllers. Leave it
  off unless you need it. A Library app can save it, and hardware video
  decoding, from Leptron's Launcher; a launch option you set wins.
- **Desktops other than GNOME and KDE Plasma on Wayland** are untested; X11
  is not supported. With several monitors or
  fractional scaling, Android may get the wrong screen size; set
  `LEPTON_RESOLUTION`.
- **Android data belongs to one Android runtime.** A game's data records the
  Android image and sysbake that created it (its runtime fingerprint). A
  Lepton tool with a different runtime refuses to start the game and keeps
  the data; select the tool that created it, or reset the game's data
  ([details](INSTALL-STEAM-DECK.md#game-data-between-launches)).
- **Hardware video decoding** (`LEPTON_VIDEO_HWACCEL=true`) is experimental
  and tested with VLC and Fossify Gallery; HDR is shown as SDR. Games that
  draw their videos themselves (Unity games such as Outsmarted) can show a
  green bar along the video's right or bottom edge while it is on, which it
  is by default in TV bundles. With hardware decoding off, the video fills
  the screen.
- **Media keys in Gaming Mode:** a keyboard's Play/Pause key does nothing;
  Next and Previous work. The key is lost in the nested Gamescope before it
  reaches Android. Use the controller or the app's on-screen controls. In
  Desktop Mode, media keys work with `LEPTON_MEDIA_CONTROLS=true`. VLC
  ignores Next and Previous from media keys; its on-screen buttons work.
- **Clipboard** (v0.5.0 images): text only, and only on direct Wayland
  desktops, not through Gamescope (Steam Deck). Text copied before a game starts
  may need copying again. Text an app marks as sensitive stays in Android;
  other Android text reaches the shared desktop clipboard.
  `LEPTON_CLIPBOARD_SHARING=false` turns synchronisation off
  ([details](compat_tool/LOCAL-DESKTOP.md#clipboard)).
