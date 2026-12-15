# Leptron's command line

## Commands in this build

```
leptron status [--json]
leptron runtime list [--all] [--json]
leptron runtime info R [--verbose] [--timeout SECONDS] [--json]
leptron runtime check R [--timeout SECONDS] [--json]
leptron runtime available [--prereleases] [--json]
leptron version [--json]          # also: leptron --version
leptron help [COMMAND ...]        # also: leptron COMMAND --help
```

**R** names a Lepton Runtime by its version (`0.5.0` or `v0.5.0`), its name
(`Lepton 0.5.0`), its Steam tool ID, or its folder (anything with a `/`). A
name that fits more than one Runtime is refused (`ambiguous`) with the
candidates; one that fits none is refused (`unknown-runtime`).

- `runtime list` shows the usable Lepton Runtimes Leptron finds (see
  [layout.md](layout.md)), newest first: version, Android System, ARM64
  Translator and place. `--all` adds older Runtimes and those needing
  attention. With `--json`, every Runtime found is listed, with its `state`:
  `ready`, `older`, or `attention` (and a `reason`).
- `runtime info` shows a Lepton Runtime's version, Android System, ARM64
  Translator and place. `--verbose` adds the Steam tool ID, folder, Android
  image and Android Base.
- `runtime check` asks the Runtime whether its files are complete and
  unchanged. It never repairs anything, and never uses the cache.
- `runtime available` lists the published Lepton Runtime releases, newest
  first, with the date and whether each is a prerelease, signed, or already
  installed. Prereleases are shown with `--prereleases`, or while no stable
  release exists. It reads GitHub's release list and downloads nothing.
- `status` adds Steam's folder, the number of Runtimes found and anything
  needing attention. It runs no Runtime: Runtimes not yet read are counted
  as such.
- `--json` may come before or after the command.

## Releases and trust

Leptron reads releases from the Lepton project on GitHub, anonymously, over
`https` only and only from GitHub's release hosts, also after redirects.
When it downloads a release (`runtime install`, from the next step of this
phase), the files go to `$XDG_CACHE_HOME/leptron/downloads/VERSION/`, a
private folder; a file is kept only once it matches the release's `.sha256`
file, which must list exactly the archive and the installer.

Leptron ships the Lepton release key (`keys/allowed_signers`). A signed
release must carry a valid signature by that key; an invalid signature is
refused (`signature-invalid`) and can never be overridden. A release without
a signature is **unsigned**: its checksums only show that the files were not
damaged, so Leptron asks before installing it.

## Results

With `--json`, every command prints exactly one JSON object on stdout.

| Exit code | Meaning |
|---|---|
| 0 | Done |
| 1 | Error |
| 2 | Usage: the command line was wrong |
| 3 | Refused (also busy, or confirmation required) |

A refusal or error carries these fields:

| Field | Content |
|---|---|
| `status` | `refused`, `busy`, `confirmation-required` or `error` |
| `reason` | A stable code. Programs act on this, never on the text |
| `source` | `runtime` when the Lepton Runtime decided, `leptron` when Leptron did |
| `title` | One line saying what did not happen |
| `message` | What happened, for a person |
| `data` | Details: always `runtime` (the folder given), plus any the Runtime reported, such as `problems` |
| `actions` | What to do next: a list of `{text, command}`; `command` may be null |

Without `--json`, the same title, message and actions go to stderr, and
stdout stays empty.

## Words

Leptron says:

| Say | Not |
|---|---|
| Lepton Runtime | Lepton tool, compatibility tool (except Steam's own terms, such as "Steam's compatibility tools folder") |
| Android System | Android image or container version |
| ARM64 Translator | ARM translator |
| App Profile | container, Container Storage |
| `leptron runtime …`, `leptron profile …` | plural command groups |

`tests/test_terms.py` checks Leptron's messages, help and documentation
against this list.
