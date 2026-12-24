package dev.lepton.leptronator.smoke;

import android.app.Activity;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.widget.TextView;
import java.io.BufferedReader;
import java.io.FileReader;
import java.util.Arrays;
import java.util.Random;

/**
 * Leptronator smoke test. Compares JNI results with values computed in Java,
 * enough times for the translator's hot-code tiers to engage, and reports
 * which native-bridge pieces are mapped. One summary line is logged with the
 * tag LeptronatorSmoke and the prefix "LEPTRONATOR_SMOKE".
 */
public final class MainActivity extends Activity {
    private static final String TAG = "LeptronatorSmoke";
    private static final int ITERATIONS = 200_000;

    private static long umulhJava(long a, long b) {
        return Math.multiplyHigh(a, b) + ((a >> 63) & b) + ((b >> 63) & a);
    }

    private int failures;
    private final StringBuilder report = new StringBuilder();

    private void check(String what, long input, long got, long want) {
        if (got != want) {
            failures++;
            if (failures <= 10) {
                String line = String.format("FAIL %s(0x%x): got 0x%x want 0x%x", what, input, got, want);
                Log.e(TAG, line);
                report.append(line).append('\n');
            }
        }
    }

    private static String mapsSummary() {
        boolean bridge = false, qemu = false, smoke = false;
        String smokePath = "";
        try (BufferedReader r = new BufferedReader(new FileReader("/proc/self/maps"))) {
            for (String l; (l = r.readLine()) != null; ) {
                if (l.contains("libberberis_arm64.so")) bridge = true;
                // Other translators: mapped files only. Android property areas
                // such as /dev/__properties__/...qemu_sf_lcd_density_prop are not.
                int slash = l.indexOf('/');
                String path = slash < 0 ? "" : l.substring(slash);
                if (!path.startsWith("/dev/__properties__/")) {
                    String name = path.substring(path.lastIndexOf('/') + 1).toLowerCase();
                    if (name.contains("qemu") || name.contains("ndk_translation")) qemu = true;
                }
                if (l.contains("libleptronator_smoke.so")) {
                    smoke = true;
                    smokePath = l.substring(l.indexOf('/'));
                }
            }
        } catch (Exception e) {
            return "maps=error:" + e;
        }
        return "bridgeMapped=" + bridge + " otherTranslatorMapped=" + qemu
                + " smokeLibMapped=" + smoke + " smokeLib=" + smokePath;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        long start = System.nanoTime();
        String result;
        try {
            long[] fixed = {0L, 1L, -1L, 0x0123456789ABCDEFL, 0x8000000000000000L, 0x00000000FFFFFFFFL};
            for (long a : fixed) {
                for (long b : fixed) check("umulh", a ^ b, Native.umulh(a, b), umulhJava(a, b));
                check("rbit", a, Native.rbit(a), Long.reverse(a));
                check("clz", a, Native.clz(a), Long.numberOfLeadingZeros(a));
                check("cnt+addv", a, Native.neonPopcount(a), Long.bitCount(a));
            }
            Random rnd = new Random(42);
            for (int i = 0; i < ITERATIONS; i++) {
                long a = rnd.nextLong(), b = rnd.nextLong();
                check("umulh", a, Native.umulh(a, b), umulhJava(a, b));
                check("rbit", a, Native.rbit(a), Long.reverse(a));
                check("clz", a, Native.clz(a), Long.numberOfLeadingZeros(a));
                check("cnt+addv", a, Native.neonPopcount(a), Long.bitCount(a));
            }
            int arm64 = Native.compiledForArm64();
            long ms = (System.nanoTime() - start) / 1_000_000;
            result = String.format("LEPTRONATOR_SMOKE RESULT=%s failures=%d checks=%d compiledForArm64=%d"
                    + " ms=%d supportedAbis=%s nativeLibraryDir=%s %s",
                    failures == 0 ? "PASS" : "FAIL", failures, 4 * ITERATIONS + 6 * 6 + 3 * 6, arm64, ms,
                    Arrays.toString(Build.SUPPORTED_ABIS), getApplicationInfo().nativeLibraryDir,
                    mapsSummary());
        } catch (Throwable t) {
            result = "LEPTRONATOR_SMOKE RESULT=ERROR " + t + " " + mapsSummary();
            Log.e(TAG, "error", t);
        }
        Log.i(TAG, result);
        report.append(result.replace(" ", "\n"));
        TextView view = new TextView(this);
        view.setText(report);
        view.setTextIsSelectable(true);
        setContentView(view);
    }
}
