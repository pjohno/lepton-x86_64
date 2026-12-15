# Files and folders

Leptron follows the XDG Base Directory specification. An `XDG_*` variable is
used when it holds an absolute path, otherwise its default.

## Program

| Path | Contents |
|---|---|
| `$XDG_DATA_HOME/leptron/versions/VERSION/` | One installed version: `bin/leptron`, `lib/leptron/`, `keys/allowed_signers` (the Lepton release key), documents, `MANIFEST.sha256`, `INSTALL-RECORD.json` and a copy of its `install.sh`. Read-only |
| `$XDG_DATA_HOME/leptron/current` | Link to the version in use, `versions/VERSION` |
| `$XDG_DATA_HOME/leptron/previous` | Link to the version before it, for `--rollback` |
| `$XDG_DATA_HOME/leptron/command.json` | Only after `--take-over-command`: the link it replaced |
| `$XDG_DATA_HOME/leptron/.install.lock` | Serialises installer runs |
| `~/.local/bin/leptron` | Link to `../share/leptron/current/bin/leptron` (relative to its folder) |

`bin/leptron` runs Python in isolated mode (`-I -B`), so `PYTHONPATH`, the
user's site packages and `PYTHON*` variables cannot change what it imports,
and no bytecode is written into the installation.

## Leptron's own folders

Created only when a feature first needs them. This development build creates
the cache folder (`runtimes.json`, and `downloads/VERSION/`, private, for
downloaded Lepton Runtime releases) and, after `runtime use`, the settings
folder.

| Folder | Purpose |
|---|---|
| `$XDG_CONFIG_HOME/leptron/` | Settings: `config.json` (0600) holds the Lepton Runtime for new apps; later the Library location and preferences |
| `$XDG_DATA_HOME/leptron/` | The program (above), and later Leptron's records |
| `$XDG_STATE_HOME/leptron/` | Logs and operation journals |
| `$XDG_CACHE_HOME/leptron/` | Downloads and caches; deletable at any time |
| `$XDG_RUNTIME_DIR/leptron/` | Locks |

## What Leptron does not own

Leptron never writes into these. A Lepton Runtime is installed only by its
own bundle's installer, which Leptron runs. Uninstalling or purging Leptron
never removes them:
- Lepton Runtimes in `~/.local/share/lepton/compatibilitytools.d/` or
  Steam's `compatibilitytools.d/`;
- Android Libraries (default `~/Android_Library/`);
- App Profiles (`ROOT/compatdata/PACKAGE` in a Library,
  `~/.local/share/lepton-compat-data/`, Steam's `compatdata/`);
- Lepton's own settings and caches.

## Where Leptron looks for Lepton Runtimes

| Place | Found by | Shown as |
|---|---|---|
| `$XDG_DATA_HOME/lepton/compatibilitytools.d/FOLDER/` | Listing the folder | Standalone |
| `STEAM/compatibilitytools.d/FOLDER/`, registered by its own `compatibilitytool.vdf` | Listing the folder | Steam |
| `$LEPTRON_COMPATIBILITYTOOLS_DIR/FOLDER/` (one extra folder; it adds, never replaces) | Listing the folder | Extra folder |
| The folder an external `STEAM/compatibilitytools.d/TOOL_ID.vdf` names | Reading Steam's registration | Older location |

`STEAM` is native Steam's folder: `~/.steam/root` or `~/.local/share/Steam`,
which must agree (`LEPTRON_STEAM_ROOT` replaces both). Flatpak Steam is not
supported. A Steam folder that is not yours alone, or two different ones, is
not used, and `status` says why.

Nothing else is looked at: no historical installation folders, and not
Lepton's retired `~/.config/lepton-x86_64/*.env` files. A Runtime anywhere
else can still be named by its folder.

**Running a Runtime's `lepton-runtime`.** Leptron runs it only when the
Runtime's folder and `lepton-runtime` are yours and nobody else can change
them. For a folder found through an external registration, the registration
file must be too, and the folder must be inside your home with every folder
above it, up to the home, yours alone. Otherwise the Runtime is listed as
needing attention and nothing in it is run; naming its folder yourself
(`leptron runtime info FOLDER`) is your decision.

**Older Runtimes** without `lepton-runtime` are recognised from their
`BUNDLE.json` and `toolmanifest.vdf`, shown by `runtime list --all`, and never
run.

**Cache.** `$XDG_CACHE_HOME/leptron/runtimes.json` (mode 0600) keeps what each
Runtime's `describe` said, keyed by its folder and the size and times of
`lepton-runtime` and `BUNDLE.json`. `status` reads only this cache and runs
nothing; `runtime check` never uses it.

Leptron uses a Lepton Runtime only through `TOOL_ROOT/lepton-runtime` (see
[runtime-interface.md](runtime-interface.md)).
