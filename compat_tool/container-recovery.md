# Recovering from a stalled container shutdown

This procedure preserves Android profiles, shared files, receipts, ownership and
runtime fingerprints. Run commands as the same desktop user that launched the
game. Do not run `podman system reset`, delete Podman's lock/database files,
renumber locks, delete profiles, recursively change ownership, or manually
unmount Android overlays.

## Identify the blocked shutdown client

Stop issuing additional shutdown/cleanup commands. Record the exact container
ID from the original output. Read process state without asking Podman for its
locked inventory:

```sh
ps -u "$USER" -o pid,ppid,pgid,stat,wchan:24,args
```

Look for a **stopped** (`T`/`Tl`) client whose complete command is
`podman exec -i CONTAINER_ID /system/bin/reboot -p`, usually below an orphaned
`timeout 5`. Verify the user, PID, full container ID, and complete command before
sending a signal. Never signal all Podman processes, conmon, the Android init
process, or an unverified process group.

Resume only that verified stopped client (replace `PID` with its numeric PID):

```sh
kill -CONT PID
timeout --foreground --kill-after=2s 8s podman ps -a
```

This allows the already-requested shutdown's exec cleanup to release Podman's
container lock. On the reproduced v0.4.1 container, resuming this client restored
Podman immediately, without changing profile identity or ownership.

If the same verified client remains stopped or stuck, recheck its command and
PID immediately before signalling it. Terminate **only that shutdown client**:

```sh
kill -TERM PID
kill -CONT PID
```

Wait two seconds. If that same client still exists, recheck its identity and use
`kill -KILL PID`. Killing a client does not justify deleting container storage.
Check Podman with the bounded command above before trying anything else.

## Finish a recovered shutdown

Inspect only the exact container, with a hard deadline:

```sh
timeout --foreground --kill-after=2s 8s podman inspect CONTAINER_ID
```

An absent container is a successful shutdown. If it is stopped, let its original
launcher finish cleanup. A stopped container that remains can be removed
with `podman rm CONTAINER_ID` (never `--force`): persistent app data lives in
the profile, not in the container, and is retained. If it is still running,
stop it with `TOOL_ROOT/lepton-runtime stop CONTAINER_ID` (the
`lepton-runtime sessions` list names it), or with Leptron's `leptron stop APP`.

If a client shows `D` (uninterruptible kernel I/O), signals cannot guarantee its
immediate exit. Keep the profile and mounts intact; capture `ps`, kernel/storage
errors and mount information for diagnosis. A controlled reboot may be necessary
if the underlying device cannot recover. Do not keep starting cleanup jobs or
force-unmount active profile storage.

## What changed

The affected wrapper used `timeout 5 podman exec -i ... reboot -p`. GNU timeout
put the client in a separate background process group while stdin still referred
to the user's terminal. A terminal job-control stop could freeze that client
while it held a container lock; subsequent exec-exit cleanup, inspect and list
operations waited behind it. No kill-after deadline existed. Python killed only
the wrapper shell after 45 seconds, leaving its children behind. The observed
failure was a stopped client, not evidence of corrupt app data or a stuck mount.

See the [upstream description of the same lock/job-control mechanism](https://bugzilla.redhat.com/show_bug.cgi?id=1732525).

Manual stop now uses a terminal-independent process session, closed stdin, no
interactive exec option, bounded client groups and exact immutable IDs. It sends
version-neutral Android HOME/power-off commands directly; it does not source the
managing CLI's library or an arbitrary installed tool's code. The original
launcher's compatibility tool continues to own its container/prefix cleanup.
Per-container locks serialize manual requests. The launcher's existing global
lock serializes shutdown mutations; manual stop releases it during the save wait and while observing exit
so older supported launchers can finish. A stopped or concurrently removed
container is successful. An unknown/error state retains all resources and reports
the failed operation, rather than dumping a subprocess wrapper.

Current launchers also acquire the global lock on signal-driven teardown,
close shutdown stdin, remove the redundant second reboot, and bound shutdown,
inspection and removal clients. Recovery does not patch already-running launchers.

## Validation

`python3 tests/test-container-shutdown.py` runs process, timeout and state-race
regressions. `LEPTON_REAL_PODMAN=1 python3 tests/test-container-shutdown.py` also
creates an isolated rootless vfs store under `/tmp`, real containers with tiny
Android-command fixtures, real exec/exit/cleanup operations and persistent-data
checks. It never resets or removes the user's default store. Test evidence is
left in the printed temporary directory. These fixtures validate Podman lifecycle
behaviour. The full Android checks and subsequent Steam Deck results below are
separate from these fixtures; they do not imply testing every GPU, game or Steam
client UI flow.

Local validation on 6 December 2026 used Podman 5.8.9 and Intel UHD Graphics 630.
Full 2048 Android launches used disposable profiles, copies of host tools/sysbake,
and isolated Podman stores; published Android artifacts were preserved.

| Host shutdown code | Standalone route | Steam compatibility entrypoint |
| --- | --- | --- |
| v0.4.0 beta.1 | Manual stop passed | Manual stop passed |
| v0.4.1 beta.1 | Manual stop passed | Manual stop passed |
| Current v0.4.2 source | Manual stop and app-exit cleanup passed | Manual stop and app-exit cleanup passed |

Manual requests returned in approximately 3.8–3.9 seconds including the 3-second
HOME/save interval. Every owning launcher exited with status 0, removed its
container automatically, and left an immediately responsive empty Podman
inventory. Profile fingerprints remained unchanged. Automatic exit tests used
Android `am force-stop` to trigger the launcher's app-exit watcher. Steam-route
tests invoked the normal compatibility entrypoint with Steam's environment;
they did not automate the Steam client UI. Additional Steam Deck checks are
recorded below.
The original affected profile's receipt/fingerprint hashes, UID, GID and modes
also matched before and after recovery.

The v0.4.2-beta.3 local test bundle has since been rebuilt with the shutdown fix
and application-detail formatting changes. Its archive/installer checksums,
packaged Python 3.9 regressions, and all 16 packaged real-Podman shutdown tests
passed. Independent archive comparison confirmed unchanged Android rootfs,
overlays, sysbake, raw xattrs and runtime fingerprint inputs. This records a local
test candidate, not a published release.

Subsequent manual Steam Deck testing successfully exercised both manual
container shutdown and abandoned stopped-container cleanup. These are additional
hardware results; they do not extend the earlier Intel entrypoint tests into a
claim of automated Steam client UI coverage. Stopped-container cleanup retains
persistent app data and remains separate from profile deletion.


## Steam exit and launch recovery (beta.4 acceptance candidate)

Subsequent Steam acceptance found two distinct outcomes: Intel could leave an
`exited` container, while Deck Gaming Mode could leave Android running after
Steam reported exit. Further Deck comparison reproduced exited-container
retention with both v0.4.1 and v0.4.2. That retention is inherited behaviour; it
must not be confused with a running-container leak or with completed removal.

A local controlled signal comparison reproduced a SIGPIPE exit in both the
v0.4.1 and beta.3 launcher/logger code: a later group termination killed the
logging pipeline after the first SIGTERM reached the handler. The next write
could terminate the launcher before cleanup. Beta.3 also added a fatal global
lock acquisition in teardown, providing another early-exit path. The Deck log
alone does not establish which path occurred, or Steam's exact kill interval.
Local real-Android Metrolist testing with v0.4.1 also retained an exited
container under the controlled signal sequence. Actual Steam UI comparisons
remain necessary.

The correction arms a per-launch user service before creating the Android
container. It watches the original launcher's process identity and accepts its
shutdown request, so terminating the Steam-facing process group cannot cancel
cleanup. A unique label binds it to that launch; it uses central stop and the
same global/per-container locks, then verifies non-forced container removal.
It cannot act on a replacement launch. Lock contention is retried within a
bounded recovery window; failure records an explicit diagnostic and retains
profiles instead of bypassing locks. No Android artifacts or fingerprint
inputs change. An unavailable guardian refuses launch before container creation.

Shutdown messages append directly to the launcher log rather than depending
on the Gamescope console pipeline. Per-launch status and logs are under
`${XDG_RUNTIME_DIR:-$HOME/.lepton-runtime}/lepton-lifecycle/`; the launcher log
prints the exact record path. `done` means Android stopped and removal was
verified, unless `LEPTON_KEEP_CONTEXT` explicitly requested container retention.
A `failed` status needs investigation or confirmed manual stop; it never
justifies resetting profiles. The active user service is named
`lepton-lifecycle-<record-name>` and can also be inspected with `systemctl --user`.

### Recovering when a previous session blocks launch

The launch check distinguishes a verified active launcher, an abandoned running
container, a stopped/exited container and an unknown or unverified state. An
abandoned Android instance may still be playing audio or holding unsaved state;
it is never stopped automatically just because its launcher has exited.

Where the existing Zenity/KDialog interface is available, choose **View diagnostic
details**, **Stop previous session and relaunch**, or **Cancel**. Stopping requires
a separate explicit confirmation for that exact session, including genuinely
active applications. Recovery releases the launch lock before prompting and
uses the same stop as `lepton-runtime stop`. It waits for the verified
old launcher to finish, removes only its positively identified stopped container,
then rechecks availability before normal fingerprint/ownership validation.
Cancellation leaves the session running. Unknown ownership/state, a replacement
container, failed shutdown or an owner still closing refuses a second instance.

Start commands allocate their own temporary prefix before recovery; they never
borrow the previous container's prefix. The old launcher or guardian may remove
its own prefix during confirmed shutdown without invalidating the replacement's
network configuration, generated launch scripts or other temporary files.
Inspection commands continue to use the existing container's prefix.

Inside the existing Gaming Mode bridge, the dialog uses the nested game display,
so recovery can be offered without switching desktops. This presentation still
requires actual Steam Deck acceptance. Without a usable dialog, the error names
the application/container and prints the exact `lepton-runtime stop NAME`
command, and Leptron's `leptron session list` and `leptron stop`.
Exited containers follow existing verified lifecycle cleanup; no profile reset
or deletion is used for recovery.

Repeated actual Gaming Mode launch/exit/relaunch cycles are a mandatory release
gate. See [the acceptance checklist](../RELEASING.md#mandatory-steam-lifecycle-acceptance-for-v042).
