#!/bin/bash
# SPDX-License-Identifier: MIT
# Each app launch marks Android's setup complete before the app starts:
# without it Android drops media keys and ignores HOME (sent at Stop).
# The "Viewing full screen" message that this enables is marked as seen first.
set -euo pipefail
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
fail() { echo "FAIL: $*" >&2; exit 1; }
rc_function="$(sed -n '/^function generate_app_launch_rc()/,/^}/p' "$repo/compat_tool/liblepton/mounting.sh")"
trigger=$(grep -n 'on property:sys.boot_completed=1 && property:ro.lepton.app_baked=1' <<<"$rc_function" | cut -d: -f1)
setup=$(grep -n 'settings put secure user_setup_complete 1' <<<"$rc_function" | cut -d: -f1)
seen=$(grep -n 'settings put secure immersive_mode_confirmations confirmed' <<<"$rc_function" | cut -d: -f1)
launch=$(grep -n 'lepton_launch_commands' <<<"$rc_function" | cut -d: -f1)
[[ -n "$trigger" && -n "$setup" && -n "$launch" ]] || fail 'trigger, setup or launch line missing'
[[ $(wc -l <<<"$setup") == 1 ]] || fail 'setup line more than once'
(( trigger < setup && setup < launch )) || fail 'setup is not marked between boot and the app launch'
[[ -n "$seen" ]] || fail 'the full-screen message is not marked as seen'
(( trigger < seen && seen < setup )) || fail 'the full-screen message is not marked as seen before setup'
echo 'PASS: app launches mark Android setup complete before the app starts'
