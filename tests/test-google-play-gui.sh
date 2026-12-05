#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Drive lepton-google-play-gui with scripted zenity/kdialog stand-ins and a
# fake lepton-add-game that records its arguments. Steam is never invoked.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir -p "$work/tools" "$work/bin" "$work/home/Downloads"
cp "$repo/compat_tool/tools/lepton-google-play-gui" "$repo/compat_tool/tools/lepton-steam-account.sh" "$work/tools/"
# Selection logic itself is exercised with real fixtures by maintenance/Install Game tests.
cat > "$work/tools/lepton-manage-installs" <<'PYMANAGER'
import os, sys
if os.environ.get('CANCEL_TOOL'):
    sys.exit(1)
print('lepton_gapps_test')
PYMANAGER
gui="$work/tools/lepton-google-play-gui"
U1="$work/Steam/userdata/123" U2="$work/Steam/userdata/456"

# Fake lepton-add-game: list users, status from a file, validation, changes.
cat > "$work/tools/lepton-add-game" <<'PY'
import os, sys
args = sys.argv[1:]
open(os.environ['LOG'], 'a').write(' '.join(args) + '\n')
status = os.environ['STATUS']
if '--list-users' in args:
    print(os.environ['USERS'], end=''); sys.exit(0)
if '--status' in args:
    print(open(status).read() if os.path.exists(status) else '', end=''); sys.exit(0)
user = args[args.index('--userdata') + 1] if '--userdata' in args else os.environ['U1']
art = [a.split('=', 1) for i, a in enumerate(args) if i and args[i - 1] == '--artwork']
for kind, path in art:
    if 'bad' in path:
        print('ERROR: %s is not a valid PNG, JPEG or ICO image' % path); sys.exit(1)
if '--dry-run' in args:
    print('PASS: valid'); sys.exit(0)
if os.environ.get('FAKE_ADD_FAIL'):
    print('ERROR: Steam is still running. Exit Steam completely. Nothing was changed.'); sys.exit(1)
open(os.environ['UI_LOG'], 'a').write('CHANGE ' + ' '.join(args) + '\n')
if '--artwork-only' not in args:
    open(status, 'a').write('%s\t3000000001\tGoogle Play (Lepton)\t\n' % user)
print('Steam AppID: 3000000001')
for kind, _ in art:
    print('Imported ' + kind)
PY
cat > "$work/bin/zenity" <<'SH'
#!/bin/bash
text=''; for a in "$@"; do [[ "$a" == --text=* ]] && text="${a#--text=}"; done
echo "zenity $1 ${text%%$'\n'*}" >> "$UI_LOG"
case "$1" in
  --question) echo "Q: $text" >> "$UI_LOG.full"
              [[ -n "${NO_ON:-}" && "$text" =~ $NO_ON ]] && exit 1; exit 0 ;;
  --file-selection) answer="$(head -n 1 "$PICKS")"; sed -i 1d "$PICKS"
              [[ "$answer" != CANCEL && -n "$answer" ]] || exit 1; printf '%s\n' "$answer" ;;
  --list) printf '%s\n' "$@" > "$UI_LOG.list"; printf '%s\n' "$LIST_PICK" ;;
  --info|--error) printf '%s\n---\n' "$text" >> "$UI_LOG.$1" ;;
esac
SH
cat > "$work/bin/kdialog" <<'SH'
#!/bin/bash
echo "kdialog $*" >> "$UI_LOG"
case " $* " in
  *' --yesno '*) [[ -n "${NO_ON:-}" && "$*" =~ $NO_ON ]] && exit 1; exit 0 ;;
  *' --getopenfilename '*) answer="$(head -n 1 "$PICKS")"; sed -i 1d "$PICKS"
              [[ "$answer" != CANCEL && -n "$answer" ]] || exit 1; printf '%s\n' "$answer" ;;
  *' --radiolist '*) printf '%s\n' "$@" > "$UI_LOG.radiolist"; printf '%s\n' "$LIST_PICK" ;;
esac
SH
printf '#!/bin/sh\necho steam >> "$UI_LOG.steam"\n' > "$work/bin/steam"
chmod +x "$work/bin/"*
reset() { rm -f "$work/log" "$work/ui"* "$work/status"; : > "$work/picks"; }
picks() { printf '%s\n' "$@" > "$work/picks"; }
run() { env HOME="$work/home" PATH="$work/bin:/usr/bin:/bin" LEPTON_DIALOG="${UI:-zenity}" LOG="$work/log" \
            UI_LOG="$work/ui" STATUS="$work/status" PICKS="$work/picks" U1="$U1" \
            USERS="${USERS-$U1	123	Player One
}" "$@" bash "$gui" ${GUI_ARGS:-}; }
calls() { grep -c -- "$1" "$work/log" || true; }

# Installer offer declined: nothing read beyond the question, nothing changed.
reset; NO_ON='Would you like to add Google Play' GUI_ARGS=--offer run
[[ ! -e "$work/log" ]] || fail 'declined offer ran lepton-add-game'
grep -q 'Would you like to add Google Play to your Steam library' "$work/ui.full"

# Cancelling tool selection never reaches a write or validation call.
reset; CANCEL_TOOL=1 NO_ON='Optional: Steam library artwork' run
[[ "$(calls --dry-run)" == 0 ]] || fail 'tool cancellation reached validation'
[[ ! -f "$work/ui" ]] || ! grep -q '^CHANGE' "$work/ui"

# Accepted; artwork skipped: validate, ask for Steam to be closed, then add.
reset; NO_ON='Optional: Steam library artwork' GUI_ARGS=--offer run
grep -qx -- "--google-play --userdata $U1 --tool-id lepton_gapps_test --dry-run" "$work/log"
grep -qx -- "--google-play --userdata $U1 --tool-id lepton_gapps_test" "$work/log"
# One account: used without a list, but named in every call that uses it.
[[ ! -e "$work/ui.list" ]]
[[ "$(grep -vc -- '--list-users\|--status' "$work/log")" == "$(calls "--userdata $U1 --tool-id lepton_gapps_test")" ]]
grep -q 'Steam must be fully closed before Lepton changes its library' "$work/ui.full"
# The user confirms Steam is closed before Steam's files are changed.
[[ "$(grep -n 'Ready to add' "$work/ui" | cut -d: -f1)" -lt "$(grep -n "^CHANGE --google-play --userdata $U1 --tool-id lepton_gapps_test\$" "$work/ui" | cut -d: -f1)" ]]
grep -q 'Google Play (Lepton) was added to Steam' "$work/ui.--info"
grep -q 'safe to start Steam again' "$work/ui.--info"
not_order=$(awk '/--google-play --userdata .* --dry-run/{d=NR} /^--google-play --userdata [^ ]* --tool-id lepton_gapps_test$/{a=NR} END{print (d<a)?"ok":"bad"}' "$work/log")
[[ "$not_order" == ok ]]

# Several Steam accounts: the user picks one, and every call names it.
reset; USERS="$U1	123	Player One
$U2	456	Player Two
" LIST_PICK="$U2" NO_ON='Optional: Steam library artwork' run
grep -qx -- "--google-play --userdata $U2 --tool-id lepton_gapps_test --dry-run" "$work/log"
grep -qx -- "--google-play --userdata $U2 --tool-id lepton_gapps_test" "$work/log"
[[ "$(grep -c -- '--userdata' "$work/log")" == 2 ]]
grep -Fqx -- '--text=Add Google Play for which Steam account?' "$work/ui.list"
[[ "$(grep -A2 -Fx "$U2" "$work/ui.list" | tr '\n' '|')" == "$U2|Player Two|456|" ]]
reset; USERS="$U1	123	Player One
$U2	456	Player Two
" LIST_PICK='' run
[[ "$(calls '--dry-run')" == 0 ]] || fail 'no account chosen but continued'
[[ ! -e "$work/ui.--error" ]] || fail 'cancelling the account list showed an error'
# The second account already has Google Play: its status, not the first's, is used.
reset; printf '%s\t-\t\n%s\t3000000002\tPlay Two\t\n' "$U1" "$U2" > "$work/status"
USERS="$U1	123	Sam
$U2	456	Sam
" LIST_PICK="$U2" NO_ON='Import Steam library artwork for it now' run
grep -q 'already in your Steam library ("Play Two")' "$work/ui.--info"
[[ "$(grep -A2 -Fx "$U1" "$work/ui.list" | tr '\n' '|')" == "$U1|Sam|123|" ]]
# No Steam account: start Steam and sign in.
reset; USERS='' run && fail 'no account accepted' || true
grep -q 'No Steam account was found' "$work/ui.--error"
[[ "$(calls '--google-play')" == 0 ]]

# Artwork: portrait chosen, horizontal skipped, a bad hero then skipped,
# logo chosen, icon skipped. One import call with only the valid files.
reset; picks "$work/home/Downloads/cover.png" CANCEL "$work/home/Downloads/bad.png" \
             "$work/home/Downloads/logo.png" CANCEL
NO_ON='cannot be used as the Hero' run
grep -qx -- "--google-play --userdata $U1 --tool-id lepton_gapps_test --artwork-only --artwork portrait=$work/home/Downloads/cover.png --artwork logo=$work/home/Downloads/logo.png" "$work/log"
grep -q 'steamgriddb.com/game/5451976' "$work/ui.full"
grep -q 'Lepton does not download or include artwork' "$work/ui.full"
grep -q 'Artwork imported. It is now safe to start Steam again' "$work/ui.--info"
# Only once the last change is made is Steam declared safe to start.
[[ "$(grep -c 'safe to start Steam again' "$work/ui.--info")" == 1 ]]

# Already in Steam: left unchanged (never re-added); existing artwork is
# only replaced after confirmation.
reset; printf '%s\t3000000001\tMy Store\tportrait,hero\n' "$U1" > "$work/status"
picks CANCEL "$work/home/Downloads/new-hero.png" CANCEL CANCEL   # horizontal, hero, logo, icon
NO_ON='already has a Portrait' run
[[ "$(calls "^--google-play --userdata $U1 --tool-id lepton_gapps_test\$")" == 0 ]] && [[ "$(calls '--dry-run$')" == 0 ]]
grep -q 'already in your Steam library ("My Store")' "$work/ui.--info"
grep -q 'already has a Hero' "$work/ui.full"
grep -qx -- "--google-play --userdata $U1 --artwork-only --artwork hero=$work/home/Downloads/new-hero.png --replace-artwork hero" "$work/log"
reset; printf '%s\t3000000001\tGoogle Play (Lepton)\t\n' "$U1" > "$work/status"
NO_ON='Import Steam library artwork for it now' run
[[ "$(wc -l < "$work/log")" == 2 ]]   # list users + status only

# Artwork later (menu entry): needs the shortcut and a closed Steam.
reset; GUI_ARGS=--artwork run && fail 'artwork without shortcut accepted' || true
grep -q 'Google Play is not in Steam yet' "$work/ui.--error"
reset; printf '%s\t3000000001\tGoogle Play (Lepton)\t\n' "$U1" > "$work/status"
picks CANCEL CANCEL CANCEL CANCEL "$work/home/Downloads/icon.png"
GUI_ARGS=--artwork run
grep -q 'Steam must be fully closed' "$work/ui.full"
grep -qx -- "--google-play --userdata $U1 --artwork-only --artwork icon=$work/home/Downloads/icon.png" "$work/log"
reset; printf '%s\t3000000001\tGoogle Play (Lepton)\t\n' "$U1" > "$work/status"
NO_ON='Steam must be fully closed' GUI_ARGS=--artwork run
[[ "$(calls '--artwork-only')" == 0 ]]

# Failures: the add is refused (e.g. Steam still running); cancel at the
# Steam step changes nothing.
reset; if FAKE_ADD_FAIL=1 run; then fail 'add failure reported success'; fi
grep -q "Steam's shortcuts were not changed" "$work/ui.--error"
reset; NO_ON='Ready to add' run
[[ "$(calls "^--google-play --userdata $U1 --tool-id lepton_gapps_test\$")" == 0 ]]
grep -q 'Google Play was not added' "$work/ui.--info"

# kdialog works too.
reset; UI=kdialog NO_ON='Optional: Steam library artwork' run
grep -qx -- "--google-play --userdata $U1 --tool-id lepton_gapps_test" "$work/log"
reset; UI=kdialog USERS="$U1	123	Player One
$U2	456	
" LIST_PICK="$U2" NO_ON='Optional: Steam library artwork' run
grep -qx -- "--google-play --userdata $U2 --tool-id lepton_gapps_test" "$work/log"
[[ "$(tr '\n' '|' < "$work/ui.radiolist")" == "--title|Leptron: Add Google Play to Steam|--radiolist|Add Google Play for which Steam account?|$U1|Player One (account ID 123)|off|$U2|Steam account ID 456|off|" ]]
# Artwork later for the second account: the prompt says so and the import names it.
reset; printf '%s\t-\t\n%s\t3000000002\tGoogle Play (Lepton)\t\n' "$U1" "$U2" > "$work/status"
picks CANCEL CANCEL CANCEL CANCEL "$work/home/Downloads/icon.png"
UI=kdialog USERS="$U1	123	Player One
$U2	456	Player Two
" LIST_PICK="$U2" GUI_ARGS=--artwork run
grep -Fqx 'Import Google Play artwork for which Steam account?' "$work/ui.radiolist"
grep -qx -- "--google-play --userdata $U2 --artwork-only --artwork icon=$work/home/Downloads/icon.png" "$work/log"

[[ ! -e "$work/ui.steam" ]] || fail 'GUI started Steam'
grep -Eq '^[^#]*\bsteam\b +-' "$gui" && fail 'GUI invokes steam'
echo 'PASS: Google Play GUI: offer, add after Steam is closed, accounts (one, several, same or no names, none, cancel), optional/invalid/existing artwork, later import, failures, kdialog; never runs Steam'
