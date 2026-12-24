#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Android's shared storage and shared host folders (issues #37 and #64), for
# profiles in Steam's folders and outside them (lepton-play). Disposable host
# fixtures; runs the real setup_mounts with stubs and checks Podman's mount
# arguments and the profile's folders. No Android boot.
#
# Layout: the profile's external/ is mounted as /data/media/0 on a fresh
# /data/media. Sharing is opt-in and read-only unless :rw. A host folder shared
# under a standard folder's name (Documents, Download, Movies, Music,
# Pictures) is mounted inside Android's own folder as NAME/Shared; any other
# name is mounted as that folder.
set -Eeuo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
source "$repo/tests/lib/assert-status.sh"
work="$(mktemp -d)"
work="$(realpath -e -- "$work")"
trap 'chmod -R u+rwx -- "$work" 2>/dev/null; rm -rf -- "$work"' EXIT

for fn in podman_cmdline podman_mount_entry podman_mount_entry_type podman_mount_entry_optional \
          lepton_xdg_user_dir lepton_shared_folder_entries lepton_trim lepton_array_has \
          lepton_shared_protected_paths lepton_shared_check_defaults lepton_shared_check_custom \
          lepton_shared_name_ok lepton_shared_folder_ok lepton_shared_host_ok lepton_shared_library_at \
          remove_empty_android_folder share_host_folder lepton_shared_link_is_ours \
          lepton_shared_default_word lepton_tell_player_shared lepton_shared_place lepton_shared_guest_path \
          lepton_shared_mounts_file lepton_shared_mount_list lepton_shared_mount_list_write \
          setup_shared_folders lepton_steam_mount_mode setup_mounts; do
    eval "$(sed -n "/^function $fn()/,/^}/p" "$repo/compat_tool/liblepton/mounting.sh")"
    declare -F "$fn" > /dev/null || { echo "FAIL: $fn not found"; exit 1; }
done
# Array assignments may continue on the next line.
eval "$(awk '/^LEPTON_SHARED_[A-Z_]*=/ {p=1; arr=/=\(/} p {print} p && (!arr || /\)[[:space:]]*$/) {p=0}' \
          "$repo/compat_tool/liblepton/mounting.sh")"
[[ ${#LEPTON_SHARED_FOLDER_DEFAULTS[@]} == 5 && "$LEPTON_SHARED_SUBFOLDER" == Shared ]] ||
    { echo "FAIL: shared-folder settings not loaded"; exit 1; }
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
unset XDG_CONFIG_HOME XDG_DATA_HOME LEPTON_SHARED_FOLDERS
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
listed() { grep -qxF -- "$1" "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts" 2>/dev/null; }
# shared NAME HOST [MODE]: HOST mounted (read-only unless MODE) at NAME's place,
# a real folder of the profile that Lepton lists as its mount point.
shared() {
    local place
    place="$(lepton_shared_place "$1")"
    mounted_at "$2" "/data/media/0/$place" "${3:-ro}" && [[ -d "$ext/$place" && ! -L "$ext/$place" ]] && listed "$place"
}
# not_shared NAME: nothing mounted at NAME's place, and no mount point listed.
not_shared() {
    local place
    place="$(lepton_shared_place "$1")"
    ! grep -qF -- "destination=/data/media/0/$place," "$work/mounts" && ! listed "$place"
}
count_mounts() { grep -c -- "destination=/data/media/0/" "$work/mounts" || true; }
snapshot() { find "$ext" -printf '%P %y %l\n' | sort; }
# The storage layout every profile launch gets.
storage_layout() {
    grep -qxF -- "type=tmpfs,destination=/data/media,tmpfs-mode=0770,notmpcopyup" "$work/mounts" &&
        mounted_at "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/obb" /data/media/obb rw &&
        mounted_at "$ext" /data/media/0 rw && [[ "$(grep -c -- 'destination=/data/media/0,' "$work/mounts")" == 1 ]]
}
# Android's own empty folder (as on a phone).
android_folder() { [[ -d "$ext/$1" && ! -L "$ext/$1" && -z "$(ls -A -- "$ext/$1")" ]]; }
use_profile() {
    export STEAM_COMPAT_DATA_PATH="$steam/steamapps/compatdata/$1"
    mkdir -p "$STEAM_COMPAT_DATA_PATH"
    ext="$STEAM_COMPAT_DATA_PATH/external"
}
standard=(Documents Download Movies Music Pictures)

# --- Steam-style profile (compatdata inside a mounted Steam library) ----------
export STEAM_COMPAT_CLIENT_INSTALL_PATH="$steam"
export STEAM_COMPAT_LIBRARY_PATHS="$steam"
use_profile 123

# Default (option unset): nothing shared, quietly. Shared storage is external/,
# mounted as /data/media/0 (not at its host path inside the read-only
# library), and Android's five standard folders are its own.
assert_status 0 run_mounts
storage_layout || fail "storage layout"
[[ "$(count_mounts)" == 0 ]] || fail "a folder shared by default"
for d in Documents Downloads Videos Music Pictures; do ! grep -qF "source=$HOME/$d," "$work/mounts" || fail "$d mounted by default"; done
for d in "${standard[@]}"; do android_folder "$d" || fail "no Android $d folder"; done
! grep -qE "Shared folder|WARNING|ERROR" "$work/messages" || fail "default launch not quiet"
! mounted "$ext" || fail "external also mounted at its host path"
[[ ! -e "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" ]] || fail "media/0 made in the data layer"
[[ ! -e "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts" ]] || fail "mount list without mounts"
mounted_at "$steam" "$steam" ro || fail "Steam library not mounted read-only"
# none and an empty value are the same.
for value in none "" " , "; do
    LEPTON_SHARED_FOLDERS="$value" assert_status 0 run_mounts
    [[ "$(count_mounts)" == 0 ]] || fail "shared with '$value'"
done
# Idempotent.
cp "$work/mounts" "$work/mounts.before"; snapshot > "$work/tree.before"
assert_status 0 run_mounts
cmp -s "$work/mounts" "$work/mounts.before" && diff <(snapshot) "$work/tree.before" > /dev/null ||
    fail "second default launch changed something"

# Standard folders by name: read-only, inside Android's own folder as Shared.
LEPTON_SHARED_FOLDERS="Documents, videos, MUSIC" assert_status 0 run_mounts
shared Documents "$HOME/Documents" && shared Movies "$HOME/Videos" && shared Music "$HOME/Music" ||
    fail "named standard folders not shared read-only at NAME/Shared"
not_shared Download && not_shared Pictures || fail "unnamed folders shared"
[[ "$(count_mounts)" == 3 ]] || fail "expected 3 shared mounts, got $(count_mounts)"
grep -qF "Shared folder Documents: $HOME/Documents (read-only), in Android at Documents/Shared" "$work/messages" ||
    fail "no message for a shared folder"
for d in "${standard[@]}"; do [[ -d "$ext/$d" && ! -L "$ext/$d" ]] || fail "Android's $d is not its own folder"; done
[[ "$(cat "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts")" == $'Documents/Shared\nMovies/Shared\nMusic/Shared' ]] ||
    fail "mount list: $(cat "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts")"
storage_layout || fail "storage layout with shared folders"
# :rw lets the game write; :ro and nothing mean read-only.
LEPTON_SHARED_FOLDERS="Documents:rw,Videos:RO,Music" assert_status 0 run_mounts
shared Documents "$HOME/Documents" rw && shared Movies "$HOME/Videos" ro && shared Music "$HOME/Music" ro ||
    fail ":rw and :ro"
grep -qF "(read-write), in Android at Documents/Shared" "$work/messages" || fail "no read-write message"

# Turning folders off removes only Lepton's empty mount points; Android's own
# folders stay.
LEPTON_SHARED_FOLDERS="Music" assert_status 0 run_mounts
not_shared Documents && not_shared Movies && shared Music "$HOME/Music" || fail "folders off"
[[ ! -e "$ext/Documents/Shared" && ! -e "$ext/Movies/Shared" ]] || fail "mount points of folders off kept"
android_folder Documents && android_folder Movies || fail "Android's own folders changed"
grep -q 'Shared folder off: Documents/Shared' "$work/messages" && grep -q 'Shared folder off: Movies/Shared' "$work/messages" ||
    fail "no message for folders turned off"
[[ "$(cat "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts")" == Music/Shared ]] || fail "mount list not updated"
for d in Documents Downloads Videos Music Pictures; do [[ -d "$HOME/$d" ]] || fail "host $d touched"; done
LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
[[ "$(count_mounts)" == 0 && ! -e "$ext/Music/Shared" && ! -e "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts" ]] ||
    fail "none left a mount point or list"
for d in "${standard[@]}"; do android_folder "$d" || fail "no Android $d folder with none"; done

# What apps save in Android's own folders stays private, beside the share,
# whether sharing is on or off.
echo game > "$ext/Pictures/screenshot.png"
LEPTON_SHARED_FOLDERS=Pictures:rw assert_status 0 run_mounts
shared Pictures "$HOME/Pictures" rw || fail "Pictures not shared beside Android's own files"
[[ "$(cat "$ext/Pictures/screenshot.png")" == game && ! -e "$HOME/Pictures/screenshot.png" ]] || fail "private Pictures file changed"
LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
[[ "$(cat "$ext/Pictures/screenshot.png")" == game && ! -e "$ext/Pictures/Shared" ]] || fail "private file with sharing off"
LEPTON_SHARED_FOLDERS=Pictures assert_status 0 run_mounts
shared Pictures "$HOME/Pictures" && [[ "$(cat "$ext/Pictures/screenshot.png")" == game ]] || fail "sharing on again"
rm -f "$ext/Pictures/screenshot.png"

# MediaProvider's markers alone count as empty; real thumbnails do not.
LEPTON_SHARED_FOLDERS=none run_mounts
mkdir -p "$ext/Movies/Shared/.thumbnails"; echo uuid > "$ext/Movies/Shared/.thumbnails/.database_uuid"
: > "$ext/Movies/Shared/.thumbnails/.nomedia"
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
shared Movies "$HOME/Videos" && [[ -z "$(ls -A -- "$ext/Movies/Shared")" ]] || fail "marker-only Shared folder not used"
LEPTON_SHARED_FOLDERS=none run_mounts
mkdir -p "$ext/Movies/Shared/.thumbnails"; echo uuid > "$ext/Movies/Shared/.thumbnails/.database_uuid"
echo thumb > "$ext/Movies/Shared/.thumbnails/1.jpg"
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
[[ -f "$ext/Movies/Shared/.thumbnails/1.jpg" ]] && not_shared Movies || fail "Shared folder with thumbnails changed"
grep -q 'Shared folder Movies/Shared not shared from' "$work/messages" || fail "no message for kept Shared folder"
rm -rf -- "$ext/Movies/Shared"
# A non-empty .nomedia is not MediaProvider's marker.
mkdir -p "$ext/Movies/Shared/.thumbnails"; echo uuid > "$ext/Movies/Shared/.thumbnails/.database_uuid"
echo note > "$ext/Movies/Shared/.thumbnails/.nomedia"
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
[[ -s "$ext/Movies/Shared/.thumbnails/.nomedia" ]] && not_shared Movies || fail "non-empty .nomedia removed"
rm -rf -- "$ext/Movies/Shared"

# Android's own Shared folder with files (made while sharing was off) is
# kept, and the folder is not shared; the launch continues.
mkdir -p "$ext/Music/Shared"; echo mine > "$ext/Music/Shared/song.ogg"
LEPTON_SHARED_FOLDERS=Music assert_status 0 run_mounts
[[ "$(cat "$ext/Music/Shared/song.ogg")" == mine ]] && not_shared Music || fail "Android's Shared folder with files changed"
grep -q 'not shared from' "$work/messages" || fail "no message for Android's own Shared folder"
rm -rf -- "$ext/Music/Shared"

# A link Lepton did not make is left alone when the folder is off...
rm -rf -- "$ext/Movies"; ln -s /elsewhere "$ext/Movies"
LEPTON_SHARED_FOLDERS=none assert_status 0 run_mounts
link_is /elsewhere "$ext/Movies" || fail "unknown link changed"
grep -q 'left unchanged' "$work/messages" || fail "no warning for unknown link"
# ...and stops the launch, before anything changes, when the folder is on.
LEPTON_SHARED_FOLDERS="Music,Movies" assert_status 3 run_mounts
link_is /elsewhere "$ext/Movies" && [[ ! -e "$ext/Music/Shared" ]] || fail "changes before the unknown-link stop"
grep -q "a link in its Android shared storage was not made by this Lepton tool" "$work/popup" || fail "unclear popup for a link"
rm -f "$ext/Movies"; mkdir -m 0700 "$ext/Movies"
# A link or a file where the mount point goes stops the launch too.
ln -s /elsewhere "$ext/Movies/Shared"
LEPTON_SHARED_FOLDERS=Movies assert_status 3 run_mounts
link_is /elsewhere "$ext/Movies/Shared" || fail "link at Movies/Shared changed"
rm -f "$ext/Movies/Shared"; echo x > "$ext/Movies/Shared"
LEPTON_SHARED_FOLDERS=Movies assert_status 3 run_mounts
[[ -f "$ext/Movies/Shared" ]] && grep -q 'a file is in the way of a shared folder' "$work/popup" || fail "file at Movies/Shared"
rm -f "$ext/Movies/Shared"

# Unknown names stop the launch before anything changes.
LEPTON_SHARED_FOLDERS=Downloads run_mounts
LEPTON_SHARED_FOLDERS="Downloads,Photos" assert_status 3 run_mounts
grep -q "'Photos': there is no folder Photos in your home folder" "$work/messages" || fail "no message for unknown name"
# The popup names the game, the problem and the fix, not just "see the log".
grep -q "^TestGame can't start: its LEPTON_SHARED_FOLDERS launch option has a problem. Nothing was changed." "$work/popup" &&
    grep -q "^• 'Photos': there is no folder Photos" "$work/popup" &&
    grep -q "Launch Options. Value: Downloads,Photos$" "$work/popup" || { cat "$work/popup"; fail "popup lacks the problem"; }
listed Download/Shared || fail "mount list changed by invalid option"

# A missing default folder, named: reported, not created; its mount point
# stays, empty, and nothing is mounted there.
LEPTON_SHARED_FOLDERS=Videos run_mounts
rmdir "$HOME/Videos"
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
grep -q 'WARNING: shared folder Movies: .* is not there' "$work/messages" || fail "missing named default not reported"
! grep -qF 'destination=/data/media/0/Movies/Shared,' "$work/mounts" && listed Movies/Shared && [[ ! -e "$HOME/Videos" ]] ||
    fail "missing Videos"
mkdir "$HOME/Videos"

# The mount list is Lepton's: entries outside shared storage are ignored.
LEPTON_SHARED_FOLDERS=none run_mounts
mkdir -p "$work/outside"
printf '../../../outside\n/etc\n.hidden\n' > "$STEAM_COMPAT_DATA_PATH/.lepton-shared-mounts"
assert_status 0 run_mounts
[[ -d "$work/outside" ]] || fail "a listed folder outside shared storage was removed"

# --- Profiles of earlier tools: links into /lepton/shared and to HOME --------
use_profile 789
mkdir -p "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media"
ln -s "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0"
ln -s /lepton/shared/Documents "$ext/Documents"; ln -s "$HOME/Downloads" "$ext/Download"; ln -s "$HOME/Videos" "$ext/Movies"
ln -s /lepton/shared/Books "$ext/Books"
mkdir -p "$ext/Music"; echo song > "$ext/Music/saved-by-game.ogg"     # Android's own, with a file
mkdir -p "$ext/Pictures/.thumbnails"; echo uuid > "$ext/Pictures/.thumbnails/.database_uuid"
LEPTON_SHARED_FOLDERS="Documents,Music" assert_status 0 run_mounts
shared Documents "$HOME/Documents" && shared Music "$HOME/Music" || fail "earlier profile: folders not shared"
[[ "$(cat "$ext/Music/saved-by-game.ogg")" == song ]] || fail "Android Music with files changed"
for d in Download Movies Books; do [[ ! -L "$ext/$d" ]] || fail "Lepton's old $d link kept"; done
grep -q 'Shared folder off: Download' "$work/messages" && grep -q 'Shared folder off: Books' "$work/messages" ||
    fail "no message for old links removed"
android_folder Download && android_folder Movies || fail "no Android folder in place of old links"
[[ -d "$ext/Pictures/.thumbnails" ]] || fail "Android's Pictures changed"
link_is "$ext" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "earlier tools' media/0 link changed"
for d in Documents Downloads Videos; do [[ -d "$HOME/$d" ]] || fail "host $d touched by the update"; done
LEPTON_SHARED_FOLDERS="Documents,Music" assert_status 0 run_mounts
! grep -q 'off' "$work/messages" || fail "old links removed twice"
# An old-style link to some other folder is not Lepton's.
use_profile 791
mkdir -p "$ext"; ln -s "$HOME/Music" "$ext/Download"
LEPTON_SHARED_FOLDERS=Downloads assert_status 3 run_mounts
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
LEPTON_SHARED_FOLDERS="Downloads,Music,Pictures,Documents" assert_status 0 run_mounts
shared Download "$HOME/Téléchargements" || fail "localised Downloads not used"
shared Music "$HOME/Musik" || fail "localised Music not used"
shared Pictures "$work/media/Photo Drive/Bilder" || fail "relocated Pictures not used"
shared Documents "$HOME/Documents" || fail "invalid XDG line did not fall back to ~/Documents"
[[ ! -e "$work/pwned" ]] || fail "user-dirs.dirs was executed"
! grep -qF "source=$HOME," "$work/mounts" || fail "HOME mounted"
! grep -qE 'Desktop|Public' "$work/mounts" || fail "Desktop or Public shared"
# A folder set to HOME is an error, and nothing changes.
snapshot > "$work/tree.good"
LEPTON_SHARED_FOLDERS="Music,Videos" assert_status 3 run_mounts
grep -q 'your Movies folder is set to your home folder' "$work/messages" || fail "no error for named HOME folder"
diff <(snapshot) "$work/tree.good" > /dev/null || fail "profile changed by HOME folder error"
# A relocated folder that isn't there (drive unplugged): not created.
mv "$work/media" "$work/media.unplugged"
LEPTON_SHARED_FOLDERS=Pictures assert_status 0 run_mounts
listed Pictures/Shared && [[ ! -e "$work/media" ]] || fail "unplugged XDG Pictures"
mv "$work/media.unplugged" "$work/media"
# XDG pointing at protected or system folders: refused.
mkdir -p "$HOME/.ssh"
cat > "$HOME/.config/user-dirs.dirs" <<EOF
XDG_DOCUMENTS_DIR="/etc"
XDG_DOWNLOAD_DIR="\$HOME/.ssh"
XDG_MUSIC_DIR="/"
XDG_PICTURES_DIR="$STEAM_COMPAT_DATA_PATH"
XDG_VIDEOS_DIR="\$HOME/Videos"
EOF
LEPTON_SHARED_FOLDERS=Documents assert_status 3 run_mounts
grep -q 'Documents: /etc is a system folder' "$work/messages" || fail "no error for named XDG /etc"
for n in Downloads Music Pictures; do LEPTON_SHARED_FOLDERS=$n assert_status 3 run_mounts; done
LEPTON_SHARED_FOLDERS=Videos assert_status 0 run_mounts
shared Movies "$HOME/Videos" || fail "Videos not shared next to protected folders"
# XDG_CONFIG_HOME is used when set.
mkdir -p "$work/xdgconf"; printf 'XDG_MUSIC_DIR="%s"\n' "$HOME/Musik" > "$work/xdgconf/user-dirs.dirs"
XDG_CONFIG_HOME="$work/xdgconf" LEPTON_SHARED_FOLDERS=Music assert_status 0 run_mounts
shared Music "$HOME/Musik" || fail "XDG_CONFIG_HOME not used"
rm -f "$HOME/.config/user-dirs.dirs"

# --- Custom host folders: any path, mounted as their own folder ---------------
use_profile 456
books="$HOME/Books"; films="$work/media/USB Drive/Films"; outside="$work/srv/Comics"
mkdir -p "$books" "$films" "$outside"

# A single path: shown under its final name, read-only.
LEPTON_SHARED_FOLDERS="$books" assert_status 0 run_mounts
shared Books "$books" || fail "Books not shared as Books"
[[ "$(count_mounts)" == 1 ]] || fail "a path alone shared more than itself"
grep -qF "Shared folder Books: $books (read-only), in Android at Books" "$work/messages" || fail "no message for custom folder"
LEPTON_SHARED_FOLDERS="$books:rw" assert_status 0 run_mounts
shared Books "$books" rw || fail "Books not read-write with :rw"
# ~/ is expanded by Lepton (Steam passes it quoted), trailing / ignored.
LEPTON_SHARED_FOLDERS="~/Books/" assert_status 0 run_mounts
shared Books "$books" || fail "~/Books not shared"

# A name alone is a folder in your home; with spaces it is one name.
mkdir -p "$HOME/My Comics"
LEPTON_SHARED_FOLDERS="Books, My Comics:rw" assert_status 0 run_mounts
shared Books "$books" && shared "My Comics" "$HOME/My Comics" rw || fail "bare names"
[[ "$(count_mounts)" == 2 ]] || fail "bare names shared more than themselves"
# none with folders: only those folders.
LEPTON_SHARED_FOLDERS="none,Books" assert_status 0 run_mounts
shared Books "$books" && [[ "$(count_mounts)" == 1 ]] || fail "none,Books"
grep -q 'Shared folder off: My Comics' "$work/messages" && [[ ! -e "$ext/My Comics" ]] || fail "My Comics mount point kept"
# A bare name that isn't there stops the launch (it may be a misspelt default).
LEPTON_SHARED_FOLDERS="Picture" assert_status 3 run_mounts
grep -q "'Picture': there is no folder Picture in your home folder" "$work/messages" || fail "no message for missing bare name"
# A path given under a standard folder's name goes inside it, as Shared; the
# same folder under another name is its own folder.
mkdir -p "$work/other/Tunes"
LEPTON_SHARED_FOLDERS="Music=$work/other/Tunes:rw,music videos=$HOME/Videos" assert_status 0 run_mounts
shared Music "$work/other/Tunes" rw && shared "music videos" "$HOME/Videos" || fail "Music=path"
LEPTON_SHARED_FOLDERS="pictures=$work/other/Tunes" assert_status 0 run_mounts
mounted_at "$work/other/Tunes" /data/media/0/Pictures/Shared ro || fail "a standard name in another case not mapped"
LEPTON_SHARED_FOLDERS="~/Downloads" assert_status 0 run_mounts
shared Downloads "$HOME/Downloads" && [[ -d "$ext/Downloads" ]] && not_shared Download || fail "~/Downloads"

# Mixture of default names and paths, with spaces and outside HOME.
LEPTON_SHARED_FOLDERS="Downloads, $books ,$films,Strips = $outside" assert_status 0 run_mounts
shared Download "$HOME/Downloads" || fail "Download not shared in mixed list"
shared Books "$books" && shared Films "$films" && shared Strips "$outside" || fail "custom folders in mixed list"
[[ "$(count_mounts)" == 4 ]] || fail "expected 4 shared mounts, got $(count_mounts)"
# An Android Library's storage folder may be shared, under any name; the
# APK and obb/ next to it are not.
lib="$HOME/Android_Library/com.example.game"
mkdir -p "$lib/Container Storage" "$lib/obb"; touch "$lib/com.example.game.12334.apk"
LEPTON_SHARED_FOLDERS="Downloads,Container Storage=~/Android_Library/com.example.game/Container Storage" run_mounts ||
    fail "library Container Storage stopped"
shared "Container Storage" "$lib/Container Storage" || fail "library Container Storage not shared"
! grep -qE "source=$lib(/obb)?," "$work/mounts" || fail "library folder or obb shared"

# Old space-separated default names still work next to comma-separated paths.
LEPTON_SHARED_FOLDERS="Documents Videos,$books" assert_status 0 run_mounts
shared Documents "$HOME/Documents" && shared Movies "$HOME/Videos" && shared Books "$books" || fail "spaces + path"
not_shared Download || fail "Download shared in spaces + path"

# Repeated launch: same mounts, same folders, nothing turned off or warned.
cp "$work/mounts" "$work/mounts.before"; snapshot > "$work/tree.before"
LEPTON_SHARED_FOLDERS="Documents Videos,$books" assert_status 0 run_mounts
cmp -s "$work/mounts" "$work/mounts.before" || fail "repeat launch changed the mounts"
diff <(snapshot) "$work/tree.before" > /dev/null || fail "repeat launch changed shared storage"
! grep -q 'off\|WARNING\|ERROR' "$work/messages" || fail "repeat launch reported changes"

# Changing a mapping: same name, other folder. One mount, new source.
other="$work/other/Books"; mkdir -p "$other"
LEPTON_SHARED_FOLDERS="$books" run_mounts
LEPTON_SHARED_FOLDERS="$other" assert_status 0 run_mounts
shared Books "$other" && [[ "$(grep -c 'destination=/data/media/0/Books,' "$work/mounts")" == 1 ]] || fail "changed Books mapping"
! grep -qF "source=$books," "$work/mounts" || fail "old Books source still mounted"
# Renaming: the old mount point goes, the new one appears.
LEPTON_SHARED_FOLDERS="Novels=$books" assert_status 0 run_mounts
shared Novels "$books" && [[ ! -e "$ext/Books" ]] || fail "rename"
grep -q 'Shared folder off: Books' "$work/messages" || fail "no message for removed Books"
# Back to the default removes Lepton's mount points only.
echo keep > "$ext/notes.txt"; mkdir -p "$ext/DCIM"; echo photo > "$ext/DCIM/p.jpg"
ln -s /somewhere/else "$ext/MyLink"; ln -s /lepton/shared/Other "$ext/Odd"
assert_status 0 run_mounts
[[ ! -e "$ext/Novels" && "$(count_mounts)" == 0 ]] || fail "Novels kept after removal"
[[ "$(cat "$ext/notes.txt")" == keep && "$(cat "$ext/DCIM/p.jpg")" == photo ]] || fail "Android files changed"
link_is /somewhere/else "$ext/MyLink" && link_is /lepton/shared/Other "$ext/Odd" || fail "unrelated links changed"
[[ -d "$books" && -d "$films" && -d "$outside" && -d "$other" ]] || fail "host folders touched"

# A custom name over Android's own folder: empty -> used; with files -> kept.
mkdir -p "$HOME/DCIM"
LEPTON_SHARED_FOLDERS="$HOME/DCIM" assert_status 0 run_mounts
[[ "$(cat "$ext/DCIM/p.jpg")" == photo ]] && not_shared DCIM || fail "Android DCIM changed"
grep -q 'Shared folder DCIM not shared from' "$work/messages" || fail "no message for kept DCIM"
rm -rf -- "$ext/DCIM"; mkdir "$ext/DCIM"
LEPTON_SHARED_FOLDERS="$HOME/DCIM" assert_status 0 run_mounts
shared DCIM "$HOME/DCIM" || fail "empty Android DCIM not used"
# An empty folder Android had of the same name is Android's: it is used as
# the mount point while shared, and removed when no longer shared.
LEPTON_SHARED_FOLDERS=none run_mounts; rm -f "$ext/MyLink" "$ext/Odd" "$ext/notes.txt"
[[ ! -e "$ext/DCIM" ]] || fail "DCIM mount point kept"
# A file where a custom folder goes stops the launch.
echo x > "$ext/Films"
LEPTON_SHARED_FOLDERS="$films" assert_status 3 run_mounts
[[ -f "$ext/Films" ]] || fail "file at Films changed"
rm -f "$ext/Films"

# Missing folder (drive not connected): launch continues, nothing else
# changes; it comes back when the folder does.
LEPTON_SHARED_FOLDERS="$films,$books" run_mounts
mv "$work/media" "$work/media.unplugged"
LEPTON_SHARED_FOLDERS="$films,$books" assert_status 0 run_mounts
listed Films && ! grep -q 'Films' "$work/mounts" || fail "missing drive"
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
shared Films "$films" && ! grep -qE "source=(/etc|$outside)," "$work/mounts" || fail "link inside a shared folder was mounted"
rm -f "$films/etc-link" "$films/comics-link"
# A host symlink that leads somewhere protected is refused.
ln -s "$HOME/.ssh" "$HOME/Keys"
LEPTON_SHARED_FOLDERS="$HOME/Keys" assert_status 3 run_mounts
grep -q 'hidden folder of your home' "$work/messages" || fail "no error for link to ~/.ssh"
rm -f "$HOME/FilmsLink" "$HOME/Keys"

# Folders on /mnt drives are mounted into shared storage like any other
# (Android hides /mnt itself). Needs a writable folder under /mnt on this host.
mntdir=""
for d in /mnt/*/; do [[ -w "$d" ]] && mntdir="$(mktemp -d "${d}lepton-shared-test.XXXXXX")" && break; done
if [[ -n "$mntdir" ]]; then
    mkdir "$mntdir/Games Media"
    LEPTON_SHARED_FOLDERS="$mntdir/Games Media" run_mounts || { rm -rf -- "$mntdir"; fail "/mnt folder stopped"; }
    shared "Games Media" "$mntdir/Games Media" || { rm -rf -- "$mntdir"; fail "/mnt folder not shared"; }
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
snapshot > "$work/tree.good"
mkdir -p "$work/a/Books" "$work/b/Books"; echo x > "$work/file.txt"; mkdir -p "$work/locked"; chmod 000 "$work/locked"
invalid() {
    local value="$1" expect="$2"
    LEPTON_SHARED_FOLDERS="$value" assert_status 3 run_mounts
    grep -qF -- "$expect" "$work/messages" || fail "no '$expect' for: $value"
    grep -q 'Shared folders unchanged' "$work/messages" || fail "no unchanged message for: $value"
    diff <(snapshot) "$work/tree.good" > /dev/null || fail "shared storage changed by invalid option: $value"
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
invalid "none:ro" "none can't be read-only or read-write"
if [[ $(id -u) != 0 ]]; then invalid "$work/locked" "don't have permission"; fi
chmod 755 "$work/locked"
# Every problem is reported, not just the first.
LEPTON_SHARED_FOLDERS="Photos,Android=$books,$work/file.txt" assert_status 3 run_mounts
[[ "$(grep -c 'ERROR: LEPTON_SHARED_FOLDERS' "$work/messages")" == 3 ]] || fail "not every problem reported"
# A foreign link where a custom folder goes is found before anything changes.
LEPTON_SHARED_FOLDERS="Documents,$books" run_mounts
snapshot > "$work/tree.good"
ln -s /elsewhere "$ext/Films"
LEPTON_SHARED_FOLDERS="$films" assert_status 3 run_mounts
link_is /elsewhere "$ext/Films" || fail "foreign Films link changed"
diff <(snapshot | grep -v '^Films ') "$work/tree.good" > /dev/null || fail "other folders changed before the foreign-link stop"
rm -f "$ext/Films"

# --- lepton-play profile: data root outside every mounted path ----------------
unset STEAM_COMPAT_LIBRARY_PATHS LEPTON_SHARED_FOLDERS
export STEAM_COMPAT_DATA_PATH="$work/lepton-compat-data/org.example.game"
mkdir -p "$STEAM_COMPAT_DATA_PATH"
ext="$STEAM_COMPAT_DATA_PATH/external"
assert_status 0 run_mounts
storage_layout || fail "lepton-play storage layout"
! mounted "$ext" || fail "lepton-play external mounted at its host path"
LEPTON_SHARED_FOLDERS="Music,$books" assert_status 0 run_mounts
shared Music "$HOME/Music" && shared Books "$books" || fail "lepton-play shared folders"

# A profile under /mnt or /tmp, which Android's init hides, needs nothing
# special: external/ is mounted as /data/media/0. The link an earlier tool
# left for it (an alias, or its host path) stays untouched in the data layer.
for old in /lepton/profile-external "$work/hidden/lepton-compat-data/org.example.hidden/external"; do
    export STEAM_COMPAT_DATA_PATH="$work/hidden/lepton-compat-data/org.example.hidden"
    mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media" "$STEAM_COMPAT_DATA_PATH/external"
    ext="$STEAM_COMPAT_DATA_PATH/external"
    printf 'kept\n' > "$ext/keep.txt"
    ln -sfnT -- "$old" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0"
    chmod 0550 "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media"   # as Android leaves it
    assert_status 0 run_mounts
    storage_layout || fail "hidden-path storage layout"
    ! grep -q 'profile-external' "$work/mounts" || fail "alias still mounted"
    link_is "$old" "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media/0" || fail "earlier media/0 link changed"
    grep -qx kept "$ext/keep.txt" || fail "hidden-path profile files changed"
done

echo "PASS: shared storage layout and opt-in shared folders"

# A managed launch shares nothing from its library automatically: Container
# Storage is not shared (decision 78), and nothing at all by default. An
# existing Container Storage folder and its files stay on disk, and the link
# an earlier version made in the profile goes.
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
[[ ! -L "$ext/Container Storage" ]] || fail "old Container Storage link kept"
grep -qx mine "$storage/transfer.txt" && [[ -L "$storage/nested-link" ]] || fail "Container Storage contents changed"
! grep -qF "source=$LEPTON_LIBRARY_ROOT" "$work/mounts" || fail "library exposed"
assert_status 0 run_mounts
[[ "$(count_mounts)" == 0 ]] || fail "a folder shared by default for a managed launch"
# Users who relied on it share it explicitly, like any folder; it is the one
# folder of a library that may be shared. The name is not reserved.
LEPTON_SHARED_FOLDERS="Container Storage=$storage:rw" assert_status 0 run_mounts
shared "Container Storage" "$storage" rw && [[ "$(count_mounts)" == 1 ]] || fail "explicit Container Storage not shared"
LEPTON_SHARED_FOLDERS="container storage=$books" assert_status 0 run_mounts
shared "container storage" "$books" || fail "the name Container Storage is still reserved"
snapshot > "$work/tree.good"
invalid "Whole=$LEPTON_LIBRARY_ROOT" "holds an Android Library"
invalid "Game=$LEPTON_LIBRARY_ROOT/org.example.game" "holds an Android Library"

# leptron run's profile inside the library (ROOT/compatdata/PACKAGE, since
# v0.4.0-beta.1): the profile's own storage mounted, the library itself
# never; neither the library, its compatdata nor the profile can be shared.
export STEAM_COMPAT_DATA_PATH="$LEPTON_LIBRARY_ROOT/compatdata/org.example.game"
mkdir -p "$STEAM_COMPAT_DATA_PATH/baked/data_overlay/media" "$STEAM_COMPAT_DATA_PATH/external"
printf 'in library\n' > "$STEAM_COMPAT_DATA_PATH/external/keep.txt"
ext="$STEAM_COMPAT_DATA_PATH/external"
assert_status 0 run_mounts
storage_layout || fail "storage layout for a profile in the library"
! grep -qF "source=$LEPTON_LIBRARY_ROOT," "$work/mounts" || fail "entire library was exposed"
! grep -qF "source=$LEPTON_LIBRARY_ROOT/compatdata," "$work/mounts" || fail "every leptron run profile was exposed"
grep -qx 'in library' "$STEAM_COMPAT_DATA_PATH/external/keep.txt" || fail "profile storage in the library was changed"
LEPTON_SHARED_FOLDERS=Documents assert_status 0 run_mounts
shared Documents "$HOME/Documents" || fail "Documents for a profile in the library"
snapshot > "$work/tree.good"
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
    LEPTON_SHARED_FOLDERS=Documents assert_status 0 run_mounts
    [[ "$(count_mounts)" == 0 ]] && ! grep -q 'destination=/data/media' "$work/mounts" || fail "sysbake received shared storage"
)
echo "PASS: no automatic Container Storage (contents kept, explicit sharing, name free), protected library, leptron run profile inside the library, and sysbake exclusion"
