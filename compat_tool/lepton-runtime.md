# lepton-runtime: the interface of one Lepton tool

Every installed Lepton tool has `TOOL_ROOT/lepton-runtime`, next to
`lepton-x86_64-entry`. Anything outside the tool uses it to inspect, verify
and launch the tool, and to maintain the profiles it runs: Leptron, scripts
and people. The tool's internal files may move between releases; this command
stays. It reads none of Leptron's settings and writes none of its preferences.
It starts no daemons. Each call does its work and exits.

```
TOOL_ROOT/lepton-runtime [--json] COMMAND ...
```

## Results

- With `--json`, the command prints exactly one JSON object on stdout.
  Human-readable progress goes to stderr.
- Without `--json`, the command prints a message, or the result as JSON when
  there is no message.
- Every result has `status`: `ok`, `new`, `refused`, `confirmation-required`
  or `error`.
- A refusal also has `reason`, a stable code (see below), and `message`, text
  for a person.
- Callers ignore fields they do not know.

| Exit | Meaning |
|---|---|
| 0 | done (or nothing to do) |
| 1 | error (an I/O failure, for example) |
| 2 | usage: the request is invalid; nothing was read or changed |
| 3 | refused: nothing was changed; `reason` says why |
| 4 | busy: the profile, base or game is in use; try again later |
| 5 | confirmation required: the result holds the plan; repeat with `--yes` |

## Versions

`describe` reports `interface: {major, minor}` and `capabilities`.
- A caller requires the major version it was written for.
- A caller uses `minor` and `capabilities` to decide whether an optional
  operation is available.
- A new capability raises `minor`.
- A changed meaning raises `major`.

Interface 1.0 capabilities:
- `describe`, `verify`, `check`;
- `launch`, `launch-profile`, `launch-apply-only`, `launch-reset`,
  `launch-recover-base`, `launch-shared-folders`;
- `profile-status`, `profile-copy`;
- `reset`;
- `recover-base`, `recover-base-source`;
- `base-remove`;
- `sessions`, `stop`;
- `migrate`.

## Commands

| Command | Does |
|---|---|
| `describe` | Reports the tool's identity: tool ID, display name, root, image and base IDs, Android version, variant and translator. Also reports whether Steam registers it here. |
| `verify` | Checks the tool's Android image and base, and its installation record, against what was installed (reason `modified`). Launcher scripts are not covered. It never repairs anything. |
| `check --profile P [--package PKG] [--library L]` | Read-only: reports whether this tool may run the profile. Result `ok` or `new`, or a refusal. |
| `profile status --profile P [--library L]` | Reports the profile's metadata, the state of its preserved base, whether a launch holds it, and the containers that use it. |
| `profile copy --from P --library L --package PKG [--replace-existing] [--yes]` | Copies a profile into a Library app's profile, with its base preserved in the Library. |
| `launch [options] TARGET` | Starts an APK or APKM the way Steam would. Replaces the calling process. |
| `reset --profile P [--library L] [--expect DIGEST] [--yes]` | Resets the profile's Android data, as `LEPTON_RESET_APP_DATA=true` does. |
| `recover-base --profile P [--library L] [--source TOOL] [--yes]` | Preserves a missing or damaged pinned base again, from an identical verified base. |
| `base remove STORE BASE_ID [--yes]` | Deletes one preserved base that no profile pins and no launch holds. |
| `sessions` | Lists Lepton's containers. |
| `stop SESSION` | Stops one container gracefully. App data is kept. |
| `migrate plan\|apply\|backups\|restore\|recover --library L ...` | Plans, applies and undoes migrations of Library apps. `apply` needs `--expect`, the digest from `plan`; an unverified migration also needs `--accept-unverified`. A backup is always kept. |

### Launch options

`launch` takes every option as an argument, not as a variable inherited from
the caller. Inherited `LEPTON_LIBRARY_APPLY_ONLY`, `LEPTON_RESET_APP_DATA`,
`LEPTON_RECOVER_BASE` and `LEPTON_STANDALONE_PROFILE` are removed.

| Option | Effect |
|---|---|
| `--profile DIR` | The profile to use. The default is the package's standalone profile, `~/.local/share/lepton-compat-data/PACKAGE`. |
| `--shader-cache DIR` | The shader cache. The default is `~/.cache/lepton-shadercache/PACKAGE`. |
| `--package PKG` | The app's package. The default is read from TARGET. |
| `--app-id N` | Names the container. The default is derived from the package, as for `lepton-play`. |
| `--apply-only` | Installs the Library app's pending update, then stops. |
| `--reset` | Resets the profile first. The launcher checks that this is safe. |
| `--recover-base` | Recovers a missing or damaged base first, from an identical one. |
| `--shared-folders LIST` | `LEPTON_SHARED_FOLDERS` for this launch. |

A Library app's APK (`LIBRARY/PACKAGE/PACKAGE.apk`) is recognised from the
target and the Library marker. No settings are needed.

### Library recognition

Commands that take a profile find its Android Library in this order:
1. an explicit `--library`, which must hold a valid marker;
2. the Library around `LIBRARY/compatdata/PACKAGE`;
3. the Library recorded in the profile's `baked/lepton-managed.json`, while
   that Library's marker still names it.

## Reasons

| Reason | Exit | Meaning |
|---|---|---|
| `usage` | 2 | Invalid request. |
| `profile` | 3 | Not a usable profile folder (`/` or the home folder, for example). |
| `library` | 3 | Invalid Android Library marker. |
| `package` | 3 | The profile belongs to another package, or the package cannot be read. |
| `unsupported` | 3 | Android data from before the v0.5.0 baseline, without `profile.json`. |
| `metadata` | 3 | Damaged profile metadata. |
| `state` | 3 | An interrupted migration, import or restore. |
| `image` | 3 | The profile needs another Android image. |
| `migration-required` | 3 | As `image`, for a Library app; the result holds the migration plan and digest. |
| `base-missing` | 3 | The profile's preserved base is missing. |
| `base-corrupt` | 3 | The profile's preserved base is damaged. |
| `base-unavailable` | 3 | The base's store, such as the Library's drive, is not available. |
| `tool` | 3 | This tool's Android runtime cannot be read. |
| `modified` | 3 | `verify` found installed files that differ from the installation record. |
| `in-use` | 3 | A profile pins the base. |
| `store` | 3 | Not a base store. |
| `changed` | 3 | The plan changed since it was confirmed. |
| `unverified` | 3 | The migration is unverified, and `--accept-unverified` was not given. |
| `import`, `migration`, `podman`, `stop`, `runtime` | 3 | The operation refused; `message` says why. |
| `busy`, `base-busy` | 4 | A game or launch is using it. |
| `confirmation-required` | 5 | Review the plan, then repeat with `--yes` (and `--expect` where the plan has a digest). |
