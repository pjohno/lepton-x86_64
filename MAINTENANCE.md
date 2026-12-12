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
leptron containers stop CONTAINER_ID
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

`leptron list` shows an aligned Name, Application ID, Version, Origin and
Installation Location table. `--verbose`/`-v` retains expanded game, launcher,
app data and storage details and adds compatibility tool assignments.
`--short`/`-s` prints only package IDs; it needs no Podman or Steam inspection.
`--columns=application` is equivalent. Select other columns with, for example,
`--columns=name,application,version` (also `origin` and `installation`).
Columns use Unicode display widths and shrink to a terminal; redirected output
contains no generated colour or terminal controls. `list --json`, `--details-json`
and legacy four-column `--tsv` remain available.

Installation Location describes configured launchers: **Steam** requires an
existing shortcut targeting the library APK; **Standalone** requires an owned,
unchanged application-menu desktop entry; both yield **Steam|Standalone**.
Neither yields **None**. Retained app data and historical receipts do not create
launcher presence. A `None` entry is still available through direct `leptron run`;
verbose output identifies direct standalone execution without a menu launcher.
Unavailable Steam libraries/accounts and changed menu files are reported as
warnings/details; they never authorise deletion. Listing creates no app data.

```bash
leptron config com.example.game tool show
leptron config com.example.game tool set TOOL_ID
leptron config com.example.game tool clear
leptron run com.example.game --tool-id TOOL_ID
```

`run`, `apply`, application-menu launchers and Manage Games standalone launches
share the per-app assignment. There is no default tool: each game is given its
Lepton compatibility tool when it is installed (`leptron install` asks in a
terminal, or takes `--runtime TOOL_ID`, which a script must pass when several
tools are installed; Install Game asks in a dialog). An explicit `--tool-id` (or
legacy `--tool ID|DIR`) wins for one launch and never saves the choice; then the
saved app assignment. A game without one (installed before v0.5.0, or after
`tool clear`) uses the only installed tool, or the first launch in a terminal
asks from every installed tool and saves the answer. A missing explicitly
selected tool or changed saved runtime identity is an error. A Steam launch uses its explicitly selected versioned tool, validates the shared
Library profile and records the compatible selection for subsequent launches.
Management preferences never supply an application runtime.

Existing menu receipts supply their selected runtime until an assignment is
explicitly changed or cleared. This lazy migration writes nothing during reads
and does not recreate desktop entries. Repeating `add-to-menu --tool-id ID` also
changes the shared standalone assignment. Neither operation resets, deletes,
migrates or rewrites Android app data. Runtime fingerprints establish profile
compatibility; release numbers never do. Older tools retain their original CLI
feature sets; run the current manager to use these selection controls.

Manage Games exposes both tool assignments, Steam shortcut/account selection,
per-app standalone selection, and a separate **Running games and containers**
page. Steam mappings are shared by AppID across local accounts, so identical
AppIDs share the mapping even when shown as separate shortcuts.

```bash
leptron containers list
leptron containers stop CONTAINER_ID
leptron containers info ID
leptron containers stop ID --dry-run
leptron containers stop ID                 # confirms before graceful shutdown
leptron containers stop --all --yes
leptron containers clean --dry-run
leptron containers shell ID
leptron containers logs ID
```

Inventory spans the user's Podman store across installed tools. Tool/package,
launch type and profile paths are reported when identifiable; missing tools
remain unknown. Ambiguous ownership is read-only. Stop sends HOME, allows the
existing save wait, requests Android shutdown, then uses the established stop
fallback. Cleanup accepts only stopped, positively identified game containers,
rechecks them under the launch lock and uses non-forced removal. Build, sysbake,
debug and unrelated containers, app data, library files, launchers and shared
storage are outside its deletion scope. Shell/log diagnostics do not clean up.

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

Manual container shutdown uses bounded, noninteractive Podman clients and keeps
persistent profiles. The original launching tool owns its cleanup, even when
the managing CLI comes from a newer version. See [container shutdown recovery](compat_tool/container-recovery.md)
for diagnosing and recovering a stalled pre-fix shutdown without resetting storage.


The v0.4.2-beta.3 local test bundle includes the shutdown fix and has passed
packaged regression and real-Podman checks without changing Android artifacts
or runtime fingerprint inputs. Manual container shutdown and cleanup of
abandoned stopped containers have also been successfully tested on Steam Deck.
Use `leptron containers clean --dry-run` to review cleanup before confirming;
this removes eligible stopped containers while retaining persistent app data.


Steam exit acceptance subsequently identified inherited exited-container
retention and a separate running-container leak. Beta.4 adds an independent
per-launch shutdown guardian and confirmed recovery of an existing session;
[recovery and diagnostics](compat_tool/container-recovery.md#steam-exit-and-launch-recovery-beta4-acceptance-candidate)
explain the distinction. A running session always requires confirmation before
stop/relaunch; unknown state blocks launch. Actual Gaming Mode cycles remain a
[mandatory release check](RELEASING.md#mandatory-steam-lifecycle-acceptance-for-v042).
