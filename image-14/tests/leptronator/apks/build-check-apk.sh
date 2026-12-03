#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build an ARM64-only Leptronator check APK from in-tree prebuilts. The JNI
# library links against guest libraries built in the tree (product output
# system/lib64/arm64/), so its NEEDED entries are real guest libraries.
#
#   build-check-apk.sh OUT_DIR                     CPU feature-reporting checks
#   CPU_CORRECTNESS=1 build-check-apk.sh OUT_DIR   also run CPU correctness probes
#   CHECK=gles build-check-apk.sh OUT_DIR          GLES rendering checks
#   CHECK=vulkan build-check-apk.sh OUT_DIR        Vulkan swapchain and pixel checks
#   CHECK=goprobe build-check-apk.sh OUT_DIR       Go runtime probe
# Environment: LEPTRONATOR_TREE (required), ABI (arm64-v8a or x86_64),
# LEPTON_ROOTFS (required for ABI=x86_64).
set -Eeuo pipefail

TREE=${LEPTRONATOR_TREE:?Set LEPTRONATOR_TREE to the prepared Android checkout that built Leptronator}
OUT=${1:?Usage: $0 OUT_DIR}
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
CHECK=${CHECK:-cpuchecks}
ABI=${ABI:-arm64-v8a}
case "$ABI" in
    arm64-v8a) TARGET=aarch64-linux-android29 LIBDIR=lib64/arm64 SUFFIX=arm64 ;;
    # The translator product builds only the ARM64 bridge parts, so the x86_64
    # control links against the platform libraries of Lepton's rootfs (read-only).
    x86_64) TARGET=x86_64-linux-android29 LIBDIR=lib64 SUFFIX=x86_64
            PRODUCT=${LEPTON_ROOTFS:?Set LEPTON_ROOTFS to a Lepton rootfs for the x86_64 control} ;;
    *) echo "FAIL: unknown ABI=$ABI" >&2; exit 1 ;;
esac
case "$CHECK" in
    cpuchecks) LIBS=(libc.so) ;;
    gles) LIBS=(libEGL.so libGLESv2.so libandroid.so libc.so) ;;
    vulkan) LIBS=(libvulkan.so libandroid.so libc.so) ;;
    goprobe) LIBS=(libc.so) ;;
    *) echo "FAIL: unknown CHECK=$CHECK" >&2; exit 1 ;;
esac
SRC=$HERE/$CHECK
PRODUCT=${PRODUCT:-$TREE/out/target/product/leptronator_x86_64}

CLANG=$TREE/prebuilts/clang/host/linux-x86/clang-r510928/bin/clang
JDK=$TREE/prebuilts/jdk/jdk17/linux-x86
TOOLS=$TREE/prebuilts/sdk/tools/linux
ANDROID_JAR=$TREE/prebuilts/sdk/34/public/android.jar
KEY=$TREE/build/make/target/product/security/testkey
GUEST_LIBS=()
for l in "${LIBS[@]}"; do
    if [[ "$ABI" == x86_64 && "$l" == libc.so ]]; then
        GUEST_LIBS+=("$PRODUCT/system/apex/com.android.runtime/lib64/bionic/libc.so")
    else
        GUEST_LIBS+=("$PRODUCT/system/$LIBDIR/$l")
    fi
done
SYSROOT_INC=$TREE/bionic/libc/include
JNI_INC=$TREE/libnativehelper/include_jni

for f in "$CLANG" "$JDK/bin/javac" "$TOOLS/bin/aapt2" "$TOOLS/lib/d8.jar" "$TOOLS/lib/apksigner.jar" \
         "$TOOLS/bin/zipalign" "$ANDROID_JAR" "$KEY.pk8" "$KEY.x509.pem" "${GUEST_LIBS[@]}" "$JNI_INC/jni.h"; do
    [[ -e "$f" ]] || { echo "FAIL: missing $f" >&2; exit 1; }
done
export PATH=$JDK/bin:$PATH

WORK=$(mktemp -d)
trap 'rm -rf -- "$WORK"' EXIT
mkdir -p "$OUT" "$WORK/classes" "$WORK/dex" "$WORK/apk/lib/$ABI"

javac --release 11 -classpath "$ANDROID_JAR" -d "$WORK/classes" $(find "$SRC/java" -name '*.java' | sort)
java -cp "$TOOLS/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 29 --lib "$ANDROID_JAR" \
    --output "$WORK/dex" $(find "$WORK/classes" -name '*.class' | sort)

# Headers: bionic's arm64 uapi/kernel headers from the tree.
EXTRA_LIBS=()
EXTRA_CFLAGS=()
if [[ "$CHECK" == cpuchecks && "${CPU_CORRECTNESS:-0}" == 1 ]]; then
    EXTRA_CFLAGS+=(-DLEPTON_CPU_CORRECTNESS)
    EXTRA_LIBS+=("$PRODUCT/system/$LIBDIR/libdl.so")
fi
if [[ "$CHECK" == goprobe ]]; then
    # Build the Go probe library from source with the tree's Go toolchain, linking
    # its cgo runtime against the same platform/guest libraries.
    GO=$TREE/prebuilts/go/linux-x86/bin/go
    goarch=$([[ $ABI == x86_64 ]] && echo amd64 || echo arm64)
    mkdir -p "$WORK/golibs" "$WORK/gocache" "$WORK/gopath"
    for l in "${GUEST_LIBS[@]}"; do ln -sf "$l" "$WORK/golibs/$(basename "$l")"; done
    gl=$([[ $ABI == x86_64 ]] && echo "$PRODUCT/system/lib64" || echo "$PRODUCT/system/lib64/arm64")
    for l in libdl.so liblog.so; do ln -sf "$gl/$l" "$WORK/golibs/$l"; done
    (cd "$SRC/go" && HOME=$WORK GOCACHE=$WORK/gocache GOPATH=$WORK/gopath GOTOOLCHAIN=local GOFLAGS=-trimpath \
        GOPROBE_TARGET=$TARGET GOPROBE_TREE=$TREE GOPROBE_CLANG=$CLANG GOPROBE_LIBDIR=$WORK/golibs \
        GOPROBE_ASM=$([[ $ABI == x86_64 ]] && echo x86 || echo arm64) \
        CGO_ENABLED=1 GOOS=android GOARCH=$goarch CC=$SRC/cc-wrapper.sh \
        "$GO" build -buildmode=c-shared -o "$WORK/apk/lib/$ABI/libgoprobe.so" .)
    # Go c-shared output has no SONAME: link by -l so NEEDED is "libgoprobe.so".
    EXTRA_LIBS=(-L"$WORK/apk/lib/$ABI" -lgoprobe)
fi

"$CLANG" --target="$TARGET" -fPIC -shared -O2 -Wall -Werror -nostdlib "${EXTRA_CFLAGS[@]}" \
    -isystem "$TREE/bionic/libc/include" \
    -isystem "$TREE/bionic/libc/kernel/uapi" \
    -isystem "$TREE/bionic/libc/kernel/uapi/asm-$([[ $ABI == x86_64 ]] && echo x86 || echo arm64)" \
    -isystem "$TREE/bionic/libc/kernel/android/uapi" \
    -isystem "$JNI_INC" \
    -isystem "$TREE/frameworks/native/opengl/include" \
    -isystem "$TREE/frameworks/native/include" \
    -isystem "$TREE/frameworks/native/libs/nativewindow/include" \
    -isystem "$TREE/frameworks/native/libs/arect/include" \
    -isystem "$TREE/frameworks/native/libs/nativebase/include" \
    -isystem "$TREE/external/vulkan-headers/include" \
    -fuse-ld=lld -Wl,-soname,libleptronator_$CHECK.so -Wl,--build-id=sha1 -Wl,-z,noexecstack \
    -Wl,--no-undefined "${GUEST_LIBS[@]}" "${EXTRA_LIBS[@]}" \
    -o "$WORK/apk/lib/$ABI/libleptronator_$CHECK.so" "$SRC/jni/${CHECK}_arm64.c"

RENAME=()
[[ "$ABI" == arm64-v8a ]] || RENAME=(--rename-manifest-package "dev.lepton.leptronator.$CHECK.$SUFFIX")
"$TOOLS/bin/aapt2" link -o "$WORK/apk/base.apk" --manifest "$SRC/AndroidManifest.xml" -I "$ANDROID_JAR" \
    --min-sdk-version 29 --target-sdk-version 34 "${RENAME[@]}"
cp "$WORK/dex/classes.dex" "$WORK/apk/classes.dex"
(cd "$WORK/apk" && zip -q -X -0 base.apk lib/"$ABI"/*.so && zip -q -X base.apk classes.dex)
"$TOOLS/bin/zipalign" -f -p 4 "$WORK/apk/base.apk" "$WORK/apk/aligned.apk"
java -jar "$TOOLS/lib/apksigner.jar" sign --key "$KEY.pk8" --cert "$KEY.x509.pem" \
    --out "$OUT/leptronator-$CHECK-$SUFFIX.apk" "$WORK/apk/aligned.apk"
java -jar "$TOOLS/lib/apksigner.jar" verify "$OUT/leptronator-$CHECK-$SUFFIX.apk"
(cd "$OUT" && sha256sum "leptronator-$CHECK-$SUFFIX.apk" > "$CHECK-$SUFFIX.SHA256SUMS" && cat "$CHECK-$SUFFIX.SHA256SUMS")
