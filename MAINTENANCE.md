# Managing v0.4.x compatibility tools

Management selection and game runtime selection are independent.
The `leptron` Bash command and general desktop/menu utilities follow the newest
valid **base** installation, ordered by semantic version (including prereleases).
Installing GApps, NDK, combined or other customised images never displaces a
base management installation. Removal falls back to the next newest base; if
none remains, a valid custom installation keeps management accessible.

```bash
leptron tools list --json
leptron tools default
leptron tools auto-default             # refresh management links
leptron tools choose --dialog          # explicitly choose any game runtime
leptron tools audit
leptron shortcuts list
leptron shortcuts set-tool APPID --tool-id TOOL_ID --userdata ACCOUNT --dry-run
leptron shortcuts remove APPID --userdata ACCOUNT --dry-run
leptron containers list
leptron containers clean --dry-run
```

Base/custom classification uses BUNDLE.json component flags and customisation
provenance, not folder names or friendly labels. Older metadata without the
Widevine flag follows its documented false default when GApps/NDK are explicit.
Unknown legacy installations are described as unknown and cannot silently win
over a known base. Semantic versions come from metadata; custom identifiers may
use their recorded source version. Unknown-version ties retain a valid current
selection, then use a deterministic ID tie-break without pretending it is a
version ordering. Management cannot be pinned to an older/custom runtime while
a newer base exists; use per-game selection instead. The compatibility
`tools set-default ID` command validates this policy rather than overriding it.

When only base versions are installed, new games automatically use the latest
valid base. With distinct/custom/unknown runtimes present, the chooser suggests
the latest base and shows version, GApps and ARM64 translation capabilities.
Explicit `--tool-id` always wins, including older versions. Ambiguous
noninteractive creation requires that override. A sole fully identified custom
runtime can be selected when it is the only eligible runtime. To list all
versions explicitly, use `tools choose --dialog`; Steam's per-game Compatibility
settings and CLI `--tool-id` allow deliberately using an older base.

```bash
leptron add-to-steam com.example.game --tool-id lepton_x86_64_v0_4_0_beta_1
```

**Leptron: Manage Installs** refreshes automatic management selection and removes
installations. Installation/removal/default refresh updates the Bash and private
command links together. A stable desktop dispatcher adapts `--gui-manage` to
`--gui` for v0.4.0 managers and displays failures with diagnostic details.
Existing generated entries are upgraded without rewriting unrelated desktop
files.

Google utilities use four shared entries and select a valid GApps runtime when
launched. A sole eligible runtime is automatic; multiple runtimes prompt with
versions and capabilities. The latest uniquely identifiable semantic version
is preselected. Cancellation launches nothing and does not change profiles,
accounts, Steam assignments or Google Play shortcuts. General management remains
on the newest base. Installer-created legacy Google entries are migrated only
when their filename, label, comment, icon and exact launch command match the
historical installer signature for a known installation;
ambiguous or user-created files are retained. Shared entries are removed after
the last eligible runtime is removed. A private resolver copy keeps this policy
independent of the selected base manager's feature set. After a v0.4.0
management window completes, the dispatcher reconciles shared entries and
base management selection with the stable resolver.

The stable release updater remains accessible after all installs are removed.
Older releases keep their own feature sets; install the new base tool for the
new CLI/listing features. After running an original older installer that writes
its old default policy, run the current manager's `--auto-default` to restore
base selection. Do not run uncoordinated older managers concurrently.

No management selection reassigns an existing Steam game or changes Android
profiles. Existing assignments survive game updates and new tool installs.
Default env/command links retain the older formats and use locks, fsynced
recovery journals and atomic individual replacements.

## Executing tool version

`leptron --version` and `leptron version` report the invoked management tool,
including through a symbolic link or from a renamed installation. They read its
own `BUNDLE.json`, independently of the selected default and other installations.
Custom bundles retain their bundle identifier and source version. Explicit
version metadata takes precedence; missing legacy metadata reports `unknown`.

`leptron version --verbose` also shows architecture, image variant, Android
version/API, tool ID and the resolved installation path. Architecture and Android
fields use metadata when available, then the installed platform's read-only build
properties. Version reporting needs no Steam, Podman or running Android.

`leptron tools list` presents each installation in a separated block, identifies
the default management tool, and retains status/resource counts and warnings.
`leptron tools list --json` retains its existing schema.

## Application list

`leptron list` shows aligned **App Name | Name | Version | Steam Shortcut |
Steam Compat | Library Data** columns, sorted by label and package. Statuses
refer to resources found on disk, not stale receipt counts. Orphaned managed
compatdata remains visible after its shortcut/tool is deleted. Externally deleted
profiles no longer count as data. Unavailable Steam libraries are reported and
never treated as evidence authorising deletion. Listing creates no app data.
`list --json` retains the existing schema; `list --tsv` provides the legacy
package/label/version/APK tab-separated output for scripts.

Audit reports stale registrations and unavailable assignments. Historical
assignments can belong to Steam store games and remain read-only. Shortcut
repair requires an existing identified Lepton shortcut, Steam closed, and
confirmation (or `--yes` for scripts). It backs up affected files and refuses
changes made after the displayed plan. Repairs preserve profiles. A different
image variant can reject the existing profile: retain its original tool until
compatibility is established. Legacy bridge options naming another installation
require recreation of the shortcut or manual editing in Steam.

Profile inspection, reset and removal use the existing Android Library policy:

- Reset app data removes Android state while preserving the managed APK/OBB,
  library configuration, shared storage and unrelated profiles.
- Remove profile deletes only identified profile entries. It keeps unrelated
  files in a mixed compatdata directory.
- Remove shortcut changes Steam configuration; it keeps Android data.
- Uninstall removes the managed library app. `--purge` additionally requests
  profiles and shortcuts; review the plan before confirming.

`LEPTON_RESET_APP_DATA=true` supports an explicit reset on the managed launch
path. An unavailable removable library remains unavailable; it is never treated
as an empty or deleted library. Reconnect it before repair. Stale receipts do
not require reimporting an APK: recreate its shortcut from the existing library,
select a tool, and a fresh profile is created on launch.

Permission-limited Android metadata is read through rootless Podman's user
namespace with bounded reads and link checks. Inspection does not chmod data.
Mounts, running containers and launcher locks can legitimately refuse cleanup.
Stopped-container cleanup is separate from profile cleanup, uses labelled
container IDs with reinspection and non-forced removal, and never prunes global
Podman storage. Inventory errors retain resources and report the reason.

`image-14/scripts/deck-clean-slate.sh --local --check` uses repository helpers,
even if installed tools are broken. `--execute` authorises deletion of the
listed identified tools; `--game-data` separately authorises canonical profile
removal. Exit Steam and Lepton first. Downloads, settings, logs, support folders
and ambiguous files are retained for manual review. The script does not remove
stopped containers; use `leptron containers clean` separately. Remote operation
transfers the same helpers to a temporary directory; it needs no working install.
