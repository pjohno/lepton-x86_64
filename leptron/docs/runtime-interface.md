# How Leptron uses a Lepton tool

Each Lepton tool has a stable command, `TOOL_ROOT/lepton-runtime`. The tool
specifies it in its own documentation (`lepton-runtime.md`, in the Lepton
project). Leptron is a client of that command and nothing else:
- it does not import, read or run a tool's internal files;
- it does not decide anything about profiles, bases or migrations that the
  runtime decides.

## Calls

Leptron runs `TOOL_ROOT/lepton-runtime --json COMMAND ...`:
- stdin is `/dev/null`;
- the call runs in its own process group;
- every call has a time limit. When the limit passes, Leptron stops the
  whole group (TERM, then KILL).

The entry must be a regular executable file. Leptron does not follow a link
there. The tool folder itself may be a link.

## Results

The tool prints exactly one JSON object on stdout and progress on stderr.
Leptron accepts only that: no output, non-JSON output, a JSON value that is
not an object, or more than one value is an error (`malformed-output`).
Fields Leptron does not know are ignored.

| Exit code | Leptron's status |
|---|---|
| 0 | `ok`, or the tool's own `new` (anything else with exit 0 is `inconsistent`) |
| 1 | `error` |
| 2 | `error`, reason `usage`: Leptron sent a request the tool does not accept |
| 3 | `refused`, with the tool's `reason` |
| 4 | `busy` |
| 5 | `confirmation-required` |
| other, or a signal | `error`, reason `exit-N` |

Every outcome records whether the tool (`source: runtime`) or Leptron
(`source: leptron`) decided it. Leptron acts on `reason`, never on message
text.

## Versions

Before asking a tool anything else, Leptron runs `describe` and checks:
- `interface.major` is one it supports. This build supports interface 1.
- `capabilities` lists the operation it needs.

A tool with another major is refused (`unsupported-interface`). A missing
capability is refused too (`unsupported-capability`). Product versions are
never compared.

## Leptron's own refusals

| Reason | Meaning |
|---|---|
| `not-found` | The path does not exist |
| `not-a-tool` | The path is not a folder |
| `no-interface` | The folder has no `lepton-runtime`: it is not a Lepton tool, or a tool from before interface 1.0 |
| `entry-not-regular` | `lepton-runtime` is a link or not a file |
| `entry-not-executable` | `lepton-runtime` is not executable |
| `unsupported-interface`, `unsupported-capability` | See "Versions" |
| `timeout`, `start-failed`, `malformed-output`, `inconsistent`, `exit-N` | The call failed |

## Tests

`tests/test_runtime_client.py` runs the client against
`tests/fake-runtime/lepton-runtime`. The fake answers with output captured
from a real tool (`tests/fixtures/interface/`) and with broken output. While
Leptron was developed inside the Lepton repository, a test there also ran
this client against the real `lepton-runtime` of each commit, and checked
that the captured fixtures still matched it.
