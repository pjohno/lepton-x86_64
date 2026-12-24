# Leptronator test fixtures

Leptronator is the ARM64-to-x86_64 native bridge for Lepton. It is derived
from Digitalis and AOSP Berberis. The normal build compiles it with
`image-14/scripts/build-leptronator-x86_64.sh` from the pins in
[`image-14/leptronator/sources.lock`](../../leptronator/sources.lock); see
BUILDING.md and [image-14/docs/leptronator.md](../../docs/leptronator.md).

This directory holds the sources of the ARM64 and x86_64 JNI test APKs.
They test the whole container (translator, guest libraries, proxies,
graphics drivers and launcher), not the translator alone.

## Building the APKs

The scripts use only prebuilts from the prepared Android checkout (clang,
JDK 17, `android.jar` for API 34, aapt2, d8, zipalign, apksigner and the
AOSP test key). The ARM64 JNI libraries link against the guest libraries
that the translator build installed in
`out/target/product/leptronator_x86_64/system/lib64/arm64/`, so build the
translator first. The checkout is only read.

```sh
export LEPTRONATOR_TREE=/path/to/prepared/aosp    # LEPTON_WORKSPACE/aosp
image-14/tests/leptronator/apks/build-test-apks.sh OUT_DIR   # smoke APKs
image-14/tests/leptronator/apks/build-check-apk.sh OUT_DIR   # CPU feature checks
CHECK=gles    image-14/tests/leptronator/apks/build-check-apk.sh OUT_DIR
CHECK=vulkan  image-14/tests/leptronator/apks/build-check-apk.sh OUT_DIR
CHECK=goprobe image-14/tests/leptronator/apks/build-check-apk.sh OUT_DIR
```

`ABI=x86_64` builds the native control of a check APK; it links against the
platform libraries of a Lepton rootfs given in `LEPTON_ROOTFS`.
`CPU_CORRECTNESS=1` adds FPCR rounding, large private reservation and
SIGTRAP checks to the CPU fixture. Use a separate output directory to keep
both that APK and the standard CPU fixture.

## Running them

Run an APK with `tests/runtime/run-apk.sh --app --expect-abi arm64-v8a` on
a test stage. For the Vulkan fixture, check for
`LEPTRONATOR_VULKAN RESULT=PASS` in `app-logcat.log`, the green frame in
`screen.png`, and the guest `libvulkan.so`, the host proxy and the selected
Vulkan driver in `app-maps.txt`.

## Where changes belong

| Change | Repository |
|---|---|
| Translation engine, JIT, CPU features, syscalls, signals, memory, JNI, translator-side proxies, Android 14 build adaptations, Route A libc++ 18 modules, payload audits | [pjohno/leptronator](https://github.com/pjohno/leptronator) |
| Guest bionic, guest linker, proxy generation, native bridge product packages | [pjohno/platform_frameworks_libs_native_bridge_support](https://github.com/pjohno/platform_frameworks_libs_native_bridge_support) |
| Translator product, payload collection, notices, injection, sysbake, bundles, test APKs, runtime harness, launcher and Steam integration | this repository (Lepton) |

The collector, injector, test APKs and product stay in Lepton because they
encode Lepton's rootfs layout, properties and exclusion policy, or inherit
its device configuration. Moving them would make Leptronator depend on
Lepton.
