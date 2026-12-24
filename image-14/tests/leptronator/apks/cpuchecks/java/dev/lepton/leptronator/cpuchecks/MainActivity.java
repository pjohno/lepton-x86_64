// SPDX-License-Identifier: MIT
package dev.lepton.leptronator.cpuchecks;

import android.app.Activity;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;
import java.io.BufferedReader;
import java.io.FileReader;

/**
 * Leptronator CPU feature-reporting checks. The ARM64 library reports what
 * translated code sees (getauxval, /proc/self/auxv, guest /proc/cpuinfo, MRS
 * registers, feature instructions). This activity adds the view of code that
 * is not translated: Java reading /proc/cpuinfo, which libnativebridge
 * bind-mounts from /system/etc/cpuinfo.arm64.txt. Every line is logged with
 * the tag LeptronatorCpu; the last is "LEPTRONATOR_CPU RESULT=PASS|FAIL".
 */
public final class MainActivity extends Activity {
    private static final String TAG = "LeptronatorCpu";

    private static String value(String text, String key) {
        for (String l : text.split("\n")) {
            if (l.startsWith(key)) {
                int c = l.indexOf(": ");
                return c < 0 ? "" : l.substring(c + 2);
            }
        }
        return null;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        String nativeReport;
        boolean ok = true;
        try {
            nativeReport = Native.run();
        } catch (Throwable t) {
            nativeReport = "NATIVE_RESULT=FAIL exception " + t;
        }
        StringBuilder all = new StringBuilder();
        for (String l : nativeReport.split("\n")) {
            Log.i(TAG, "LEPTRONATOR_CPU " + l);
            all.append(l).append('\n');
        }
        ok &= nativeReport.contains("NATIVE_RESULT=PASS");

        int reg = Native.registeredAdd(12, 34);
        String regLine = "CHECK " + (reg == 12034 ? "PASS" : "FAIL")
                + " native registered with RegisterNatives returns " + reg + " (want 12034)";
        Log.i(TAG, "LEPTRONATOR_CPU " + regLine);
        all.append(regLine).append('\n');
        ok &= reg == 12034;

        StringBuilder javaView = new StringBuilder();
        try (BufferedReader r = new BufferedReader(new FileReader("/proc/cpuinfo"))) {
            for (String l; (l = r.readLine()) != null; ) javaView.append(l).append('\n');
        } catch (Exception e) {
            javaView.append("error ").append(e);
        }
        String jv = javaView.toString();
        int processors = jv.split("\nprocessor|^processor", -1).length - 1;
        String jFeatures = value(jv, "Features");
        String jPart = value(jv, "CPU part");
        String jImpl = value(jv, "CPU implementer");
        String line = "JAVA_CPUINFO processors=" + processors + " features=" + jFeatures
                + " implementer=" + jImpl + " part=" + jPart
                + " x86=" + (jv.contains("GenuineIntel") || jv.contains("AuthenticAMD"));
        Log.i(TAG, "LEPTRONATOR_CPU " + line);
        all.append(line).append('\n');

        // Java (untranslated) and guest views must describe the same CPU.
        String guestLine = null;
        for (String l : nativeReport.split("\n")) if (l.startsWith("GUEST_CPUINFO ")) guestLine = l;
        boolean same = guestLine != null && jFeatures != null && jPart != null && jImpl != null
                && guestLine.contains("features=" + jFeatures + " implementer=" + jImpl)
                && guestLine.contains("part=" + jPart + " ");
        String c = "CHECK " + (same ? "PASS" : "FAIL")
                + " Java /proc/cpuinfo (cpuinfo.arm64.txt) describes the guest CPU";
        Log.i(TAG, "LEPTRONATOR_CPU " + c);
        all.append(c).append('\n');
        ok &= same;

        String result = "LEPTRONATOR_CPU RESULT=" + (ok ? "PASS" : "FAIL");
        Log.i(TAG, result);
        all.append(result).append('\n');
        TextView v = new TextView(this);
        v.setText(all.toString());
        setContentView(v);
    }
}
