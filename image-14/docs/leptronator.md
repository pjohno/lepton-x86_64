# Leptronator in Lepton

From v0.5.0, Lepton's standard x86_64 bundle runs ARM64 Android apps
through Leptronator, an ARM64-to-x86_64 native bridge derived from
Digitalis and AOSP Berberis, compiled from source during the build. Google's
NDK translation stays available only for development comparison bundles
(`--with-ndk`); `--native-only` builds a bundle without any ARM64 support.
BUILDING.md has the step-by-step build; this page describes how the pieces
fit together.

## Sources

[`image-14/leptronator/sources.lock`](../leptronator/sources.lock) pins two
repositories by full commit hash:

| Repository | AOSP project | Contents |
|---|---|---|
| [pjohno/leptronator](https://github.com/pjohno/leptronator) | `frameworks/libs/binary_translation` | translator, host proxies, Android 14 build adaptations, Route A static libc++ 18 |
| [pjohno/platform_frameworks_libs_native_bridge_support](https://github.com/pjohno/platform_frameworks_libs_native_bridge_support) | `frameworks/libs/native_bridge_support` | guest linker and bionic, guest halves of proxied libraries, proxy generators |

The lock also records the Android manifest, toolchain, lunch target and the
upstream Teto patches carried in Leptronator. The build checks that the
prepared checkout matches the manifest and toolchain before it compiles.

To move to a new translator revision, commit and push the change to the
translator repository, build the new pair, run the payload audits and the
test APKs (`image-14/tests/leptronator/`), and only then change
`sources.lock`. Lepton never builds unpinned translator sources.

## Build and packaging

1. `image-14/scripts/build-leptronator-x86_64.sh --check-sources` fetches
   only the two pinned commits into a temporary directory, so missing
   access fails before any long build. `do_build_x86_64.sh` runs it first.
2. `build-leptronator-x86_64.sh --execute` checks the pins out in the
   prepared Android checkout, installs the build-only product
   `aosp_leptronator_x86_64` (`image-14/leptronator/product/`), builds the
   targets in `image-14/leptronator/build-targets.txt` in the Ubuntu 26
   builder, and collects the payload:
   - `payload/`: the allow-listed x86_64 host libraries, ARM64 guest
     libraries, guest linker, `app_process64` and configuration. A modified
     guest library ships only together with its host proxy.
   - `SHA256SUMS`, `INVENTORY.txt` (size, machine and `NEEDED` per file),
     `PROVENANCE.txt` (pins, Android manifest, builder image, toolchain),
     `CXX_ABI_AUDIT.*`.
   - `licenses/`: licence and notice texts for every payload file; see
     [leptronator-notices.md](leptronator-notices.md).
3. `make-deck-bundle-x86_64.sh` (or `--leptronator-payload DIR` to reuse a
   verified payload) injects it into a fresh copy of the Android 14 rootfs
   with `image-14/scripts/internal/inject-leptronator.sh`. The injector
   sets the native bridge and ABI properties, verifies that every other
   file is unchanged, and writes its report, the payload records and the
   licences to `compat_tool/leptronator-provenance/` in the bundle.
   `BUNDLE.json` records `"translator": "leptronator"`.

The incremental builder (`build-incremental-bundle-x86_64.sh`) builds the
translator into its own output folder unless `--leptronator-payload`,
`--with-ndk` or `--native-only` is given.

## On the Deck

`lepton-customize` recognises Leptronator bundles: it checks every payload
file against `payload-SHA256SUMS`, keeps the provenance directory, adds
GApps and Widevine without touching the translator, and refuses to add NDK
translation. The launcher treats the bundle as ARM64-capable, so
ARM64-only `.apkm` games run. `lepton-install-bundle --tool-only` installs
a bundle as an additional Steam tool for side-by-side testing.

## Open work before a public release

| Area | Work |
|---|---|
| Reproducibility | Build the payload from independent output directories and account for embedded build paths and ELF build IDs. `PROVENANCE.txt` and the injection report record absolute build-machine paths. |
| Upgrades | Profiles are pinned to their image by content (`profile.json`), so two Leptronator builds are told apart, and `leptron profile migrate` moves a profile between images with a backup and a validation boot ([android-library.md](../../compat_tool/android-library.md#moving-a-game-to-another-android-image-leptron-migrate)). Still to do: prove upgrades from NDK-translated profiles on cloned profiles; until then `leptron profile migrate` refuses NDK to Leptronator. |
| Compatibility and performance | Compare matched CPU workloads and GLES/Vulkan games with NDK translation, including frame times, sustained load, memory and stability; finish Steam Deck Gaming Mode checks; decide how to handle camera2 NDK, NNAPI and private Android libraries where apps need them. |
| Distribution | Resolve the provenance items in Leptronator's `leptronator/docs/PROVENANCE.md` (27 Digitalis files without licence headers) and the open items in [leptronator-notices.md](leptronator-notices.md). Keep Google inputs and commercial APKs out of public archives. |

## NDK translation is deprecated

From v0.5.0, Leptronator is the only ARM64 translator in the standard
bundles. Google's NDK translation is deprecated:

- It is built only for development comparison bundles (`--with-ndk`, from
  Google inputs you supply); release bundles do not include it.
- Its options (`LEPTON_NDK_TRANSLATION_MODE`, `LEPTON_NDK_COMPAT`, the auxv
  shim in `compat_tool/liblepton/ndk_auxv/`) apply only to those bundles; a
  Leptronator or native bundle ignores them.
- A profile made with an NDK bundle keeps running on that bundle (its pin
  names the image). `leptron profile migrate` refuses to move it to Leptronator until
  that path is proven on cloned profiles; starting the game afresh on the new
  bundle is the alternative. Profiles from bundles without an ARM64
  translator can be migrated to a Leptronator bundle, subject to the other
  checks `leptron profile migrate` makes.

Once Leptronator has replaced NDK translation in testing, the NDK-specific
build options, payload tools, auxv shim and launcher paths will be removed in
a later release. The archived NDK comparison builds stay available.
