// SPDX-License-Identifier: MIT
package dev.lepton.leptronator.cpuchecks;

final class Native {
    static { System.loadLibrary("leptronator_cpuchecks"); }
    private Native() {}
    /** Runs the ARM64-side checks; returns their report (see cpuchecks_arm64.c). */
    static native String run();
    /** Bound with RegisterNatives in JNI_OnLoad; returns a * 1000 + b. */
    static native int registeredAdd(int a, int b);
    private static long callback(long value) { return value ^ 0x5a5aa5a55a5aa5a5L; }
}
