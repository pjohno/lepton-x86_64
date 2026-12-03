package dev.lepton.leptronator.smoke;

/** JNI entry points; implemented per ABI in jni/smoke_*.c. */
final class Native {
    static { System.loadLibrary("leptronator_smoke"); }
    private Native() {}
    static native long rbit(long a);
    static native long umulh(long a, long b);
    static native int clz(long a);
    static native int neonPopcount(long a);
    static native int compiledForArm64();
}
