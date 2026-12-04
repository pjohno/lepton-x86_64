# Managing v0.4.x compatibility tools

A default installation supplies the `leptron` command and desktop utilities.
Each Steam game has its own compatibility tool assignment. Changing the default
preserves Steam assignments and Android profiles.

```bash
leptron tools list --json
leptron tools default
leptron tools set-default TOOL_ID
leptron tools choose --dialog
leptron tools audit
leptron shortcuts list
leptron shortcuts set-tool APPID --tool-id TOOL_ID --userdata ACCOUNT --dry-run
leptron shortcuts remove APPID --userdata ACCOUNT --dry-run
leptron containers list
leptron containers clean --dry-run
```

**Leptron: Manage Installs** offers default selection and removal. Installations
in Lepton's own folder and Steam's compatibility tool folder are supported.
Missing, incomplete or conflicting tools cannot be selected. Capability fields
show known metadata; an unknown capability is never inferred from a folder name.
Installing an additional tool preserves a valid selected default. Removing the
default selects a valid survivor, or clears the default when none remain.
Default changes use a lock, recovery journal and atomic file replacements.
Older tools retain the per-tool env and `default.env` format. The original
v0.4.0-beta.1 installer keeps its historical default-selection behaviour;
reselect your preferred default after using that older installer. The links are
replaced individually; a killed update is recovered by the next management
operation. Uncoordinated older managers should not run concurrently.

Adding a managed app to Steam requires confirming a tool, even with one install.
The default is suggested. Scripts must supply `--tool-id TOOL_ID`:

```bash
leptron add-to-steam com.example.game --tool-id lepton_x86_64_v0_4_1_beta_1
```

Install Game and Google Play/Game windows select once. Cancelling selection
leaves Steam unchanged. Artwork-only updates preserve the existing assignment.
Internal runtime-profile and unmanaged APK paths retain their developer routing.
Google game setup selects a GApps tool before launching Android.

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
