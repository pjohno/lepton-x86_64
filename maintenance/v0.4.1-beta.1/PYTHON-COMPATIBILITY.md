# Python compatibility and the Android Library installation blocker

The supported minimum remains **Python 3.9**, as already documented in README.md
and BUILDING.md. Installer and host prerequisite checks now enforce that existing
minimum with an actionable message. No Python upgrade is needed to work around
this bug. No Android image, rootfs, overlays, sysbake, xattrs or fingerprint changes
are involved; existing v0.4.0 profiles remain compatible.

## Root cause and why Deck installs worked

The published v0.4.0-beta.1 runtime closes `Popen.stdin`, then calls
`communicate(timeout=...)`. Python 3.10's POSIX implementation flushes that closed
stream and raises ValueError. Python 3.14 explicitly tolerates that error for a
closed stream. This is a Python compatibility defect, not an Intel/AMD distinction.
Fresh Steam Deck installations on Python 3.14 can therefore succeed with the same
published defective code. They were not merely reusing existing profiles.

The exact published runtime is reproduced against real child processes with:

```bash
git show v0.4.0-beta.1:compat_tool/tools/android-library-runtime > /tmp/lepton-old-runtime
LEPTON_TEST_RUNTIME_SOURCE=/tmp/lepton-old-runtime python3.10 -B \
  tests/test-android-upload.py UploadTests.test_fresh_apk_real_process -v
```

The old source fails on Python 3.10 and succeeds on Python 3.14. The corrected
production implementation passes both. CPython source documents the difference:
[3.10 subprocess](https://github.com/python/cpython/blob/3.10/Lib/subprocess.py)
and [3.14 subprocess](https://github.com/python/cpython/blob/3.14/Lib/subprocess.py).
Interpreter selection is via the host PATH/shebang, including `python3 -E` in the
launcher; Steam is not necessary to reproduce the difference. Record it with
`python3 -E -c 'import sys; print(sys.executable); print(sys.version)'` in the actual
launch environment when diagnosing further host differences.

## Fix and test coverage

Clearing stdin after closing avoids the flush exception, but does not solve a
blocked upload or full stdout/stderr pipes before communicate starts its timer.
The production upload now multiplexes nonblocking stdin, stdout and stderr with
selectors. It buffers at most one APK chunk and bounded diagnostic tails, applies
a monotonic deadline to pipe I/O and child completion, checks size and SHA256,
and detaches closed stdin. Failures and interrupts kill/reap the local exec process
group, then abandon only the session created by this transaction. No APK is loaded
whole into memory. Ordinary source reads remain local blocking filesystem reads;
the pipe timeout is not a mechanism for interrupting a stalled kernel filesystem.

Journaled sessions survive host interruption and are reconciled on retry, including
an uncertain Android commit. Cleanup failures are visible and retain the journal;
permission errors are not mistaken for a missing session merely because their
message contains the word session. Android 14 reports the same access exception
for missing and inaccessible sessions. That ambiguous case now requires a complete,
read-only `dumpsys package installs` inventory proving the recorded session is absent;
active, malformed or unavailable inventories preserve the journal. The peer mirrors
this actual Android 14 behaviour, including historical entries after completion.
The platform source is [PackageInstallerService](https://github.com/aosp-mirror/platform_frameworks_base/blob/android-14.0.0_r1/services/core/java/com/android/server/pm/PackageInstallerService.java). A hard kill in the narrow interval between
Android session creation and durable recording cannot be guaranteed recoverable
without Android-side transaction identification; unrelated sessions are never
swept to conceal that limitation.

Existing profile tests substituted FakeAndroid.install, so their successful APK,
APKM and recovery coverage never executed Android.upload or its subprocess pipes.
Tests now keep production upload/install/reconcile code and replace only the Android
transport with an executable protocol peer. Real child processes exercise fresh
APK uploads, selected APKM splits, updates, noisy duplex pipes, early exit/broken
pipes, digest/size failures, blocked input/output, inherited open descriptors,
KeyboardInterrupt, a hard-killed host after journaling, rejected/uncertain commits,
and failed/retried session cleanup. Account/save sentinels and installed identities
are checked. Real Android/Deck acceptance remains separate from these fixtures.

The surrounding audit found no second close-then-communicate sequence in shipped
host tools. The updater's progress dialog did have blocking writes and an unbounded
wait: these are now nonblocking/bounded, with real stalled/exited-dialog tests.
Customisation helper communicate calls already drain output and clean process groups.

Maintenance packaging explicitly refreshes android-library-runtime and
android_library.py. Its host allowlist was also checked against source changes
since v0.4.0: host prerequisite and clean-slate helpers are refreshed too. Tests
compare every allowlisted host file's archive bytes to source, preventing source
fixes from being omitted from the candidate. Android platform paths remain outside
this allowlist.

## Permanent compatibility checks

Run `python3.9 -B tests/run-python-compatibility.py --expected-version 3.9`, then
repeat with each supported interpreter. There are no pip dependencies. The audit
includes suffixless executables, Python modules, quoted shell -c snippets, heredocs
and embedded helper programs. It checks Python 3.9 syntax, compiles on the selected
interpreter, inventories stdlib/internal dependencies and rejects known newer APIs.
It is a static inventory plus regression coverage, not proof of every possible
unused dynamic code path. Interpreter guards verify both the positive selection
and deliberate rejection of a mismatched interpreter for child commands.

GitHub Actions runs 3.9 through 3.14 and newer stable 3.15 (see the
[official 3.15 release](https://www.python.org/downloads/release/python-3150/)).
All matrix results feed an aggregate gate; fail-fast is disabled. The workflow runs
on PRs, main pushes, candidate tags, manual release validation and release events.
Require successful candidate-tag/manual validation before release approval and
configure the aggregate gate as required. The independent complete host workflow
suite is retained. Hosted CI requires an approved push; adding the workflow locally
does not imply hosted runs or branch protection have already been configured.

## Secondary messages: separate findings

- **Unknown Lepton/rootfs versions:** the legacy banner reads version.txt files
  that the published archive does not contain. This is informational and unrelated
  to install-write, Android boot or fingerprint validation. The metadata-based
  `leptron version --verbose` is available. Avoid inventing image provenance or
  modifying immutable platform files just to remove the cosmetic banner.
- **Unsafe setfattr restore warnings:** attr 2.6 warns whenever restore is requested
  without physical/no-dereference flags, even for a plain file with no symlinks.
  A disposable user-xattr fixture reproduces both warnings with exit 0 and correct
  restoration. The original archive's sysbake.xattrs has 1,172 paths and no direct
  archived symlink records. This does not establish safety of a user-modified
  installation or all ancestor paths. Do not suppress warnings or relax checks.
  Restoration hardening requires separate ancestor/symlink and ownership validation
  across supported attr versions before changing this sensitive metadata operation.
- **Context not running, then clean shutdown:** the attach guard checks a podman-ps
  status listing, while shutdown checks container inspect state, sends HOME/reboot
  and waits. There is also a redundant legacy reboot attempt after graceful stop.
  An attach/check after the container stops can report an error even though shutdown
  succeeded. The exact original order cannot be proven from the short excerpt;
  retain the full launch log for real-device follow-up. The graceful-stop/diagnostic
  fixture tests cover stopped/running containers and preserved saves. Do not label
  a failed application install successful just because teardown completed cleanly.

These secondary messages are not evidence that the Python upload fix needs an
Android rebuild. Banner/shutdown cosmetic changes are deferred; xattr hardening
remains an explicit separate safety follow-up. Real-device reinstallation/update,
account preservation and full-log review remain required before beta approval.

For focused host development commands, optional isolated parallelism and measured
per-suite/per-version performance, see [test performance](PYTHON-TEST-PERFORMANCE.md).
The default compatibility selection remains the complete release matrix workload.

The compatibility selection also includes retention/recovery, game-level management,
application-menu launchers, Manage Games GUI and the shared completion backend.
Bash/Zsh/Fish tests exercise actual argument completion, including a Zsh pseudo-terminal
Tab-key test; desktop tests execute generated entries through gio. The dedicated CI
shell job installs test shells once, requires these checks and feeds the aggregate
compatibility gate. For local release validation, put installed Zsh/Fish on PATH and
set `LEPTON_REQUIRE_SHELL_TESTS=1 LEPTON_REQUIRE_DESKTOP_TESTS=1` so missing shells/gio
are failures. No shell or interpreter is downloaded by the test runner itself.
