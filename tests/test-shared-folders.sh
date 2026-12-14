#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Shared-storage host folders (issue #37) and profile shared storage outside
# Steam's folders (lepton-play). Disposable host fixtures; runs the real
# setup_mounts with stubs and checks Podman's mount arguments. No Android boot.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$repo/tests/lib/assert-status.sh"
work="$(mktemp -d)"
work="$(realpath -e -- "$work")"
trap 'chmod -R u+rwx -- "$work" 2>/dev/null; rm -rf -- "$work"' EXIT
hidden="$work/hidden"

for fn in lepton_android_hides podman_cmdline podman_mount_entry podman_mount_entry_optional safe_storage_link \
          lepton_xdg_user_dir lepton_shared_folder_entries lepton_trim lepton_array_has \
          lepton_shared_protected_paths lepton_shared_check_defaults lepton_shared_check_custom \
          lepton_shared_name_ok lepton_shared_folder_ok lepton_shared_host_ok lepton_shared_library_at \
          remove_empty_android_folder share_host_folder lepton_shared_link_is_ours \
          lepton_shared_default_word lepton_tell_player_shared lepton_shared_custom_names \
          setup_shared_folders lepton_steam_mount_mode setup_mounts; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/mounting.sh")"
    declare -F "$fn" > /dev/null || { echo "FAIL: $fn not found"; exit 1; }
done
# Array assignments may continue on the next line.
eval "$(awk '/^LEPTON_SHARED_[A-Z_]*=/ {p=1; arr=/=\(/} p {print} p && (!arr || /\)[[:space:]]*$/) {p=0}' \
          "$repo/compat_tool/liblepton/mounting.sh")"
[[ ${#LEPTON_SHARED_FOLDER_DEFAULTS[@]} == 5 ]] || { echo "FAIL: default folders not loaded"; exit 1; }
[[ "${LEPTON_SHARED_HIDDEN_ROOTS[*]}" == "/mnt /tmp" ]] || { echo "FAIL: hidden roots not loaded"; exit 1; }
# The fixtures live under /tmp; only $hidden stands for a path Android hides.
LEPTON_SHARED_HIDDEN_ROOTS=(/mnt "$hidden")
eval "$(sed -n '/^function host_path_in_container()/,/^}/p' "$repo/compat_tool/liblepton/liblepton.sh")"
for fn in lepton_managed_app lepton_managed_mounts; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/android_library.sh")"
    declare -F "$fn" > /dev/null || { echo "FAIL: $fn not found"; exit 1; }
done

print() { printf '%s' "$*"; }
println() { printf '%s\n' "$*" >> "$work/messages"; }
die() { printf 'DIE: %s\n' "$*" >> "$work/messages"; exit 3; }
# The launch popup: the first message wins, as in utils.sh.
lepton_tell_player() { [[ -s "$work/popup" ]] || printf '%s\n' "$@" > "$work/popup"; }
lepton_session_name() { print TestGame; }
is_app() { return 1; }
is_app_baked() { return 1; }
is_sysbake() { return 1; }
steamos_devmode_enabled() { return 1; }
get_app_id() { :; }
get_baked_app_data_dir() { print "$STEAM_COMPAT_DATA_PATH/baked"; }
data_mount_path() { print "$(get_baked_app_data_dir)/data_overlay"; }
data_workdir() { print "$(get_baked_app_data_dir)/data_workdir"; }
app_workdir() { print "$(get_baked_app_data_dir)/app_workdir"; }
app_datadir() { print "$(get_baked_app_data_dir)/app_overlay"; }
lepton_basename() { basename -- "$1"; }

export HOME="$work/home"
unset XDG_CONFIG_HOME XDG_DATA_HOME
mkdir -p "$HOME/Documents" "$HOME/Downloads" "$HOME/Videos" "$HOME/Music" "$HOME/Pictures" \
         "$HOME/.steam" "$work/tool/liblepton"
# Globals setup_mounts reads. No rootfs_overlay next to LEPTON_DIR.
export LEPTON_DIR="$work/tool/liblepton" BAKED_SYSTEM_DATA_DIR="$work/sysbake" LEPTON_DATA_DIR="$work/contexts" LEPTON_CONTEXT=test
steam="$work/steam"
mkdir -p "$steam"

fail() { echo "FAIL: $*"; [[ ! -f "$work/messages" ]] || cat "$work/messages"; exit 1; }

# Run setup_mounts in a subshell; leave the mount arguments in $work/mounts.
run_mounts() {
    : > "$work/messages"; : > "$work/popup"
    ( PODMAN_CMDLINE=(); setup_mounts; printf '%s\n' "${PODMAN_CMDLINE[@]}" > "$work/mounts" )
}
mounted() { grep -qxF -- "type=bind,source=$1,destination=$1,rw" "$work/mounts"; }
mounted_at() { grep -qxF -- "type=bind,source=$1,destination=$2,${3:-rw}" "$work/mounts"; }
link_is() { [[ -L "$2" && "$(readlink -- "$2")" == "$1" ]]; }
# shared NAME HOST [MODE]: HOST mounted at /lepton/shared/NAME, linked as NAME.
shared() { mounted_at "$2" "/lepton/shared/$1" "${3:-rw}" && link_is "/lepton/shared/$1" "$ext/$1"; }
not_shared() { [[ ! -L "$ext/$1" ]] && ! grep -qF -- "destination=/lepton/shared/$1," "$work/mounts"; }
count_mounts() { grep -c -- "destination=/lepton/shared/" "$work/mounts" || true; }
snapshot() { find "$ext" -maxdepth 1 -printf '%f %l\n' | sort; }
use_profile() {
    export STEAM_COMPAT_DATA_PATH="$steam/steamapps/compatdata/$1"
    mkdir -p "$STEAM_COMPAT_DATA_PATH"
    ext="$STEAM_COMPAT_DATA_PATH/external"
}
# The five default folders: Android name and host folder.
defaults=(Documents:Documents Download:Downloads Movies:Videos Music:Music Pictures:Pictures)
all_defaults_shared() {
    local d
    for d in "${defaults[@]}"; do shared "${d%%:*}" "$HOME/${d#*:}" || return 1; done
}

# --- Steam-style profile (compatdata inside a mounted Steam library) ----------
export STEAM_COMPAT_CLIENT_INSTALL_PATH="$steam"
export STEAM_COMPAT_LIBRARY_PATHS="$steam"
use_profile 123

# Default (option unset): five folders, mounted under /lepton/shared, quietly.
unset LEPTON_SHARED_FOLDERS
assert_status 0 run_mounts
all_defaults_shared || fail "default folders not all shared"
[[ "$(count_mounts)" == 5 ]] || fail "expected 5 default mounts, got $(count_mounts)"
for d in Documents Downloads Videos Music Pictures; do ! mounted "$HOME/$d" || fail "$d also mounted at its host path"; done
! grep -q 'Shared folder' "$work/messages" || fail "default launch not quiet"
link_is "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "media/0 link"
# Inside a read-only Steam library (the default): external alone is mounted rw
# over it, once. With LEPTON_STEAM_MOUNTS=rw the library mount covers it.
[[ "$(grep -cxF -- "type=bind,source=$ext,destination=$ext,rw" "$work/mounts")" == 1 ]] ||
    fail "external not mounted rw once over the read-only library"
mounted_at "$steam" "$steam" ro || fail "Steam library not mounted read-only"
LEPTON_STEAM_MOUNTS=rw assert_status 0 run_mounts
! mounted "$ext" || fail "external mounted twice for a writable Steam library"
LEPTON_STEAM_MOUNTS=ro assert_status 0 run_mounts
# Idempotent.
cp "$work/mounts" "$work/mounts.before"; snapshot > "$work/links.before"
assert_status 0 run_mounts
cmp -s "$work/mounts" "$work/mounts.before" && diff <(snapshot) "$work/links.before" > /dev/null ||
    fail "second default launch changed something"
! grep -q 'Shared folder' "$work/messages" || fail "second default launch not quiet"

# Turning folders off removes only Lepton's link and its mount.
LEPTON_SHARED_FOLDERS="Documents, videos, MUSIC" assert_status 0 run_mounts
not_shared Download && not_shared Pictures || fail "Download/Pictures kept when off"
# Android does not remake Documents or Download: Lepton leaves an empty
# folder of Android's own in place of the link.
android_folder() { [[ -d "$ext/$1" && ! -L "$ext/$1" && -z "$(ls -A -- "$ext/$1")" ]]; }
android_folder Download && android_folder Pictures || fail "no empty Android folder for Download/Pictures when off"
shared Documents "$HOME/Documents" && shared Movies "$HOME/Videos" && shared Music "$HOME/Music" ||
    fail "kept folders not shared"
grep -q 'Shared folder off: Download' "$work/messages" && grep -q 'Shared folder off: Pictures' "$work/messages" ||
    fail "no message for folders turned off"
[[ -d "$HOME/Downloads" && -d "$HOME/Pictures" ]] || fail "host folders touched"
LEPTON_SHARED_FOLDERS="music pictures" assert_status 0 run_mounts
shared Music "$HOME/Music" && shared Pictures "$HOME/Pictures" && not_shared Documents || fail "Music Pictures selection"

# none / empty: nothing shared, nothing mounted, host folders untouched.
for value in none ""; do
    LEPTON_SHARED_FOLDERS="$value" assert_status 0 run_mounts
    for d in "${defaults[@]}"; do
        not_shared "${d%%:*}" || fail "${d%%:*} shared with '$value'"
        [[ -d "$HOME/${d#*:}" ]] || fail "host ${d#*:} touched"
        android_folder "${d%%:*}" || fail "no Android ${d%%:*} folder with '$value'"
    done
done

# Android made a real Download folder while sharing was off.
# Empty: replaced by the link when sharing is turned back on.
android_folder Download || fail "no Android Download folder"
LEPTON_SHARED_FOLDERS=Downloads assert_status 0 run_mounts
shared Download "$HOME/Downloads" || fail "empty Android folder not replaced by link"
# With files: kept, not linked, launch continues.
LEPTON_SHARED_FOLDERS=none run_mounts
echo irreplaceable > "$ext/Download/book.pdf"
LEPTON_SHARED_FOLDERS=Download assert_status 0 run_mounts
[[ -d "$ext/Download" && ! -L "$ext/Download" && "$(cat "$ext/Download/book.pdf")" == irreplaceable ]] ||
    fail "Android folder with files changed"
! grep -q 'destination=/lepton/shared/Download,' "$work/mounts" || fail "Downloads mounted though not linked"
grep -q 'not linked' "$work/messages" || fail "no message for kept folder"
rm -rf -- "$ext/Download"

# MediaProvider's marker alone (seen in Movies, Music, Pictures) counts as empty.
LEPTON_SHARED_FOLDERS=none run_mounts
mkdir -p "$ext/Movies/.thumbnails"; echo uuid > "$ext/Movies/.thumbnails/.database_uuid"
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
shared Movies "$HOME/Videos" || fail "marker-only Android folder not replaced"
# Real thumbnails next to the marker are kept.
LEPTON_SHARED_FOLDERS=none run_mounts
mkdir -p "$ext/Movies/.thumbnails"; echo uuid > "$ext/Movies/.thumbnails/.database_uuid"
echo thumb > "$ext/Movies/.thumbnails/1.jpg"
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
[[ -f "$ext/Movies/.thumbnails/1.jpg" && -f "$ext/Movies/.thumbnails/.database_uuid" && ! -L "$ext/Movies" ]] ||
    fail "folder with thumbnails changed"
rm -rf -- "$ext/Movies"

# A link Lepton did not make is left alone when the folder is off...
ln -s /elsewhere "$ext/Movies"
LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
link_is /elsewhere "$ext/Movies" || fail "unknown link changed"
grep -q 'left unchanged' "$work/messages" || fail "no warning for unknown link"
# ...and stops the launch, before anything changes, when the folder is on.
LEPTON_SHARED_FOLDERS=Movies assert_status 3 run_mounts
link_is /elsewhere "$ext/Movies" || fail "unknown link changed when on"
rm -f "$ext/Movies"

# Unknown names stop the launch before anything changes.
run_mounts
LEPTON_SHARED_FOLDERS="Downloads,Photos" assert_status 3 run_mounts
grep -q "'Photos': there is no folder Photos in your home folder" "$work/messages" || fail "no message for unknown name"
# The popup names the game, the problem and the fix, not just "see the log".
grep -q "^TestGame can't start: its LEPTON_SHARED_FOLDERS launch option has a problem. Nothing was changed." "$work/popup" &&
    grep -q "^• 'Photos': there is no folder Photos" "$work/popup" &&
    grep -q "Launch Options. Value: Downloads,Photos$" "$work/popup" || { cat "$work/popup"; fail "popup lacks the problem"; }
shared Download "$HOME/Downloads" || fail "links changed by invalid option"

# A missing default folder is skipped quietly; its link is kept, and the
# folder is not created on the host.
rmdir "$HOME/Videos"
assert_status 0 run_mounts
! grep -q 'destination=/lepton/shared/Movies,' "$work/mounts" || fail "missing Videos mounted"
link_is /lepton/shared/Movies "$ext/Movies" || fail "missing Videos' link removed"
[[ ! -e "$HOME/Videos" ]] || fail "missing Videos created"
! grep -q 'Movies' "$work/messages" || fail "missing default folder not quiet"
# Asked for by name, it is reported.
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
grep -q 'WARNING: shared folder Movies: .* is not there' "$work/messages" || fail "missing named default not reported"
mkdir "$HOME/Videos"

# --- Profiles from before /lepton/shared: links to host paths -----------------
use_profile 789
mkdir -p "$ext"
ln -s "$HOME/Documents" "$ext/Documents"; ln -s "$HOME/Downloads" "$ext/Download"; ln -s "$HOME/Videos" "$ext/Movies"
mkdir -p "$ext/Music"; echo song > "$ext/Music/saved-by-game.ogg"     # Android's own, with a file
mkdir -p "$ext/Pictures/.thumbnails"; echo uuid > "$ext/Pictures/.thumbnails/.database_uuid"  # Android's, empty
unset LEPTON_SHARED_FOLDERS
assert_status 0 run_mounts
shared Documents "$HOME/Documents" && shared Download "$HOME/Downloads" && shared Movies "$HOME/Videos" ||
    fail "old links not updated to /lepton/shared"
[[ "$(grep -c 'link updated to /lepton/shared' "$work/messages")" == 3 ]] || fail "no message for updated links"
shared Pictures "$HOME/Pictures" || fail "empty Android Pictures not replaced in old profile"
[[ -d "$ext/Music" && ! -L "$ext/Music" && "$(cat "$ext/Music/saved-by-game.ogg")" == song ]] ||
    fail "Android Music with files changed"
grep -q 'Shared folder Music not linked' "$work/messages" || fail "no message for kept Android Music"
for d in Documents Downloads Videos; do [[ -d "$HOME/$d" ]] || fail "host $d touched by update"; done
assert_status 0 run_mounts
! grep -q 'link updated' "$work/messages" || fail "links updated twice"
# Old links for folders turned off are removed like current ones.
use_profile 790
mkdir -p "$ext"
ln -s "$HOME/Documents" "$ext/Documents"; ln -s "$HOME/Downloads" "$ext/Download"; ln -s "$HOME/Videos" "$ext/Movies"
LEPTON_SHARED_FOLDERS=Documents assert_status 0 run_mounts
shared Documents "$HOME/Documents" || fail "old Documents link not updated"
android_folder Download && android_folder Movies || fail "old links of folders off kept"
grep -q 'Shared folder off: Download' "$work/messages" && grep -q 'Shared folder off: Movies' "$work/messages" ||
    fail "no message for old links removed"
# An old-style link to some other folder is not Lepton's.
use_profile 791
mkdir -p "$ext"; ln -s "$HOME/Music" "$ext/Download"
assert_status 3 run_mounts
link_is "$HOME/Music" "$ext/Download" || fail "foreign Download link changed"

# --- XDG user directories: localised, relocated, turned off, protected --------
use_profile 800
mkdir -p "$HOME/.config" "$HOME/Musik" "$HOME/Téléchargements" "$work/media/Photo Drive/Bilder"
cat > "$HOME/.config/user-dirs.dirs" <<EOF
# This file is written by xdg-user-dirs-update
XDG_DESKTOP_DIR="\$HOME/Desktop"
XDG_DOWNLOAD_DIR="\$HOME/Téléchargements"
XDG_MUSIC_DIR="\$HOME/Musik"
XDG_PICTURES_DIR="$work/media/Photo Drive/Bilder"
XDG_VIDEOS_DIR="\$HOME/"
XDG_DOCUMENTS_DIR="\$(touch $work/pwned)"
XDG_PUBLICSHARE_DIR="\$HOME/Public"
EOF
unset LEPTON_SHARED_FOLDERS
assert_status 0 run_mounts
shared Download "$HOME/Téléchargements" || fail "localised Downloads not used"
shared Music "$HOME/Musik" || fail "localised Music not used"
shared Pictures "$work/media/Photo Drive/Bilder" || fail "relocated Pictures not used"
shared Documents "$HOME/Documents" || fail "invalid XDG line did not fall back to ~/Documents"
[[ ! -e "$work/pwned" ]] || fail "user-dirs.dirs was executed"
not_shared Movies || fail "Videos set to HOME was shared"
! grep -qF "source=$HOME," "$work/mounts" || fail "HOME mounted"
grep -q 'WARNING: shared folder Movies: your Movies folder is set to your home folder' "$work/messages" ||
    fail "no warning for XDG folder set to HOME"
! grep -qE 'Desktop|Public' "$work/mounts" || fail "Desktop or Public shared"
# Named explicitly, a folder set to HOME is an error, and nothing changes.
snapshot > "$work/links.good"
LEPTON_SHARED_FOLDERS="Music,Videos" assert_status 3 run_mounts
grep -q 'your Movies folder is set to your home folder' "$work/messages" || fail "no error for named HOME folder"
diff <(snapshot) "$work/links.good" > /dev/null || fail "links changed by HOME folder error"
# A relocated folder that isn't there (drive unplugged): not created, link kept.
mv "$work/media" "$work/media.unplugged"
assert_status 0 run_mounts
link_is /lepton/shared/Pictures "$ext/Pictures" || fail "unplugged XDG Pictures link removed"
[[ ! -e "$work/media" ]] || fail "unplugged XDG folder created"
mv "$work/media.unplugged" "$work/media"
# XDG pointing at protected or system folders: warned and skipped by default.
mkdir -p "$HOME/.ssh"
cat > "$HOME/.config/user-dirs.dirs" <<EOF
XDG_DOCUMENTS_DIR="/etc"
XDG_DOWNLOAD_DIR="\$HOME/.ssh"
XDG_MUSIC_DIR="/"
XDG_PICTURES_DIR="$STEAM_COMPAT_DATA_PATH"
XDG_VIDEOS_DIR="\$HOME/Videos"
EOF
assert_status 0 run_mounts
for n in Documents Download Music Pictures; do not_shared "$n" || fail "protected XDG $n shared"; done
shared Movies "$HOME/Videos" || fail "Videos not shared next to protected folders"
[[ "$(grep -c '^WARNING: shared folder' "$work/messages")" == 4 ]] || fail "not every protected XDG folder reported"
LEPTON_SHARED_FOLDERS=Documents assert_status 3 run_mounts
grep -q 'Documents: /etc is a system folder' "$work/messages" || fail "no error for named XDG /etc"
# XDG_CONFIG_HOME is used when set.
mkdir -p "$work/xdgconf"; printf 'XDG_MUSIC_DIR="%s"\n' "$HOME/Musik" > "$work/xdgconf/user-dirs.dirs"
XDG_CONFIG_HOME="$work/xdgconf" LEPTON_SHARED_FOLDERS=Music assert_status 0 run_mounts
shared Music "$HOME/Musik" || fail "XDG_CONFIG_HOME not used"
rm -f "$HOME/.config/user-dirs.dirs"

# --- Music and Pictures used as custom names (round 2 profiles) ---------------
use_profile 810
mkdir -p "$work/other/Music"
LEPTON_SHARED_FOLDERS="~/Music,~/Pictures" assert_status 0 run_mounts
shared Music "$HOME/Music" && shared Pictures "$HOME/Pictures" || fail "custom Music/Pictures"
# The same profile with the new default: same links, nothing to change.
assert_status 0 run_mounts
shared Music "$HOME/Music" && ! grep -q 'Music' "$work/messages" || fail "custom Music to default changed it"
# A path in place of a default folder.
LEPTON_SHARED_FOLDERS="Documents,Music=$work/other/Music" assert_status 0 run_mounts
shared Music "$work/other/Music" && [[ "$(grep -c 'destination=/lepton/shared/Music,' "$work/mounts")" == 1 ]] ||
    fail "Music=path did not replace the default"

# --- Custom host folders (any path, mounted under /lepton/shared) -------------
use_profile 456
books="$HOME/Books"; films="$work/media/USB Drive/Films"; outside="$work/srv/Comics"
mkdir -p "$books" "$films" "$outside"

# A single path: shown under its final name.
LEPTON_SHARED_FOLDERS="$books" assert_status 0 run_mounts
shared Books "$books" || fail "Books not shared at /lepton/shared/Books"
# Naming no default folder keeps all five: folders given are added to them.
all_defaults_shared || fail "defaults dropped when only a path is listed"
[[ "$(count_mounts)" == 6 ]] || fail "expected 6 mounts for defaults + Books, got $(count_mounts)"
grep -qF "Shared folder Books: $books (read-write)" "$work/messages" || fail "no message for custom folder"
# ~/ is expanded by Lepton (Steam passes it quoted), trailing / ignored.
LEPTON_SHARED_FOLDERS="~/Books/" assert_status 0 run_mounts
shared Books "$books" || fail "~/Books not shared"

# A name alone is a folder in your home; with spaces it is one name.
mkdir -p "$HOME/My Comics"
LEPTON_SHARED_FOLDERS="Books, My Comics:ro" assert_status 0 run_mounts
shared Books "$books" && shared "My Comics" "$HOME/My Comics" ro && all_defaults_shared ||
    fail "bare names not shared next to the defaults"
# none with folders: only those folders.
LEPTON_SHARED_FOLDERS="none,Books" assert_status 0 run_mounts
shared Books "$books" || fail "Books not shared with none"
for d in "${defaults[@]}"; do not_shared "${d%%:*}" || fail "${d%%:*} shared with none,Books"; done
# A bare name that isn't there stops the launch (it may be a misspelt default).
LEPTON_SHARED_FOLDERS="Picture" assert_status 3 run_mounts
grep -q "'Picture': there is no folder Picture in your home folder" "$work/messages" || fail "no message for missing bare name"
# A folder given under a default's name, or the same folder, replaces that
# default instead of clashing with it.
LEPTON_SHARED_FOLDERS="~/Downloads" assert_status 0 run_mounts
shared Downloads "$HOME/Downloads" && not_shared Download && shared Music "$HOME/Music" ||
    fail "~/Downloads did not replace the default Download"
mkdir -p "$work/other/Tunes"
LEPTON_SHARED_FOLDERS="Music=$work/other/Tunes" assert_status 0 run_mounts
shared Music "$work/other/Tunes" && shared Pictures "$HOME/Pictures" &&
    [[ "$(grep -c 'destination=/lepton/shared/Music,' "$work/mounts")" == 1 ]] || fail "Music=path did not replace the implicit Music"

# Mixture of default names and paths, with spaces and outside HOME.
LEPTON_SHARED_FOLDERS="Downloads, $books ,$films,Strips = $outside" assert_status 0 run_mounts
shared Download "$HOME/Downloads" || fail "Download not shared in mixed list"
shared Books "$books" && shared Films "$films" && shared Strips "$outside" || fail "custom folders in mixed list"
[[ "$(count_mounts)" == 4 ]] || fail "expected 4 shared mounts, got $(count_mounts)"
for n in Documents Movies Music Pictures; do not_shared "$n" || fail "$n linked though not listed"; done
# The future APK library's layout: only its storage folder is shared, under
# the package name; the APK and obb/ next to it are not.
lib="$HOME/Android_Library/com.example.game"
mkdir -p "$lib/Container Storage" "$lib/obb"; touch "$lib/com.example.game.12334.apk"
LEPTON_SHARED_FOLDERS="Downloads,Container Storage=~/Android_Library/com.example.game/Container Storage" run_mounts ||
    fail "library Container Storage stopped"
shared "Container Storage" "$lib/Container Storage" || fail "library Container Storage not shared"
! grep -qE "source=$lib(/obb)?," "$work/mounts" || fail "library folder or obb shared"

# Old space-separated default names still work next to comma-separated paths.
LEPTON_SHARED_FOLDERS="Documents Videos,$books" assert_status 0 run_mounts
shared Documents "$HOME/Documents" && shared Movies "$HOME/Videos" && shared Books "$books" ||
    fail "spaces + path mapping"
not_shared Download || fail "Download linked in spaces + path"

# Repeated launch: same links, same mounts, no stray messages.
cp "$work/mounts" "$work/mounts.before"; snapshot > "$work/links.before"
LEPTON_SHARED_FOLDERS="Documents Videos,$books" assert_status 0 run_mounts
cmp -s "$work/mounts" "$work/mounts.before" || fail "repeat launch changed the mounts"
diff <(snapshot) "$work/links.before" > /dev/null || fail "repeat launch changed links"
! grep -q 'off\|WARNING\|ERROR\|updated' "$work/messages" || fail "repeat launch reported changes"

# Read-only, for a path and a default folder.
LEPTON_SHARED_FOLDERS="$films:ro,Downloads:RO" assert_status 0 run_mounts
shared Films "$films" ro || fail "Films not read-only"
shared Download "$HOME/Downloads" ro || fail "Downloads not read-only"
grep -qF "Shared folder Films: $films (read-only)" "$work/messages" || fail "no read-only message"
grep -qF "Shared folder Download: $HOME/Downloads (read-only)" "$work/messages" || fail "no read-only default message"

# Changing a mapping: same name, other folder. One link, one mount, new source.
other="$work/other/Books"; mkdir -p "$other"
LEPTON_SHARED_FOLDERS="$books" run_mounts
LEPTON_SHARED_FOLDERS="$other" assert_status 0 run_mounts
shared Books "$other" && [[ "$(grep -c 'destination=/lepton/shared/Books,' "$work/mounts")" == 1 ]] || fail "changed Books mapping"
! grep -qF "source=$books," "$work/mounts" || fail "old Books source still mounted"
# Renaming: the old link goes, the new one appears.
LEPTON_SHARED_FOLDERS="Novels=$books" assert_status 0 run_mounts
shared Novels "$books" || fail "Novels not shared"
[[ ! -e "$ext/Books" && ! -L "$ext/Books" ]] || fail "stale Books link after rename"
grep -q 'Shared folder off: Books' "$work/messages" || fail "no message for removed Books"
# Removing every custom folder (back to the default) removes their links only.
echo keep > "$ext/notes.txt"; mkdir -p "$ext/DCIM"; echo photo > "$ext/DCIM/p.jpg"
ln -s /somewhere/else "$ext/MyLink"; ln -s /lepton/shared/Other "$ext/Odd"
unset LEPTON_SHARED_FOLDERS
assert_status 0 run_mounts
[[ ! -L "$ext/Novels" ]] || fail "Novels link kept after removal"
all_defaults_shared || fail "defaults not restored"
[[ "$(count_mounts)" == 5 ]] || fail "custom mounts left after removal"
[[ "$(cat "$ext/notes.txt")" == keep && "$(cat "$ext/DCIM/p.jpg")" == photo ]] || fail "Android files changed"
link_is /somewhere/else "$ext/MyLink" && link_is /lepton/shared/Other "$ext/Odd" || fail "unrelated links changed"
[[ -d "$books" && -d "$films" && -d "$outside" && -d "$other" ]] || fail "host folders touched"

# A custom name over Android's own folder: empty -> linked; with files -> kept.
mkdir -p "$HOME/DCIM"
LEPTON_SHARED_FOLDERS="$HOME/DCIM" assert_status 0 run_mounts
[[ -d "$ext/DCIM" && ! -L "$ext/DCIM" && "$(cat "$ext/DCIM/p.jpg")" == photo ]] || fail "Android DCIM changed"
not_shared DCIM || fail "DCIM mounted though not linked"
grep -q 'Shared folder DCIM not linked' "$work/messages" || fail "no message for kept DCIM"
rm -rf -- "$ext/DCIM"; mkdir "$ext/DCIM"
LEPTON_SHARED_FOLDERS="$HOME/DCIM" assert_status 0 run_mounts
shared DCIM "$HOME/DCIM" || fail "empty Android DCIM not replaced"
LEPTON_SHARED_FOLDERS=none run_mounts; rm -f "$ext/MyLink" "$ext/Odd" "$ext/notes.txt"

# Missing folder (drive not connected): launch continues, its link is kept,
# nothing else changes; it comes back when the folder does.
LEPTON_SHARED_FOLDERS="$films,$books" run_mounts
mv "$work/media" "$work/media.unplugged"
LEPTON_SHARED_FOLDERS="$films,$books" assert_status 0 run_mounts
link_is /lepton/shared/Films "$ext/Films" || fail "missing drive's link removed"
! grep -q 'Films' "$work/mounts" || fail "missing folder mounted"
shared Books "$books" || fail "other folder affected by missing drive"
grep -q "WARNING: shared folder Films: $films is not there" "$work/messages" || fail "no warning for missing folder"
# A link to an unplugged drive counts as missing too.
ln -s "$work/media/USB Drive/Films" "$HOME/FilmsLink"
LEPTON_SHARED_FOLDERS="$HOME/FilmsLink" assert_status 0 run_mounts
grep -q 'shared folder FilmsLink: .* is not there' "$work/messages" || fail "dangling host link not reported missing"
mv "$work/media.unplugged" "$work/media"
LEPTON_SHARED_FOLDERS="$films,$books" assert_status 0 run_mounts
shared Films "$films" || fail "reconnected drive not shared"
# A host symlink to a folder: mounted from the real folder, named after the link.
LEPTON_SHARED_FOLDERS="$HOME/FilmsLink" assert_status 0 run_mounts
shared FilmsLink "$films" || fail "host symlink not resolved to its folder"
# Links inside a shared folder are not followed or mounted.
ln -s /etc "$films/etc-link"; ln -s "$outside" "$films/comics-link"
LEPTON_SHARED_FOLDERS="$films" assert_status 0 run_mounts
shared Films "$films" && ! grep -qE "source=(/etc|$outside)," "$work/mounts" ||
    fail "link inside a shared folder was mounted"
rm -f "$films/etc-link" "$films/comics-link"
# A host symlink that leads somewhere protected is refused.
ln -s "$HOME/.ssh" "$HOME/Keys"
LEPTON_SHARED_FOLDERS="$HOME/Keys" assert_status 3 run_mounts
grep -q 'hidden folder of your home' "$work/messages" || fail "no error for link to ~/.ssh"
rm -f "$HOME/FilmsLink" "$HOME/Keys"

# Folders on /mnt drives are mounted under /lepton/shared, not at their /mnt
# path (Android hides /mnt). Needs a writable folder under /mnt on this host.
mntdir=""
for d in /mnt/*/; do [[ -w "$d" ]] && mntdir="$(mktemp -d "${d}lepton-shared-test.XXXXXX")" && break; done
if [[ -n "$mntdir" ]]; then
    mkdir "$mntdir/Games Media"
    LEPTON_SHARED_FOLDERS="$mntdir/Games Media" run_mounts || { rm -rf -- "$mntdir"; fail "/mnt folder stopped"; }
    shared "Games Media" "$mntdir/Games Media" || { rm -rf -- "$mntdir"; fail "/mnt folder not under /lepton/shared"; }
    rm -rf -- "$mntdir"
else
    echo "SKIP: no writable folder under /mnt for the /mnt mount check"
fi

# --- Which real folders may be shared -----------------------------------------
ERRORS=() PROTECTED=()
HOME_REAL="$(realpath -m -- "$HOME")"
lepton_shared_protected_paths
for p in /run/media/deck/SDCARD /run/media/deck/SDCARD/Films /var/home/deck/Books /var/mnt/data/Films \
         /srv/media /opt/games/saves /tmp/share "$HOME/Books" "$HOME/Music/Lepton"; do
    lepton_shared_host_ok "$p" x || fail "$p refused"
done
for p in / "$HOME" "$work" /home /var/home /mnt /media /var/mnt /run/media /run/media/deck \
         /run/user/1000 /etc/ssh /usr/share /proc/1 /dev/shm /boot /root /var /var/lib/flatpak /var/log \
         "$HOME/.ssh" "$HOME/.local/share/Steam" "$HOME/.config" \
         "$work/tool" "$work/tool/images" "$LEPTON_DATA_DIR" "$HOME/.local/share/lepton-compat-data/x" \
         "$STEAM_COMPAT_DATA_PATH" "$STEAM_COMPAT_DATA_PATH/external" "$steam/steamapps"; do
    assert_status 1 lepton_shared_host_ok "$p" x
done
# Any Android Library is known by its marker, even when this launch does not
# use it and no settings name it: never shared, nor a folder inside it or
# directly holding it. Neighbouring folders on the same card are fine.
card="$work/Card"
mkdir -p "$card/Lib/org.example.game" "$card/Films"
printf '{"schema_version": 1, "id": "card"}\n' > "$card/Lib/.lepton-library.json"
(
    unset LEPTON_LIBRARY_ROOT
    ERRORS=() PROTECTED=()
    lepton_shared_protected_paths
    lepton_shared_host_ok "$card/Films" x || fail "folder beside a library refused"
    for p in "$card/Lib" "$card/Lib/org.example.game" "$card"; do
        ERRORS=()
        ! lepton_shared_host_ok "$p" x || fail "$p shared although it holds a library"
        [[ "${ERRORS[*]}" == *"holds an Android Library ($card/Lib)"* ]] || fail "unclear library refusal for $p: ${ERRORS[*]}"
    done
)

# --- Invalid options: launch stops, nothing at all is changed -----------------
LEPTON_SHARED_FOLDERS="Documents,$books,$films:ro" assert_status 0 run_mounts
snapshot > "$work/links.good"
mkdir -p "$work/a/Books" "$work/b/Books"; echo x > "$work/file.txt"; mkdir -p "$work/locked"; chmod 000 "$work/locked"
invalid() {
    local value="$1" expect="$2"
    LEPTON_SHARED_FOLDERS="$value" assert_status 3 run_mounts
    grep -qF -- "$expect" "$work/messages" || fail "no '$expect' for: $value"
    grep -q 'Shared folders unchanged' "$work/messages" || fail "no unchanged message for: $value"
    diff <(snapshot) "$work/links.good" > /dev/null || fail "links changed by invalid option: $value"
}
invalid "Downloads,Photos" "there is no folder Photos in your home folder"
invalid "$work/a/Books,$work/b/Books" "Books is already used by another item"
invalid "Downloads,$work/a/Books,books=$work/b/Books" "books is already used"
invalid "Downloads,Downloads" "Download is listed twice"
invalid "Music,~/Music" "Music is already used by another item"
invalid "Pictures,pictures=$books" "pictures is already used"
invalid "$books,Library=$books" "is already shared by another item"
invalid "Documents,Stuff=$HOME/Documents" "is already shared by another item"
invalid "Android=$books" "Android is kept for Android"
invalid "$work/Android" "is kept for Android"
invalid ".hidden=$books" "can't be a shared-storage folder name"
invalid "a:b=$books" "can't be a shared-storage folder name"
invalid "Books=relative/path" "give a folder path starting with / or ~/"
invalid "relative/path" "a folder path starts with / or ~/ (~/relative/path"
invalid "Downloads $books" "separate folder paths from other items with commas"
invalid "$HOME/../x" "without . or .. parts"
invalid "~otheruser/Books" "write ~/ for your home folder"
invalid "$work/file.txt" "is not a folder"
invalid "/" "not the whole of it"
invalid "$HOME" "holds your whole home folder"
invalid "~" "holds your whole home folder"
invalid "$work" "holds your whole home folder"
invalid "/etc" "is a system folder"
invalid "/var/log" "is a system folder"
invalid "Keys=~/.ssh" "hidden folder of your home"
invalid "$STEAM_COMPAT_DATA_PATH/baked" "holds Lepton's own data"
invalid "$STEAM_COMPAT_DATA_PATH/.." "without . or .. parts"
invalid "$steam/steamapps" "holds Lepton's own data"
invalid "Downloads"$'\n'"$books" "control character"
if [[ $(id -u) != 0 ]]; then invalid "$work/locked" "don't have permission"; fi
chmod 755 "$work/locked"
# Every problem is reported, not just the first.
LEPTON_SHARED_FOLDERS="Photos,Android=$books,$work/file.txt" assert_status 3 run_mounts
[[ "$(grep -c 'ERROR: LEPTON_SHARED_FOLDERS' "$work/messages")" == 3 ]] || fail "not every problem reported"
# A foreign link where a custom folder goes is found before anything changes.
LEPTON_SHARED_FOLDERS="Documents,$books" run_mounts
ln -s /elsewhere "$ext/Films"
LEPTON_SHARED_FOLDERS="$films" assert_status 3 run_mounts
link_is /elsewhere "$ext/Films" || fail "foreign Films link changed"
shared Documents "$HOME/Documents" && link_is /lepton/shared/Books "$ext/Books" ||
    fail "other links changed before the foreign-link stop"
rm -f "$ext/Films"

# --- lepton-play profile: data root outside every mounted path ----------------
unset STEAM_COMPAT_LIBRARY_PATHS LEPTON_SHARED_FOLDERS
export STEAM_COMPAT_DATA_PATH="$work/lepton-compat-data/org.example.game"
mkdir -p "$STEAM_COMPAT_DATA_PATH"
ext="$STEAM_COMPAT_DATA_PATH/external"
assert_status 0 run_mounts
mounted "$ext" || fail "lepton-play external not mounted (dangling /data/media/0)"
link_is "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "lepton-play media/0 link"
all_defaults_shared || fail "lepton-play default folders"
LEPTON_SHARED_FOLDERS="Music,$books" assert_status 0 run_mounts
shared Music "$HOME/Music" && shared Books "$books" || fail "lepton-play custom folders"

# A profile under /mnt or /tmp is hidden by Android's tmpfs: it is mounted
# at the alias instead, without a library, and its existing link follows.
export STEAM_COMPAT_DATA_PATH="$hidden/lepton-compat-data/org.example.hidden"
mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media"
ext="$STEAM_COMPAT_DATA_PATH/external"
mkdir -p "$ext"; printf 'kept\n' > "$ext/keep.txt"
ln -s -- "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0"
assert_status 0 run_mounts
mounted_at "$ext" /lepton/profile-external || fail "hidden-path profile not aliased"
! mounted "$ext" || fail "hidden-path profile mounted where Android hides it"
link_is /lepton/profile-external "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "hidden-path link not moved"
grep -qx kept "$ext/keep.txt" || fail "hidden-path profile files changed"
for alias in /lepton/shared/x /lepton/managed-obb /lepton; do
    LEPTON_PROFILE_EXTERNAL_STORAGE="$alias" assert_status 3 run_mounts
done

# The experimental /lepton alias (run-apk.sh) keeps its own mount only.
export STEAM_COMPAT_DATA_PATH="$work/lepton-compat-data/org.example.alias"
mkdir -p "$STEAM_COMPAT_DATA_PATH"
ext="$STEAM_COMPAT_DATA_PATH/external"
LEPTON_PROFILE_EXTERNAL_STORAGE=/lepton/profile-external assert_status 0 run_mounts
grep -qxF -- "type=bind,source=$ext,destination=/lepton/profile-external,rw" "$work/mounts" || fail "alias mount"
! mounted "$ext" || fail "alias profile also mounted at host path"
link_is /lepton/profile-external "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "alias media/0 link"

echo "PASS: shared folders and profile shared storage"

# A managed launch shares nothing from its library automatically: Container
# Storage is no longer shared (decision 78), and LEPTON_SHARED_FOLDERS=none
# means no folder at all. An existing Container Storage folder and its files
# stay on disk, and the link an earlier version made in the profile goes.
export LEPTON_LIBRARY_ROOT="$work/Managed Android Library"
storage="$LEPTON_LIBRARY_ROOT/Container Storage"
mkdir -p "$storage" "$LEPTON_LIBRARY_ROOT/org.example.game/obb"
printf '{"schema_version": 1, "id": "managed"}\n' > "$LEPTON_LIBRARY_ROOT/.lepton-library.json"
touch "$LEPTON_LIBRARY_ROOT/org.example.game/org.example.game.apk"
printf 'mine\n' > "$storage/transfer.txt"
ln -s "$books" "$storage/nested-link"
ln -sfnT "/lepton/shared/Container Storage" "$ext/Container Storage"   # left by an earlier version
LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
[[ "$(count_mounts)" == 0 ]] || fail "a folder was shared with LEPTON_SHARED_FOLDERS=none"
not_shared "Container Storage" || fail "Container Storage still shared"
grep -qx mine "$storage/transfer.txt" && [[ -L "$storage/nested-link" ]] || fail "Container Storage contents changed"
! grep -qF "source=$LEPTON_LIBRARY_ROOT" "$work/mounts" || fail "library exposed"
unset LEPTON_SHARED_FOLDERS
assert_status 0 run_mounts
shared Documents "$HOME/Documents" || fail "default folders missing for a managed launch"
not_shared "Container Storage" || fail "Container Storage shared by default"
# Users who relied on it share it explicitly, like any folder; it is the one
# folder of a library that may be shared. The name is no longer reserved.
LEPTON_SHARED_FOLDERS="Container Storage=$storage" assert_status 0 run_mounts
shared "Container Storage" "$storage" || fail "explicit Container Storage not shared"
[[ "$(count_mounts)" == 6 ]] || fail "expected the defaults and the explicit folder, got $(count_mounts)"
LEPTON_SHARED_FOLDERS="container storage=$books" assert_status 0 run_mounts
shared "container storage" "$books" || fail "the name Container Storage is still reserved"
snapshot > "$work/links.good"
invalid "Whole=$LEPTON_LIBRARY_ROOT" "holds an Android Library"
invalid "Game=$LEPTON_LIBRARY_ROOT/org.example.game" "holds an Android Library"

# With a managed launch, the same alias is used for a hidden profile.
# The backing host directory and its files are kept.
export STEAM_COMPAT_DATA_PATH="$hidden/lepton-compat-data/org.example.library"
mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media" "$STEAM_COMPAT_DATA_PATH/external"
ext="$STEAM_COMPAT_DATA_PATH/external"
printf 'kept
' > "$ext/keep.txt"
ln -sfnT -- "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0"
LEPTON_PROFILE_EXTERNAL_STORAGE= LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
mounted_at "$ext" /lepton/profile-external || fail "common storage profile alias missing"
link_is /lepton/profile-external "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "legacy alias not replaced"
grep -qx kept "$ext/keep.txt" || fail "existing profile storage was changed"

# leptron run's profile inside the library (ROOT/compatdata/PACKAGE, since
# v0.4.0-beta.1): the default folders as for any game,
# the profile's own storage mounted, the library itself never; neither the
# library, its compatdata nor the profile can be shared.
export STEAM_COMPAT_DATA_PATH="$LEPTON_LIBRARY_ROOT/compatdata/org.example.game"
mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media" "$STEAM_COMPAT_DATA_PATH/external"
printf 'in library\n' > "$STEAM_COMPAT_DATA_PATH/external/keep.txt"
ext="$STEAM_COMPAT_DATA_PATH/external"
assert_status 0 run_mounts
not_shared "Container Storage" || fail "Container Storage shared for a profile in the library"
shared Documents "$HOME/Documents" || fail "default folders missing for a profile in the library"
! grep -qF "source=$LEPTON_LIBRARY_ROOT," "$work/mounts" || fail "entire library was exposed"
! grep -qF "source=$LEPTON_LIBRARY_ROOT/compatdata," "$work/mounts" || fail "every leptron run profile was exposed"
grep -qx 'in library' "$STEAM_COMPAT_DATA_PATH/external/keep.txt" || fail "profile storage in the library was changed"
snapshot > "$work/links.good"
invalid "Profiles=$LEPTON_LIBRARY_ROOT/compatdata" "holds Lepton's own data"
invalid "Game=$STEAM_COMPAT_DATA_PATH/external" "holds Lepton's own data"
# Anywhere else in the library a profile is still refused: only the reserved
# compatdata/PACKAGE place is mounted this way.
for misplaced in "$LEPTON_LIBRARY_ROOT/org.example.game/profile" "$LEPTON_LIBRARY_ROOT/compatdata/a/b" \
                 "$LEPTON_LIBRARY_ROOT"; do
    mkdir -p "$misplaced"
    STEAM_COMPAT_DATA_PATH="$misplaced" assert_status 3 run_mounts
    grep -q 'Android Library must be outside' "$work/messages" || fail "unclear refusal for $misplaced"
done
(
    is_sysbake() { return 0; }
    LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
    [[ "$(count_mounts)" == 0 ]] || fail "sysbake received a shared-folder mount"
)
echo "PASS: no automatic Container Storage (contents kept, explicit sharing, name free), LEPTON_SHARED_FOLDERS=none, protected library, leptron run profile inside the library, and sysbake exclusion"
