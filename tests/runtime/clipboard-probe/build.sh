#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the clipboard probe APK (Java only) from a prepared Android checkout's
# prebuilts, as image-14/tests/leptronator/apks/build-test-apks.sh does.
#   build.sh AOSP_DIR OUT_APK
set -Eeuo pipefail
TREE=${1:?Usage: $0 AOSP_DIR OUT_APK}
OUT=${2:?Usage: $0 AOSP_DIR OUT_APK}
SRC=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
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
mkdir -p "$WORK/classes" "$WORK/dex"
javac --release 11 -classpath "$ANDROID_JAR" -d "$WORK/classes" $(find "$SRC/java" -name '*.java' | sort)
java -cp "$TOOLS/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 29 --lib "$ANDROID_JAR" \
    --output "$WORK/dex" $(find "$WORK/classes" -name '*.class' | sort)
"$TOOLS/bin/aapt2" link -o "$WORK/base.apk" --manifest "$SRC/AndroidManifest.xml" -I "$ANDROID_JAR" \
    --min-sdk-version 29 --target-sdk-version 34
mkdir -p "$WORK/lib/x86_64"
"$CLANG" --target=x86_64-linux-android29 -ffreestanding -nostdlib -fPIC -shared -O2 -Wall -Werror \
    -fuse-ld=lld -Wl,-soname,libclipboardprobe.so -Wl,--build-id=sha1 -Wl,-z,noexecstack \
    -o "$WORK/lib/x86_64/libclipboardprobe.so" "$SRC/jni/stub.c"
(cd "$WORK" && zip -q -X -0 base.apk lib/x86_64/libclipboardprobe.so)
(cd "$WORK/dex" && zip -q -X "$WORK/base.apk" classes.dex)
"$TOOLS/bin/zipalign" -f -p 4 "$WORK/base.apk" "$WORK/aligned.apk"
java -jar "$TOOLS/lib/apksigner.jar" sign --key "$KEY.pk8" --cert "$KEY.x509.pem" --out "$OUT" "$WORK/aligned.apk"
java -jar "$TOOLS/lib/apksigner.jar" verify "$OUT"
echo "built $OUT"
