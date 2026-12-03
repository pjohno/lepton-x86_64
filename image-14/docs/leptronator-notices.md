# Leptronator payload: licences and notices

A Lepton bundle built with Leptronator adds an ARM64 native bridge to the
Android 14 rootfs: x86_64 host libraries from
[Leptronator](https://github.com/pjohno/leptronator) and ARM64 guest
libraries built in the same Android checkout. This page lists which licence
and notice texts cover those files and where they come from. It records a
review. It is not legal advice and does not by itself authorise public
distribution of a bundle.

## Where the texts are

`image-14/scripts/internal/collect-leptronator-payload.sh` writes the texts
into the payload's `licenses/` directory, and the bundle carries them in
`compat_tool/leptronator-provenance/licenses/`:

- `LICENSE`, `NOTICE` and `LICENSES/*` from the pinned Leptronator commit;
- `NBS-LICENSE` and `NBS-NOTICE` from the pinned native_bridge_support commit;
- `TETO-NOTICE` (`image-14/leptronator/TETO-NOTICE`) for the Teto changes
  carried in Leptronator;
- `aosp/*`: texts copied from the Android checkout the payload was built in;
- `PAYLOAD-NOTICES.txt`: every payload file with the texts that apply to it.

The table that drives this is `image-14/leptronator/payload-notices.txt`.
The collector fails if a named text is missing, if a table line matches no
payload file, or if a payload file has no text, so a new library in a
future pin cannot ship without a decision here.

## Review (android-14.0.0_r75, Leptronator v0.1.0-alpha.1 sources)

The AOSP texts are the `license_text` entries of each project's
`license {}` module in its `Android.bp`, the same texts Android's own
`NOTICE.xml.gz` is generated from. The Lepton image's NOTICE does not
cover these guest libraries, because they are built for the separate
`leptronator_x86_64` product, so the payload ships its own copies.

| Payload files | Source | Texts |
|---|---|---|
| `libberberis_arm64.so`, `libberberis_exec_region.so`, `libberberis_proxy_*.so`, `cpuinfo.arm64.txt`, `ld.config.arm64.txt` | Leptronator (Digitalis, Berberis) | `LICENSE`, `NOTICE`; `TETO-NOTICE` for `libberberis_arm64.so` |
| statically linked into the host libraries | LLVM libc++/libc++abi 18 (clang-r510928); AOSP `external/zlib`; AOSP `system/libbase`, `libziparchive` (Apache-2.0) | `LLVM-Apache-2.0-WITH-LLVM-exception.txt`, `zlib.txt`, `LICENSE` |
| `linker64`, `app_process64`, `libnative_bridge_vdso.so` and the guest halves of proxied libraries (`libc`, `libm`, `libEGL`, `libGLESv*`, `libvulkan`, `libandroid`, …) | native_bridge_support | `NBS-LICENSE`, `NBS-NOTICE` |
| `libc.so`, `libstdc++.so`, `linker64`, `ld-android.so` | `bionic/libc`, `bionic/linker` | `aosp/bionic-libc-NOTICE`, `aosp/bionic-linker-NOTICE` |
| allocators and string routines in `libc.so` | `external/scudo`, `external/gwp_asan`, `external/jemalloc_new`, Arm optimized-routines | `aosp/scudo-LICENSE.TXT`, `aosp/gwp_asan-LICENSE.TXT`, `aosp/jemalloc-COPYING`, `Arm-optimized-routines-…txt` |
| `libm.so` | `bionic/libm` | `aosp/bionic-libm-NOTICE` |
| `libdl.so`, `libdl_android.so` | `bionic/libdl` | `aosp/bionic-libdl-NOTICE` |
| `libc++.so` | `external/libcxx`, `external/libcxxabi` | `aosp/libcxx-LICENSE.TXT`, `aosp/libcxxabi-LICENSE.TXT`, `aosp/libcxxabi-NOTICE` |
| `libcompiler_rt.so` | `external/compiler-rt` | `aosp/compiler-rt-LICENSE.TXT`, `aosp/compiler-rt-NOTICE` |
| `libcrypto.so`, `libssl.so` | `external/boringssl` | `aosp/boringssl-NOTICE` |
| `libandroidicu.so`, `libicu.so`, `libicuuc.so`, `libicui18n.so` | `external/icu` | `aosp/icu-NOTICE`, `aosp/icu4c-LICENSE` |
| `libsqlite.so` | `external/sqlite` (public domain) | `aosp/sqlite-NOTICE` |
| `libz.so` | `external/zlib` | `zlib.txt` (identical to the AOSP `LICENSE`) |
| `libbase.so`, `libcutils.so`, `libutils.so`, `libsync.so`, `liblog.so` | `system/libbase`, `system/core`, `system/logging` | `aosp/<project>-NOTICE` |
| `libvndksupport.so` | `system/core/libvndksupport` (Android-Apache-2.0, no project NOTICE) | `aosp/Android-Apache-2.0-LICENSE` |

Checks made during the review:

- The guest `libc.so` contains the Scudo, GWP-ASan and jemalloc allocators;
  `libz.so` is zlib 1.3.0.1.
- `LICENSES/zlib.txt` and `LICENSES/Arm-optimized-routines-…txt` in
  Leptronator are byte-identical to the AOSP `external/zlib` and
  `external/arm-optimized-routines` licence files, so they are not copied
  twice.
- The guest `libc++.so` is AOSP's `external/libcxx`, not the clang-r510928
  libc++ 18 linked into the host libraries, so it has its own texts.

## Open items

- Digitalis's translator sources have no licence file of their own. The
  maintainer has assessed them as Apache-2.0 (Leptronator's
  `leptronator/docs/PROVENANCE.md`); 27 files added by Digitalis carry no
  licence header, and that uncertainty is recorded there.
- `PROVENANCE.txt` and the injection report record absolute paths of the
  build machine (Android checkout, source rootfs, payload directory).
  Review or regenerate them before publishing a bundle.
- Public distribution of Leptronator bundles has not been authorised.
