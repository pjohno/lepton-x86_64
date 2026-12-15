# Leptron's command line

## Commands in this build

```
leptron status [--json]
leptron runtime info PATH [--verbose] [--timeout SECONDS] [--json]
leptron runtime check PATH [--timeout SECONDS] [--json]
leptron version [--json]          # also: leptron --version
leptron help [COMMAND ...]        # also: leptron COMMAND --help
```

- `runtime info` shows a Lepton Runtime's version, Android System and ARM64
  Translator. `--verbose` adds the Steam tool ID, folder, Android image and
  Android Base.
- `runtime check` asks the Runtime whether its files are complete and
  unchanged. It never repairs anything.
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
