# Leptron

Leptron is the Android application manager for
[Lepton](https://github.com/pjohno/lepton-x86_64) Runtimes. A Lepton Runtime
runs Android apps in a container. Leptron is a separate program that will:
- manage the Android Library and its apps;
- find, download and install Lepton Runtimes;
- assign a Lepton Runtime to each app;
- create Steam Shortcuts and desktop entries.

Lepton works without Leptron. Leptron installs and starts without any Lepton
Runtime, and offers one when none is installed. Leptron uses a Lepton Runtime
only through its own command, `TOOL_ROOT/lepton-runtime`. It never implements
migration, recovery or other App Profile safety logic itself.

## Status

**Development build (0.1.0-dev).** It can:
- report its version, installation and folders (`leptron status`);
- find, show and check Lepton Runtimes
  (`leptron runtime list`, `leptron runtime info|check R`);
- install, upgrade, roll back and uninstall itself.

Downloading and installing Lepton Runtimes, the Android Library, apps, Steam
and desktop integration follow in later development phases.

## Requirements

- Linux, with Python 3.9 or newer and its standard library. Nothing else is
  needed: no `pip` packages, and no network for the program itself.

## Install

See [INSTALL.md](INSTALL.md). In short:

```
sh leptron-VERSION.install.sh
```

## Use

```
leptron version
leptron help runtime
leptron status
leptron runtime list
leptron runtime info 0.5.0
leptron runtime check ~/.local/share/lepton/compatibilitytools.d/TOOL_ID
```

Every command takes `--json` and then prints one JSON object. Exit codes:
0 done, 1 error, 2 usage, 3 refused. See [docs/cli.md](docs/cli.md).

## Development

```
python3 tests/run-tests.py        # the test suite (no network, no Lepton needed)
sh scripts/build-dist.sh          # dist/leptron-VERSION.tar.gz, .sha256, .install.sh
```

More detail:
- [docs/cli.md](docs/cli.md): commands, results and words;
- [docs/layout.md](docs/layout.md): the files Leptron installs and uses;
- [docs/runtime-interface.md](docs/runtime-interface.md): how Leptron calls Lepton.

## Licence

MIT, see [LICENSE](LICENSE). Files derived from other projects keep their
original notices; [PROVENANCE.md](PROVENANCE.md) lists the origin of every
file.
