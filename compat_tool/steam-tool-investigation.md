# Steam compatibility tools: v0.5.0 investigation

The separate development dispatcher is retired. Steam games now select a
versioned Lepton tool directly. No Stable or Beta channel tools are introduced.

## What was registered

| Tool | Internal ID | Location and registration | Purpose and disposition |
|---|---|---|---|
| Leptron (each game's own Android runtime) | `lepton_leptron` | `<Steam>/compatibilitytools.d/Leptron/compatibilitytool.vdf`, `install_path "."`; `toolmanifest.vdf` starts `lepton-x86_64-entry`, which ran `lib/lepton_dispatch.py` | Choose a profile and find an installed runtime matching its pin, then replace itself with that runtime's entry point. It contained no Android image. Retired. |
| Lepton x86_64 (development) | `lepton_x86_64_dev` | Standalone `lepton-x86_64-dev.vdf` or `lepton_x86_64_dev.vdf` in `compatibilitytools.d`, with an absolute checkout/install `compat_tool` path | Run a development checkout through Steam. Historical, unversioned registration; retired unless it identifies a genuine bundle. |
| Versioned Lepton tools | `lepton_x86_64_<bundle-id>` and customised versioned IDs | Local bundle plus `<tool-id>.vdf` pointing at `compat_tool`, or self-contained bundle under `compatibilitytools.d/<directory>/compatibilitytool.vdf` | Complete Android runtime and host launcher. Preserved, including old test versions. |

Source history contains one dispatcher ID and one display name, introduced in
`eca9c97`. Its installation marker was `dispatcher.json` (schema 1, version 1).
Repeated installation replaced the canonical `Leptron` directory, but did not
find renamed/copied dispatcher directories or standalone development VDFs.
Steam scans both standalone VDFs and each tool directory's `compatibilitytool.vdf`;
manual copies and previous registration layouts can therefore expose duplicates.
Multiple genuine bundle versions are intentional and remain available.

Read-only inspection of the host accessible during development found:

| Registration | Target | Finding |
|---|---|---|
| `lepton-x86_64-dev.vdf` | `/home/paulwork/Codes/lepton86/compat_tool` | Missing checkout; stale unversioned development tool. |
| `lepton_x86_64_v0_4_0_test.vdf` | `~/.local/share/lepton_x86_64_v0_4_0_test/compat_tool` | Missing installation; versioned registration preserved. |
| `lepton_x86_64_v0_4_0_shared_folders.vdf` | `~/.local/share/lepton_x86_64_v0_4_0_shared_folders/compat_tool` | Missing installation; versioned registration preserved. |
| `lepton_x86_64_v0_4_3_beta_1.vdf` | `~/.local/share/lepton_x86_64_v0_4_3_beta_1/compat_tool` | Installation present; preserved. |

This host has no `lepton_leptron` registration. It is not a live inspection of the
Steam Deck mentioned in the report; no Deck logs were supplied.

## Why launches fail

There is a concrete argument-contract defect in the removed dispatcher's
manifest: its command was `/lepton-x86_64-entry %verb%`, without the `--`
separator used by genuine bundles (`/lepton-x86_64-entry %verb% --`). It forwarded
the resulting arguments unchanged to the versioned entry. The downstream
`compat_tool/lepton` resolves the Library target and APK from `${3:-}`: with
`waitforexitandrun APK` the third argument is missing. That handoff can therefore
fail to find the app, independently of Android compatibility. Previous dispatcher
tests recorded the forwarded arguments without exercising the downstream contract.
The versioned bundle manifest retains the correct separator. Its entry also
normalizes Steam's `run` verb to Lepton's supported `waitforexitandrun` command.

The stale checkout and missing installations above cannot execute their registered
entry points. The dispatcher had additional failure paths: it required an
installed matching image (or legacy fingerprint), searched a limited set of
installation locations, refused disconnected Libraries and conflicting Steam
and Library profiles, and delegated to a normal versioned entry point. An old
tool without that entry point could not be launched through it. A copied dispatcher
could also hold older launcher/identity code indefinitely. Its management-default
fallback for unassigned new games could select a runtime the user had not chosen.
A later profile compatibility check could then refuse the runtime.

These are source-confirmed failure conditions. Confirming which occurred in the
reported Deck launch would require its installed
registration files, selected tool and launch log. The extra dispatch layer is
unnecessary for the requested architecture regardless of that diagnosis.

## Dependencies and replacement

Previously, the installer's dispatcher questions and options, guided installation's
automatic install and shortcut switch, `leptron dispatcher` commands, and tool-health
special cases depended on the separate Steam tool. Its Library profile resolution
also supplied the shared-profile behavior missing from the versioned Steam entry.

The questions, options, registration commands, special cases and installation tests
are removed. `lepton_launch.py` now performs profile resolution and validates the
explicitly selected versioned runtime before Android or display startup. It uses
the existing launcher, Library/app and profile locks, runtime identity checks,
profile-source decisions, migration assessment, confirmation, backups and rollback.
Eligible migration is offered in a desktop dialog; unverified migration needs a
second risk acceptance. Without a dialog, the error gives the equivalent migration
command, which requires confirmation. Incompatible changes preserve the profile
and assignment. Successful validation records Steam's tool for menu and CLI use;
a CLI one-launch override does not overwrite the saved assignment.

The stable desktop launcher remains useful: it resolves management utilities and
per-app menu entries. It is not registered as a Steam compatibility tool. No app
launch depends on a separately registered dispatcher. Management tool preferences
never provide an application runtime. v0.4.3 import/migration remains; newer
launchers are the v0.5.0 baseline. Running a v0.4.3 image with new host tooling is
not introduced here.

## Existing installations

Bundle installation retires every positively identified dispatcher registration,
including copies with different directory names, and the historical unversioned
checkout registration. Registration files are renamed to `.vdf.retired` (with a
numeric suffix on collision), so Steam does not load them after restarting.
Cleanup preserves unknown files, symlinks and genuine bundles rather than deleting
an entire directory based on its name. It is idempotent and leaves Steam shortcut
records and compatibility mappings untouched.

Packaging also removes the obsolete `lepton_dispatch.py` helper from reused
development stages, so the updated bundle cannot reintroduce its registration command.

Keep an existing shortcut and change **Properties > Compatibility** to a versioned
Lepton tool. Its AppID, artwork and controller configuration stay intact. With Steam
exited, `leptron shortcuts set-tool APPID --tool-id TOOL_ID --yes` changes just the
parsed compatibility assignment and saves a config backup. Existing Steam data
requires the explicit profile-import procedure before Library launches; the source
is retained and two profiles with data are never silently merged or selected.

## Validation (12 December 2026)

The full offline regression runner, `python3 tests/run-workflow-tests.py`, passed
all 116 suites: zero failed or omitted suites and 19 skipped cases requiring
optional external prerequisites. Affected suites were also rechecked after final
launcher, migration-confirmation, packaging and display changes.

| Requirement | Regression evidence |
|---|---|
| Only versioned tools registered | Real installer fixtures retire duplicate dispatcher registrations, preserve versioned registrations and reject removed installer options. Packaging a reused stage excludes the retired helper. |
| Existing shortcuts can be reassigned | Repair changes the parsed tool mapping, backs up config and preserves shortcut bytes and existing data. AppIDs remain unchanged; artwork and controller records are never edited. |
| Steam selection recorded after validation | The real versioned shell/Python entry runs against fixture installations and records the selected version with the authoritative Library profile. |
| Shared profile and assignment | Launcher, CLI selection and actual desktop-entry tests use the shared Library profile and recorded assignment. Explicit advanced CLI profile overrides remain explicit. |
| Incompatible changes preserve data | Tests compare profile and assignment contents before and after refusal. Existing migration tests cover backup, validation, rollback and recovery. Dialog tests cover cancellation and separate unverified-risk acceptance; stale confirmed plans refuse. |
| Guided install selects versioned tool directly | Real-command tests inspect the new shortcut mapping and Library assignment; no dispatcher is installed. A missing assignment requires a replacement choice. |
| No management default supplies app runtime | Multiple-tool, missing-tool, management-link and details-display tests verify explicit selection behavior. |

The 19 optional skips include real Podman/service recovery, real Google inputs,
unavailable Fish/Zsh completion engines and optional storage/runtime checks.
No live Steam Deck launch, migration or rendered Steam tool menu was available
for verification. Installing the updated bundle on the Deck is still required
to retire its existing registrations; this source change does not remotely edit it.
