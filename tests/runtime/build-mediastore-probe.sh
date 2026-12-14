#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build a disposable, signed MediaStore probe APK (org.lepton.mediaprobe) for
# the issue #64 storage tests. On launch it lists what MediaStore shows an
# ordinary app with media permissions (videos, audio, images), opens each item
# through MediaStore, loads its thumbnail, and logs the result under the tag
# LeptonMediaProbe. Started with --ez write true it also writes as apps do: a
# file in its own app folder and an image added through MediaStore to
# Pictures/LeptonProbe. It never asks for a scan.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "Usage: $0 SDK_PLATFORM/android.jar NEW_OUTPUT_DIRECTORY" >&2
    exit 2
fi
sdk="${LEPTON_ANDROID_BUILD_TOOLS:?Set LEPTON_ANDROID_BUILD_TOOLS to Android SDK Build Tools}"
android_jar="$(realpath -e -- "$1")"
out="$(realpath -m -- "$2")"
mkdir -- "$out"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
package=org.lepton.mediaprobe

mkdir -p "$work/src" "$work/classes" "$work/dex"
cat > "$work/src/Probe.java" <<'JAVA'
package org.lepton.mediaprobe;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.provider.MediaStore;
import android.util.Log;
import android.util.Size;
import android.widget.TextView;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.OutputStream;

public final class Probe extends Activity {
    private static final String TAG = "LeptonMediaProbe";
    private static final String[] COLUMNS = {"_id", "_data", "volume_name", "relative_path",
            "_display_name", "mime_type", "_size", "date_modified"};

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        final TextView text = new TextView(this);
        text.setTextSize(18);
        text.setText("Lepton MediaStore probe");
        setContentView(text);
        final boolean write = getIntent().getBooleanExtra("write", false);
        new Thread(() -> {
            String summary = run(write);
            runOnUiThread(() -> text.setText(summary));
        }).start();
    }

    private String run(boolean write) {
        String run = Long.toString(System.currentTimeMillis());
        Log.i(TAG, "BEGIN run=" + run + " volumes=" + MediaStore.getExternalVolumeNames(this));
        if (write) {
            Log.i(TAG, "WRITE run=" + run + " appdir=" + writeAppFile(run) + " mediastore=" + writeImage(run));
        }
        int video = list(run, "video", MediaStore.Video.Media.getContentUri("external"));
        int audio = list(run, "audio", MediaStore.Audio.Media.getContentUri("external"));
        int images = list(run, "image", MediaStore.Images.Media.getContentUri("external"));
        String summary = "SUMMARY run=" + run + " video=" + video + " audio=" + audio + " image=" + images;
        Log.i(TAG, summary);
        return summary;
    }

    private int list(String run, String kind, Uri collection) {
        ContentResolver resolver = getContentResolver();
        int count = 0;
        try (Cursor c = resolver.query(collection, COLUMNS, null, null, "_id")) {
            if (c == null) {
                Log.w(TAG, "QUERY run=" + run + " kind=" + kind + " cursor=null");
                return -1;
            }
            while (c.moveToNext()) {
                count++;
                Uri item = ContentUris.withAppendedId(collection, c.getLong(0));
                Log.i(TAG, "ROW run=" + run + " kind=" + kind + " id=" + c.getLong(0)
                        + " volume=" + c.getString(2) + " rel=" + c.getString(3)
                        + " name=" + c.getString(4) + " mime=" + c.getString(5)
                        + " size=" + c.getLong(6) + " data=" + c.getString(1)
                        + " open=" + open(resolver, item) + " thumb=" + thumb(resolver, item));
            }
        } catch (RuntimeException e) {
            Log.w(TAG, "QUERY run=" + run + " kind=" + kind + " error=" + e);
            return -1;
        }
        return count;
    }

    private static String thumb(ContentResolver resolver, Uri item) {
        if (Build.VERSION.SDK_INT < 29) return "n/a";
        try {
            android.graphics.Bitmap b = resolver.loadThumbnail(item, new Size(96, 96), null);
            return "ok:" + b.getWidth() + "x" + b.getHeight();
        } catch (Exception e) {
            return "error:" + e.getClass().getSimpleName() + ":" + e.getMessage();
        }
    }

    private String writeAppFile(String run) {
        try {
            File dir = getExternalFilesDir(null);
            if (dir == null) return "error:no-dir";
            try (OutputStream out = new FileOutputStream(new File(dir, "probe-" + run + ".txt"))) {
                out.write(run.getBytes());
            }
            return "ok:" + dir;
        } catch (Exception e) {
            return "error:" + e.getClass().getSimpleName() + ":" + e.getMessage();
        }
    }

    private String writeImage(String run) {
        // A 1x1 PNG.
        byte[] png = android.util.Base64.decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", 0);
        ContentResolver resolver = getContentResolver();
        try {
            ContentValues values = new ContentValues();
            values.put("_display_name", "probe-" + run + ".png");
            values.put("mime_type", "image/png");
            values.put("relative_path", "Pictures/LeptonProbe/");
            Uri uri = resolver.insert(MediaStore.Images.Media.getContentUri("external_primary"), values);
            if (uri == null) return "error:insert-null";
            try (OutputStream out = resolver.openOutputStream(uri)) {
                out.write(png);
            }
            return "ok:" + uri;
        } catch (Exception e) {
            return "error:" + e.getClass().getSimpleName() + ":" + e.getMessage();
        }
    }

    private static String open(ContentResolver resolver, Uri item) {
        try (ParcelFileDescriptor fd = resolver.openFileDescriptor(item, "r");
             FileInputStream in = new FileInputStream(fd.getFileDescriptor())) {
            byte[] head = new byte[4];
            return in.read(head) == 4 ? "ok" : "short";
        } catch (Exception e) {
            return "error:" + e.getClass().getSimpleName();
        }
    }
}
JAVA
keytool -genkeypair -keystore "$work/probe.jks" -storepass test-only -keypass test-only \
    -alias probe -dname "CN=Lepton MediaStore probe" -keyalg RSA -keysize 2048 -validity 3650 >/dev/null 2>&1
javac --release 8 -classpath "$android_jar" -d "$work/classes" "$work/src/Probe.java"
"$sdk/d8" --lib "$android_jar" --min-api 26 --output "$work/dex" "$work/classes/org/lepton/mediaprobe/"*.class
cat > "$work/AndroidManifest.xml" <<XML
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
          package="$package" android:versionCode="2" android:versionName="2">
    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="33" />
    <uses-permission android:name="android.permission.READ_MEDIA_VIDEO" />
    <uses-permission android:name="android.permission.READ_MEDIA_AUDIO" />
    <uses-permission android:name="android.permission.READ_MEDIA_IMAGES" />
    <application android:label="Lepton MediaStore Probe">
        <activity android:name=".Probe" android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
XML
"$sdk/aapt2" link -I "$android_jar" --manifest "$work/AndroidManifest.xml" -o "$work/unsigned.apk"
(cd "$work/dex"; zip -q -u "$work/unsigned.apk" classes.dex)
"$sdk/apksigner" sign --ks "$work/probe.jks" --ks-pass pass:test-only --key-pass pass:test-only \
    --out "$out/mediaprobe.apk" "$work/unsigned.apk"
sha256sum "$out/mediaprobe.apk"
