# Changelog

Leptron uses semantic versioning. Builds before the first release are
`0.1.0-dev.N`.

## 0.1.0-dev.5 (unreleased)

- Launch and apply Library revisions through Lepton Runtime interface 1.3.
  Manage per-app Runtime preferences and read-only or read-write Shared Folders.
- Inspect sessions and App Profiles, and preview checked Runtime maintenance,
  backups, restore and migration.
- Preview application uninstall, retaining User Data by default. Report
  retained profiles, allocated storage and standalone Runtime dependencies.

## 0.1.0-dev.4 (unreleased)

- List Library contents independently, including checked APK revisions,
  candidates, and historical Android installation receipts.
- Import and stage APK, APKM and XAPK files with explicit signature
  outcomes. Cancel, restore and repair checked file transactions and
  schedule reinstall without resetting User Data.
- Refresh missing display names and versions from stored APKs, including
  explicitly approved legacy fallback names.

## 0.1.0-dev.3 (unreleased)

- Show, create, select and disconnect an Android Library. Save both the path
  and Library identity, and detect disconnected and replaced storage.
- Inspect APK, APKM and XAPK files using the bundled native reader. Resolve
  display names and version strings from supported Android resources.

## 0.1.0-dev.2 (unreleased)

- `runtime describe` and `runtime verify` are now `runtime info` and
  `runtime check`. `info` shows the Lepton Runtime, Android System and ARM64
  Translator versions; `--verbose` adds the identity.
- `leptron version` and `leptron help [COMMAND]`. `--version` prints
  `Leptron VERSION (Lepton Runtime interface 1)`.
- Refusals and errors carry `title`, `message`, `data` and `actions`, in text
  and in JSON. Exit codes and reasons are unchanged, apart from `not-a-tool`,
  now `not-a-folder`.
- Wording: "Lepton Runtime" throughout; a test keeps retired terms out.
- `--purge` refuses a folder that overlaps Lepton's own `~/.local/share/lepton`.
- Finding Lepton Runtimes: `runtime list [--all]`; `runtime info|check R` by
  version, name, Steam tool ID or folder; `status` shows Steam's folder, the
  Runtimes and anything needing attention. Leptron looks in the standalone
  folder, Steam's folder, one extra folder and Steam's external registrations,
  and runs a Runtime's `lepton-runtime` only when its files are the user's
  alone. Older Runtimes without the interface are listed, never run.
- Lepton Runtime interface 1.1: `info` shows the Android release and the ARM64
  Translator's name and version (or source revision) when the Runtime reports
  them; 1.0 Runtimes keep working.
- `runtime available [--prereleases]` lists published Lepton Runtime
  releases. Leptron ships the Lepton release key; downloads are verified
  against the release's checksums and signature, an invalid signature is
  always refused, and an unsigned release needs confirmation.
- `runtime install VERSION|FILE`, `runtime update [R]` and `runtime use R
  --new-apps`: Runtimes are installed beside the existing ones by the
  bundle's own installer (`--runtime-only`), into Steam's folder when Steam
  is found, otherwise the standalone folder. `--reinstall` replaces only the
  same Runtime (tool ID, bundle, Android image and Base confirmed first),
  keeping its settings. Installing never changes the Runtime apps or new
  apps use. Kept `.previous-*` copies are listed as such and never run.

## 0.1.0-dev.1 (unreleased)

- First development build: `--version`, `status`, and `runtime describe` and
  `runtime verify` for a named Lepton tool, through `lepton-runtime`
  interface 1.
- Self-contained installer: install, atomic upgrade, rollback, uninstall and
  purge, without touching Lepton tools, Android Libraries, profiles or
  another program's `leptron` command.
