# Leptron v0.4.2 development scope

Started 2026-12-06 on `feature/v0.4.2`, from latest public main
`46573a9048b81b25cdd4d9af5433c82f0fa7c9d9` (PR #65).

The [published v0.4.1-beta.1 release](https://github.com/pjohno/lepton-x86_64/releases/tag/v0.4.1-beta.1)
was published on 2026-12-05 at 16:44 UTC. GitHub push workflow runs
47543773614 and 47525068601 report success at that commit. The archive SHA256 is
`f98082ebccecefa9099c505141c715109aeb42d47391af990247544601a5420a`;
its runtime fingerprint is
`b48be89fb9e2eb6dc309e01e454efd35aa173042ddde5724b71025b9aad5912a`.
The archive was read from the existing final release artifact directory and
verified against GitHub's asset digest, its signed checksum manifest (the
repository's lepton-release key) and the prior platform baseline.
`platform-before.json` records that verified source. No installed tool was modified.

## Audit and issue disposition

Reviewed every open issue returned by GitHub on 2026-12-06 and the previous
maintenance roadmap. Open status alone is not proof that a feature is missing.

| Issue | Disposition |
| --- | --- |
| [#59](https://github.com/pjohno/lepton-x86_64/issues/59) | XAPK importer, package inspection, staged updates, GUI file chooser and completion included. |
| [#63](https://github.com/pjohno/lepton-x86_64/issues/63) | Existing labelled-container cleanup extended with info, graceful stop, shell/log diagnostics and Manage Games container page. |
| [#61](https://github.com/pjohno/lepton-x86_64/issues/61) | Origin metadata groundwork included; repository networking, index verification, downloads and F-Droid UI deferred. |
| [#57](https://github.com/pjohno/lepton-x86_64/issues/57) | Existing management default policy, tool chooser, retained-data recovery, shortcut repair and verified-bundle packaging retained. Persistent standalone assignments are the focused follow-up. |
| [#51](https://github.com/pjohno/lepton-x86_64/issues/51) | Already implemented: UID-scoped checks in installer/manager/cleanup; four current-user/other-user combinations covered by existing tests. No replacement implementation. |
| [#43](https://github.com/pjohno/lepton-x86_64/issues/43) | Already implemented: explicit Steam account selection in desktop game creation and Manage Games. Existing GUI/account fixtures retained. |
| #15, #52 | Retained-data/reset safeguards retained. RetroArch root cause and cross-image backup/migration remain unresolved; no automatic recovery or reset claim. |
| #22 | Standalone execution retained; general UMU installation is outside this maintenance release. |
| #41, #42 | TV and VR platform variants deferred. |
| #53, #54, #56, #58, #60, #62, #64 | microG, Widevine investigation, production Android security, display resizing, translation, upstream review and MediaStore are separate platform/investigation work. |
| #55 | Build progress work remains deferred pending independent build verification. Independent workspaces were not changed. |

The v0.4.1 follow-up review documented missing legacy version.txt banner inputs,
attr 2.6 restore warnings and shutdown/attach races. These remain explicit
follow-ups: this patch does not suppress xattr warnings, change restoration
flags without ancestor/ownership validation, invent Android provenance or
claim a real-device shutdown race is fixed. Existing graceful-stop, interruption,
symlink, profile and diagnostic regressions remain required.

## Implementation decisions

- Library package format remains APK/APKM. XAPK is an import envelope, unpacked
  into a private temporary directory and converted to deterministic APK/APKM
  bytes, with OBBs passed through the existing validation/staging path. APK
  manifests and verified certificates determine identity; manifest.json is not
  trusted. Original downloads are read-only inputs.
- Exactly one base package is required. All splits must agree on package,
  version and verified signers; split names normalize to existing APKM ABI
  conventions. Archive members are bounded (10,000 entries, 8 GiB total,
  4 GiB per member, compression ratio at most 1,000). Traversal, links, encrypted
  entries and file/directory conflicts are refused. Case-insensitive collision
  checks apply only to outer APKM/XAPK envelopes; APK internals retain Android
  case-sensitive resource naming (see APK-CASE-REGRESSION.md).
- APK/APKM stable-target transitions remain constrained by the existing library
  policy. A single-APK XAPK can update an existing APK; a single-APK update to
  an existing APKM is wrapped as APKM. Adding splits to an existing APK is
  refused rather than changing its launcher target or breaking older tools.
  Supporting that transition is an unresolved follow-up, not a completed claim.
  `.apks` is deferred: nested bundletool layouts would expand scope.
- Existing origin-less entries read as `manual`. New imports record
  `origin: {type: manual}`. A future repository can add `repository`,
  `package_version`, `signing_identity` and index provenance inside this object.
  Updates preserve this object; manual replacement of repository-managed apps
  is refused so signing provenance cannot silently change.
- Per-app `standalone_tool` is an additive config field containing `tool_id` and
  `runtime_fingerprint`, or null for an explicit clear. Legacy menu receipts
  supply the assignment until changed or cleared. Reads never migrate files.
  Changes persist in config without rewriting the desktop file or deleting data.
- Selection order: explicit `--tool-id`/legacy `--tool ID|DIR`, saved assignment,
  independent global standalone default, existing safe automatic tool chooser.
  Explicit launch overrides never save an assignment. A missing explicit tool
  or changed saved runtime fingerprint fails clearly. The runtime's profile
  fingerprint check remains authoritative, including for explicit overrides.
- Global standalone selection is independent of the newest-base management
  selection and Steam mappings. Changing it leaves per-app choices intact.
- Steam mappings are shown per shortcut/account. Steam's mapping file is shared
  by those accounts; setting one mapping can affect another shortcut with the
  same AppID. Existing shortcut repair still requires Steam closed and backups.
- Container inventory uses the user-scoped Podman store and positive labels.
  Lifecycle actions additionally require a game name and absolute profile path,
  exclude sysbake/build/debug/dev/test contexts, reinspect exact IDs and lock
  against launches. Cleanup never force-removes a container or prunes storage.
  Stop reuses `graceful_stop_container`, avoiding historical PID signalling.
  Shell/log diagnostics use exact inspected IDs and never remove resources.

## Acceptance criteria and release gates

- Compact list, verbose details, package-only output and selected columns work;
  Unicode widths, redirected output, legacy JSON, detailed JSON and TSV covered.
- Menu presence means an owned, unchanged desktop entry exists. Steam presence
  means an extant shortcut points at the library target. App data and receipts
  alone never count as a configured launcher. `None` can still be run directly;
  verbose output calls this out. Unreadable resources produce warnings.
- Explicit/saved/global/automatic selection, unavailable tools, unchanged launcher
  identity, legacy receipt migration and retained data remain covered by tests.
- Untrusted archive and container safety cases pass focused tests; the complete
  host workflow, Python 3.9–3.15 matrix and packaged host tests are release gates.
- Candidate packaging must preserve platform entries, owners, modes, links,
  raw xattrs, overlays and fingerprints and recheck the source archive checksum.
- Manual Steam Deck, AMD and Intel acceptance remains outstanding until a person
  executes the checklist below. No merge, publication or installation is implied.

## Manual acceptance checklist

Run on Steam Deck Desktop/Gaming Mode, AMD Linux and Intel Linux with disposable
profiles. Keep existing installed tools intact until candidate approval.

- [ ] Import single/split APK, APKM and XAPK, with/without OBB; cancel a GUI update.
- [ ] Check the supplied Snap Puzzle and VoL XAPKs. Crossy Road's supplied XAPK
      includes only armeabi-v7a native code; record the unsupported-ABI outcome,
      not a successful gameplay claim. The importer now refuses that exclusively 32-bit native payload with a clear error; the original file is preserved.
- [ ] Stage an update, launch, verify saves; reject a mismatched signature; verify
      original download checksums, menu identity and Steam AppID are unchanged.
- [ ] Check compact/verbose/short listings with Unicode and narrow/redirected output.
- [ ] Check two Steam userdata accounts and each shortcut's assigned runtime.
- [ ] Set standalone global/app choices; run via CLI, apply, menu and GUI; use a
      one-off override; clear the saved choice. Confirm menu file stays unchanged.
- [ ] Disconnect/remove an assigned tool; verify a clear error with no fallback.
- [ ] Switch identical-fingerprint v0.4.0, v0.4.1 and candidate tools both ways;
      verify Steam and standalone saves. Reject a different fingerprint without reset.
- [ ] Inspect running/stopped game containers across tools; graceful-stop one/all;
      check save behavior and bounded shutdown. Read logs and open a shell.
- [ ] Dry-run/cancel cleanup; clean stopped game containers; verify persistent data,
      shared storage, library, launchers, unrelated/build/sysbake containers survive.
- [ ] Interrupt import/install/shutdown and retry; verify existing recovery safeguards.
- [ ] Capture unresolved xattr, version-banner and shutdown messages with full logs.


## Candidate procedure

The candidate uses bundle ID `v0.4.2-beta.1`, with no Android rebuild. From a
clean reviewed commit, use the existing packager with the verified v0.4.1
archive, this release's `platform-before.json`, and output
`bundles/candidates/v0.4.2-beta.1/lepton-x86_64-v0.4.2-beta.1.tar.gz`.
Run preflight first, then `--execute`. Candidates and full logs stay local in
ignored `bundles/` and `release/v0.4.2/`; committed validation summaries live
alongside this document. Verify every unchanged tar member's bytes, numeric
ownership, mode, link target and PAX metadata, compare platform digests and raw
xattrs, run the checksum manifest and test the packaged upload/runtime helper.
Candidate checksums are local evidence; official signing/publication requires
release approval.
