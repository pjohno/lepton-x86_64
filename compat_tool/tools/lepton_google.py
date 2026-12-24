#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Google services facts about a Runtime and an App Profile.

has_google_services(compat_tool): the Runtime's Android image has Google
Play services (the same test the launch path makes).

device_id(profile): the profile's Google Services Framework Android ID, which
Google asks for at google.com/android/uncertified when it says the device is
not certified. The database belongs to Android's users, so it is read inside
`podman unshare`, by this file run as a script, read-only. None when the
profile has no ID yet (Android has not signed in or not started)."""
import os
from pathlib import Path
import sqlite3
import sys

GMS_APK = "images/rootfs/system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk"
GSERVICES = "baked/data_overlay/data/com.google.android.gsf/databases/gservices.db"


def has_google_services(compat_tool):
    return (Path(compat_tool) / GMS_APK).is_file()


def read_id(database):
    """The android_id row of DATABASE, or None. Runs inside podman unshare."""
    path = Path(database)
    if path.is_symlink() or not path.is_file():
        return None
    try:
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1) as connection:
            row = connection.execute("select value from main where name=?", ("android_id",)).fetchone()
    except sqlite3.Error:
        return None
    value = str(row[0]) if row else ""
    return value if value.isdigit() and int(value) > 0 else None


def device_id(profile):
    import lepton_host as host
    database = Path(profile) / GSERVICES
    if not host.podman_available():
        return None
    import subprocess
    try:
        result = host.run_podman("unshare", sys.executable, "-I", "-B", os.path.abspath(__file__), str(database),
                                 timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = (result.stdout or "").strip()
    return value if result.returncode == 0 and value.isdigit() else None


if __name__ == "__main__":
    found = read_id(sys.argv[1]) if len(sys.argv) == 2 else None
    if found is None:
        sys.exit(1)
    print(found)
