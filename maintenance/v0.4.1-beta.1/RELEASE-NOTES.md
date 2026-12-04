# v0.4.1-beta.1 candidate

Host compatibility-tool maintenance using the published v0.4.0-beta.1 Android
platform. Android rootfs, image-side overlays, sysbake, sysbake.xattrs and runtime
fingerprint are preserved. No Android rebuild, property changes or rebake.

- CLI and GUI default installation selection, validation and journal recovery.
- Explicit tool choice for managed app and Google shortcut creation.
- Current-Linux-user Steam process checks.
- Read-only inspection of subordinate-UID Android metadata through Podman.
- Stale registration/assignment audit and confirmed shortcut repairs with backups.
- Separate, confirmed cleanup of stopped labelled Lepton containers.
- Conservative clean-slate cleanup with canonical profile plans and mount guards.
- Bundle-to-bundle maintenance packaging without an AOSP workspace.

See [management](../../MAINTENANCE.md), [packaging](../../RELEASING.md#bundle-to-bundle-maintenance-packaging)
and the [acceptance checklist](ACCEPTANCE.md).

Version policy: v0.n.0 changes the Android platform; v0.n.m changes host files
while preserving profiles for the corresponding image variant; beta.N stabilises
that release; the unsuffixed version follows successful testing. A stable
v0.4.0 is not required before v0.4.1. Later v0.4.1 betas should focus on fixes.

Automated fixtures do not establish actual Android runtime or Deck acceptance.
Different standard/GApps/NDK/Widevine variants require independent baselines and
bidirectional tests. No custom variant has been packaged in this session.
