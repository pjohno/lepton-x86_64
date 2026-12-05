# Game management usability: architecture review

Status: implemented in host tools; automated integration validation is recorded
under the local release evidence. Real Android/Deck acceptance remains separate.

## Current behaviour verified in source

- `leptron add-to-steam PACKAGE` already loads the stable APK/APKM from the
  configured Android Library and delegates to lepton-add-game. Reimport is not
  necessary. Existing tool choice, explicit tool ID and Steam-user selection
  should be reused.
- `leptron run PACKAGE` and apply share standalone_data_root, including recognition
  of older standalone locations. Menu launches must use that same data selection.
- `profiles reset` already delegates to one transaction planner with launcher and
  library locks, in-use checks, mount checks, dry-run plans and confirmation digests.
  It removes installed Android data, internal data, unpacked APK caches and the
  Android folder in external storage. It preserves the fingerprint, unrelated
  shared Documents/Download files, APKs and launchers. Game-level reset must call
  this implementation, not implement another filesystem deletion routine.
- Default uninstall keeps app data and refuses while Steam shortcuts target the
  application. --remove-shortcuts and --purge explicitly broaden that scope.
  Existing default behaviour must not silently change.
- The GUI already requests --remove-shortcuts for its keep-saves uninstall.
  Purge is presently a separate top-level operation.
- orphan_reason currently calls Steam data orphaned when its shortcut disappears,
  and standalone library data orphaned when its APK disappears. Deliberate retention
  is not represented. Changing labels alone would leave a destructive UX defect.
- Library per-app receipts are removed with library application files. Durable
  retention/recovery identity must therefore live outside the removed app folder.
- Standalone data is retained outside the app folder and can be reused at the same
  library/package location. Earlier standalone locations require matching library
  identity. This is not an unconditional recovery guarantee.
- Steam data is keyed by Steam AppID. Recreating a shortcut with a changed name,
  target or library location can generate a different AppID. Reimporting an APK
  alone does not prove it will reconnect the intended Steam app data.

## Main game menu

1. View game details
2. Add to Steam / Remove from Steam, based on actual shortcuts
3. Add to application menu / Remove from application menu, based on owned entries
4. Reset game data, when applicable data exists
5. Uninstall game
6. Advanced profile management

Refresh actual resource status after actions; do not use stale receipt counts as
proof that a launcher or data folder exists. An unreadable resource is unknown,
not absent. Shared Google Play and non-library profiles stay in advanced management.

Reset selection labels should identify Steam account/AppID/data folder individually,
Standalone app data, and an explicit all-app-data choice. Multiple accounts can
reference one physical Steam data folder: deduplicate by canonical data path.
The CLI should refuse ambiguous noninteractive reset without --steam, --standalone
or --all. Multiple matching Steam data folders must still be listed in the plan;
--steam explicitly selects that category, not an arbitrary first item.

## CLI and compatibility

Add reset PACKAGE [--steam|--standalone|--all], add-to-menu and remove-from-menu.
Retain profile commands and their destructive scope. Reset supports the same
--dry-run/--yes/--json/--expect plan mechanism as profile operations.

Preserve the existing default uninstall and its flags. Add an explicit
--remove-launchers option used by the redesigned GUI and documented for CLI users.
It includes Steam shortcuts and owned application-menu entries. --purge must also
remove owned application-menu entries, with the complete proposed scope shown
before confirmation. Never delete an unrelated desktop entry or artwork file.

The GUI's single uninstall dialogue offers Uninstall and keep app data, or
Uninstall and delete app data. It calls CLI plans with explicit launcher-removal
flags and displays estimated reclaimable bytes, exact affected data and retained
Container Storage/unrelated files. It must not claim recovery is guaranteed when
identity, location, runtime fingerprint or permissions cannot be established.

## Retention and recovery prerequisite

Introduce durable per-library/package retention records outside app directories,
including the library ID, package, canonical data paths, launch category, original
Steam shortcut identity/account and runtime fingerprint. Write retention intent
under the existing operation locks before removing launchers/application files;
include it in confirmation and recovery handling. Refuse marking running or
unidentified data as safely retained. Do not silently adopt foreign profiles.

Discovery should distinguish retained app data from orphaned data and unavailable
libraries. Normal orphan cleanup must skip explicitly retained data. Advanced
management may remove retained data only after an explicit plan/confirmation.
Deleting a launcher must preserve its data and its identity for later recovery.

Reinstallation should discover retained data by matching library ID and package,
then expose recoverable Steam/standalone records independently. Reconnecting Steam
requires matching the original shortcut/AppID or an explicitly reviewed recovery
operation; do not copy whole compatdata trees or automatically merge saves. Test
changed labels, library locations, deleted library markers and newer installed APKs.

## Application menu launcher safety

Store entries only in XDG_DATA_HOME/applications (fallback ~/.local/share/applications).
No physical Desktop entries. Use deterministic IDs derived from library ID/package,
plus an ownership receipt outside the application directory being uninstalled.

Use a stable host dispatcher and selected tool ID, rather than an installation's
versioned absolute executable path. Validate the original library identity/path
at launch, independently of a later configured-library change. Resolve the runtime
through authoritative installation metadata; preserve explicit runtime choice,
existing data selection and fingerprint validation. Missing tools/libraries must
produce visible errors, never launch the same package from another library.
Account for deliberately selecting an older management tool lacking new flags.

Desktop Exec is not a shell command: implement desktop-entry quoting and percent
escaping explicitly. Escape Name/Icon string values separately. Reject controls,
symlinks, duplicate Exec keys, unexpected actions and conflicting user-owned files.
Use Categories=Game; Terminal=false, and owned app artwork or a safe fallback.
Use existing available artwork where verified; copy only owned icon assets, never
APKs/OBBs. Artwork lifetime must be independent of another tool's installation.

Creation must be atomic and no-clobber. Removal plans should bind the exact owned
entry contents and identity into the confirmation digest, then revalidate before
unlinking. Adding launchers must not instantiate app data. Removing a menu entry
must work safely even when the game library is disconnected.

## Listing, details and documentation

Human list output should use game blocks, sorted by label/package. Show version,
Steam shortcut existence, application-menu entry existence, library file usage,
each individually identified Steam app-data folder and standalone data usage.
Show totals without counting a physical path twice. Incomplete measurements should
be explicit lower bounds or unknown, never zero. Keep list --json and --tsv formats
unchanged; use a separate additive details interface for new GUI status fields.

Categorise help as Game management, Steam integration, Application menu integration,
Advanced Android profile management, Library/storage, Compatibility tools, and
Configuration/diagnostics. Explain Android Library versus Steam Library versus
application menu. Use app data in ordinary actions and Android profile in advanced
commands. Steam and standalone app data remain separate; no shared-data conversion.

## Required validation before completion

Cover real generated desktop commands with spaces, quotes, percent signs and dollar
characters; selected/removed/replaced runtimes; disconnected libraries; XDG paths;
no-clobber/no-follow ownership; repeated/external launcher removal; all Steam users;
individual/multiple app-data reset; dry-run/confirmation/cancellation/in-use guards;
keep-data uninstall/reinstall/recovery; purge and artwork ownership; retained-data
exclusion from orphan cleanup; unchanged machine interfaces and old destructive flags.
Run the independent full workflow and Python 3.9–3.15 compatibility matrix, then
rebuild/compare an immutable-platform candidate. Real-device acceptance is separate.

The implementation follows this reviewed design. Cross-account and cross-filesystem
Steam recovery are conservatively refused; unknown runtime/account identities are
preserved for inspection. CLI defaults and Android platform contents remain unchanged.
See android-library.md for operational commands and manual acceptance limits.
