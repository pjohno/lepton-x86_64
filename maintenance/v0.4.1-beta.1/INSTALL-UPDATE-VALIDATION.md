# Existing-package installation and launcher preservation

Validated locally on 2026-12-05 for `feature/v0.4.1-compat-tool`.
These changes affect host tools only; the published v0.4.0-beta.1 Android
platform remains the immutable packaging input.

## Behaviour and cause

The GUI's existing-package `newer` branch prepared an update and then fell
through into the new-installation name, account and Steam-shortcut prompts.
The earlier test answered the name prompt and checked an existing shortcut,
so it did not detect the unwanted dialogue or the no-launcher case. The new
APKM/no-launcher regression fails against the original GUI: its dialogue
sequence includes the extra name and shortcut questions. The fixed sequence
is file selection, update confirmation and completion information.

`leptron install FILE` now reuses inspection of the actual APK/APKM metadata
and the existing update transaction. New packages install normally; identical
files report an existing installation or prepared update. Conflicting content
at the same version, downgrades and unsupported format replacements preserve
the existing application and explain the refusal. A newer version displays
both versions and asks for confirmation in an interactive terminal. Automation
must use `leptron update FILE` or `leptron install FILE --update`; `--yes`
continues to mean library initialisation approval only. Dry-run previews stay
read-only. The explicit update command retains its advanced replacement option.

Confirmation is bound to the inspected APK bytes and library state, checked
again inside the existing import lock. Concurrent changes require inspection
and confirmation again. This operation token does not replace or alter the
runtime fingerprint. Existing prepared-update, previous-APK, signature and
runtime compatibility checks remain in use.

Updates and identical-file imports finish without launcher selection. Steam
AppIDs, targets, runtime mappings, launch options, artwork, menu entries and
Steam/standalone app data remain intact, including when no launcher exists.
Explicit launcher additions are idempotent for the intended Steam account or
owned application-menu entry. Conflicting explicit runtime choices refuse
without duplicating or silently changing the existing launcher.

## Automated results

The independent complete host workflow passed **625 unittest cases** across
46 invocations, with **7 existing optional skips**, plus all shell groups.
The compatibility runner passed all **19 suites / 320 cases** per interpreter
(one existing opt-in Podman skip per version):

| Python | Wall seconds |
| --- | ---: |
| 3.9 | 117.92 |
| 3.10 | 96.67 |
| 3.11 | 114.44 |
| 3.12 | 117.83 |
| 3.13 | 119.84 |
| 3.14 | 124.70 |
| 3.15 | 115.06 |

Cached interpreters were reused, with two versions and two isolated suite
workers per version running concurrently. Tests include actual CLI processes,
PTY confirmation/cancellation, Zenity/KDialog front ends, all four launcher
states, APKM updates, changed-source/library refusal, account-specific
idempotency, and real-subprocess upload/recovery coverage. GUI fixtures inherit
the selected interpreter's PATH and isolate XDG/runtime directories. Source
hashes remained unchanged throughout both full gates.

Local logs, per-case timings and the original-GUI failing regression are under
`release/v0.4.1-beta.1/install-update-validation/` (ignored evidence). Candidate
checksums and immutable-platform/packaged-runtime checks are recorded there
after packaging. Manual Android/Steam Deck acceptance and hosted CI remain
pending; local host fixtures do not claim real-device execution. Nothing was
pushed, published, merged or deployed.
