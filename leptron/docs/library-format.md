# Library format and package metadata

Lepton's Library format module is the single authoritative implementation.
Leptron ships a read-only-oriented projection for marker and app-path
validation, the existing journal and candidate names, and the Library's
locking convention. Runtime-specific data, Android
execution, App Profile locking, protection, recovery and migrations are
outside this projection. The paired format tests use the same cases in
`tests/fixtures/library/` and can keep sharing those cases after extraction.

To synchronise, obtain the authoritative module from a reviewed Lepton
commit and supply that standalone Python file to the projection tool.

```sh
python3 scripts/sync-library-format.py /path/to/pinned-format.py
python3 scripts/sync-library-format.py --check /path/to/pinned-format.py
```

Review the generated diff and any new imports or definitions, update the pin
and attribution in [PROVENANCE.md](../PROVENANCE.md), and run the independent
and paired format tests. Earlier fixtures remain readable. Changes to
Runtime behavior take place in Lepton's authoritative code. Settings saved
by Leptron are separate from Library metadata.

## APK metadata and display names

The vendored Rust extractor is pinned to the Lepton sources identified in
[PROVENANCE.md](../PROVENANCE.md). Update the upstream source and lockfile
from a deliberate revision, reapply the documented resource integration
and review the changes. The APK identity reader uses the existing binary
manifest parser. The additive ARSC adapter uses the Apache-licensed
[asc-arsc 0.1.1](https://docs.rs/asc-arsc/0.1.1/asc_arsc/) table reader and
does not change manifest package or version-code interpretation. Cargo
locks its two direct internal dependencies and the full build graph. The
artifact carries the notices collected at build time.

The application label is used for the Library name. The launcher label has
its own field. It follows the chosen enabled MAIN/LAUNCHER component, with
an explicit alias label taking precedence and an unlabeled alias inheriting
its target label. The application label and package ID supply the remaining
fallbacks. See [Android's launcher label rules](https://developer.android.com/reference/android/content/pm/LauncherActivityInfo#getLabel())
and [AOSP alias inheritance](https://android.googlesource.com/platform/frameworks/base/+/a3a17cada56111c4782c549b505dc3ba4e44314c/core/java/com/android/internal/pm/pkg/component/ParsedActivityImpl.java).
Multiple launcher components are reported using the extractor's existing
activity-first discovery order. Android's enabled state and chooser behavior
can still vary per install.

Literal strings and resource string references are supported for labels and
versionName. Only configuration splits in an inspected APKM or XAPK supply
additional resource tables, after matching package, version and available
signature verification. Resource references are bounded in depth. The reader
uses at most 24 MiB per table, 48 MiB in aggregate and 64 split tables, in
addition to the existing ZIP limits. Invalid, missing or oversized tables
can leave names unresolved. The inspector uses compatible language, region
and script subtags, with default table values and English fallback. Android
framework resources, dynamic package references and device overlays require
a Runtime context and are outside this lookup. Package ID remains available
when label resolution fails. Previously imported metadata stays as it was.
