# Leptron's command line

## Commands in this build

```
leptron status [--json]
leptron runtime list [--all] [--json]
leptron runtime info R [--verbose] [--timeout SECONDS] [--json]
leptron runtime check R [--timeout SECONDS] [--json]
leptron runtime available [--prereleases] [--json]
leptron runtime install VERSION|FILE [--steam | --standalone] [--reinstall] [--yes]
                        [--accept-unsigned] [--dry-run] [--json]
leptron runtime update [R] [--steam | --standalone] [--yes] [--accept-unsigned] [--dry-run] [--json]
leptron runtime use [R --new-apps | --default --new-apps] [--json]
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
- `runtime install` installs a Lepton Runtime **beside** the ones already
  installed, from a published release (`VERSION`) or a bundle file
  (`NAME.tar.gz` with `NAME.install.sh` and `NAME.tar.gz.sha256` beside it).
  Leptron verifies the bundle (see below), then runs the bundle's own
  installer with `--runtime-only`: Leptron itself never extracts, registers or
  sets up a Runtime. It goes into Steam's compatibility tools folder when
  Steam is found, otherwise into Lepton's standalone folder; `--steam` and
  `--standalone` choose. Afterwards Leptron checks the new Runtime. An
  installed Runtime is never replaced: installing the same one again is
  refused (`already-installed`).
- `--reinstall` replaces the installed copy of the **same** Lepton Runtime,
  for example when `runtime check` finds damage. Leptron first has the
  bundle's installer report the bundle's identity without changing anything,
  and goes on only when the Steam tool ID, bundle, Android image and Android
  Base all match the installed copy (a matching version alone is not
  enough; otherwise `different-runtime`). It asks before replacing anything
  (`--yes` skips that question). The Runtime's settings are kept, a copy
  holding saved app profiles is kept beside it, and a failure restores the
  installed copy.
- `runtime update` installs the newest published release newer than R
  (default: the newest installed Lepton Runtime) beside it. R stays installed
  and apps keep the Lepton Runtime they use. A stable Runtime is offered
  stable releases only, while one exists.
- `runtime use` shows the Lepton Runtime that new apps use. `use R
  --new-apps` chooses it (it must have the management interface), `use
  --default --new-apps` returns to asking each time. Nothing else changes
  this choice: installing or updating a Runtime never does.
- `--dry-run` shows what would be done, and downloads and runs nothing.
- `status` adds Steam's folder, the number of Runtimes found and anything
  needing attention. It runs no Runtime: Runtimes not yet read are counted
  as such.
- `status` also shows the Lepton Runtime for new apps, or that Leptron asks each time.
- `--json` may come before or after the command.

## Android Library and APK inspection

- `leptron library [--json]` lists the selected Library and known candidates.
  A disconnected or replaced Library keeps its saved path and identity.
  Reconnect the expected Library to resume. Candidate discovery reads only the
  saved selection, the default path and a validated known legacy setting.
  The report also counts record files in Lepton's existing retained-data
  registry. The records and their data stay under Lepton's ownership.
- `leptron library create [PATH]` creates and selects an Android Library in an
  empty directory. The suggested path is `~/Android_Library/`. Disconnect
  an existing selection before creating a new Library. An existing Library
  can be selected with `library use PATH`. It is not converted or repaired.
- `leptron library disconnect` clears only Leptron's selection.
- `leptron inspect FILE [--locale TAG] [--json]` reads APK, APKM and XAPK
  metadata including package, display name, launcher label, version, ABI,
  split and XAPK OBB inventory. Package identity comes from the literal
  manifest package. The application label is the catalogue display name;
  a resolved launcher label is reported separately. Unresolved application
  names fall back to the package identifier.
- Without a locale, unqualified resources are preferred, then English. An
  explicit locale such as `fr-CA` considers compatible locale resources,
  then default values and English. This is an offline view without device
  overlays. JSON reports the label source and whether resource inspection
  was incomplete. The command leaves input files and Libraries as they are.

## Application catalogue

- `leptron list [--long] [--json]` reads the selected Library. Stored apps,
  candidate updates and last recorded Android installations are shown
  separately. A receipt describes a recorded revision and time. It does
  not report live Android state. Plain listing checks metadata and files;
  `--long` also checks APK bytes against the stored hashes.
- `leptron info APP [--json]` checks the stored APK and any candidate. Use
  an exact package ID or an unambiguous application name. It reports
  display metadata provenance where the record establishes it. An
  unrecorded provenance remains unknown.
- Disconnected or replaced Libraries are reported directly. Interrupted
  transactions are shown as repair-required. Neither catalogue command
  repairs files or accesses Steam, Android or a Runtime.

## Application transactions

- `install FILE [--name NAME] [--obb FILE]` adds an APK, APKM or XAPK
  to the selected Library. Lepton installs it into Android at first launch.
  `update FILE` prepares a candidate and keeps the active Library APK.
- Installation and updates report verified, unverified or failed host signatures.
  Unverified manual inputs require `--accept-unverified` separately. An update
  cannot bypass an established signer. Failed verification and unproven
  signer changes are refused.
- `update APP --cancel` cancels a candidate. `update APP --restore-apk`
  restores the Library APK and keeps installed Android versions and User
  Data in place. `reinstall APP` schedules the current APK without resetting
  its App Profile. `library repair [APP]` resumes a checked file journal.
  Restore and repair defer to Runtime-aware handling when profile records
  make offline safety uncertain.
- `library refresh-metadata APP|--all [--locale TAG]` can fill missing display
  and version names from the active, byte-checked APK. Use
  `--adopt-unresolved` to include legacy names equal to a package ID with
  unknown provenance. The preview shows the exact proposed changes and
  keeps known custom names. It updates display metadata without reinstalling.
- Use `--dry-run` to review a plan. For actions that require confirmation,
  apply the reviewed plan with `--yes --expect PLAN` or confirm the plan in
  an interactive terminal. Use `--replace-same-version` as a separate
  opt-in for different bytes with the same version. A changed plan is refused.
  Bulk results identify individual successes and refusals.

## Releases and trust

Leptron reads releases from the Lepton project on GitHub, anonymously, over
`https` only and only from GitHub's release hosts, also after redirects.
When it downloads a release (`runtime install`, `runtime update`), the
files go to `$XDG_CACHE_HOME/leptron/downloads/VERSION/`, a
private folder; a file is kept only once it matches the release's `.sha256`
file, which must list exactly the archive and the installer.

Leptron ships the Lepton release key (`keys/allowed_signers`). A signed
release must carry a valid signature by that key; an invalid signature is
refused (`signature-invalid`) and can never be overridden. A release without
a signature is **unsigned**: its checksums only show that the files were not
damaged, so Leptron asks before installing it. Without a terminal to ask on
(or with `--json`) an unsigned bundle is refused (`unsigned`) unless
`--accept-unsigned` is given; `--yes` does not accept it. The same rules
apply to a bundle given as a file, with its `.sig` file when there is one.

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

### Library launch and maintenance

Use `leptron runtime use R --app APP` to set a Library app's preferred
Runtime. New imports record the configured `--new-apps` preference, when
one exists. Use `leptron run APP --runtime R` to choose a Runtime for one
launch. Use `leptron update APP --now` to apply a stored APK or staged
candidate without launching its activity. Installation is decided by Android.
The checked launch path requires the `launch-checked-revision` capability.
`leptron session list` lists Runtime sessions. `leptron stop APP` selects
only a manageable session for the app's canonical App Profile.

Use `leptron config share APP NAME PATH` to make an explicit read-only
share. Add `--writable` to permit writes. Listing `config share --defaults`
does not enable any folder.

For destructive operations, preview first, then repeat with
`--yes --expect DIGEST`. Use the `digest` or `plan` returned by the
preview. Longer Runtime operations can require Podman, the original Android
Base or an idle profile. No operation stops a running app on your behalf.

- `profile backup APP`, `profile backups [APP]`, `profile restore BACKUP`
  and `profile delete-backup BACKUP` manage Runtime backups.
- `uninstall APP` keeps verified canonical User Data. Use `--delete-data`
  to include that profile in the confirmed removal. A subsequent install
  can restore it explicitly with `profile restore PACKAGE --app APP`.
- `profile adopt PACKAGE` previews recording a checked legacy retention entry
  in the versioned guard. `profile list --kept` lists profiles with a local
  guard. `profile clean` previews guarded profiles with no matching app.
- `library empty` previews uninstalling all app entries and retaining their
  profiles. `library remove` removes the marker and clears Leptron's
  selection when the directory contains only that marker.
- `storage` reports allocated bytes for detected Library and Runtime
  contents. `storage free` reports filesystem capacity and lists previous
  Runtime copies. Use `storage free --previous PATH` to preview one identified
  standalone copy, or `storage free --base BASE_ID` to preview one preserved
  Library Base. Inaccessible contents and shared files can affect totals.
- `runtime list --for APP` checks discovered Runtimes against the canonical
  profile. `runtime info R` includes available dependency evidence.
  `runtime remove R` previews removing one standalone installation.
  Incomplete evidence, bundled defaults, Steam registrations and
  dependencies can block removal.

Leptron remembers the IDs and paths of previously selected Libraries in
its own settings for dependency checks. Disconnecting one keeps that
evidence. Reconnect a Library or explicitly select its new path when a
Runtime removal is blocked by unavailable storage.
