# APK case-sensitive resource regression — release blocker

The first local v0.4.2-beta.1 candidate is superseded and must not be approved
for release. The corrected v0.4.2-beta.2 candidate has passed verification; no published release or
installed compatibility tool is modified.

## Exact rejection condition

The v0.4.2 shared `archive_entries()` validator built:

```python
canonical = {name.rstrip('/').casefold() for name in names}
if len(canonical) != len(names):
    raise ValueError('Archive contains conflicting entries')
```

That extraction-oriented check also ran inside `apk_metadata()` on signed APKs,
including APKs read from APKM/XAPK envelopes. Thus `res/3Q.xml` and `res/3q.xml`
were incorrectly collapsed to one name. The case-folded file/directory prefix
check had the same scope error. Android's APK resource namespace is case-sensitive.

The supplied `apks/com.foobnix.pro.pdf.reader_7587.apk` contains exactly 48
case-insensitive collision groups, all under `res/`. The first pair is precisely
`res/3Q.xml` / `res/3q.xml`. Rejection is reproduced with the original packaged
v0.4.2-beta.1 tools, while the published v0.4.1-beta.1 tools inspect and import it.

## Correction and retained checks

`archive_entries()` now validates a case-sensitive ZIP/APK namespace. The
separate `extraction_entries()` adds portable, case-insensitive collision checks
only for outer APKM/XAPK envelopes. Every embedded base/split APK goes through
the case-sensitive validator. APK bytes are copied, never case-renamed,
repacked, re-signed or otherwise rewritten.

Both validation paths retain exact duplicate detection, traversal/absolute-path
checks, symlink/special-entry refusal, encrypted-entry refusal, file/directory
conflict checks and the existing member-count, per-member/total expansion and
compression-ratio limits. Host signature verification, base/split signer equality,
Android's final signature checks and update/profile safeguards are unchanged.

Errors name the archive (and inner APK when applicable), exact offending entries
and reason, including distinctions between exact duplicates, case-insensitive
extraction collisions, file/directory conflicts and resource-limit violations.

## Automated regression coverage

Seven new tests in `tests/test-v042.py` cover:

- Case-distinct `res/3Q.xml` and `res/3q.xml`, including distinct-case ancestors.
- Plain APK inspection/import and raw-byte preservation.
- Base and split APKs inside APKM/XAPK, with byte-identical embedded payloads.
- Exact duplicates, traversal, symlinks and file/directory conflicts at every level.
- Continued rejection of outer case collisions and case-folded parent conflicts.
- Member count, total/per-member expansion and compression-ratio limits at both levels.
- Invalid signatures and differing base/split signers despite valid case-distinct names.

The focused library/import/GUI/runtime suites and Python 3.9–3.15 import-policy
matrix are required for this correction. Earlier full host/Python workflow evidence
remains documented in VALIDATION.md; this focused rerun covers the changed validator.

## Supplied signed APK verification

The original APK SHA256 is
`441c9b4d55ce70b02e4d140606b985abd4bd1bbb4e23311bbe8edef2126dccaf`.

Host cryptographic verification uses Google's apksig 8.7.3 library downloaded
from its official Maven repository into `/tmp`, with Android API 34 verification
bounds. The original verifies with APK Signature Scheme v3. Its certificate SHA256 is
`ea0d90df4dde7b9a9e8eaebe2e8aa47ed13f4df9d77aa64bc99c7ed309d2a84d`.

Published v0.4.1-beta.1 inspection and import pass in an isolated temporary home
and library, using helpers extracted from the checksum-verified published archive.
The imported APK matches the original SHA256 and independently verifies with the
same signing certificate. The corrected v0.4.2-beta.2 candidate also passes plain APK, APKM and XAPK
inspection/import using the same real signed PDF reader. The imported payloads
match that original SHA256 and independently verify with the same v3 certificate.
Results and artifact checks are recorded in `apk-case-regression-results.json`.

The corrected archive SHA256 is
`82801a3b4bbff04cb6cd67a94cb45270fafa0ec47caa1d693d5cc72b455fc3b4`.
Its source commit is `abc479f4143945b9b64f829de3193edcffd0fe4f`. Archive/installer
checksums, gzip integrity, all 27 host file replacements, 5,449 unchanged tar
entries, unchanged platform/fingerprint inputs and 11 packaged runtime tests pass.
The focused 25-case policy suite, 59 library tests, APKM runtime tests and Python
compatibility audit pass on all seven Python versions from 3.9 through 3.15.

No original download, launcher, user profile, Android platform, rootfs, sysbake,
ownership metadata, xattrs or runtime fingerprint is changed. These are host import
and signature checks; Android execution and manual hardware acceptance remain
separate release gates.
