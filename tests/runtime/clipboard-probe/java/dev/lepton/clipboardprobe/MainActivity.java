// SPDX-License-Identifier: MIT
package dev.lepton.clipboardprobe;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ClipDescription;
import android.os.Bundle;
import android.os.PersistableBundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.widget.EditText;

/**
 * Logs what the focused app sees on the clipboard, then writes a marker.
 * The host side copies text before and during the run and reads the marker.
 * LEPTON_CLIP READ    text seen on first focus (the host text copied before launch)
 * LEPTON_CLIP WROTE   marker this app copied (the host should paste it)
 * LEPTON_CLIP CHANGED later text seen while polling, from first focus on
 * With debug.lepton.clipprobe=sensitive_first the app's only copy is a clip
 * marked EXTRA_IS_SENSITIVE (the first Android copy is the one a nested
 * compositor without input accepts, so a leak would show):
 * LEPTON_CLIP SENSITIVE_WROTE  the secret (the host must not receive it)
 * LEPTON_CLIP SENSITIVE_READ   what Android pastes next (should be the secret)
 */
public class MainActivity extends Activity {
    private static final String TAG = "LeptonClipboardProbe";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private ClipboardManager clipboard;
    private String last;
    private boolean started;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        clipboard = getSystemService(ClipboardManager.class);
        EditText field = new EditText(this);
        field.setHint("clipboard probe");
        setContentView(field);
        field.requestFocus();
    }

    private String read() {
        ClipData clip = clipboard.getPrimaryClip();
        if (clip == null || clip.getItemCount() == 0) return "<none>";
        CharSequence text = clip.getItemAt(0).getText();
        return text == null ? "<no text>" : text.toString();
    }

    @Override
    public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (!focused || started) return;
        started = true;
        last = read();
        Log.i(TAG, "LEPTON_CLIP READ has=" + clipboard.hasPrimaryClip() + " text=" + last);
        poll();
        if ("sensitive_first".equals(property("debug.lepton.clipprobe"))) {
            handler.postDelayed(this::writeSensitive, 3000);
            return;
        }
        handler.postDelayed(() -> {
            String marker = "ANDROID-" + android.os.Process.myPid() + "-" + System.currentTimeMillis();
            clipboard.setPrimaryClip(ClipData.newPlainText("probe", marker));
            last = marker;
            Log.i(TAG, "LEPTON_CLIP WROTE text=" + marker);
        }, 3000);
    }

    private static String property(String name) {
        try {
            java.lang.Process p = new ProcessBuilder("/system/bin/getprop", name).start();
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(p.getInputStream()))) {
                String line = r.readLine();
                return line == null ? "" : line.trim();
            }
        } catch (Exception e) {
            return "";
        }
    }

    private void writeSensitive() {
        String secret = "SENSITIVE-" + android.os.Process.myPid() + "-" + System.currentTimeMillis();
        ClipData clip = ClipData.newPlainText("probe secret", secret);
        PersistableBundle extras = new PersistableBundle();
        extras.putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true);
        clip.getDescription().setExtras(extras);
        clipboard.setPrimaryClip(clip);
        last = secret;
        Log.i(TAG, "LEPTON_CLIP SENSITIVE_WROTE text=" + secret);
        handler.postDelayed(() -> Log.i(TAG, "LEPTON_CLIP SENSITIVE_READ text=" + read()), 1500);
    }

    private void poll() {
        if (hasWindowFocus()) {
            String now = read();
            if (!now.equals(last)) {
                last = now;
                Log.i(TAG, "LEPTON_CLIP CHANGED text=" + now);
            }
        }
        handler.postDelayed(this::poll, 500);
    }
}
