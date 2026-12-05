# v0.4.1-beta.1 game management and completion validation

Host-side implementation completed on `feature/v0.4.1-compat-tool`. The published
v0.4.0-beta.1 Android archive remains the immutable packaging input. No AOSP
checkout/build, image change, sysbake regeneration, push, publication or deployment.

## Automated checks

Complete independent host workflow passed: **613 recorded Python unittest cases**
across 45 invocations, **7 existing optional skips**, plus all shell workflow groups.
Real subprocess APK/APKM/update/failure/timeout/interruption tests are retained.

| Python | Suites | Cases | Wall seconds |
| --- | ---: | ---: | ---: |
| 3.9 | 17 | 295 | 90.11 |
| 3.10 | 17 | 295 | 70.16 |
| 3.11 | 17 | 295 | 91.44 |
| 3.12 | 17 | 295 | 93.77 |
| 3.13 | 17 | 295 | 92.39 |
| 3.14 | 17 | 295 | 93.27 |
| 3.15 | 17 | 295 | 84.80 |

All matrix suites passed, including GUI, actual Bash/Zsh/Fish completion and gio
execution of generated desktop entries. Each version has the existing opt-in
rootless Podman integration skip. Cached interpreters were reused. Two independent
suite workers and two interpreter versions ran at a time; wall times reflect load.

After this complete matrix, the completion backend alone was refined to include
custom data-root and older connected-library profile IDs. Its complete 11-case suite
was rerun on every Python version and passed. A source-hash comparison confirms no
other host module changed after the full matrix snapshot; all hashes remained
stable during the follow-up. Earlier failed attempts remain in local evidence.
The full current 17-suite selection remains the CI/release default with fail-fast
disabled and mandatory shell/desktop coverage in the dedicated CI job.

Detailed logs, individual timings, interpreter paths and source hashes are under
`release/v0.4.1-beta.1/game-management-validation/` (ignored local evidence).
Hosted Actions still requires an approved push; local success does not claim a
hosted run or configured branch protection.

## Behaviour covered

- Persistent retention, active/retained/orphaned/unavailable state, no-runtime
  protection, corrupt-registry preservation and deliberate deletion without APKs.
- Matching/mismatched/missing/unknown runtime identities; no fingerprint rewrite.
- Real CLI reinstall/recovery, changed Steam AppID, occupied destinations,
  cross-account/shared-AppID refusal, interrupted moves and record finalisation.
- Full-set last-compatible-tool warnings; data nested inside an installation
  refuses removal/replacement/cleanup instead of relying only on its registry.
- Dynamic game menus, explicit reset selection/cancellation, keep-data and purge
  uninstall, legacy destructive defaults and managed launcher removal.
- XDG menu entries, actual gio execution with quotes/dollars/percent/spaces,
  artwork ownership, edited/unrelated entries, parent symlinks, missing entries,
  disconnected libraries and exact-fingerprint runtime fallback/cancellation.
- Actual argument completion, live package/launcher changes, nested flags,
  installed tools, custom profile IDs, APK/APKM files/directories, Bash equals
  syntax, Zsh Tab keys/escaping, Fish engine, read-only queries and owned installs.

## Remaining acceptance limits

Manual Android/Deck/KDE/GNOME acceptance remains required, using disposable data.
Cross-account and cross-filesystem recovery are refused; unknown identities remain
preserved for inspection. Changed/unavailable profile identities are never adopted
by guesswork. A library must be reconnected and its game reinstalled before recovery.
Existing Steam compatibility assignments are never migrated by recovery or tool
installation. Steam and standalone data remain separate.

The [user guide](../../compat_tool/android-library.md#game-management-and-app-data-v041)
documents commands and shell setup. Zsh may require the installed directory in
`fpath`; Bash requires bash-completion or manual sourcing. No startup files are
edited for completion and no additional mandatory Python dependencies are added.

Candidate SHA256, exact archive/platform comparisons and packaged-runtime results
are recorded in the local release report after immutable-platform packaging. The
candidate provenance identifies its source commit and every replaced host file.
