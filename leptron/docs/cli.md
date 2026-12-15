# Leptron's command line

## Commands in this build

```
leptron status [--json]
leptron runtime list [--all] [--json]
leptron runtime info R [--verbose] [--timeout SECONDS] [--json]
leptron runtime check R [--timeout SECONDS] [--json]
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
- `status` adds Steam's folder, the number of Runtimes found and anything
  needing attention. It runs no Runtime: Runtimes not yet read are counted
  as such.
- `--json` may come before or after the command.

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
