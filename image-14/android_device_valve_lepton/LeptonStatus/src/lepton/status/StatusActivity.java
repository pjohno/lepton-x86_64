// SPDX-License-Identifier: MIT
package lepton.status;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * One line of status text and a spinner over the wallpaper (the theme shows
 * the wallpaper behind the window, so no app icons are visible).
 *
 *   am start -n lepton.status/.StatusActivity --es message "Installing …"
 *
 * A later start replaces the text. The game's own activity covers this page
 * when it opens; --ez finish true closes it.
 */
public class StatusActivity extends Activity {
    private TextView mMessage;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setDecorFitsSystemWindows(false);

        ProgressBar spinner = new ProgressBar(this);
        spinner.setIndeterminate(true);
        spinner.setIndeterminateTintList(android.content.res.ColorStateList.valueOf(Color.WHITE));

        mMessage = new TextView(this);
        mMessage.setTextColor(Color.WHITE);
        mMessage.setTextSize(TypedValue.COMPLEX_UNIT_SP, 24);
        mMessage.setGravity(Gravity.CENTER);
        mMessage.setShadowLayer(8f, 0f, 2f, 0xC0000000);
        mMessage.setPadding(0, dp(12), 0, 0);

        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setGravity(Gravity.CENTER_HORIZONTAL);
        column.addView(spinner, new LinearLayout.LayoutParams(dp(40), dp(40)));
        column.addView(mMessage, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        FrameLayout root = new FrameLayout(this);
        FrameLayout.LayoutParams placement = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        // Below the wallpaper's tagline, clear of the screen edge.
        placement.bottomMargin = getResources().getDisplayMetrics().heightPixels / 12;
        root.addView(column, placement);
        setContentView(root);

        show(getIntent());
    }

    @Override
    protected void onResume() {
        super.onResume();
        WindowInsetsController controller = getWindow().getInsetsController();
        if (controller != null) {
            controller.hide(WindowInsets.Type.systemBars());
            controller.setSystemBarsBehavior(
                    WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        show(intent);
    }

    private void show(Intent intent) {
        if (intent != null && intent.getBooleanExtra("finish", false)) {
            finish();
            return;
        }
        String message = intent == null ? null : intent.getStringExtra("message");
        mMessage.setText(message == null ? "" : message);
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value,
                getResources().getDisplayMetrics()));
    }
}
