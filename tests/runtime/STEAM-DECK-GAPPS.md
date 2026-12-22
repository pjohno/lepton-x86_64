# Steam Deck Google-services test

> **Historical test record (2 November 2026).** Bundles now ship with a one-command
> installer; see [INSTALL-STEAM-DECK.md](../../INSTALL-STEAM-DECK.md) and [GAPPS.md](../../GAPPS.md).

Start in Desktop Mode on a Wayland session, as user `deck`. This test uses a
separate installation directory and private Podman store; it does not register
or replace the existing Steam compatibility tool. Keep NDK installed: selecting
`--expect-abi x86_64` makes this Play Games test native.

Transfer the generated archive, its `.sha256` file, and
`apks/com.google.android.play.games.apkm` to `~/Downloads` on the Deck. Verify
and extract the archive, refusing to overwrite an earlier test installation:

```bash
cd "$HOME/Downloads"
sha256sum -c lepton-x86_64-gapps-view-20261102.tar.gz.sha256 &&
  mkdir "$HOME/.local/share/lepton-gapps-test-20261102" &&
  tar -xzf lepton-x86_64-gapps-view-20261102.tar.gz \
    -C "$HOME/.local/share/lepton-gapps-test-20261102" --no-same-owner
```

Run the read-only preflight before starting Android. It reports missing host
tools; do not change SteamOS's read-only filesystem just to satisfy this test.
Desktop mode does not require Weston. The Deck needs Podman, fuse-overlayfs,
rsync, Python 3, unzip, attr tools, systemctl and the usual core utilities.

```bash
stage="$HOME/.local/share/lepton-gapps-test-20261102"
bash "$stage/tests/runtime/run-apk.sh" --stage-dir "$stage" \
  --apk "$HOME/Downloads/com.google.android.play.games.apkm" \
  --expect-abi x86_64 --app --profile playgames-native \
  --rendering amd --display desktop --network-sysctls --check
```

First run: setup and sign-in, without installing the game. The Store opens as a
background dependency. Enter credentials in Android only. If it reports an
uncertified device, register the GSF ID printed by the runner; the Fedora ID and
login have not been copied. Once sign-in finishes, use Ctrl+C in Konsole and
wait for cleanup to finish before starting the next command.

```bash
bash "$stage/tests/runtime/run-apk.sh" --stage-dir "$stage" \
  --expect-abi x86_64 --profile playgames-native --setup-only \
  --rendering amd --display desktop --network-sysctls --seconds 1800 --execute
```

Install and play, using the same stage and profile:

```bash
bash "$stage/tests/runtime/run-apk.sh" --stage-dir "$stage" \
  --apk "$HOME/Downloads/com.google.android.play.games.apkm" \
  --expect-abi x86_64 --app --profile playgames-native \
  --rendering amd --display desktop --network-sysctls --seconds 1800 --execute
```

Repeat this last command for later sessions. Unchanged installed APKs are reused;
Android account and game data are retained. Try Snake with arrows, then the Deck
screen. Desktop touch results do not establish Gaming Mode touch behavior. The
previously tested Gaming Mode path also requires Gamescope's touch-mode setting
and Steam Input's **Touchscreen Native Support**; use the Steam shortcut below for Gaming Mode.

Logs remain in `$stage/.runtime-profile.playgames-native/`, including
`lepton.log`, `app-logcat.log`, `activities.txt`, `package.txt` and `screen.png`.
The profile contains personal account data; do not transfer it back or publish
its contents wholesale. If the launch fails, report Konsole's first failure and
we can select the relevant diagnostics.

## Gaming Mode shortcut

Stop the running test first. From another Deck Konsole, use:

```bash
pkill -INT -f '[/]tests/runtime/run-apk.sh.*--profile playgames-native'
```

Wait for cleanup, then fully exit Steam from Desktop Mode. The saved-profile
shortcut this test originally used has been removed. Add a normal shortcut with
[Leptron](https://github.com/pjohno/leptron) instead, choosing the GApps install
as its Lepton Runtime:

```bash
leptron steam add "$HOME/Downloads/com.google.android.play.games.apkm" \
  --runtime TOOL_ID --name "Google Play Games (Lepton GApps)"
```

Use `--dry-run` to check before writing. The app uses its own App Profile in
the Library, not the runner's saved profile, so sign in to Google again first:
`leptron run com.google.android.play.games --google-sign-in`, or **Sign in to
Google** in Leptron Launcher.

Restart Steam, find the entry under **Non-Steam**, enable **Touchscreen Native
Support** in its controller layout, then switch to Gaming Mode. For Snake, map
D-pad directions to keyboard arrow keys. Steam's Stop button ends the session.
The runner's saved profile is unchanged.
