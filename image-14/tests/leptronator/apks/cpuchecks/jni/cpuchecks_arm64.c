// SPDX-License-Identifier: MIT
// Leptronator device-side CPU feature-reporting checks (ARM64-only JNI).
// Reads every guest-visible view of the CPU from translated ARM64 code and
// reports them, with consistency verdicts, as one text block:
//   getauxval(AT_HWCAP/AT_HWCAP2/AT_PAGESZ/AT_RANDOM)
//   /proc/self/auxv (absolute and dirfd-relative opens)
//   /proc/cpuinfo as guest code sees it
//   MRS MIDR_EL1, CTR_EL0, DCZID_EL0, CNTFRQ_EL0, CNTVCT_EL0
// and executes one instruction per advertised feature with a known answer.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdarg.h>
#include <fcntl.h>
#include <jni.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/mman.h>
#include <pthread.h>
#include <ucontext.h>
#include <unistd.h>

#ifndef AT_HWCAP2
#define AT_HWCAP2 26
#endif

static const char* kHwcapNames[32] = {
    "fp", "asimd", "evtstrm", "aes", "pmull", "sha1", "sha2", "crc32",
    "atomics", "fphp", "asimdhp", "cpuid", "asimdrdm", "jscvt", "fcma", "lrcpc",
    "dcpop", "sha3", "sm3", "sm4", "asimddp", "sha512", "sve", "asimdfhm",
    "dit", "uscat", "ilrcpc", "flagm", "ssbs", "sb", "paca", "pacg"};

static char g_out[8192];
static size_t g_len;
static int g_fail;

static void out(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
static void out(const char* fmt, ...) {
  va_list ap;
  va_start(ap, fmt);
  int n = vsnprintf(g_out + g_len, sizeof(g_out) - g_len, fmt, ap);
  va_end(ap);
  if (n > 0) g_len += (size_t)n < sizeof(g_out) - g_len ? (size_t)n : sizeof(g_out) - g_len - 1;
}

static void check(int ok, const char* what) {
  out("CHECK %s %s\n", ok ? "PASS" : "FAIL", what);
  if (!ok) g_fail = 1;
}

static ssize_t read_all(int fd, char* buf, size_t cap) {
  size_t got = 0;
  for (;;) {
    ssize_t n = read(fd, buf + got, cap - 1 - got);
    if (n <= 0) break;
    got += (size_t)n;
    if (got >= cap - 1) break;
  }
  buf[got] = 0;
  return (ssize_t)got;
}

static int auxv_lookup(const uint64_t* v, size_t words, uint64_t type, uint64_t* value) {
  for (size_t i = 0; i + 1 < words; i += 2) {
    if (v[i] == type) { *value = v[i + 1]; return 1; }
    if (v[i] == AT_NULL) break;
  }
  return 0;
}

static void features_string(uint64_t hwcap, char* buf, size_t cap) {
  buf[0] = 0;
  for (int b = 0; b < 32; ++b) {
    if (hwcap & (1ULL << b)) {
      if (buf[0]) strncat(buf, " ", cap - strlen(buf) - 1);
      strncat(buf, kHwcapNames[b], cap - strlen(buf) - 1);
    }
  }
}

static const char* cpuinfo_value(const char* text, const char* key, char* buf, size_t cap) {
  const char* p = strstr(text, key);
  if (!p) return NULL;
  p = strchr(p, ':');
  if (!p) return NULL;
  p += 2;
  size_t n = strcspn(p, "\n");
  if (n >= cap) n = cap - 1;
  memcpy(buf, p, n);
  buf[n] = 0;
  return buf;
}

static void check_auxv(void) {
  uint64_t hwcap = getauxval(AT_HWCAP), hwcap2 = getauxval(AT_HWCAP2);
  uint64_t pagesz = getauxval(AT_PAGESZ), random = getauxval(AT_RANDOM);
  out("GETAUXVAL hwcap=0x%llx hwcap2=0x%llx pagesz=%llu\n", (unsigned long long)hwcap,
      (unsigned long long)hwcap2, (unsigned long long)pagesz);
  char feats[512];
  features_string(hwcap, feats, sizeof(feats));
  out("GETAUXVAL features=%s\n", feats);

  for (int variant = 0; variant < 2; ++variant) {
    int fd;
    if (variant == 0) {
      fd = open("/proc/self/auxv", O_RDONLY | O_CLOEXEC);
    } else {
      int dir = open("/proc/self", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
      fd = dir < 0 ? -1 : openat(dir, "auxv", O_RDONLY | O_CLOEXEC);
      if (dir >= 0) close(dir);
    }
    const char* how = variant == 0 ? "/proc/self/auxv" : "openat(/proc/self, auxv)";
    if (fd < 0) { out("AUXV %s open errno=%d\n", how, errno); check(0, "auxv open"); continue; }
    uint64_t words[256];
    ssize_t n = read(fd, words, sizeof(words));
    close(fd);
    size_t w = n > 0 ? (size_t)n / 8 : 0;
    uint64_t f_hwcap = ~0ULL, f_hwcap2 = ~0ULL, f_pagesz = 0, f_random = 0;
    int has_hwcap = auxv_lookup(words, w, AT_HWCAP, &f_hwcap);
    int has_hwcap2 = auxv_lookup(words, w, AT_HWCAP2, &f_hwcap2);
    auxv_lookup(words, w, AT_PAGESZ, &f_pagesz);
    auxv_lookup(words, w, AT_RANDOM, &f_random);
    out("AUXV %s words=%zu hwcap=0x%llx hwcap2=0x%llx\n", how, w,
        (unsigned long long)f_hwcap, (unsigned long long)f_hwcap2);
    char what[128];
    snprintf(what, sizeof(what), "%s AT_HWCAP == getauxval", how);
    check(has_hwcap && f_hwcap == hwcap, what);
    snprintf(what, sizeof(what), "%s AT_HWCAP2 == getauxval", how);
    check(has_hwcap2 && f_hwcap2 == hwcap2, what);
    snprintf(what, sizeof(what), "%s AT_PAGESZ/AT_RANDOM == getauxval", how);
    check(f_pagesz == pagesz && f_random == random, what);
    snprintf(what, sizeof(what), "%s ends with AT_NULL pair", how);
    check(w >= 2 && (w % 2) == 0 && words[w - 2] == AT_NULL, what);
  }
}

static uint64_t mrs_midr(void) { uint64_t v; __asm__ volatile("mrs %0, midr_el1" : "=r"(v)); return v; }
static uint64_t mrs_ctr(void) { uint64_t v; __asm__ volatile("mrs %0, ctr_el0" : "=r"(v)); return v; }
static uint64_t mrs_dczid(void) { uint64_t v; __asm__ volatile("mrs %0, dczid_el0" : "=r"(v)); return v; }
static uint64_t mrs_cntfrq(void) { uint64_t v; __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(v)); return v; }
static uint64_t mrs_cntvct(void) { uint64_t v; __asm__ volatile("mrs %0, cntvct_el0" : "=r"(v)); return v; }

static void check_cpuinfo_and_registers(void) {
  static char text[65536];
  int fd = open("/proc/cpuinfo", O_RDONLY | O_CLOEXEC);
  if (fd < 0) { check(0, "guest /proc/cpuinfo open"); return; }
  read_all(fd, text, sizeof(text));
  close(fd);
  int processors = 0;
  for (const char* p = text; (p = strstr(p, "processor")) != NULL; ++p) processors++;
  char feat[512], impl[32], var[32], part[32], rev[32];
  cpuinfo_value(text, "Features", feat, sizeof(feat));
  cpuinfo_value(text, "CPU implementer", impl, sizeof(impl));
  cpuinfo_value(text, "CPU variant", var, sizeof(var));
  cpuinfo_value(text, "CPU part", part, sizeof(part));
  cpuinfo_value(text, "CPU revision", rev, sizeof(rev));
  out("GUEST_CPUINFO processors=%d features=%s implementer=%s variant=%s part=%s revision=%s\n",
      processors, feat, impl, var, part, rev);
  check(strstr(text, "GenuineIntel") == NULL && strstr(text, "AuthenticAMD") == NULL,
        "guest /proc/cpuinfo is ARM64, not the host x86 view");
  long online = sysconf(_SC_NPROCESSORS_ONLN);
  check(processors == online, "guest /proc/cpuinfo has one block per online CPU");

  char auxfeats[512];
  features_string(getauxval(AT_HWCAP), auxfeats, sizeof(auxfeats));
  check(strcmp(feat, auxfeats) == 0, "cpuinfo Features == getauxval(AT_HWCAP) names");

  uint64_t midr = mrs_midr();
  out("MRS midr=0x%llx ctr=0x%llx dczid=0x%llx cntfrq=%llu\n", (unsigned long long)midr,
      (unsigned long long)mrs_ctr(), (unsigned long long)mrs_dczid(),
      (unsigned long long)mrs_cntfrq());
  char want[32];
  snprintf(want, sizeof(want), "0x%02llx", (unsigned long long)((midr >> 24) & 0xff));
  int ok = strcmp(impl, want) == 0;
  snprintf(want, sizeof(want), "0x%llx", (unsigned long long)((midr >> 20) & 0xf));
  ok = ok && strcmp(var, want) == 0;
  snprintf(want, sizeof(want), "0x%03llx", (unsigned long long)((midr >> 4) & 0xfff));
  ok = ok && strcmp(part, want) == 0;
  snprintf(want, sizeof(want), "%llu", (unsigned long long)(midr & 0xf));
  ok = ok && strcmp(rev, want) == 0;
  check(ok, "cpuinfo identity == MRS MIDR_EL1");
  uint64_t t0 = mrs_cntvct();
  usleep(20000);
  uint64_t t1 = mrs_cntvct();
  uint64_t f = mrs_cntfrq();
  double ms = f ? (double)(t1 - t0) * 1000.0 / (double)f : -1;
  out("TIMER cntvct delta=%llu over ~20ms sleep => %.2f ms\n", (unsigned long long)(t1 - t0), ms);
  check(t1 > t0 && ms >= 15.0 && ms < 500.0, "CNTVCT_EL0 advances at CNTFRQ_EL0 rate");
}

// One instruction per advertised feature, with a known answer.
static void check_feature_instructions(void) {
  uint64_t hwcap = getauxval(AT_HWCAP);
  if (hwcap & (1u << 7)) {  // crc32
    uint32_t c = 0xffffffffu;
    const char* s = "123456789";
    for (int i = 0; i < 9; ++i) {
      __asm__ volatile(".arch_extension crc\n crc32cb %w0, %w0, %w1" : "+r"(c) : "r"((uint32_t)(uint8_t)s[i]));
    }
    c = ~c;
    out("CRC32C(\"123456789\")=0x%08x\n", c);
    check(c == 0xe3069283u, "crc32cb known answer (CRC-32C check value)");
  }
  if (hwcap & (1u << 8)) {  // atomics (LSE)
    uint64_t mem = 40, old;
    __asm__ volatile(".arch_extension lse\n ldaddal %2, %0, [%1]" : "=r"(old) : "r"(&mem), "r"((uint64_t)2) : "memory");
    uint64_t expected = 42, cmp = 42;
    __asm__ volatile(".arch_extension lse\n casal %0, %2, [%1]" : "+r"(cmp) : "r"(&mem), "r"((uint64_t)7) : "memory");
    check(old == 40 && cmp == expected && mem == 7, "ldaddal + casal semantics");
  }
  if (hwcap & (1u << 3)) {  // aes: AESE with zero key on zero state = SubBytes(0) = 0x63..63
    uint64_t lo;
    __asm__ volatile(".arch_extension aes\n movi v0.16b, #0\n movi v1.16b, #0\n aese v0.16b, v1.16b\n fmov %0, d0"
                     : "=r"(lo) : : "v0", "v1");
    check(lo == 0x6363636363636363ULL, "aese known answer (S-box of 0 is 0x63)");
  }
  if (hwcap & (1u << 4)) {  // pmull: 0b11 x 0b11 carry-less = 0b101
    uint64_t lo;
    __asm__ volatile(".arch_extension aes\n mov x9, #3\n fmov d1, x9\n fmov d2, x9\n pmull v0.1q, v1.1d, v2.1d\n fmov %0, d0"
                     : "=r"(lo) : : "x9", "v0", "v1", "v2");
    check(lo == 5, "pmull (64x64) known answer");
  }
}

// AT_RANDOM must stay readable for the life of the process, also from threads
// started after initialisation (Go reads it from its runtime thread). A
// dangling pointer faults here and the app crashes, failing the test.
static void* read_at_random(void* out) {
  const uint8_t* p = (const uint8_t*)getauxval(AT_RANDOM);
  memcpy(out, p, 16);
  return NULL;
}

static void check_at_random(void) {
  uint8_t bytes[16] = {0};
  pthread_t t;
  int ok = pthread_create(&t, NULL, read_at_random, bytes) == 0 && pthread_join(t, NULL) == 0;
  int nonzero = 0;
  for (int i = 0; i < 16; ++i) nonzero |= bytes[i];
  out("AT_RANDOM=%p first=%02x%02x%02x%02x\n", (void*)getauxval(AT_RANDOM), bytes[0], bytes[1],
      bytes[2], bytes[3]);
  check(ok && nonzero, "AT_RANDOM readable from a later thread (process-lifetime bytes)");
}

#ifdef LEPTON_CPU_CORRECTNESS
static void check_fpcr_rounding(void) {
  uint64_t saved, status;
  __asm__ volatile("mrs %0, fpcr\n\tmrs %1, fpsr" : "=r"(saved), "=r"(status));
  const float positive = 1.0f, negative = -1.0f, half_ulp = 0x1p-24f;
  const uint32_t positive_expected[] = {0x3f800000, 0x3f800001, 0x3f800000, 0x3f800000};
  const uint32_t negative_expected[] = {0xbf800000, 0xbf800000, 0xbf800001, 0xbf800000};
  const uint16_t half_expected[] = {0x3c01, 0x3c01, 0x3c00, 0x3c00};
  const float integral_expected[] = {1.0f, 2.0f, 1.0f, 1.0f};
  uint32_t pos[4], neg[4];
  uint16_t half[4];
  float nearest[4], integral[4];
  for (size_t mode = 0; mode < 4; ++mode) {
    uint64_t fpcr = (saved & ~(3ULL << 22)) | (mode << 22);
    float up, down;
    __asm__ volatile("msr fpcr, %2\n\tfadd %s0, %s3, %s5\n\tfsub %s1, %s4, %s5"
                     : "=&w"(up), "=&w"(down)
                     : "r"(fpcr), "w"(positive), "w"(negative), "w"(half_ulp));
    memcpy(&pos[mode], &up, sizeof(up));
    memcpy(&neg[mode], &down, sizeof(down));
    const double above_halfway = 0x1.0020000000001p0;
    const float fraction = 1.25f;
    __asm__ volatile("fcvt h0, %d1\n\tstr h0, %0" : "=m"(half[mode]) : "w"(above_halfway) : "v0");
    __asm__ volatile("frintn %s0, %s2\n\tfrinti %s1, %s2"
                     : "=&w"(nearest[mode]), "=w"(integral[mode]) : "w"(fraction));
  }
  __asm__ volatile("msr fpcr, %0\n\tmsr fpsr, %1" :: "r"(saved), "r"(status));
  for (size_t mode = 0; mode < 4; ++mode) {
    out("FPCR mode=%zu add=%08x sub=%08x half=%04x nearest=%.0f integral=%.0f\n",
        mode, pos[mode], neg[mode], half[mode], nearest[mode], integral[mode]);
  }
  check(!memcmp(pos, positive_expected, sizeof(pos)) && !memcmp(neg, negative_expected, sizeof(neg)),
        "scalar FADD/FSUB obey all four FPCR rounding modes");
  check(!memcmp(half, half_expected, sizeof(half)), "FCVT fp64 to fp16 rounds once in all modes");
  check(nearest[0] == 1.0f && nearest[1] == 1.0f && nearest[2] == 1.0f && nearest[3] == 1.0f &&
        !memcmp(integral, integral_expected, sizeof(integral)), "FRINTN uses nearest and FRINTI follows FPCR");
}

static void check_fp_special_values(void) {
  uint64_t saved_fpcr, saved_fpsr;
  uint32_t nan_bits = 0x7fc01234, subnormal_bits = 1;
  float nan, subnormal, result;
  memcpy(&nan, &nan_bits, sizeof(nan));
  memcpy(&subnormal, &subnormal_bits, sizeof(subnormal));
  __asm__ volatile("mrs %0, fpcr\n\tmrs %1, fpsr\n\tmsr fpcr, xzr"
                   : "=r"(saved_fpcr), "=r"(saved_fpsr));
  __asm__ volatile("fadd %s0, %s1, %s2" : "=w"(result) : "w"(nan), "w"(1.0f));
  uint32_t propagated;
  memcpy(&propagated, &result, sizeof(result));
  __asm__ volatile("fadd %s0, %s1, %s1" : "=w"(result) : "w"(subnormal));
  uint32_t doubled;
  memcpy(&doubled, &result, sizeof(result));
  __asm__ volatile("msr fpcr, %0\n\tmsr fpsr, %1" :: "r"(saved_fpcr), "r"(saved_fpsr));
  check(propagated == nan_bits, "FADD preserves quiet NaN payload with DN clear");
  check(doubled == 2, "FADD preserves subnormals with FZ clear");
}

static _Thread_local unsigned guest_tls;

static void* exercise_exclusives(void* arg) {
  uint32_t* counter = arg;
  guest_tls += 7;
  for (unsigned i = 0; i < 10000; ++i) {
    uint32_t value, failed;
    __asm__ volatile("1: ldaxr %w0, [%2]\n\tadd %w0, %w0, #1\n\t"
                     "stlxr %w1, %w0, [%2]\n\tcbnz %w1, 1b"
                     : "=&r"(value), "=&r"(failed) : "r"(counter) : "memory");
  }
  return (void*)(uintptr_t)guest_tls;
}

static void check_threads(void) {
  uint32_t counter = 0;
  pthread_t worker;
  guest_tls = 10;
  if (pthread_create(&worker, NULL, exercise_exclusives, &counter) != 0) {
    check(0, "create guest thread for exclusive-access test");
    return;
  }
  void* main_tls = exercise_exclusives(&counter);
  void* thread_tls = NULL;
  int joined = pthread_join(worker, &thread_tls);
  check(joined == 0 && counter == 20000, "contended ARM64 LDAXR/STLXR increments");
  check(joined == 0 && (uintptr_t)main_tls == 17 && (uintptr_t)thread_tls == 7,
        "native threads have independent zero-initialized TLS");
}

static void check_mappings_and_loader(void) {
  const size_t size = (size_t)sysconf(_SC_PAGESIZE);
  volatile uint8_t* bytes = mmap(NULL, size, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (bytes == MAP_FAILED) {
    check(0, "create guest anonymous page");
  } else {
    int writable = mprotect((void*)bytes, size, PROT_READ | PROT_WRITE);
    if (writable == 0) bytes[0] = 0x61;
    int readable = mprotect((void*)bytes, size, PROT_READ);
    check(writable == 0 && readable == 0 && bytes[0] == 0x61,
          "mprotect RW to R preserves the guest page");
    check(munmap((void*)bytes, size) == 0, "unmap protected guest page");
  }
  void* math = dlopen("libm.so", RTLD_NOW | RTLD_LOCAL);
  if (!math) {
    check(0, "dlopen guest libm");
    return;
  }
  double (*square_root)(double) = (double (*)(double))dlsym(math, "sqrt");
  check(square_root && square_root(81.0) == 9.0, "call guest libm symbol from dlsym");
  check(dlclose(math) == 0, "dlclose guest libm handle");
}

static volatile sig_atomic_t trap_code;
static volatile sig_atomic_t trap_value;
static volatile sig_atomic_t trap_sender_pid;
static volatile sig_atomic_t trap_sender_uid;
static volatile sig_atomic_t trap_has_fault_pc;
static volatile sig_atomic_t execute_breakpoint;

static void record_trap(int signo, siginfo_t* info, void* context) {
  (void)signo;
  trap_code = info->si_code;
  if (execute_breakpoint) {
    ucontext_t* uc = context;
    trap_has_fault_pc = (uintptr_t)info->si_addr == uc->uc_mcontext.pc;
    uc->uc_mcontext.pc += 4;
  } else {
    trap_value = info->si_value.sival_int;
    trap_sender_pid = info->si_pid;
    trap_sender_uid = info->si_uid;
  }
}

static void check_trap_metadata(void) {
  struct sigaction action = {.sa_sigaction = record_trap, .sa_flags = SA_SIGINFO};
  struct sigaction original;
  sigemptyset(&action.sa_mask);
  if (sigaction(SIGTRAP, &action, &original) != 0) {
    check(0, "install SIGTRAP handler");
    return;
  }
  trap_code = trap_value = trap_has_fault_pc = execute_breakpoint = 0;
  const union sigval value = {.sival_int = 1979};
  int rc = pthread_sigqueue(pthread_self(), SIGTRAP, value);
  out("SIGTRAP queued rc=%d code=%d value=%d sender_pid=%d sender_uid=%d\n",
      rc, trap_code, trap_value, trap_sender_pid, trap_sender_uid);
  check(rc == 0 && trap_code == SI_QUEUE && trap_value == value.sival_int &&
        trap_sender_pid == getpid() && (uid_t)trap_sender_uid == getuid(), "queued SIGTRAP metadata");
  execute_breakpoint = 1;
  __asm__ volatile("brk #0x41");
  out("SIGTRAP breakpoint code=%d address_matches_pc=%d\n", trap_code, trap_has_fault_pc);
  check(trap_code == TRAP_BRKPT && trap_has_fault_pc, "BRK supplies architectural SIGTRAP metadata");
  sigaction(SIGTRAP, &original, NULL);
}
static void check_large_reservation(void) {
  const size_t size = 76ULL << 30;
  const int flags = MAP_PRIVATE | MAP_ANONYMOUS;
  void* mapping = mmap(NULL, size, PROT_READ | PROT_WRITE, flags, -1, 0);
  int implicit_errno = mapping == MAP_FAILED ? errno : 0;
  if (mapping != MAP_FAILED) munmap(mapping, size);
  mapping = mmap(NULL, size, PROT_READ | PROT_WRITE, flags | MAP_NORESERVE, -1, 0);
  int explicit_errno = mapping == MAP_FAILED ? errno : 0;
  out("MMAP 76GiB private anonymous errno=%d with MAP_NORESERVE errno=%d\n",
      implicit_errno, explicit_errno);
  if (mapping != MAP_FAILED) {
    volatile uint8_t* bytes = mapping;
    bytes[0] = 0x12;
    bytes[size - 1] = 0x34;
    check(bytes[0] == 0x12 && bytes[size - 1] == 0x34, "MAP_NORESERVE touches two distant pages");
    check(munmap(mapping, size) == 0, "unmap large guest reservation");
  }
}
#endif

// Registered from JNI_OnLoad with RegisterNatives (not found by name), the way
// Unity, Firebase and many engines bind their natives.
static jint registered_add(JNIEnv* env, jclass cls, jint a, jint b) {
  (void)env;
  (void)cls;
  return a * 1000 + b;
}

JNIEXPORT jint JNI_OnLoad(JavaVM* vm, void* reserved) {
  (void)reserved;
  JNIEnv* env;
  if ((*vm)->GetEnv(vm, (void**)&env, JNI_VERSION_1_6) != JNI_OK) return JNI_ERR;
  jclass cls = (*env)->FindClass(env, "dev/lepton/leptronator/cpuchecks/Native");
  if (cls == NULL) return JNI_ERR;
  static const JNINativeMethod methods[] = {
      {"registeredAdd", "(II)I", (void*)registered_add},
  };
  if ((*env)->RegisterNatives(env, cls, methods, 1) != JNI_OK) return JNI_ERR;
  return JNI_VERSION_1_6;
}

JNIEXPORT jstring JNICALL Java_dev_lepton_leptronator_cpuchecks_Native_run(JNIEnv* env, jclass cls) {
  (void)cls;
  g_len = 0;
  g_fail = 0;
  g_out[0] = 0;
#ifdef LEPTON_CPU_CORRECTNESS
  check_fpcr_rounding();
  check_fp_special_values();
  check_threads();
  check_mappings_and_loader();
  check_large_reservation();
  check_trap_metadata();
  const jlong value = 0x123456789abcdefL;
  jmethodID callback = (*env)->GetStaticMethodID(env, cls, "callback", "(J)J");
  check(callback && (*env)->CallStaticLongMethod(env, cls, callback, value) ==
                    (value ^ 0x5a5aa5a55a5aa5a5L), "ARM64 JNI callback round trips a 64-bit Java value");
#endif
  check_auxv();
  check_cpuinfo_and_registers();
  check_feature_instructions();
  check_at_random();
  out("NATIVE_RESULT=%s\n", g_fail ? "FAIL" : "PASS");
  return (*env)->NewStringUTF(env, g_out);
}
