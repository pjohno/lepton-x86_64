# SPDX-License-Identifier: MIT
"""Write Steam shortcuts.vdf entries for test fixtures only.

Lepton never writes Steam shortcuts (Leptron does). Runtime tests still
need shortcuts that look like the ones earlier Lepton versions and Leptron
wrote, so this keeps the binary format of lepton-add-game's writer, which
left Lepton in Phase 3g."""
import struct


def _string(key, value):
    return b"\x01" + key.encode() + b"\x00" + value.encode() + b"\x00"


def _integer(key, value):
    return b"\x02" + key.encode() + b"\x00" + struct.pack("<I", value)


def shortcut_entry(slot, appid, name, target, options="", start_dir=None):
    content = b"\x00" + str(slot).encode() + b"\x00" + _integer("appid", appid)
    for key, value in (("AppName", name), ("Exe", '"' + str(target) + '"'),
                       ("StartDir", '"' + str(start_dir or target.parent) + '"'),
                       ("icon", ""), ("ShortcutPath", ""), ("LaunchOptions", options)):
        content += _string(key, value)
    for key, value in (("IsHidden", 0), ("AllowDesktopConfig", 1), ("AllowOverlay", 1), ("OpenVR", 0), ("Devkit", 0)):
        content += _integer(key, value)
    content += _string("DevkitGameID", "") + _integer("DevkitOverrideAppID", 0) + _integer("LastPlayTime", 0)
    return content + b"\x00tags\x00\x08\x08"


def append_shortcut(data, insertion, entries, appid, name, target, options="", start_dir=None):
    """shortcuts.vdf bytes with one more entry (DATA, INSERTION and ENTRIES
    as lepton_steam_inventory.read_binary returns them; empty for a new file)."""
    slot = 0
    while str(slot) in entries:
        slot += 1
    result = data[:insertion] + shortcut_entry(slot, appid, name, target, options, start_dir) + (
        data[insertion:] if data else b"\x08")
    return b"\x00shortcuts\x00" + result + b"\x08" if not data else result
