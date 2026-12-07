// SPDX-License-Identifier: MIT
package dev.lepton.clipboardprobe;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.os.Bundle;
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
        handler.postDelayed(() -> {
            String marker = "ANDROID-" + android.os.Process.myPid() + "-" + System.currentTimeMillis();
            clipboard.setPrimaryClip(ClipData.newPlainText("probe", marker));
            last = marker;
            Log.i(TAG, "LEPTON_CLIP WROTE text=" + marker);
        }, 3000);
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
