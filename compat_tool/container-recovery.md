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
launcher finish cleanup. After installing the corrected host tools, use
`leptron containers clean --dry-run` to review any remaining stopped containers,
then confirm cleanup normally. Persistent app data is retained. If it is still
running, use the corrected `leptron containers stop CONTAINER_ID`.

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
