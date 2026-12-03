// SPDX-License-Identifier: MIT
package dev.lepton.leptronator.goprobe;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;

/** Loads the Go probe library and runs its export; logs "LEPTRONATOR_GO RESULT=PASS|FAIL". */
public final class MainActivity extends Activity {
    private static final String TAG = "LeptronatorGo";

    // Sum over i in 0..7 of sum_{j<100000} j % (i + 3), computed independently.
    private static long expected() {
        long total = 0;
        for (int i = 0; i < 8; i++) for (int j = 0; j < 100000; j++) total += j % (i + 3);
        return total;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        String line;
        try {
            long got = Native.probe();
            long want = expected();
            line = "LEPTRONATOR_GO RESULT=" + (got == want ? "PASS" : "FAIL") + " got=" + got + " want=" + want;
        } catch (Throwable t) {
            line = "LEPTRONATOR_GO RESULT=FAIL " + t;
        }
        Log.i(TAG, line);
        TextView v = new TextView(this);
        v.setText(line);
        setContentView(v);
    }
}
