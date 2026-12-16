# Installing Leptron

Leptron installs for one user, needs Python 3.9 or newer on x86_64 Linux, and
runs before any Lepton Runtime is installed. It installs no system packages and needs no
root access.

A release has three files:

| File | Purpose |
|---|---|
| `leptron-VERSION.tar.gz` | The program |
| `leptron-VERSION.tar.gz.sha256` | Its checksum |
| `leptron-VERSION.install.sh` | The installer. It knows the archive's checksum and refuses any other archive |

## Install or upgrade

```
sh leptron-VERSION.install.sh
```

- The program goes to `~/.local/share/leptron/versions/VERSION/` and is
  read-only. `~/.local/share/leptron/current` points to the version in use.
- An upgrade installs the new version beside the old one, then switches
  `current` in one step. If the installer stops halfway, the old version
  keeps working, and running the installer again completes the upgrade.
- The command is `~/.local/bin/leptron`. If that file already exists and is
  not Leptron's, the installer leaves it as it is and tells you how to run
  Leptron instead:
  - If it is a Lepton Runtime's own `leptron` command, or a broken link,
    `--take-over-command` replaces it. The installer records the old link,
    and uninstalling Leptron puts it back.
  - Another program's `leptron` is never replaced.
- Installing a different build of a version that is already installed needs
  `--reinstall`.

If `~/.local/bin` is not on your `PATH`, log in again, or run
`~/.local/bin/leptron` by its full path.

## Roll back

```
sh ~/.local/share/leptron/current/install.sh --rollback
```

This returns to the version that was current before the last upgrade.
Running it again goes forward again. `--prune` removes any version other
than the current and previous ones.

## Uninstall

```
sh ~/.local/share/leptron/current/install.sh --uninstall
```

This removes the program and Leptron's `leptron` command, and restores a
command the installer replaced. Leptron's settings, data, logs and cache are
kept.

```
sh ~/.local/share/leptron/current/install.sh --uninstall --purge
```

This also removes Leptron's own folders (`~/.config/leptron`,
`~/.local/share/leptron`, `~/.local/state/leptron`, `~/.cache/leptron`),
after you type `purge` (`--yes` skips the question). Before removing
anything, it checks every folder. It refuses, and removes nothing, if one of
them:
- holds an Android Library, a Lepton Runtime, an App Profile or a Steam
  compatibility tool;
- is, or is inside, Lepton's own folder `~/.local/share/lepton`;
- is a link;
- reaches into another filesystem.

Leptron's cache, including any Lepton Runtime bundles it downloaded, is
Leptron's own and is removed.

Neither form touches your Android Libraries, App Profiles, Lepton Runtimes,
Steam or any other file.

## Trying Leptron without touching your own setup

Set `HOME` (and unset the `XDG_*` variables) for the session. The installer
and Leptron then use only that folder:

```
env -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_STATE_HOME -u XDG_CACHE_HOME \
    HOME="$PWD/leptron-test-home" sh leptron-VERSION.install.sh
```


## Build requirements

Building from the detached source tree requires Python 3.9 or newer, Cargo
and Rust 1.98 or newer, the Rust `x86_64-unknown-linux-musl` target, a host C
toolchain and a musl C compiler for the target. The build invokes Cargo with
the supplied lockfile. Cargo needs access to the dependencies on the first
build, or an already populated local registry cache for offline builds.

```sh
rustup target add x86_64-unknown-linux-musl
sh scripts/build-dist.sh
```

On Linux with a musl compiler installed as `musl-gcc`, it is selected for
the target C dependencies. To use a different compiler, set
`CC_x86_64_unknown_linux_musl`. Rust uses the host `cc` linker driver with
its self-contained musl target. `CARGO_TARGET_DIR` can put temporary build
outputs outside the source tree. Official Rust toolchain copyright notices
are included in the artifact along with the crate notices. The build
checks that the result has no ELF interpreter.

## End-user requirements and SteamOS

The installed program needs an executable x86_64 Linux filesystem, a POSIX
shell for the installer and Python 3.9 or newer with its standard library.
APK inspection uses the included static native reader. Steam, a Lepton
Runtime, Rust, Java and Android SDK tools are unnecessary for Library
selection and APK inspection. An existing `apksigner` on PATH is optional
for host signature verification. SteamOS uses the same x86_64 Linux
artifact. The static reader avoids depending on the build host's libc.
Use an account-owned install and a Linux filesystem that supports ownership
and hard links for the Library. This build has been exercised on Linux
without Steam. An on-device SteamOS test remains separate.
