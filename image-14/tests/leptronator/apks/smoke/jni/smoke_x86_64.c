// Leptronator x86_64 control: the same functions with portable builtins, built
// for x86_64 only, so it runs natively without the native bridge.
#include <stdint.h>

typedef void* JNIEnv_;
typedef int64_t jlong;
typedef int32_t jint;

__attribute__((visibility("default"))) jlong
Java_dev_lepton_leptronator_smoke_Native_rbit(JNIEnv_* e, void* c, jlong a) {
  (void)e; (void)c; return (jlong)__builtin_bitreverse64((uint64_t)a);
}
__attribute__((visibility("default"))) jlong
Java_dev_lepton_leptronator_smoke_Native_umulh(JNIEnv_* e, void* c, jlong a, jlong b) {
  (void)e; (void)c;
  return (jlong)(uint64_t)(((unsigned __int128)(uint64_t)a * (uint64_t)b) >> 64);
}
__attribute__((visibility("default"))) jint
Java_dev_lepton_leptronator_smoke_Native_clz(JNIEnv_* e, void* c, jlong a) {
  (void)e; (void)c; return a == 0 ? 64 : __builtin_clzll((uint64_t)a);
}
__attribute__((visibility("default"))) jint
Java_dev_lepton_leptronator_smoke_Native_neonPopcount(JNIEnv_* e, void* c, jlong a) {
  (void)e; (void)c; return __builtin_popcountll((uint64_t)a);
}
__attribute__((visibility("default"))) jint
Java_dev_lepton_leptronator_smoke_Native_compiledForArm64(JNIEnv_* e, void* c) {
  (void)e; (void)c; return 0;
}
