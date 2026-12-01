#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# The Steam account choice the desktop tools share (lepton-steam-account.sh,
# issue #43), with scripted zenity/kdialog stand-ins and a fake account
# list; and lepton-in-terminal. No real dialogs, Steam or user files.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
mkdir -p "$work/bin"
U1="$work/Steam/userdata/123" U2="$work/Steam/userdata/456" U3="$work/Steam/userdata/789"
# What lepton-add-game --list-users prints: USERDATA, account ID, name.
cat > "$work/list-users" <<'PY'
import os, sys
assert sys.argv[1:] == ['--list-users'], sys.argv
if os.environ.get('FAKE_LIST_FAIL'):
    print('ERROR: No supported Steam installation found', file=sys.stderr); sys.exit(1)
print(os.environ['USERS'], end='')
PY
cat > "$work/bin/zenity" <<'SH'
#!/bin/bash
printf '%s\n' "$@" > "$UI_LOG.zenity"
[[ -z "${LIST_RC:-}" ]] || exit "$LIST_RC"
printf '%s\n' "$LIST_PICK"
SH
cat > "$work/bin/kdialog" <<'SH'
#!/bin/bash
printf '%s\n' "$@" > "$UI_LOG.kdialog"
[[ -z "${LIST_RC:-}" ]] || exit "$LIST_RC"
printf '%s\n' "$LIST_PICK"
SH
chmod +x "$work/bin/"*
# choose UI: run the helper; print its result and variables.
choose() {
    rm -f "$work/ui".*
    env PATH="$work/bin:/usr/bin:/bin" UI_LOG="$work/ui" bash -c '
        source "$1/compat_tool/tools/lepton-steam-account.sh"
        rc=0; choose_steam_account "$2" "$3" "Title" "Which account?" || rc=$?
        printf "rc=%s\nuserdata=%s\naccount=%s\nerror=%s\n" "$rc" "$STEAM_USERDATA" "$STEAM_ACCOUNT" "$STEAM_ACCOUNT_ERROR"
    ' choose "$repo" "$work/list-users" "$1"
}
SEVERAL="$U1	123	Player One
$U2	456	Player Two
$U3	789	
"

# One account: used without a dialog.
out="$(USERS="$U1	123	Player One
" choose zenity)"
grep -qx 'rc=0' <<< "$out" && grep -qx "userdata=$U1" <<< "$out" || fail "one account: $out"
grep -qx 'account=Player One (account ID 123)' <<< "$out" || fail "one account label: $out"
[[ ! -e "$work/ui.zenity" ]] || fail 'a dialog for a single account'

# Several (zenity): names and IDs, nothing preselected; the second is chosen.
out="$(USERS="$SEVERAL" LIST_PICK="$U2" choose zenity)"
grep -qx "userdata=$U2" <<< "$out" && grep -qx 'account=Player Two (account ID 456)' <<< "$out" || fail "$out"
grep -Fqx -- '--radiolist' "$work/ui.zenity" && grep -Fqx -- '--text=Which account?' "$work/ui.zenity" || fail 'list'
grep -Fqx -- '--hide-column=2' "$work/ui.zenity" && grep -Fqx -- '--print-column=2' "$work/ui.zenity" || fail 'columns'
! grep -Fqx 'TRUE' "$work/ui.zenity" || fail 'an account was preselected'
[[ "$(grep -A3 -Fx "$U2" "$work/ui.zenity" | tr '\n' '|')" == "$U2|Player Two|456|FALSE|" ]] || fail 'row'
# No recorded profile name: the account ID identifies it.
[[ "$(grep -A2 -Fx "$U3" "$work/ui.zenity" | tr '\n' '|')" == "$U3|Steam account|789|" ]] || fail 'unnamed row'
out="$(USERS="$SEVERAL" LIST_PICK="$U3" choose zenity)"
grep -qx 'account=Steam account ID 789' <<< "$out" || fail "unnamed: $out"
# Same names: told apart by ID; zenity's doubled "a|a" output is accepted.
out="$(USERS="$U1	123	Sam
$U2	456	Sam
" LIST_PICK="$U2|$U2" choose zenity)"
grep -qx "userdata=$U2" <<< "$out" && grep -qx 'account=Sam (account ID 456)' <<< "$out" || fail "same names: $out"
# Cancel, or OK with nothing chosen: rc 1, nothing chosen, no error.
for answer in 'LIST_RC=1' 'LIST_PICK='; do
    out="$(env USERS="$SEVERAL" "$answer" bash -c "$(declare -f choose); work='$work' repo='$repo'; choose zenity")"
    grep -qx 'rc=1' <<< "$out" && grep -qx 'userdata=' <<< "$out" && grep -qx 'error=' <<< "$out" || fail "cancel: $out"
done
# An answer that is not a listed account: an error, never another account.
out="$(USERS="$SEVERAL" LIST_PICK="$work/elsewhere" choose zenity)"
grep -qx 'rc=2' <<< "$out" && grep -qx 'userdata=' <<< "$out" || fail "unlisted: $out"
grep -q "not in Steam's account list" <<< "$out" || fail "unlisted message: $out"
# No account, or Steam's accounts cannot be read.
out="$(USERS='' choose zenity)"
grep -qx 'rc=2' <<< "$out" && grep -q 'error=No Steam account was found' <<< "$out" || fail "none: $out"
grep -q 'Start Steam and sign in' <<< "$out" || fail "none advice: $out"
out="$(USERS="$SEVERAL" FAKE_LIST_FAIL=1 choose zenity)"
grep -qx 'rc=2' <<< "$out" && grep -q 'No supported Steam installation found' <<< "$out" || fail "list error: $out"

# kdialog: a radio list (same names, one unnamed), none preselected.
out="$(USERS="$U1	123	Sam
$U2	456	Sam
$U3	789	
" LIST_PICK="$U3" choose kdialog)"
grep -qx "userdata=$U3" <<< "$out" || fail "kdialog: $out"
[[ "$(tr '\n' '|' < "$work/ui.kdialog")" == "--title|Title|--radiolist|Which account?|$U1|Sam (account ID 123)|off|$U2|Sam (account ID 456)|off|$U3|Steam account ID 789|off|" ]] ||
    fail "kdialog list: $(cat "$work/ui.kdialog")"
out="$(USERS="$SEVERAL" LIST_RC=1 choose kdialog)"
grep -qx 'rc=1' <<< "$out" || fail "kdialog cancel: $out"

# lepton-in-terminal: keeps the command's status and always ends with the prompt.
wrap="$repo/compat_tool/tools/lepton-in-terminal"
bash "$wrap" true < /dev/null > "$work/wrap-ok.log"
grep -q 'closes by itself in 60 seconds' "$work/wrap-ok.log"
if bash "$wrap" sh -c 'exit 3' < /dev/null > "$work/wrap-fail.log"; then fail 'status lost'; fi
grep -q 'exit status 3' "$work/wrap-fail.log"
grep -q 'closes by itself in 600 seconds' "$work/wrap-fail.log"
echo 'PASS: Steam account choice: one account, several (same or no names), cancel, unlisted answer, none, unreadable, zenity and kdialog; terminal close prompt'
