#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the Leptronator test APKs from in-tree prebuilts only (no Gradle, no
# SDK download): clang-r510928, JDK 17, android.jar (API 34), aapt2, d8,
# zipalign and apksigner from prebuilts/sdk/tools, signed with the AOSP test key.
#
#   build-test-apks.sh OUT_DIR
#
# Produces, in OUT_DIR:
#   leptronator-smoke-arm64.apk   lib/arm64-v8a only (AArch64 inline asm)
#   leptronator-smoke-x86_64.apk  lib/x86_64 only (control, runs natively)
#   SHA256SUMS
# The AOSP tree is only read. Environment: LEPTRONATOR_TREE (required).
set -Eeuo pipefail

TREE=${LEPTRONATOR_TREE:?Set LEPTRONATOR_TREE to the prepared Android checkout that built Leptronator}
OUT=${1:?Usage: $0 OUT_DIR}
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SRC=$HERE/smoke

CLANG=$TREE/prebuilts/clang/host/linux-x86/clang-r510928/bin/clang
JDK=$TREE/prebuilts/jdk/jdk17/linux-x86
TOOLS=$TREE/prebuilts/sdk/tools/linux
ANDROID_JAR=$TREE/prebuilts/sdk/34/public/android.jar
KEY=$TREE/build/make/target/product/security/testkey

for f in "$CLANG" "$JDK/bin/javac" "$TOOLS/bin/aapt2" "$TOOLS/lib/d8.jar" "$TOOLS/lib/apksigner.jar" \
         "$TOOLS/bin/zipalign" "$ANDROID_JAR" "$KEY.pk8" "$KEY.x509.pem"; do
    [[ -e "$f" ]] || { echo "FAIL: missing $f" >&2; exit 1; }
done
export PATH=$JDK/bin:$PATH

WORK=$(mktemp -d)
trap 'rm -rf -- "$WORK"' EXIT
mkdir -p "$OUT"

# Java: compile once, dex once.
mkdir -p "$WORK/classes" "$WORK/dex"
javac --release 11 -classpath "$ANDROID_JAR" \
    -d "$WORK/classes" $(find "$SRC/java" -name '*.java' | sort)
java -cp "$TOOLS/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 29 --lib "$ANDROID_JAR" \
    --output "$WORK/dex" $(find "$WORK/classes" -name '*.class' | sort)

build_variant() {  # abi clang-target source package-suffix
    local abi=$1 target=$2 csrc=$3 suffix=$4 d="$WORK/$1"
    mkdir -p "$d/lib/$abi"
    "$CLANG" --target="$target" -ffreestanding -nostdlib -fPIC -shared -O2 -Wall -Werror \
        -fuse-ld=lld -Wl,-soname,libleptronator_smoke.so -Wl,--build-id=sha1 -Wl,-z,noexecstack \
        -o "$d/lib/$abi/libleptronator_smoke.so" "$SRC/jni/$csrc"
    "$TOOLS/bin/aapt2" link -o "$d/base.apk" --manifest "$SRC/AndroidManifest.xml" -I "$ANDROID_JAR" \
        --rename-manifest-package "dev.lepton.leptronator.smoke.$suffix" \
        --min-sdk-version 29 --target-sdk-version 34
    cp "$WORK/dex/classes.dex" "$d/classes.dex"
    (cd "$d" && zip -q -X -0 base.apk "lib/$abi/libleptronator_smoke.so" && zip -q -X base.apk classes.dex)
    "$TOOLS/bin/zipalign" -f -p 4 "$d/base.apk" "$d/aligned.apk"
    java -jar "$TOOLS/lib/apksigner.jar" sign --key "$KEY.pk8" --cert "$KEY.x509.pem" \
        --out "$OUT/leptronator-smoke-$suffix.apk" "$d/aligned.apk"
    java -jar "$TOOLS/lib/apksigner.jar" verify "$OUT/leptronator-smoke-$suffix.apk"
    echo "built $OUT/leptronator-smoke-$suffix.apk ($abi)"
}

build_variant arm64-v8a aarch64-linux-android29 smoke_arm64.c arm64
build_variant x86_64 x86_64-linux-android29 smoke_x86_64.c x86_64

(cd "$OUT" && sha256sum leptronator-smoke-arm64.apk leptronator-smoke-x86_64.apk > SHA256SUMS && cat SHA256SUMS)
