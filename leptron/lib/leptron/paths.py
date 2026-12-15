# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Where Leptron keeps things: the only module that decides a path.

Follows the XDG Base Directory specification: a variable is used when it
holds an absolute path, otherwise its default under the home folder. Nothing
here creates a folder.
"""
import os
from pathlib import Path

NAME = "leptron"


def home():
    return Path(os.path.expanduser("~"))


def _xdg(variable, default):
    value = os.environ.get(variable, "")
    if value and os.path.isabs(value):
        return Path(value)
    return home() / default


def config_home():
    return _xdg("XDG_CONFIG_HOME", ".config")


def data_home():
    return _xdg("XDG_DATA_HOME", ".local/share")


def state_home():
    return _xdg("XDG_STATE_HOME", ".local/state")


def cache_home():
    return _xdg("XDG_CACHE_HOME", ".cache")


def config_dir():
    return config_home() / NAME


def data_dir():
    """Program versions, and later Leptron's persistent records."""
    return data_home() / NAME


def state_dir():
    return state_home() / NAME


def cache_dir():
    return cache_home() / NAME


def runtime_dir():
    """Leptron's locks; None without a usable XDG_RUNTIME_DIR."""
    value = os.environ.get("XDG_RUNTIME_DIR", "")
    return Path(value) / NAME if value and os.path.isabs(value) else None


def lepton_tools_dir():
    """The standalone folder for Lepton Runtimes (Lepton's, not Leptron's)."""
    return data_home() / "lepton" / "compatibilitytools.d"


def runtimes_cache():
    """Leptron's cache of what each Lepton Runtime said about itself."""
    return cache_dir() / "runtimes.json"


def downloads_dir():
    """Downloaded Lepton Runtime releases, one folder per version."""
    return cache_dir() / "downloads"


def config_file():
    """Leptron's settings, such as the Lepton Runtime for new apps."""
    return config_dir() / "config.json"


def versions_dir():
    return data_dir() / "versions"


def current_link():
    return data_dir() / "current"


def previous_link():
    return data_dir() / "previous"


def bin_dir():
    """Where the user's own commands live (not an XDG variable)."""
    return home() / ".local" / "bin"


def command_path():
    return bin_dir() / NAME


def folders():
    """Leptron's own folders, by role, in a stable order."""
    found = [
        ("config", config_dir()),
        ("data", data_dir()),
        ("state", state_dir()),
        ("cache", cache_dir()),
    ]
    runtime = runtime_dir()
    if runtime is not None:
        found.append(("runtime", runtime))
    return found
