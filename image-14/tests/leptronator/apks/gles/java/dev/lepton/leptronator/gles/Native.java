// SPDX-License-Identifier: MIT
package dev.lepton.leptronator.gles;

import android.view.Surface;

final class Native {
    static { System.loadLibrary("leptronator_gles"); }
    private Native() {}
    static native String runOffscreen();
    static native String runWindow(Surface surface, int frames);
}
