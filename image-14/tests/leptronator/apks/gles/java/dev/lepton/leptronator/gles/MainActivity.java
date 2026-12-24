// SPDX-License-Identifier: MIT
package dev.lepton.leptronator.gles;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.view.SurfaceHolder;
import android.view.SurfaceView;

/**
 * Leptronator GLES checks. Runs the ARM64 library's offscreen checks (five
 * EGL/ES3 context cycles with pixel-verified draws) and then renders four
 * coloured quadrants to the window for about ten seconds, verifying pixels
 * before presenting. Lines are logged with the tag LeptronatorGles; the
 * last is "LEPTRONATOR_GLES RESULT=PASS|FAIL".
 */
public final class MainActivity extends Activity implements SurfaceHolder.Callback {
    private static final String TAG = "LeptronatorGles";
    private static final int FRAMES = 600;
    private volatile String offscreen;

    private static boolean log(String report) {
        for (String l : report.split("\n")) Log.i(TAG, "LEPTRONATOR_GLES " + l);
        return report.contains("_RESULT=PASS");
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        SurfaceView view = new SurfaceView(this);
        view.getHolder().addCallback(this);
        setContentView(view);
    }

    @Override
    public void surfaceCreated(SurfaceHolder holder) {
        new Thread(() -> {
            boolean ok = log(Native.runOffscreen());
            ok &= log(Native.runWindow(holder.getSurface(), FRAMES));
            Log.i(TAG, "LEPTRONATOR_GLES RESULT=" + (ok ? "PASS" : "FAIL"));
        }, "gles-checks").start();
    }

    @Override
    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {}

    @Override
    public void surfaceDestroyed(SurfaceHolder holder) {}
}
