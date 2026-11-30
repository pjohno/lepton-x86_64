#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Drive lepton-add-game-gui with scripted zenity/kdialog stand-ins and a fake
# lepton-add-game; no real dialogs, Steam or user files are touched.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/tools" "$work/bin" "$work/home/Downloads"
cp "$repo/compat_tool/tools/lepton-add-game-gui" "$repo/compat_tool/tools/lepton-steam-account.sh" "$work/tools/"
apk="$work/home/Downloads/My Game.apk"
touch "$apk"
# Steam accounts (disposable folders): USERS is what --list-users prints.
U1="$work/Steam/userdata/123" U2="$work/Steam/userdata/456" U3="$work/Steam/userdata/789"
ONE_USER="$U1	123	Player One
"
# Fake lepton-add-game: record arguments; fail when FAKE_ADD_FAIL matches the mode
# (FAKE_ADD_FAIL=add simulates "Steam is still running"). Like the real tool,
# it refuses a --userdata that is not (or no longer: GONE) a listed account.
cat > "$work/tools/lepton-add-game" <<'PY'
import os, sys
if '--list-users' in sys.argv:
    if os.environ.get('FAKE_LIST_FAIL'):
        print('ERROR: No supported Steam installation found'); sys.exit(1)
    print(os.environ['USERS'], end=''); sys.exit(0)
open(os.environ['LOG'], 'a').write(repr(sys.argv[1:]) + '\n')
mode = 'dry' if '--dry-run' in sys.argv else 'add'
user = sys.argv[sys.argv.index('--userdata') + 1] if '--userdata' in sys.argv else None
listed = [row.split('\t')[0] for row in os.environ['USERS'].splitlines()]
if user not in listed or user == os.environ.get('GONE_' + mode.upper()):
    print('ERROR: The Steam account folder %s is not one of this Steam\'s accounts; it may have been removed. '
          'Nothing was changed.' % user); sys.exit(1)
if os.environ.get('FAKE_ADD_FAIL') == mode:
    print('ERROR: simulated ' + mode + ' failure' + (': Steam is still running. Nothing was changed.' if mode == 'add' else '')); sys.exit(1)
print('Added Steam shortcut: ' + sys.argv[sys.argv.index('--name') + 1])
PY
# Scripted zenity: answers come from environment variables.
cat > "$work/bin/zenity" <<'SH'
#!/bin/bash
echo "zenity $1" >> "$UI_LOG"
case "$1" in
  --file-selection) printf '%s\n' "$@" > "$UI_LOG.picker"; [[ -n "${PICK:-}" ]] && printf '%s\n' "$PICK" || exit 1 ;;
  --entry) printf '%s\n' "$NAME_ANSWER" ;;
  --question) printf '%s\n' "$@" > "$UI_LOG.question"; exit "${CONFIRM_RC:-0}" ;;
  --list) printf '%s\n' "$@" > "$UI_LOG.list"; [[ -z "${LIST_RC:-}" ]] || exit "$LIST_RC"; printf '%s\n' "$LIST_PICK" ;;
  --info|--error) for a in "$@"; do [[ "$a" == --text=* ]] && printf '%s\n' "${a#--text=}" > "$UI_LOG.$1"; done ;;
esac
SH
chmod +x "$work/bin/zenity"
# Any attempt to run Steam is recorded and fails the test.
printf '#!/bin/sh\necho "steam $*" >> "$UI_LOG.steam"\n' > "$work/bin/steam"
chmod +x "$work/bin/steam"
gui() { env LEPTON_DIALOG=zenity HOME="$work/home" PATH="$work/bin:/usr/bin:/bin" LOG="$work/add.log" UI_LOG="$work/ui.log" \
              USERS="$ONE_USER" "$@" bash "$work/tools/lepton-add-game-gui"; }
reset() { rm -f "$work/add.log" "$work/ui.log"*; }

# Success: dry run first, user is asked to exit Steam, then the real add.
reset
gui PICK="$apk" NAME_ANSWER='Nice Name'
grep -Fqx "['$apk', '--name', 'Nice Name', '--userdata', '$U1', '--dry-run']" "$work/add.log"
grep -Fqx "['$apk', '--name', 'Nice Name', '--userdata', '$U1']" "$work/add.log"
grep -Fq 'Now exit Steam yourself' "$work/ui.log.question"
grep -Fqx -- '--ok-label=Steam is closed' "$work/ui.log.question"
grep -Fq 'It is now safe to start Steam again' "$work/ui.log.--info"
grep -Fq 'Touchscreen Native Support' "$work/ui.log.--info"
# One Steam account: used without asking, and named in both calls.
[[ ! -e "$work/ui.log.list" ]]
grep -Fq 'for Player One (account ID 123)' "$work/ui.log.question"
grep -Fq 'for Player One (account ID 123)' "$work/ui.log.--info"

# The picker offers split-APK bundles too; their name drops the extension.
grep -Fqx -- "--file-filter=Android apps (*.apk *.apkm) | *.apk *.APK *.apkm *.APKM" "$work/ui.log.picker"
apkm="$work/home/Downloads/Roblox.apkm"
touch "$apkm"
reset; gui PICK="$apkm" NAME_ANSWER=''
grep -Fqx "['$apkm', '--name', 'Roblox', '--userdata', '$U1', '--dry-run']" "$work/add.log"
grep -Fqx "['$apkm', '--name', 'Roblox', '--userdata', '$U1']" "$work/add.log"

# Cancel at file picker or confirmation: nothing is added.
reset; gui PICK='' NAME_ANSWER=x
[[ ! -e "$work/add.log" ]]
reset; gui PICK="$apk" NAME_ANSWER=x CONFIRM_RC=1
[[ $(wc -l < "$work/add.log") == 1 ]]  # dry run only

# Validation error stops before Steam is touched; add failure is reported.
reset
if gui PICK="$apk" NAME_ANSWER=x FAKE_ADD_FAIL=dry; then echo 'FAIL: dry-run error accepted'; exit 1; fi
[[ $(wc -l < "$work/add.log") == 1 ]] && [[ ! -e "$work/ui.log.question" ]]
grep -Fq 'simulated dry failure' "$work/ui.log.--error"
# User taps "Steam is closed" but Steam is still running: fail, nothing changed.
reset
if gui PICK="$apk" NAME_ANSWER=x FAKE_ADD_FAIL=add; then echo 'FAIL: add error accepted'; exit 1; fi
grep -Fq 'Steam is still running. Nothing was changed.' "$work/ui.log.--error"
grep -Fq 'You can start Steam again' "$work/ui.log.--error"

# ---- Steam accounts ----
SEVERAL="$U1	123	Player One
$U2	456	Player Two
$U3	789	
"
# Several accounts: a list with names and IDs, nothing preselected; the
# chosen (not the first) account is used for both the check and the change.
reset; gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_PICK="$U2"
grep -Fqx -- '--radiolist' "$work/ui.log.list"
grep -Fqx -- '--text=Add "x" for which Steam account?' "$work/ui.log.list"
grep -Fqx -- '--hide-column=2' "$work/ui.log.list" && grep -Fqx -- '--print-column=2' "$work/ui.log.list"
grep -Fqx 'TRUE' "$work/ui.log.list" && { echo 'FAIL: an account was preselected'; exit 1; }
[[ "$(grep -A3 -Fx "$U2" "$work/ui.log.list" | tr '\n' '|')" == "$U2|Player Two|456|FALSE|" ]]
# No recorded profile name: the account ID identifies it.
[[ "$(grep -A2 -Fx "$U3" "$work/ui.log.list" | tr '\n' '|')" == "$U3|Steam account|789|" ]]
[[ "$(cat "$work/add.log")" == "['$apk', '--name', 'x', '--userdata', '$U2', '--dry-run']
['$apk', '--name', 'x', '--userdata', '$U2']" ]]
grep -Fq 'for Player Two (account ID 456)' "$work/ui.log.question"
grep -Fq 'for Player Two (account ID 456)' "$work/ui.log.--info"
# The third account, whose name Steam never recorded.
reset; gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_PICK="$U3"
grep -Fqx "['$apk', '--name', 'x', '--userdata', '$U3']" "$work/add.log"
grep -Fq 'for Steam account ID 789' "$work/ui.log.--info"
# Same names: the account ID column tells them apart; zenity's doubled "a|a" output is accepted.
reset; gui PICK="$apk" NAME_ANSWER=x USERS="$U1	123	Sam
$U2	456	Sam
" LIST_PICK="$U2|$U2"
[[ "$(grep -A3 -Fx "$U1" "$work/ui.log.list" | tr '\n' '|')" == "$U1|Sam|123|FALSE|" ]]
[[ "$(grep -A2 -Fx "$U2" "$work/ui.log.list" | tr '\n' '|')" == "$U2|Sam|456|" ]]
grep -Fqx "['$apk', '--name', 'x', '--userdata', '$U2']" "$work/add.log"
grep -Fq 'for Sam (account ID 456)' "$work/ui.log.--info"
# Cancel, or OK with nothing chosen: nothing checked or changed, no error.
reset; gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_RC=1
[[ ! -e "$work/add.log" && ! -e "$work/ui.log.question" && ! -e "$work/ui.log.--error" ]]
reset; gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_PICK=''
[[ ! -e "$work/add.log" && ! -e "$work/ui.log.question" && ! -e "$work/ui.log.--error" ]]
# An answer that is not a listed account is refused, never replaced by another.
reset; if gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_PICK="$work/elsewhere"; then echo 'FAIL: unlisted account'; exit 1; fi
[[ ! -e "$work/add.log" ]]; grep -Fq 'not in Steam'"'"'s account list' "$work/ui.log.--error"
# No Steam account: ask the user to start Steam and sign in.
reset; if gui PICK="$apk" NAME_ANSWER=x USERS=''; then echo 'FAIL: no accounts accepted'; exit 1; fi
[[ ! -e "$work/add.log" ]]
grep -Fq 'No Steam account was found' "$work/ui.log.--error"
grep -Fq 'Start Steam and sign in' "$work/ui.log.--error"
# Steam's accounts cannot be read at all: the tool's own message is shown.
reset; if gui PICK="$apk" NAME_ANSWER=x FAKE_LIST_FAIL=1; then echo 'FAIL: list error accepted'; exit 1; fi
grep -Fq 'No supported Steam installation found' "$work/ui.log.--error"
# The account disappears between the check and the change: reported, and no other account is used.
reset; if gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_PICK="$U2" GONE_ADD="$U2"; then
    echo 'FAIL: vanished account accepted'; exit 1; fi
[[ "$(grep -c -- "'--userdata', '$U2'" "$work/add.log")" == 2 ]] && ! grep -Fq "$U1'" "$work/add.log"
grep -Fq "account folder $U2 is not one of" "$work/ui.log.--error"
grep -Fq "Steam's shortcuts were not changed" "$work/ui.log.--error"
# Steam still running with several accounts: refused after the chosen account was checked.
reset; if gui PICK="$apk" NAME_ANSWER=x USERS="$SEVERAL" LIST_PICK="$U3" FAKE_ADD_FAIL=add; then
    echo 'FAIL: running Steam accepted'; exit 1; fi
grep -Fq 'Steam is still running. Nothing was changed.' "$work/ui.log.--error"

# Empty name falls back to the APK file name.
reset; gui PICK="$apk" NAME_ANSWER=''
grep -Fqx "['$apk', '--name', 'My Game', '--userdata', '$U1']" "$work/add.log"

# kdialog fallback when zenity is absent.
rm "$work/bin/zenity"
cat > "$work/bin/kdialog" <<'SH'
#!/bin/bash
echo "kdialog $*" >> "$UI_LOG"
case "$3" in
  --getopenfilename) printf '%s\n' "$PICK" ;;
  --inputbox) printf '%s\n' "$NAME_ANSWER" ;;
  --radiolist) shift 3; printf '%s\n' "$@" > "$UI_LOG.radiolist"; [[ -z "${LIST_RC:-}" ]] || exit "$LIST_RC"
               printf '%s\n' "$LIST_PICK" ;;
esac
SH
chmod +x "$work/bin/kdialog"
reset; gui LEPTON_DIALOG=kdialog PICK="$apk" NAME_ANSWER='KDE Name'
grep -Fqx "['$apk', '--name', 'KDE Name', '--userdata', '$U1']" "$work/add.log"
grep -q 'kdialog --title .* --yes-label Steam is closed --no-label Cancel --yesno' "$work/ui.log"
grep -q 'kdialog --title .* --msgbox' "$work/ui.log"
grep -Fq -- "--getopenfilename $work/home/Downloads *.apk *.APK *.apkm *.APKM|Android apps (*.apk *.apkm)" "$work/ui.log"
[[ ! -e "$work/ui.log.radiolist" ]]
# kdialog: several accounts (same names, one unnamed) in a radio list, none preselected.
reset; gui LEPTON_DIALOG=kdialog PICK="$apk" NAME_ANSWER=k USERS="$U1	123	Sam
$U2	456	Sam
$U3	789	
" LIST_PICK="$U3"
[[ "$(tr '\n' '|' < "$work/ui.log.radiolist")" == "Add \"k\" for which Steam account?|$U1|Sam (account ID 123)|off|$U2|Sam (account ID 456)|off|$U3|Steam account ID 789|off|" ]]
[[ "$(cat "$work/add.log")" == "['$apk', '--name', 'k', '--userdata', '$U3', '--dry-run']
['$apk', '--name', 'k', '--userdata', '$U3']" ]]
reset; gui LEPTON_DIALOG=kdialog PICK="$apk" NAME_ANSWER=k USERS="$SEVERAL" LIST_RC=1
[[ ! -e "$work/add.log" ]]
# The GUI never ran Steam in any scenario above.
[[ ! -e "$work/ui.log.steam" ]]
grep -Eq '^[^#]*\bsteam\b +-' "$repo/compat_tool/tools/lepton-add-game-gui" && { echo 'FAIL: GUI invokes steam'; exit 1; }

# lepton-in-terminal: keeps the command's status and always ends with the prompt.
wrap="$repo/compat_tool/tools/lepton-in-terminal"
bash "$wrap" true < /dev/null > "$work/wrap-ok.log"
grep -q 'closes by itself in 60 seconds' "$work/wrap-ok.log"
if bash "$wrap" sh -c 'exit 3' < /dev/null > "$work/wrap-fail.log"; then echo 'FAIL: status lost'; exit 1; fi
grep -q 'exit status 3' "$work/wrap-fail.log"
grep -q 'closes by itself in 600 seconds' "$work/wrap-fail.log"
echo 'PASS: add-game GUI success, APKM pick, cancel, validation/add errors, Steam accounts (one, several, same or no names, cancel, none, vanished), default name and kdialog; never runs Steam; terminal close prompt'
