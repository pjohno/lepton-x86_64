# v0.4.2 validation

Validation date: 2026-12-06. The original v0.4.2-beta.1 candidate is superseded
by the APK resource case-sensitivity correction; see [the blocker report](APK-CASE-REGRESSION.md). See `regression-results.json` for interpreter versions
and command outcomes, `real-xapk-results.json` for the supplied archive fixtures,
and `DEVELOPMENT.md` for scope, decisions, unresolved issues and manual acceptance.

## Automated checks

The complete isolated host workflow passed:

```sh
bash image-14/tests/run-workflow-tests.sh
```

The workflow used disposable homes/stages and a Podman guard. It did not build or
boot Android, modify the independent workspace, or operate on installed games.
Sandbox socket restrictions required execution outside the sandbox. Full output
is retained locally at `release/v0.4.2/evidence/host-workflow.log`.

The complete Python compatibility runner passed all 20 selected suites on every
interpreter below, with actual shell completion and desktop tests required:

| Python | Actual local interpreter |
| --- | --- |
| 3.9 | 3.9.25 |
| 3.10 | 3.10.19 |
| 3.11 | 3.11.14 |
| 3.12 | 3.12.12 |
| 3.13 | 3.13.9 |
| 3.14 | 3.14.0 |
| 3.15 | 3.15.0a1 |

The established CI matrix remains Python 3.9 through 3.15. Local interpreters
were downloaded into `/tmp`; no interpreter or shell was installed into the
user's system. Zsh/Fish RPM contents were extracted privately. Zsh's test-only
wrapper supplies its relocated modules/functions; production completions were
executed in actual Bash, Zsh and Fish, including interactive Zsh Tab tests.

Final feature-focused runs cover listing modes, Unicode alignment, saved/global
selection, legacy menu migration, exact container identity, XAPK import/update,
malformed archives, origin provenance and GUI parity. A refusal-message wording
assertion failed during the final pass; the original compatible wording was
restored. That exact refusal test then passed on all seven interpreters. Full
reruns of the affected GUI suite and final results are recorded in the JSON
summary. Logs remain under `release/v0.4.2/`. The final 18-case policy suite also
passes on all seven interpreters after the container timeout/ID-binding fix.
That regression executes real Bash calls and verifies direct and timeout-wrapped
Podman commands both address the inspected immutable ID.

## Supplied XAPK fixtures

- Snap Puzzle 1.0.3: imported into a temporary library as APKM, including English
  and density resource splits.
- VoL 1.8: imported as APKM with its density split.
- Crossy Road 7.15.0: explicitly refused because this file supplies only
  armeabi-v7a native code. The platform is 64-bit. This is not a runtime-playability
  success claim.

All three original checksums were unchanged. These real-file checks used the
existing packaged APK metadata reader and no host apksigner; Android signature
acceptance and gameplay remain manual tests. Synthetic signature/version,
update, OBB, cancellation and malformed-archive safeguards are automated.

## Platform and release boundary

The v0.4.1 archive and installer match their published checksum manifest; its
OpenSSH signature verifies with the repository's lepton-release key. Rootfs,
overlay, sysbake, raw xattrs and runtime fingerprint match the prior recorded
v0.4.x baseline. Maintenance packaging preflight passed. Candidate packaging and
independent verification results are recorded after creating the local bundle.

Manual Steam Deck, AMD and Intel acceptance is pending. F-Droid networking,
APK-to-split target transitions and the documented historical runtime follow-ups
are not claimed complete. No merge, publication, deployment or user-installation
update was performed.


## Verified local candidate

Bundle: `v0.4.2-beta.1`, built from source commit
`dfc741ff96fc913666257a1db15274ee7798bde4`.

Artifacts are in `bundles/candidates/v0.4.2-beta.1/`: archive, generated installer
and checksum manifest. Both checksum entries and gzip integrity pass. Archive
SHA256: `8ed9343a0df365ac717c7a36c270fd0fc9c0b4ff16826efadbcfc183aaff202b`.

Independent verification matched all 27 packaged host replacements to the source
checkout, verified 5,449 unchanged tar entries (content, numeric owners, modes,
link targets and PAX metadata), retained the image provenance, and confirmed the
installer matches its template. The archive comparator confirms identical
rootfs, overlays, sysbake, raw xattrs and runtime fingerprint inputs. The runtime
fingerprint remains
`b48be89fb9e2eb6dc309e01e454efd35aa173042ddde5724b71025b9aad5912a`.

All 11 packaged upload/recovery regression tests pass using the helper extracted
from the candidate. Candidate provenance records the source commit above; a
subsequent documentation-only evidence commit does not change those artifacts.
See `candidate-verification.json` for exact artifact paths and local log paths.
The candidate is unsigned and local. Manual hardware acceptance and release
approval remain outstanding.


## APK resource correction and current candidate

The earlier beta.1 acceptance evidence above is historical; beta.1 is superseded
because its shared validator rejected case-distinct APK resources. Current
candidate **v0.4.2-beta.2** contains the correction from source commit
`abc479f4143945b9b64f829de3193edcffd0fe4f`. See
[the blocker report](APK-CASE-REGRESSION.md) and `apk-case-regression-results.json`.

The supplied signed PDF reader passes inspection/import with published v0.4.1
and corrected v0.4.2-beta.2. Corrected APKM/XAPK wrappers containing that same
APK also pass. All imported APK payloads are byte-identical to the original and
verify with the same v3 signing certificate. The seven new archive tests cover
inner case-distinct names, unchanged signed payloads and retained safety checks.
Focused policy/library/APKM/compatibility suites pass on Python 3.9–3.15.

Current archive SHA256:
`82801a3b4bbff04cb6cd67a94cb45270fafa0ec47caa1d693d5cc72b455fc3b4`.
Artifacts are in `bundles/candidates/v0.4.2-beta.2/`. Independent checks verify
all 27 host replacements, 5,449 unchanged tar members, checksums, gzip integrity,
unchanged platform/xattrs/fingerprint inputs and 11 packaged runtime regressions.
No existing installation was modified. Hardware acceptance is still pending.
