# Files and folders

Leptron follows the XDG Base Directory specification. An `XDG_*` variable is
used when it holds an absolute path, otherwise its default.

## Program

| Path | Contents |
|---|---|
| `$XDG_DATA_HOME/leptron/versions/VERSION/` | One installed version: `bin/leptron`, `lib/leptron/`, documents, `MANIFEST.sha256`, `INSTALL-RECORD.json` and a copy of its `install.sh`. Read-only |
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
none of them.

| Folder | Purpose |
|---|---|
| `$XDG_CONFIG_HOME/leptron/` | Settings: Library location, preferences |
| `$XDG_DATA_HOME/leptron/` | The program (above), and later Leptron's records |
| `$XDG_STATE_HOME/leptron/` | Logs and operation journals |
| `$XDG_CACHE_HOME/leptron/` | Downloads and caches; deletable at any time |
| `$XDG_RUNTIME_DIR/leptron/` | Locks |

## What Leptron does not own

Leptron never writes into these. Uninstalling or purging Leptron never
removes them:
- Lepton Runtimes in `~/.local/share/lepton/compatibilitytools.d/` or
  Steam's `compatibilitytools.d/`;
- Android Libraries (default `~/Android_Library/`);
- App Profiles (`ROOT/compatdata/PACKAGE` in a Library,
  `~/.local/share/lepton-compat-data/`, Steam's `compatdata/`);
- Lepton's own settings and caches.

Leptron uses a Lepton Runtime only through `TOOL_ROOT/lepton-runtime` (see
[runtime-interface.md](runtime-interface.md)).
