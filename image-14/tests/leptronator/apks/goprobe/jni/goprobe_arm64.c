// SPDX-License-Identifier: MIT
// JNI shim for the Go runtime probe (works for arm64-v8a and x86_64 builds).
#include <jni.h>
#include <stdint.h>

extern int64_t LeptronatorGoProbe(void);

JNIEXPORT jlong JNICALL Java_dev_lepton_leptronator_goprobe_Native_probe(JNIEnv* env, jclass cls) {
  (void)env;
  (void)cls;
  return (jlong)LeptronatorGoProbe();
}
