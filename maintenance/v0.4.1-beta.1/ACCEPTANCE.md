# Pending manual acceptance

Use disposable profiles and libraries. Do not reset existing user profiles.
No Steam Deck deployment or publication is authorised by this checklist.

- Install old/new tools side by side in both supported layouts. Verify the
  automatic default advances to newer base versions; explicit manual pins survive
  side-by-side installation. Check old-installer reuse and removal.
  Confirm changing the default never changes game assignments.
- Confirm Install Game and Google Play/Game choice and cancellation with one
  and several tools; test both Zenity and KDialog and multiple Steam accounts.
- Create a profile with v0.4.0-beta.1, install an app, save identifiable data,
  launch with v0.4.1-beta.1, verify and add data, then switch back and verify all
  data. Include receipts, library updates, default env and Steam assignments.
- Repeat for each independently validated custom variant; never share a
  profile between different fingerprints to bypass validation.
- Test current-user Steam running, another Linux user's Steam running, both,
  and neither. Never terminate another user's processes.
- Remove a disposable shortcut/profile externally while retaining its library;
  recreate the shortcut without reimporting the APK. Test a disconnected card.
- Test managed reset through Gaming Mode launch options. Verify APKs, OBBs,
  Container Storage and unrelated profiles survive.
- Audit a missing tool, duplicate registration and historical store mapping;
  repair an identified shortcut and verify backups and profile preservation.
- Clean a stopped labelled disposable container; preserve running containers,
  mounted profiles and unrelated Podman resources. Exercise interrupted cleanup.
- Check shared-folder defaults/custom mappings (#37) and account selection
  (#43). Revisit RetroArch stale emulated storage (#15) with disposable data;
  never bypass an image fingerprint mismatch.

Real Android boots, application persistence and Steam Deck GUI/hardware tests
remain pending. Matching platform digests establishes identity, not runtime
acceptance. ARM64 translator, TV, VR, microG, new Widevine and cross-image
migration remain outside this maintenance release.

Acceptance refinement: install base/custom versions in both orders, including
GApps, NDK and combined flags with arbitrary custom names. Verify management
always selects the newest base by semantic version; remove it and test older
base fallback, then custom-only fallback. Verify mixed-runtime game selection
prompts and explicit older runtime overrides, without changing existing games.
Execute the actual desktop/menu Exec lines against both manager versions and
check visible diagnostics for a missing/failing helper. Verify game/storage list blocks and
JSON/TSV contracts after deleting shortcuts/profiles externally.

- Verify the four shared Google desktop/menu entries with one GApps runtime, multiple
  GApps/NDK variants and custom installation names. Check newest-version suggestion,
  explicit older selection, cancellation, replacement with account state retained, last-
  GApps removal, conservative legacy migration and unchanged Steam/Google Play
  assignments.

- Require every Python compatibility matrix version (3.9–3.15) and the independent
  full host workflow to pass before release. Re-test a fresh APK, APKM/split upload
  and data-preserving update on Intel/Python 3.10 and Deck/Python 3.14. Retain complete
  logs for the separate version-banner, xattr and shutdown messages.

- Uninstall and keep app data, remove launchers, run ordinary orphan cleanup, then
  reinstall and explicitly recover each retained folder. Test changed Steam AppIDs,
  multiple accounts, interrupted moves and an occupied destination. Confirm no
  overwrite/merge and no automatic Steam reassignment. Unknown account/runtime
  identity, mismatched fingerprints and cross-filesystem moves must preserve data.
- Remove all matching tools in one proposed batch while incompatible variants
  remain. Confirm the warning considers the complete remaining set and retained
  data stays protected until a matching runtime is reinstalled.
- Test application-menu launchers in KDE, GNOME and Deck Desktop Mode: label,
  available artwork, standalone data, changed configured library, special-character
  paths, runtime replacement/removal and exact-fingerprint fallback. Removing a
  launcher must keep app data; editing it externally must protect it from deletion.
- Check individual Steam and standalone reset selection, explicit all-data reset,
  cancellation, unavailable drives, visible errors and both uninstall choices.
  Identify each Steam AppID/account separately; verify unrelated shared files and
  Container Storage survive.
- Check Bash, Zsh and Fish completion with actual Tab keys/engines: partial packages,
  nested commands, flags, tools, profiles, retained IDs and APK/APKM filenames with
  spaces. Add/remove games and launchers without restarting the shell; disconnect
  the library and verify silent read-only queries. Check user-owned completions and
  existing low-level lepton completion remain untouched.

- Supply renamed APK/APKM files for existing packages. Check identical files,
  newer-version confirmation/cancellation, same-version conflicts and downgrades.
  Update games with Steam, menu, both and no launchers; verify no launcher workflow
  follows an update and no removed launcher is recreated. Repeat explicit launcher
  addition and check existing AppIDs, mappings, options, artwork and app data remain.
