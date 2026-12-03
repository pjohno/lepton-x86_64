// Leptronator ARM64 smoke test: results computed with AArch64-only instructions.
// Freestanding: no libc, no DT_NEEDED, so only the translator and guest linker
// are exercised. Built with -ffreestanding -nostdlib for aarch64-linux-android29.
#include <stdint.h>

typedef void* JNIEnv_;  // JNI argument types are only passed through.
typedef int64_t jlong;
typedef int32_t jint;

__attribute__((visibility("default"))) jlong
Java_dev_lepton_leptronator_smoke_Native_rbit(JNIEnv_* env, void* cls, jlong a) {
  (void)env; (void)cls;
  uint64_t r;
  __asm__("rbit %0, %1" : "=r"(r) : "r"((uint64_t)a));
  return (jlong)r;
}

__attribute__((visibility("default"))) jlong
Java_dev_lepton_leptronator_smoke_Native_umulh(JNIEnv_* env, void* cls, jlong a, jlong b) {
  (void)env; (void)cls;
  uint64_t r;
  __asm__("umulh %0, %1, %2" : "=r"(r) : "r"((uint64_t)a), "r"((uint64_t)b));
  return (jlong)r;
}

__attribute__((visibility("default"))) jint
Java_dev_lepton_leptronator_smoke_Native_clz(JNIEnv_* env, void* cls, jlong a) {
  (void)env; (void)cls;
  uint64_t r;
  __asm__("clz %0, %1" : "=r"(r) : "r"((uint64_t)a));
  return (jint)r;
}

// NEON: per-byte popcount (CNT) then horizontal add (ADDV) = popcount(a).
__attribute__((visibility("default"))) jint
Java_dev_lepton_leptronator_smoke_Native_neonPopcount(JNIEnv_* env, void* cls, jlong a) {
  (void)env; (void)cls;
  uint64_t r;
  __asm__("fmov d0, %1\n\t"
          "cnt v0.8b, v0.8b\n\t"
          "addv b0, v0.8b\n\t"
          "umov %w0, v0.b[0]"
          : "=r"(r) : "r"((uint64_t)a) : "v0");
  return (jint)r;
}

// Reports which instruction set this code was compiled for.
__attribute__((visibility("default"))) jint
Java_dev_lepton_leptronator_smoke_Native_compiledForArm64(JNIEnv_* env, void* cls) {
  (void)env; (void)cls;
  return 1;
}
