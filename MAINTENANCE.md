# Maintaining Lepton Runtimes

Since v0.5.0, Lepton is a Runtime only: the Steam compatibility tool that runs
Android. Games, Libraries, App Profiles, Steam shortcuts, menu entries and
Runtime installation are managed with [Leptron](https://github.com/pjohno/leptron).
Its [command reference](https://github.com/pjohno/leptron/blob/main/docs/cli.md)
covers every task this page used to describe for the v0.4.x management tools
(`leptron tools`, `shortcuts`, `containers`, `config … tool`, Manage Games and
Manage Installs). Those tools are not part of Lepton any more.

| Task | With Leptron |
| --- | --- |
| List, install and remove Runtimes | `leptron runtime list`, `runtime install`, `runtime remove R`, or the Launcher's Runtimes page |
| Choose an app's Runtime | `leptron runtime use R --app APP`, or **▶ Play** with a Runtime selected |
| Change a Steam shortcut's Runtime | `leptron steam update APP --runtime R`, or **Properties > Compatibility** in Steam |
| Running games | `leptron session list`, `leptron stop APP` |
| Reset or remove an app's data | `leptron reset APP`, `leptron profile remove APP canonical` |
| Move an app to another Android image | `leptron profile migrate APP --runtime R` |

## Without Leptron

Every installed Runtime has its own interface, `TOOL_ROOT/lepton-runtime`
([reference](compat_tool/lepton-runtime.md)), and its installer's removal
tool, `TOOL_ROOT/compat_tool/tools/lepton-manage-installs`:

```bash
TOOL=~/.steam/root/compatibilitytools.d/<directory>
$TOOL/lepton-runtime describe                  # this Runtime's identity
$TOOL/lepton-runtime verify                    # is its Android image as installed?
$TOOL/lepton-runtime sessions                  # Lepton's containers
$TOOL/lepton-runtime stop SESSION              # graceful stop; app data is kept
$TOOL/compat_tool/tools/lepton-manage-installs --list
$TOOL/compat_tool/tools/lepton-manage-installs --remove TOOL_ID --execute
```

`LEPTON_RESET_APP_DATA=true %command%` in a game's Steam launch options resets
its Android data at the next launch
([details](INSTALL-STEAM-DECK.md#resetting-a-games-data)).

## What the Runtime guarantees

- Installing, replacing or removing a Runtime never reassigns a game and
  never changes an App Profile. A Runtime that a game, an App Profile or a
  running app still needs is not removed.
- A game's Android data stays with the Android image that made it. Another
  image refuses it with a message, and nothing is changed until you choose a
  migration, which always keeps a backup.
- A Library on a disconnected drive is never treated as empty or removed.
  Reconnect it first.
- Stopping a session lets the game save for a few seconds, asks Android to
  shut down, and keeps the profile. Stopped-container cleanup removes only
  positively identified stopped game containers, with non-forced removal, and
  never prunes Podman storage. See
  [container shutdown recovery](compat_tool/container-recovery.md).
- Permission-limited Android metadata is read through rootless Podman's user
  namespace. Inspection never changes permissions.

The Deck clean-slate script (`deck-clean-slate.sh`) left Lepton in v0.5.0
with the rest of app management. Leptron's
[clean-slate steps](https://github.com/pjohno/leptron/blob/main/docs/steam-deck.md#starting-again-from-a-clean-slate)
replace it.
