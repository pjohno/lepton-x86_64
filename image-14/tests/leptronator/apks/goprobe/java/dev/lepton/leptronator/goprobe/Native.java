// SPDX-License-Identifier: MIT
package dev.lepton.leptronator.goprobe;

final class Native {
    static {
        System.loadLibrary("goprobe");  // Go runtime initialisation runs here
        System.loadLibrary("leptronator_goprobe");
    }
    private Native() {}
    static native long probe();
}
