# v0.4.1-beta.1 candidate

Host compatibility-tool maintenance using the published v0.4.0-beta.1 Android
platform. Android rootfs, image-side overlays, sysbake, sysbake.xattrs and runtime
fingerprint are preserved. No Android rebuild, property changes or rebake.

- Automatic latest-base management selection, validation and journal recovery.
- Metadata-aware game runtime selection, independent of management selection.
- Current-Linux-user Steam process checks.
- Read-only inspection of subordinate-UID Android metadata through Podman.
- Stale registration/assignment audit and confirmed shortcut repairs with backups.
- Separate, confirmed cleanup of stopped labelled Lepton containers.
- Conservative clean-slate cleanup with canonical profile plans and mount guards.
- Bundle-to-bundle maintenance packaging without an AOSP workspace.

See [management](../../MAINTENANCE.md), [packaging](../../RELEASING.md#bundle-to-bundle-
maintenance-packaging)
and the [acceptance checklist](ACCEPTANCE.md).

Version policy: v0.n.0 changes the Android platform; v0.n.m changes host files
while preserving profiles for the corresponding image variant; beta.N stabilises
that release; the unsuffixed version follows successful testing. A stable
v0.4.0 is not required before v0.4.1. Later v0.4.1 betas should focus on fixes.

Automated fixtures do not establish actual Android runtime or Deck acceptance.
Different standard/GApps/NDK/Widevine variants require independent baselines and
bidirectional tests. No custom variant has been packaged in this session.

Acceptance improvements: management automatically follows the newest valid base
version, with custom-only fallback. Game runtime selection is separate and
metadata-driven. Base-only games default to the newest base; mixed variants
prompt. Desktop dispatch adapts legacy manager arguments and shows failures.
`leptron list` has sorted game/resource/storage blocks; JSON remains unchanged and
legacy TSV is available with `--tsv`.

Google desktop and menu utilities now share four entries across all installed GApps
variants. Runtime selection happens at launch, preserving per-installation accounts and
profiles; cancellation changes nothing. Legacy installer entries are conservatively
migrated, and the shared utilities remain until the last eligible installation is removed.
Steam game assignments and existing Google Play shortcuts are untouched.

CLI usability: `leptron --version`, `leptron version` and `version --verbose`
report the executing installation from bundle metadata, with read-only platform
property fallbacks for legacy architecture/Android details. Human `tools list`
uses aligned installation blocks with the management default and warnings; JSON
output is unchanged.

Release blocker fix: Android Library uploads now stream through bounded duplex
subprocess I/O on Python 3.9+, fixing the published v0.4.0 close/communicate defect.
Session cleanup/recovery and updater progress process handling are hardened.
Dedicated Python 3.9–3.15 CI reuses host tests and exercises real upload processes,
including failure, timeout and interruption. See [compatibility investigation](PYTHON-COMPATIBILITY.md).

Game management now presents game-level actions, separate Steam/standalone app data,
application-menu launchers, explicit reset selection and one uninstall dialogue.
Persistent retention records protect deliberately kept data from orphan cleanup,
including without an installed runtime. Explicit, fingerprint-validated recovery
supports changed Steam AppIDs with no overwrite/merge and journaled atomic moves.
Last-compatible-tool warnings evaluate the entire remaining installation set.
Legacy CLI destructive defaults are preserved; `--remove-launchers` is explicit.
Human list output uses sorted game/storage blocks; JSON/TSV remain compatible.

Bash, Zsh and Fish share a read-only dynamic completion backend derived from CLI
parser definitions. Owned per-user completion files update with installation;
no startup configuration is edited and no Python dependencies are added.

Additional safety: recovery refuses target AppIDs shared with an unrelated game
or an unrecorded account. Recorded data nested inside a tool directory blocks tool
removal/replacement/cleanup. Application-menu runtime fallback prompts when several
customised compatible runtimes remain; cancelling changes no data or launcher state.

Existing-package installation now distinguishes new applications, identical files,
conflicts and upgrades using APK/APKM metadata. Interactive upgrades ask first;
automation requires `update` or `install --update`. Inspection tokens prevent a
changed file/library from being updated under stale confirmation. The GUI finishes
after an update instead of falling through to Steam shortcut creation. Updates
preserve all launch configuration and app data, including intentionally absent
launchers. Managed launcher addition is idempotent per account/entry and does not
silently change an explicit existing runtime selection.
