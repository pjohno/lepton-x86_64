# Releasing the Lepton Runtime

This guide publishes a tested base bundle as a GitHub Release at
<https://github.com/pjohno/lepton-x86_64/releases>. Users install a release
as described in
[INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md#install-from-github-releases).

The publisher, `image-14/scripts/publish-release.sh`, never builds Android or
bundles; it only uploads files you've already built and tested. No GitHub
Actions job builds Android.

## Release files and versions

A release of version `VERSION` contains exactly:

| File | Made by |
| --- | --- |
| `lepton-x86_64-VERSION.tar.gz` | `make-deck-bundle-x86_64.sh --bundle-id VERSION` (standard release), or `deploy-compat-x86_64.sh --package-only` ([launcher-only release](#launcher-only-releases-using-a-validated-stage)) |
| `lepton-x86_64-VERSION.tar.gz.sha256` | the same; SHA256 of the archive **and** the installer |
| `lepton-x86_64-VERSION.install.sh` | the same (`compat_tool/tools/lepton-install-bundle`) |
| `lepton-x86_64-VERSION.tar.gz.sha256.sig` | `publish-release.sh --execute`, when signing |

An Android TV release has the same files, named `lepton-tv-x86_64-VERSION`; see
[Android TV releases](#android-tv-releases).

Release artifacts use `lepton-x86_64-VERSION` for both SteamOS and Linux
desktops. The release manager also accepts complete older releases named
`lepton-x86_64-steamdeck-VERSION`. Keep previously downloaded archives,
installers and checksum/signature files under their original names: run their
`.install.sh` as before, or pass the archive to `lepton-install-bundle`.
Renaming a signed release would invalidate its checksum manifest or signature.

**Versions** are [Semantic Versioning 2.0](https://semver.org) with a leading
`v` and no build metadata: `v0.1.0-alpha`, `v0.1.0-alpha.2`, `v0.2.0-beta.1`,
`v1.0.0`.
- The version is also the bundle ID and the Git tag.
- The installed Steam tool ID is `lepton_x86_64_` plus the version, with `.`
  and `-` replaced by `_` (for example `lepton_x86_64_v0_1_0_alpha`).
- Steam shows the version first: `lepton v0.1.0-alpha x86_64 (community)`.
  The packager writes this name into `BUNDLE.json` (a `--tool-name` given when
  packaging is kept), and the installer applies the same rule to bundles named
  the older way (`Lepton x86_64 (community) - VERSION`). Replacing an install
  keeps its tool ID but shows the new version's name.
- New tools go into Steam's `compatibilitytools.d` by default. Without
  supported Steam or with `--local`, they go into Lepton's standalone folder (see
  [INSTALL-STEAM-DECK.md](INSTALL-STEAM-DECK.md#installation-folders)).
- A version with a `-` part (alpha, beta, rc) is published as a GitHub
  **prerelease**.

The release manager orders versions by SemVer precedence, never alphabetically:
- numbers compare as numbers;
- a prerelease comes before its release: `v0.2.0-alpha` < `v0.2.0`;
- prerelease parts compare one by one: numeric parts before words, numbers as
  numbers, and more parts after fewer.

So `v0.1.0-alpha` < `v0.1.0-alpha.2` < `v0.1.0-alpha.10` < `v0.1.0-beta` <
`v0.1.0` < `v0.10.0`.

**Release contents.** A release contains the base bundle only:
- **No Google files in the archive:**
  - no Google host `adb` (the installer downloads it);
  - no GApps;
  - no NDK translation;
  - no Widevine.
- **No local data:** no saved profiles, build workspaces or keys.

The publisher refuses an archive containing any of these, whatever its
metadata says. It also requires `BUNDLE.json` to say `gapps: false`,
`ndk: false` and `widevine: false` (bundles made before the `widevine` field
existed may omit it), and refuses local `lepton-customize` bundles
(`origin: lepton-customize` or `Packaging: lepton-customize` provenance).
Custom bundles with Google components are for personal use and are never
official releases. `lepton-compare-bundles` shows what changed against the
previous release before publishing.

## Launcher-only releases using a validated stage

Before publishing, record the bundle's actual GPU HALs and image fixes in the
release notes. Intel Gen9+ ANV/Iris requires `vendor/lib64/hw/vulkan.intel.so`
and remains experimental; do not assume older releases include it. Android
patches 0012 (direct Wayland window-close task removal) and 0013 (AMD Codec2
allocator) require an image containing them. A launcher-only release cannot
add these fixes to an old rootfs. Automatic Codec2 audio selection is separate
from ordinary game audio and does not establish AVC/video or application
playback compatibility, including Widevine applications.

There are two kinds of release:

| | Standard release | Launcher-only release |
| --- | --- | --- |
| Use when | The Android image, patches or image inputs changed | Only launcher scripts, injected hooks, tools or docs changed |
| Android images | Built (step 2) | **Not built.** The previous release's images are reused |
| Bundle | `make-deck-bundle-x86_64.sh` (step 3) | `deploy-compat-x86_64.sh --package-only` from the validated stage (replaces steps 2 and 3) |
| sysbake | **New.** Existing game profiles stop with a fingerprint mismatch and need their original tool | **Unchanged.** Existing game profiles keep working |

Steps 1 and 4–9 of the [release workflow](#release-workflow) apply to both.
A launcher-only release must not run `build-images-x86_64.sh` or
`make-deck-bundle-x86_64.sh`: the bundle pipeline creates a new sysbake, which
existing profiles refuse.

Launcher fixes can reuse the tested Android system and sysbake. Use one only
when the image inputs are unchanged since the images were built: `git diff
--stat IMAGE_COMMIT HEAD --` followed by the `LEPTON_IMAGE_INPUTS` paths in
`image-14/scripts/lib/image-provenance.sh` must print nothing. Record full
rootfs/sysbake manifests and compatibility-input hashes before packaging, then
use the existing stage read-only, from a clean checkout of the merged release
commit (the bundle records the commit and whether the tree was clean):

```bash
bash image-14/scripts/internal/deploy-compat-x86_64.sh --package-only --execute \
  --stage-dir "$VALIDATED_STAGE" --bundle-dir "$RELEASE_BUNDLE_DIR" \
  --bundle-id v0.4.0-beta.1
```

This refreshes host runtime scripts and injected launcher hooks in a temporary
payload. It does not prepare Android or regenerate sysbake. Compare the archive's
complete Android contents against the baseline, recheck the source stage, and
verify the packaged scripts against the reviewed checkout. Stop on unexplained
Android differences. Check that the archive contains `tools/IMAGE-PROVENANCE.txt`
(it is copied only when the images folder's `BUILD-INFO.txt` matches the
stage's `build.prop`); the publisher refuses a bundle without it.
Release/tool identity changes alone must not reset game profiles (see
[Game data between launches](INSTALL-STEAM-DECK.md#game-data-between-launches)).
The existing checksum/signing and approval requirements still apply.

## Release workflow

Run everything from a clean checkout of the repository on the build machine,
with the GitHub CLI (`gh`) signed in (`gh auth login`).

### 1. Merge into `main` and push it

The release commit is the commit the bundle is made from. It must be on the
`github` remote's `main` branch:
```bash
git switch main && git pull && git push github main
```

### 2. Build the Android images

Build them from the release commit's checkout (with its submodules checked
out), so they record what they were built from in `images/BUILD-INFO.txt`:
the commit, whether the image inputs (device files, Waydroid and Valve
projects, patches) had uncommitted changes, whether the folders copied into
the Android checkout still match the repository, and whether every Lepton
patch is applied. After changes to the image or patches, run
`prepare-x86_64.sh --reset` first; see [BUILDING.md](BUILDING.md). Without
changes the build is quick (nothing is recompiled).
```bash
bash image-14/scripts/build-images-x86_64.sh --execute
```

The bundle carries this record as `tools/IMAGE-PROVENANCE.txt`. The publisher
refuses a release whose images were built with modified inputs, without every
patch applied, or from a commit whose image inputs differ from the release
commit's. Images built at an earlier commit are accepted when only other files
(scripts, docs) changed since.

### 3. Make the versioned base bundle

Make it from that exact commit, with no uncommitted changes. The bundle records
its commit and "clean" in `tools/BUNDLE-PROVENANCE.txt`, and the publisher
checks both.
```bash
git status --short          # must print nothing
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --bundle-id v0.1.0-alpha
```

### 4. Run the automated checks
```bash
bash image-14/tests/run-workflow-tests.sh
```

### 5. Test the bundle on a Steam Deck

Install it the way users will: copy the three files to the Deck's `Downloads`
and run `bash lepton-x86_64-v0.1.0-alpha.install.sh`. Then check:
- the graphics check (`tests/runtime/run-apk.sh --gpu-check --execute` in the
  install's folder) reports RADV;
- a few APK and APKM games, added with Leptron;
- Leptron's Runtimes page lists the new Runtime.

For a GApps candidate bundle (built yourself, never published as an official
release), also run the
[Google Play acceptance test](GAPPS.md#steam-deck-acceptance-test).

### 6. Check provenance and licences

Read the archive's `tools/PROVENANCE.txt` and `tools/BUNDLE-PROVENANCE.txt`.
Make sure the licences in `LICENSES/` and the bundle's `tools/licenses/` cover
what is shipped. Make sure no file came from a source you can't redistribute.

### 7. Check, sign, draft and upload

```bash
bash image-14/scripts/publish-release.sh --check   --version v0.1.0-alpha --signing-key ~/.config/lepton-release/signing-key
bash image-14/scripts/publish-release.sh --execute --version v0.1.0-alpha --signing-key ~/.config/lepton-release/signing-key
```

**`--check` changes nothing.** It verifies:
- the repository and the `gh` sign-in;
- a clean checkout;
- that the bundle's commit is on `github/main`, and that any existing tag
  points at it;
- that exactly the three files are present, and their checksums;
- that the installer is byte-identical to the one in the commit;
- the contents rules above;
- that each file is under GitHub's 2 GiB limit;
- the signature setup;
- that no **published** release with this version exists.

**`--execute`:**
1. signs the `.sha256` file (with `--signing-key`);
2. creates a **draft** release targeting the bundle's commit, with notes filled
   in from [.github/RELEASE_TEMPLATE.md](.github/RELEASE_TEMPLATE.md);
3. uploads the files;
4. verifies each uploaded file's name and size, and its SHA256 when GitHub
   reports one;
5. prints the draft's address.

Drafts are invisible to users and to the release manager. If the upload is
interrupted, run `--execute` again:
- files already uploaded and identical are skipped;
- a file that differs (for example a partial upload) is only replaced with
  `--replace-draft-assets`, and only on a draft.

Until a release key exists (see below), use `--unsigned` instead of
`--signing-key`.

### 8. Review the release notes

Open the draft on GitHub:
- **Edit the notes:** replace the closing comment with the changes since the
  previous release, and check the known limitations.
- **Check the files:** the draft must list the expected files.

### 9. Publish
```bash
bash image-14/scripts/publish-release.sh --publish --version v0.1.0-alpha
```

This checks everything again, including that the draft's files match the local
ones, and then publishes the draft:
- **Alpha, beta and rc versions:** published as prereleases, and never marked
  "latest".
- **Stable versions:** marked "latest".

GitHub creates the tag `v0.1.0-alpha` at the release commit when the release is
published.

**Once published, a release is never changed by the script.** `--check`,
`--execute` and `--publish` all refuse that version. To fix a published
release, publish a new version.

**What is never uploaded:** only the release files listed above are uploaded.
Workspaces, stages, Google inputs, signing keys and credentials never are.

## Android TV releases

The Android TV bundle is made from the same Android images and has the same
version as the standard release, but it is a separate GitHub Release with the
tag `tv-VERSION`. Release managers and Leptron skip a release that holds any
unexpected file, so TV files must never be added to a standard release.

Publish the standard release first: the TV notes link to it. Then, from the same
commit, add `--tv` in steps 3 and 7 to 9:
```bash
bash image-14/scripts/make-deck-bundle-x86_64.sh --execute --tv --bundle-id v0.1.0
bash image-14/scripts/publish-release.sh --check   --tv --version v0.1.0 --signing-key ~/.config/lepton-release/signing-key
bash image-14/scripts/publish-release.sh --execute --tv --version v0.1.0 --signing-key ~/.config/lepton-release/signing-key
bash image-14/scripts/publish-release.sh --publish --tv --version v0.1.0
```

- `--version` stays the plain version; the script adds `tv-` to the tag.
- The notes come from [.github/RELEASE_TEMPLATE_TV.md](.github/RELEASE_TEMPLATE_TV.md).
- A TV release is never marked "latest", so that stays the standard release.
- The publisher refuses a standard bundle with `--tv`, a TV bundle without it,
  and TV bundles made with `lepton-customize tv`.
- Leptron 0.1.0 does not offer TV releases. Release a newer Leptron with
  `runtime install --tv` first, or at the same time.
- In step 5, test TV apps with a controller on the Deck, and with the standard
  Runtime of the same version installed beside it.

## First stable release

The release manager preselects the newest prerelease (alpha, beta or rc)
while `PRERELEASE_PERIOD = True` in `compat_tool/tools/lepton-release-manager`.
Set it to `False` (and raise `MANAGER_VERSION`) in the commit for the first
stable release, so stable releases become the default choice.

Raise `MANAGER_VERSION` whenever the release manager changes. Current Lepton
installers leave any existing shared manager unchanged. Version 4 is the first
after v0.3.0-alpha (version 3). Released managers find later releases by
their tags and asset names (`lepton-x86_64-TAG.tar.gz`, `.sha256`,
`.install.sh`, `.sha256.sig`), so keep both unchanged.

## Release signing

**Mechanism:**
- Releases are signed with an OpenSSH key (`ssh-keygen -Y sign`, namespace
  `lepton-release`). This works on SteamOS without extra software.
- The signature covers the `.sha256` file, which lists the SHA256 of the archive
  and the installer, so it authenticates both.
- The public keys the release manager trusts are in
  [compat_tool/release-keys/allowed_signers](compat_tool/release-keys/allowed_signers),
  and remain in the bundle with the legacy manager.

**Never commit a private key.** Keep it outside the repository (for example in
`~/.config/lepton-release/`), with a passphrase, and keep a backup offline.

**Create the first key** (once):
```bash
mkdir -p ~/.config/lepton-release && chmod 700 ~/.config/lepton-release
ssh-keygen -t ed25519 -C "lepton-release-$(date +%Y)" -f ~/.config/lepton-release/signing-key
printf 'lepton-release namespaces="lepton-release" %s\n' \
    "$(cut -d' ' -f1-3 ~/.config/lepton-release/signing-key.pub)" >> compat_tool/release-keys/allowed_signers
git commit -m "release: add release signing key" compat_tool/release-keys/allowed_signers
```

**The order matters.** The key must be in `allowed_signers` in the release
commit, because that's the file the release's own manager will use. The
publisher checks this. It also refuses to publish **unsigned** releases from
then on, because the release manager rejects them.

**Verify a release by hand:**
```bash
ssh-keygen -Y verify -f allowed_signers -I lepton-release -n lepton-release \
    -s lepton-x86_64-VERSION.tar.gz.sha256.sig < lepton-x86_64-VERSION.tar.gz.sha256
sha256sum --check lepton-x86_64-VERSION.tar.gz.sha256
```

**Key rotation:**
1. Create the new key, and add its line to `allowed_signers` next to the old
   one. You can add `valid-after="YYYYMMDD"` to the new key.
2. Publish a release signed with the **old** key. Installing it gives users a
   manager that trusts both keys.
3. Sign the following releases with the new key.
4. Later, remove the old key, or limit it with `valid-before="YYYYMMDD"`.

**If a key is lost or stolen:**
1. Remove it from `allowed_signers`, add a new key, and publish a release signed
   with the new key.
2. Tell users. Their installed manager doesn't trust the new key yet, so the new
   release must be installed by hand once, as a **first installation**, from
   the GitHub page.
3. If the key was stolen, also review recent releases, and delete any that you
   didn't publish.

No trust is ever added silently: the manager never learns a key from a
download.

## Trust model

| Step | What protects it | What it does not cover |
| --- | --- | --- |
| First installation | HTTPS download from the GitHub project page; the installer checks the archive against its `.sha256` | A compromised GitHub account could replace all three files together |
| Release manager, signed release | Signature by a key in the installed `allowed_signers`; then SHA256 of each file; no redirects outside GitHub's hosts | A stolen signing key (see above) |
| Release manager, unsigned release | SHA256 of each file (detects damaged downloads) | Authenticity: the user is told so and must confirm before the installer runs |
| Google ADB | Pinned SHA256 and version in the installer | — |

The manager makes sure nothing downloaded runs before it is verified:
- files keep temporary names until they're verified;
- the installer's checksum is checked again just before it runs;
- the installer runs as the user, never as root.

## Updating the release manager

`compat_tool/tools/lepton-release-manager` has a `MANAGER_VERSION` number.
**Increase it whenever the file (or the `lepton-manage-installs` copy it uses)
changes.**

| Version | Change |
| --- | --- |
| 2 | Releases, updates, repair, signatures |
| 3 | Installs in Steam's `compatibilitytools.d` (`--steam-compat`): asks where a new tool goes, keeps each install's layout on update and repair, refuses older installers for such installs, reports Steam-folder problems |

The legacy manager remains in the bundle. The installer leaves any shared
copy in `~/.local/share/lepton-release-manager/` and its trusted keys alone.

**When it's removed:** nothing removes it automatically. Removing Lepton
Runtimes never removes it; delete the folder by hand when no Lepton needs it.

## Troubleshooting the publisher

| Message | Fix |
| --- | --- |
| `is not on github/main` | Push the commit (and `git fetch github`), or make the bundle from a pushed commit |
| `made from a checkout with uncommitted changes` | Commit, then make the bundle again |
| `installer differs` | The bundle was made with a different installer; make it again from the release commit |
| `The existing draft targets …` | Delete the draft on GitHub (or fix its target) and run `--execute` again |
| `differs … --replace-draft-assets` | A file of the draft is incomplete or different; run `--execute --replace-draft-assets` |
| `already published` | Published releases are final; release a new version |

## Maintenance release policy

`v0.n.0` changes the Android platform, rootfs or sysbake. `v0.n.m` updates host
compatibility tools while preserving profiles for the corresponding image
variant. `v0.n.m-beta.N` stabilises that release; the unsuffixed version follows
successful testing. There is no requirement to publish stable v0.4.0 first.
Never make different image variants appear compatible by changing fingerprint
validation. Test each variant independently and test both directions with data.

## v0.4.2 host packaging regression guard

The unpublished v0.4.2 candidate built from an older validated stage omitted
`lepton_session_recovery.py`, `lepton_lifecycle.py`, and `lepton_clean_slate.py`.
Rebuild the candidate from corrected main and repeat Intel and Steam Deck
acceptance before publication, including launching 2048 and the mandatory
Steam lifecycle checks below. The failed candidate must not be published.
Reuse the validated Android stage; no Android rebuild, sysbake regeneration,
fingerprint changes, or changes to existing app data are needed for this fix.

`image-14/scripts/lib/host-tools.json` is the shared host-tool inventory and mode
manifest for standard/stage-only deployment, stage-to-bundle packaging, and
bundle-to-bundle maintenance. Add new host helpers and their dependencies there.
Maintenance now refreshes the complete host-tool set, including display and
customization helpers, rather than retaining a second partial list. Android,
overlay, sysbake, and fingerprint preservation checks remain enforced.

Run these disposable-fixture regressions before producing a replacement:

```bash
python3 -B tests/test-maintenance-packaging.py
bash image-14/tests/test-deploy-packaging.sh
bash image-14/tests/test-deploy-compat-rootfs-source.sh
```

The tests inspect actual extracted host payloads, compare manifest bytes and
modes, import every local Python module without checkout imports, and exercise
recovery and lifecycle entrypoints. They also reject missing recovery,
and lifecycle modules. The Python compatibility CI matrix includes
the maintenance packaging regression under Python 3.9 through 3.15. Set
`PACKAGED_PYTHON=/path/to/python3.9` for the shell tests to execute their packaged
runtime checks with Python 3.9 as well.

## Bundle-to-bundle maintenance packaging

For v0.4.x, the dedicated entry point below can consume an original verified
published bundle without a complete build stage or AOSP checkout. Do not use
an extracted bundle as a build stage: the ordinary stage packager normalises
ownership, filters SELinux xattr records and expects stage assets. Maintenance
packaging instead streams the archive and retains every unchanged tar entry's
content and metadata, including numeric owners, permission bits, symlink and
hardlink targets and PAX records. Android is never extracted or executed.
`sysbake.xattrs` is copied verbatim, without filtering or regeneration.

Required inputs are the original published archive, its previously verified
platform baseline JSON, and this host source checkout. Keep the baseline and
detailed machine-specific records locally in ignored build/evidence directories;
tracked instructions must not link to those private records. If a baseline must
be established, verify a validated stage against the exact published archive:

```bash
python3 image-14/scripts/internal/verify-maintenance-platform.py \
  /path/to/validated-stage /path/to/published-bundle.tar.gz \
  > /tmp/lepton-platform-baseline.json
```

Use the JSON only when verification succeeds, and retain it with that archive's
checksum. An extracted archive is not a validated stage. Without a stage, obtain
the existing independently verified baseline for that exact archive rather than
inventing or weakening its platform hashes.

Compiled host helpers already present in the published bundle are retained. Stage-only ADB, image
build inputs, a sysbake workspace and the AOSP tree are unnecessary. A missing
input or differing baseline is an error; never regenerate Android to resolve it.

From a reviewed source commit, run preflight (default is read-only):

```bash
python3 image-14/scripts/internal/package-maintenance-bundle.py \
  --source bundles/lepton-x86_64-v0.4.0-beta.1.tar.gz \
  --baseline /tmp/lepton-platform-baseline.json \
  --bundle-id v0.4.1-beta.1 \
  --output bundles/candidates/lepton-x86_64-v0.4.1-beta.1.tar.gz
```

After source tests pass, repeat with `--execute`. Use a fresh candidate output
directory. The command never overwrites an archive, installer or checksum.
It creates a private temporary candidate on the output filesystem; unchanged
Android payloads never share writable filesystem hardlinks with the original.
The original archive is read-only input and its SHA256 is checked again after
packaging. Output publication uses exclusive links from the private temporary
files; these links never reference the source archive.

The explicit `HOST_FILES` allowlist replaces host management files; the packager
also explicitly replaces `compat_tool/lepton` and
`compat_tool/liblepton/liblepton.sh` so the launcher-side shutdown fix is included.
Host management documentation, `BUNDLE.json`, installation instructions
and `tools/MAINTENANCE-PROVENANCE.json` are updated. The original bundle
provenance is retained as `tools/BASE-BUNDLE-PROVENANCE.txt`, while the normal
`tools/BUNDLE-PROVENANCE.txt` records the maintenance source commit. Other host files and compiled
helpers remain from the original release. Future patches must review and test
changes to this allowlist. Provenance records the checkout commit and individual
replacement file hashes; the original image/build provenance remains intact.

Before publication, packaging compares the source archive with the recorded
rootfs, overlay, sysbake, xattr digests and runtime fingerprint. It then compares
the candidate platform trees, raw xattrs, fingerprint and unchanged tar metadata
with the source, and rechecks the source archive hash. It generates a versioned
installer from the current template and a SHA256 manifest covering both files.
Verify the manifest and archive independently:

```bash
(cd bundles/candidates && sha256sum -c lepton-x86_64-v0.4.1-beta.1.tar.gz.sha256)
gzip -t bundles/candidates/lepton-x86_64-v0.4.1-beta.1.tar.gz
python3 compat_tool/tools/lepton-compare-bundles \
  bundles/lepton-x86_64-v0.4.0-beta.1.tar.gz \
  bundles/candidates/lepton-x86_64-v0.4.1-beta.1.tar.gz --json -
```

Gzip headers and new tar entries use fixed timestamps, making output repeatable
for identical source archive, replacement files and checkout commit. Existing
archive timestamps remain unchanged. Candidate artifacts are unsigned local
outputs; packaging does not publish, push, deploy or boot Android. Run the full
host workflow suite and manual acceptance for the changed features on the target
hardware. For shutdown changes, test Steam and standalone routes, older supported tools, concurrent stop
requests, timeouts, disappearing containers, automatic cleanup and preservation
of app data. Run the real Podman regressions as well as the ordinary host suite:

```bash
LEPTON_REAL_PODMAN=1 python3 -B tests/test-container-shutdown.py
```

Record the hardware and whether the actual Steam client UI or only its
compatibility entrypoint was exercised. Detailed logs stay local; carry concise
results and remaining limitations into tracked release documentation. A
matching fingerprint establishes platform identity; it does not replace actual
bidirectional Android profile testing. Custom GApps/NDK/Widevine variants require
their own verified archive and independent baseline. The local v0.4.2-beta.3
candidate was rebuilt from the verified beta.2 archive with the same recorded
Android platform hashes. Packaged regressions, real Podman tests and archive
preservation checks passed. Manual shutdown and abandoned stopped-container
cleanup have subsequently passed Steam Deck testing; see
[shutdown validation](compat_tool/container-recovery.md#validation).


### Mandatory Steam lifecycle acceptance for v0.4.2

A compatibility-entrypoint test is insufficient to approve automatic shutdown.
Before merge or final release packaging, run the actual Steam client on Steam
Deck in Gaming Mode and Desktop Mode. For both Metrolist (background services)
and 2048, repeat launch → normal Steam exit → relaunch at least three times,
then repeat with Steam's **Stop Game** action. Also check standalone execution,
manual `leptron containers stop`, abandoned stopped-container cleanup, and
confirmation-based recovery from an existing running session.

For every exit, separately verify Android is no longer running **and** the exact
container has been removed. `exited` alone does not satisfy automatic cleanup
acceptance. Confirm that Podman responds immediately and that settings/saves,
shared files, receipts, ownership and runtime fingerprints survive relaunch.
Recovery must distinguish an active launcher, an abandoned running container,
an exited container and an unknown state; cancellation must leave the previous
session alone. A failed shutdown must refuse the second launch with recovery
instructions. Do not reset data to make a test pass.

User acceptance has confirmed exited-container retention in both v0.4.1 and
v0.4.2; record that as inherited behaviour. A still-running container that blocks
relaunch is a separate failure. Beta.3 manual stop and stopped-container cleanup
passed Steam Deck testing, but its automatic Steam exit was not reliable. The
beta.4 guardian/recovery correction requires fresh actual-client acceptance;
local signal, service and Podman tests do not substitute for these checks.
