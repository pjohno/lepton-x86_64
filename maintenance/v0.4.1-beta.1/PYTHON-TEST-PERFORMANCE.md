# Python test performance and test selection

The full release gates remain mandatory. Focused commands are development tools,
not a substitute for the complete matrix, host workflow or packaged-runtime checks.

## Development commands

Use the existing host interpreter; these commands install or download nothing.

```bash
python3 -B tests/run-python-compatibility.py --suite upload --jobs 2 --timings /tmp/upload-times.json
python3 -B tests/run-python-compatibility.py --suite retention --timings /tmp/retention-times.json
python3 -B tests/run-python-compatibility.py --suite cli
python3 -B tests/run-python-compatibility.py --suite profiles --timings /tmp/profile-times.json

# One actual regression, typically well below a second:
python3 -B tests/run-python-compatibility.py --test test-android-upload.py \
  --case UploadTests.test_fresh_apk_real_process --timings /tmp/one-test.json
```

`--test` can select several existing suites. `--case` requires one suite and accepts
named unittest classes/methods, rather than a filter that might silently match zero
tests. `--suite retention` runs focused retention cases; `--suite profiles` runs the
larger profile integration suite. Omitted selection flags always run every suite.
Output explicitly distinguishes focused development from full compatibility runs.

`--timings` records interpreter identity, suite wall times, status, individual test
durations including fixtures, setup/body/teardown/cleanup phases, and direct child
process starts. It preserves real execution, assertions and failure exit status.
Without this option, only suite wall timing is collected; no per-case instrumentation
is installed. Every selected suite is attempted even when another fails.

`--jobs` defaults to 1. Optional suite-level parallelism uses separate processes,
homes, XDG directories, runtime directories, logs and timing files. Python binaries
and source files are shared read-only; mutable fixture state is not shared. Start
with 2 workers, avoid nested oversubscription, and do not run packaging or Git-sensitive
host recovery fixtures concurrently with unrelated repository mutations.

## Release and CI

```bash
python3.9 -B tests/run-python-compatibility.py --expected-version 3.9 --timings /tmp/python-3.9.json
# Repeat for every minor version through 3.15, using already-installed interpreters.
# Optional: add --jobs 2 for isolated suite parallelism; keep the full selection.
bash image-14/tests/run-workflow-tests.sh
```

CI retains every version 3.9–3.15, fail-fast disabled and the aggregate gate. Its
command uses the full default selection, with timing reports printed in job logs.
No CI/release job uses a focused selection. setup-python runs once per job; local
tests reuse explicitly selected cached interpreters instead of rebuilding/downloading
them. Interpreter guards remain active for shell shebangs and Python children.

After building the immutable-platform candidate and verifying source/baseline hashes,
repeat the complete real-process upload tests against the verified candidate host
files in a disposable extraction, with its sibling Python modules present:

```bash
LEPTON_TEST_RUNTIME_SOURCE="$host_fixture/compat_tool/tools/android-library-runtime" \
  python3.9 -B tests/test-android-upload.py -v
```

Repeat for the supported interpreters required by release validation. This does not
replace archive ownership/mode/link/xattr/fingerprint comparisons or real-device
acceptance. A host-tools fixture is not a complete Android build stage. No new
candidate is approved by running focused performance checks.

## Measured baseline: completed f17acc3 matrix

The table uses the retained successful release-matrix logs on this Intel machine.
Values are seconds reported by unittest (tests plus their fixtures), excluding
interpreter startup, runner setup, CI interpreter provisioning and report output.
They are not end-to-end CI wall times. Versions were scheduled three at a time, so
shared-machine load affects comparisons; differences are not solely interpreter cost.
Each version ran 248 tests with one optional rootless-container integration skip.

| Suite | 3.9 | 3.10 | 3.11 | 3.12 | 3.13 | 3.14 | 3.15 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `test-python-compatibility.py` | 1.266 | 1.247 | 1.185 | 1.229 | 1.237 | 1.303 | 1.490 |
| `test-android-upload.py` | 13.566 | 12.953 | 13.577 | 13.701 | 13.646 | 13.478 | 15.065 |
| `test-progress-subprocess.py` | 2.038 | 2.072 | 2.035 | 2.035 | 2.035 | 2.035 | 2.021 |
| `test-android-library.py` | 21.820 | 12.689 | 18.317 | 18.354 | 19.050 | 20.427 | 19.007 |
| `test-profile-management.py` | 55.472 | 43.796 | 52.756 | 53.310 | 61.973 | 61.362 | 50.200 |
| `test-register-tool.py` | 0.160 | 0.024 | 0.170 | 0.215 | 0.182 | 0.023 | 0.189 |
| `test-private-storage.py` | 0.152 | 0.125 | 0.130 | 0.317 | 0.129 | 0.125 | 0.121 |
| `test-cli-version.py` | 2.149 | 1.420 | 1.857 | 3.140 | 1.948 | 2.057 | 1.883 |
| `test-add-game-tool-selection.py` | 1.004 | 0.421 | 1.025 | 1.865 | 1.182 | 0.434 | 1.128 |
| `test-release-manager.py` | 0.188 | 0.163 | 0.153 | 0.368 | 0.161 | 0.165 | 0.140 |
| `test-google-play-shortcut.py` | 0.692 | 0.336 | 0.730 | 0.912 | 0.810 | 0.327 | 0.749 |
| `runtime/test-apkm.py` | 0.027 | 0.023 | 0.023 | 0.052 | 0.022 | 0.021 | 0.020 |
| **Reported total** | 98.534 | 75.269 | 91.958 | 95.498 | 102.375 | 101.757 | 92.013 |

## Current complete matrix measurements

Measured on the current working tree, with one suite worker per interpreter and
at most two interpreter versions running at a time. Suite values are wall seconds
including child interpreter startup and timing instrumentation. This differs from
the older unittest-only baseline above; do not treat their difference as a controlled
speedup measurement. Each version discovered 256 tests across 14 suites.

The execution sandbox rejected POSIX ACL creation with EINVAL in private-storage
fixtures. Every other suite passed in every initial run. Only the affected ACL
suite was rerun with approved filesystem access, passing on all seven versions
with its original safety assertions and optional Podman skip intact. Its table
row uses that successful retry. The initial full-run exit statuses remain failed
in the raw evidence; no failures were relabelled or converted to skips. Every
suite has a passing result on every supported version after those targeted retries.
The separate complete two-worker host run passed without a retry.

| Suite / measurement | 3.9 | 3.10 | 3.11 | 3.12 | 3.13 | 3.14 | 3.15 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `test-test-runner.py` | 3.375 | 2.620 | 3.221 | 3.321 | 3.271 | 3.872 | 3.504 |
| `test-python-compatibility.py` | 1.318 | 1.270 | 1.317 | 1.266 | 1.317 | 1.367 | 1.259 |
| `test-android-upload.py` | 9.039 | 8.534 | 9.141 | 8.983 | 9.033 | 9.339 | 8.946 |
| `test-progress-subprocess.py` | 2.270 | 2.171 | 2.269 | 2.268 | 2.319 | 2.319 | 2.283 |
| `test-android-library.py` | 18.210 | 12.694 | 16.400 | 17.801 | 17.753 | 20.917 | 18.442 |
| `test-profile-management.py` | 54.139 | 45.220 | 50.520 | 51.918 | 55.187 | 56.226 | 52.308 |
| `test-retained-data.py` | 2.470 | 2.018 | 2.470 | 2.419 | 2.519 | 2.770 | 2.477 |
| `test-register-tool.py` | 0.216 | 0.114 | 0.265 | 0.265 | 0.264 | 0.315 | 0.255 |
| `test-private-storage.py` (approved retry) | 0.316 | 0.215 | 0.315 | 0.315 | 0.315 | 0.365 | 0.324 |
| `test-cli-version.py` | 1.921 | 1.517 | 1.868 | 1.918 | 1.968 | 2.320 | 1.951 |
| `test-add-game-tool-selection.py` | 1.119 | 0.515 | 1.167 | 1.367 | 1.317 | 1.467 | 1.368 |
| `test-release-manager.py` | 0.416 | 0.265 | 0.415 | 0.415 | 0.415 | 0.516 | 0.395 |
| `test-google-play-shortcut.py` | 0.867 | 0.415 | 0.866 | 0.966 | 0.966 | 1.066 | 0.939 |
| `runtime/test-apkm.py` | 0.115 | 0.114 | 0.114 | 0.114 | 0.114 | 0.114 | 0.099 |
| **Initial full-run wall** | 95.750 | 77.677 | 90.343 | 93.341 | 96.755 | 102.972 | 94.496 |
| ACL retry runner wall | 0.362 | 0.256 | 0.358 | 0.360 | 0.361 | 0.411 | 0.355 |

Slowest individual test in these runs was the profile dry-run safety check
(`LibraryTests.test_dry_runs_change_nothing`), which intentionally starts 14 CLI
commands. Its whole-case seconds were:

| Python | 3.9 | 3.10 | 3.11 | 3.12 | 3.13 | 3.14 | 3.15 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Dry-run safety test | 4.551 | 3.661 | 4.286 | 4.338 | 4.629 | 4.831 | 4.334 |

Raw JSON (including every individual test), logs, original failed attempts, ACL
retries, focused benchmarks and source hashes are saved locally under
`release/v0.4.1-beta.1/test-performance/`. This ignored evidence is not part of
an installable bundle or a replacement for final release validation.

## Current host measurements and safe optimisation

Single local measurements on Python 3.10.20:

| Workload | Wall seconds |
| --- | ---: |
| Upload + progress suites, original sequential timeout scenarios | 14.908 |
| Same suites, independent timeout scenarios run concurrently | 10.646 |
| Same suites, also two isolated suite workers | 8.883 |
| One fresh-install regression, including runner startup | 0.305 |
| Profile integration suite, instrumented | 43.454 |
| Complete current host-Python selection, two isolated suite workers | 55.669 |

These are observations, not timing guarantees or a controlled interpreter comparison.
The upload selection improved by about 40% in this measurement. The three timeout
scenarios still each use their actual two-second production deadline, five-second
upper-bound assertion, real child processes, session-abandon checks and recovery.
Only their independent waits overlap. Every peer owns its PM state, data, receipt
and process group. Cleanup failure is propagated as a test failure. No timeout was
shortened; no real subprocess was replaced by a mock.

The complete two-worker run passed all 14 suites, discovering 256 tests, with the
existing opt-in rootless Podman integration skip. The current single-worker host
run took 77.677s, but its ACL suite encountered the execution sandbox restriction
described below. Machine load and sandbox access differed, so this is not a
controlled full-suite speedup comparison. The much smaller fixture setup cost and
the overlapping real timeout waits provide the stronger evidence for the chosen
optimisations.

Focused upload/progress checks also passed on every cached interpreter, using two
suite workers and scheduling two interpreter versions at a time:

| Python | 3.9 | 3.10 | 3.11 | 3.12 | 3.13 | 3.14 | 3.15 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Wall seconds | 9.236 | 8.628 | 9.177 | 9.179 | 9.277 | 9.329 | 9.022 |

The four runner/instrumentation regressions passed on all seven versions too.
These checks include fixture timing, real child execution, failure propagation,
selected-interpreter checks, named-case selection and isolated parallel suites.

Slow individual tests measured before overlapping timeout scenarios:

- Blocked-input/output/inherited-pipe scenarios: 6.483s; after overlap: 2.180s.
- Rejected/uncertain commit recovery: 2.800s.
- Stalled/exited progress dialog: 2.040s.
- Profile dry-run invariance: 3.823s, including 14 direct child commands.
- Google app-data reset/removal: 1.887s, including 6 direct child commands.
- Damaged metadata/ambiguous ownership: 1.838s, including 9 direct child commands.

The measured 45-test profile suite spent 0.160s in setup, 42.980s in test bodies and
0.096s in cleanup. Sharing mutable fixtures would sacrifice isolation for negligible
benefit: setup is under 0.5% of wall time. Most cost is fresh CLI/process and filesystem
safety checks in the test bodies. The dry-run test intentionally exercises multiple
commands and JSON/text plans; those calls should not be removed or mocked.

Further opportunities: avoid repeating the full seven-version matrix after each
small edit; run focused host tests first, then a full matrix on a stable candidate.
Reuse cached interpreters. Consider caching immutable helper assets only after
measurement, and batch read-only inventory within one immutable plan snapshot if
profiling warrants it. Never cache safety checks across confirmation or execution,
share mutable homes between tests, or infer release success from focused runs.

These measurements predate the additional game-management and shell-completion
suites. They remain a performance baseline, not the final candidate validation;
consult the latest release evidence for current counts and results.
