# SPDX-License-Identifier: MIT
"""Guided setup after leptron install: the game's tool, Steam shortcut, menu entry, launch.

Runs once the APK is safely in the Android Library. Every step reuses the
command that already does that job (leptron config tool set, add-to-steam,
shortcuts set-tool, add-to-menu, run), so a step here behaves exactly as the
same step typed by hand.

A new game always gets its Lepton compatibility tool: the only one
installed, else the one the user picks from every installed tool (there is
no default), or --runtime; leptron install refuses, before installing, a new
game without a terminal when several tools are installed and --runtime names
none. After a new install in a terminal the other steps are offered as
questions. Without a terminal, and after an update or a repeated install,
they run only when their option says so (--steam-shortcut, --menu-shortcut,
--launch); launchers the user removed stay removed.

A step that fails is reported with the command that retries it; the install
itself is never undone. An update or reinstall keeps the app's runtime and
its existing shortcuts: nothing is reassigned and nothing is duplicated.
"""
import contextlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import android_library as lib
import lepton_steam

LEPTRON = Path(__file__).resolve().parent / "leptron"
ASK_STEAM_EXIT = ("Steam is running. Exit Steam completely (Steam menu > Exit), then press Enter. "
                  "Type s and Enter to skip the Steam shortcut: ")


def requested(args):
    """True when any guided-install option was given on the command line."""
    return any(getattr(args, name, None) is not None
               for name in ("runtime", "steam_shortcut", "menu_shortcut", "launch", "shortcut_name"))


def wanted(args, interactive, new=False):
    """Whether the guided steps run after this install at all. A new game
    always gets its tool; the other steps need a terminal or an option."""
    if getattr(args, "dry_run", False):
        return False
    return new or interactive or requested(args)


def terminal():
    return sys.stdin.isatty() and sys.stdout.isatty()


class Actions:
    """The side effects of each step. Each runs the existing leptron command,
    so the guided install and the individual commands cannot drift apart.
    Tests replace these."""

    def __init__(self, leptron=LEPTRON):
        self.leptron = [sys.executable, str(leptron)]

    def call(self, *argv, stdin=None, quiet=False):
        # quiet: the command's report on stdout repeats what the guide says;
        # its errors still reach stderr.
        return subprocess.call(self.leptron + [str(a) for a in argv], stdin=stdin,
                               stdout=subprocess.DEVNULL if quiet else None)

    def set_runtime(self, package, tool_id):
        return self.call("config", package, "tool", "set", tool_id, stdin=subprocess.DEVNULL, quiet=True) == 0

    def add_to_steam(self, package, tool_id, name, userdata):
        argv = ["add-to-steam", package, "--tool-id", tool_id, "--name", name]
        if userdata:
            argv += ["--userdata", userdata]
        return self.call(*argv, stdin=subprocess.DEVNULL) == 0

    def use_dispatcher(self, appid, user):
        import lepton_dispatch
        return self.call("shortcuts", "set-tool", appid, "--tool-id", lepton_dispatch.TOOL_ID,
                         "--userdata", user, "--yes", stdin=subprocess.DEVNULL, quiet=True) == 0

    def install_dispatcher(self):
        return self.call("dispatcher", "install", stdin=subprocess.DEVNULL, quiet=True) == 0

    def add_to_menu(self, package):
        return self.call("add-to-menu", package, stdin=subprocess.DEVNULL) == 0

    def launch_steam(self, appid):
        # Steam's URL for a non-Steam shortcut is its 64-bit game ID.
        url = f"steam://rungameid/{(int(appid) << 32) | 0x02000000}"
        program = shutil.which("steam")
        argv = [program, url] if program else [shutil.which("xdg-open") or "xdg-open", url]
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return True

    def launch_standalone(self, package):
        return self.call("run", package) == 0


class Guide:
    def __init__(self, root, package, args, interactive, actions=None, ask=input, out=None):
        self.root, self.package, self.args = Path(root), package, args
        self.interactive = interactive
        self.actions = actions or Actions()
        self.ask_input = ask
        self.out = out or (lambda text: print(text, flush=True))
        self.results = []  # (step, ok, message, retry command or None)
        self.name = None
        self.tool_id = None
        self.appid = None
        self.no_runtime = False  # the game has no Lepton compatibility tool: nothing can launch

    # Plumbing ------------------------------------------------------------

    def config(self):
        return lib.load_app(self.root, self.package)[1]

    def ask(self, question):
        try:
            return self.ask_input(question).strip()
        except EOFError:
            return ""

    def yes(self, question, default=True):
        answer = self.ask(question + (" [Y/n] " if default else " [y/N] ")).lower()
        return default if not answer else answer in {"y", "yes"}

    def done(self, step, message):
        self.results.append((step, True, message, None))
        self.out(message)

    def failed(self, step, message, retry=None):
        self.results.append((step, False, message, retry))
        self.out(message + (f" Retry with: {retry}" if retry else ""))

    def choice(self, option, question, default=True):
        """True/False for a step: the command line's choice, else the user's
        answer in a terminal, else False (nothing is done unasked)."""
        given = getattr(self.args, option, None)
        if given is not None:
            return given
        # Nothing to offer when no runtime is installed: no shortcut could run.
        return self.interactive and not self.no_runtime and self.yes(question, default)

    # Runtime -------------------------------------------------------------

    def installs(self):
        return lepton_steam.manage_module().valid_installs(read_only=True)

    def ordered(self, entries):
        """Every installed tool, newest base version first (a stable order to
        choose from; nothing is preselected)."""
        manager = lepton_steam.manage_module()
        def key(entry):
            try:
                version = manager.semantic_version(entry.get("version") or entry.get("bundle"))
            except Exception:  # noqa: BLE001 - order only
                version = ()
            return (entry.get("variant") == "base", version)
        entries = sorted(entries, key=lambda e: e["id"])
        try:
            return sorted(entries, key=key, reverse=True)  # stable: same version stays by ID
        except TypeError:
            return entries

    def pinned(self):
        """(tool entry, None) of a standalone profile of this app that already
        holds data, (None, message) when no installed tool can run it, or
        (None, None) when there is no such profile."""
        import android_profiles as profiles
        import lepton_standalone as standalone
        for folder in (self.root / lib.PROFILES / self.package, profiles.standalone_root() / self.package):
            entry, problem = standalone.pinned(folder)
            if entry or problem:
                return entry, problem
        return None, None

    def runtime(self):
        import lepton_standalone as standalone
        retry = f"leptron config {self.package} tool set TOOL_ID"
        assigned = standalone.saved(self.root, self.package, self.config())
        if assigned and assigned.get("tool_id"):
            self.tool_id = assigned["tool_id"]
            given = getattr(self.args, "runtime", None)
            note = ""
            if given and given != self.tool_id:
                note = f" (--runtime {given} ignored: the app keeps its runtime; change it with {retry})"
            self.done("runtime", f"Lepton compatibility tool: {self.tool_id}, already assigned to {self.package}{note}.")
            return
        entry, problem = self.pinned()
        if problem:
            self.failed("runtime", "Lepton compatibility tool: " + problem)
            return
        if entry:
            # Existing app data decides; recording it changes nothing.
            self.store_runtime(entry["id"], "the runtime its existing app data was made with")
            return
        try:
            entries = self.installs()
        except (SystemExit, ValueError, OSError) as error:
            self.failed("runtime", f"Lepton compatibility tool: installed tools could not be read ({error}).", retry)
            return
        if not entries:
            self.no_runtime = True
            self.failed("runtime", "Lepton compatibility tool: none is installed.", retry)
            return
        given = getattr(self.args, "runtime", None)
        if given is not None:
            if not any(e["id"] == given for e in entries):
                self.failed("runtime", f"Lepton compatibility tool: {given} is not installed "
                            "(see leptron tools list).", retry)
                return
            self.store_runtime(given, "chosen")
            return
        if len(entries) == 1:
            self.store_runtime(entries[0]["id"], "the only Lepton compatibility tool")
            return
        if not self.interactive:
            # leptron install refuses this before installing; kept for callers.
            self.failed("runtime", "Lepton compatibility tool: several are installed; none was chosen.", retry)
            return
        entries = self.ordered(entries)
        manager = lepton_steam.manage_module()
        self.out(f"Which Lepton compatibility tool should {self.package} use? It keeps this tool: "
                 "its data is made with it.")
        for number, entry in enumerate(entries, 1):
            try:
                text = manager.describe(entry)
            except Exception:  # noqa: BLE001 - a description is only cosmetic
                text = entry["id"]
            self.out(f"  {number}. {text}")
        for _ in range(3):
            try:
                answer = self.ask_input(f"Tool number (1-{len(entries)}): ").strip()
            except EOFError:
                break
            if answer.isdigit() and 1 <= int(answer) <= len(entries):
                self.store_runtime(entries[int(answer) - 1]["id"], "chosen")
                return
            self.out(f"Please type a number from 1 to {len(entries)}.")
        self.failed("runtime", "Lepton compatibility tool: none was chosen; the first launch asks again.", retry)

    def store_runtime(self, tool_id, how):
        if self.actions.set_runtime(self.package, tool_id):
            self.tool_id = tool_id
            self.done("runtime", f"Lepton compatibility tool: {tool_id} ({how}).")
        else:
            self.failed("runtime", f"Lepton compatibility tool: {tool_id} could not be assigned.",
                        f"leptron config {self.package} tool set {tool_id}")

    # Name ----------------------------------------------------------------

    def shortcut_name(self):
        """The app's display name, asked for once when the APK has none."""
        if self.name:
            return self.name
        config = self.config()
        given = getattr(self.args, "shortcut_name", None)
        name = given or (config["name"] if config["name"] != self.package else None)
        if name is None and self.interactive:
            answer = self.ask(f"The app's name could not be read from the APK. Name for its shortcuts "
                              f"(Enter: {self.package}): ")
            name = answer or None
        if name and any(c in name for c in "\x00\r\n"):
            self.out("That name cannot be used; the package name is used instead.")
            name = None
        if name and name != config["name"]:
            with lib.lock(self.root, True):
                current = lib.load_app(self.root, self.package)[1]
                lib.atomic_json(self.root / self.package / "config.json", dict(current, name=name))
        self.name = name or config["name"]
        return self.name

    # Steam ---------------------------------------------------------------

    def steam(self):
        try:
            steam = lepton_steam.steam_root(required=False)
        except (ValueError, SystemExit) as error:
            return None, str(error)
        if not steam:
            return None, "Steam is not installed"
        if not (Path(steam) / "config/config.vdf").is_file():
            # A leftover folder, or Steam never started: no shortcut can be added.
            return None, "Steam has not been set up yet (start it once and sign in)"
        return steam, None

    def apk(self):
        _, config, apk = lib.load_app(self.root, self.package)
        return apk

    def existing_shortcuts(self):
        return list(lepton_steam.shortcuts_for(self.apk()))

    def steam_shortcut(self):
        steam, reason = self.steam()
        retry = f"leptron add-to-steam {self.package}"
        if steam is None:
            if getattr(self.args, "steam_shortcut", None):
                self.failed("steam", f"Steam shortcut: not created; {reason}.", retry)
            elif self.interactive:
                self.out(f"Steam shortcut: skipped; {reason}.")
            return
        try:
            existing = self.existing_shortcuts()
        except (ValueError, OSError) as error:
            self.failed("steam", f"Steam shortcut: Steam's shortcuts could not be read ({error}).", retry)
            return
        if existing:
            if getattr(self.args, "steam_shortcut", None) is not False:
                self.appid = existing[0]["appid"]
                names = ", ".join(str(s["name"]) for s in existing)
                self.done("steam", f"Steam shortcut: already in Steam ({names}); kept as it is.")
            return
        if not self.choice("steam_shortcut", "Add a Steam shortcut? It runs through the Leptron dispatcher."):
            return
        name = self.shortcut_name()
        tool = self.tool_id
        if tool is None:
            self.failed("steam", "Steam shortcut: the game has no Lepton compatibility tool.",
                        f"leptron config {self.package} tool set TOOL_ID, then {retry}")
            return
        user = self.steam_user(steam)
        if user is None:
            self.failed("steam", "Steam shortcut: choose the Steam account.", retry + " --userdata USERDATA_DIR")
            return
        while lepton_steam.steam_running():
            if not self.interactive or self.ask(ASK_STEAM_EXIT).lower() in {"s", "skip"}:
                self.failed("steam", "Steam shortcut: not created while Steam is running.",
                            f"exit Steam, then {retry}")
                return
        from lepton_dispatch import installed
        tools_dir = lepton_steam.manage_module().compat_tools_dir(create=False)
        dispatcher = installed(tools_dir)[0] is not None
        if not dispatcher:
            dispatcher = self.actions.install_dispatcher()
        if not self.actions.add_to_steam(self.package, tool, name, str(user)):
            self.failed("steam", "Steam shortcut: not created.", retry)
            return
        made = [s for s in self.existing_shortcuts() if s["user"] == user.name]
        if not made:
            self.failed("steam", "Steam shortcut: Steam's shortcuts do not show the new shortcut.", retry)
            return
        self.appid = made[0]["appid"]
        switch = f"leptron shortcuts set-tool {self.appid} --tool-id lepton_leptron --userdata {user.name}"
        if not dispatcher:
            self.failed("steam", f"Steam shortcut: added with {tool}; the Leptron dispatcher could not be installed.",
                        f"leptron dispatcher install, then {switch}")
            return
        if not self.actions.use_dispatcher(self.appid, user.name):
            self.failed("steam", f"Steam shortcut: added with {tool}, but could not be switched to the "
                        "Leptron dispatcher.", switch)
            return
        self.done("steam", f"Steam shortcut: added as {name}, running through the Leptron dispatcher "
                  "(restart Steam to see it).")

    def steam_user(self, steam):
        given = getattr(self.args, "userdata", None)
        if given:
            return Path(given).expanduser()
        users = lepton_steam.steam_users(steam)
        if len(users) == 1:
            return users[0][0]
        if not users or not self.interactive:
            return None
        self.out("Steam accounts:")
        for number, (user, name) in enumerate(users, 1):
            self.out(f"  {number}. {lepton_steam.describe_user(user, name)}")
        answer = self.ask("Account number (Enter: skip the Steam shortcut): ")
        if answer.isdigit() and 1 <= int(answer) <= len(users):
            return users[int(answer) - 1][0]
        return None

    # Menu ----------------------------------------------------------------

    def menu_shortcut(self):
        import lepton_menu
        if lepton_menu.lookup(lib.marker_id(self.root), self.package):
            if getattr(self.args, "menu_shortcut", None) is not False:
                self.done("menu", "Application menu: already there; kept as it is.")
            return
        if not self.choice("menu_shortcut", "Add it to the desktop application menu?"):
            return
        self.shortcut_name()
        if self.actions.add_to_menu(self.package):
            self.done("menu", "Application menu: added.")
        else:
            self.failed("menu", "Application menu: not added.", f"leptron add-to-menu {self.package}")

    # Launch --------------------------------------------------------------

    def launch(self):
        steam = self.appid is not None
        given = getattr(self.args, "launch", None)
        if given is None and self.no_runtime:
            return
        if given is None and self.interactive:
            if steam:
                answer = self.ask("Launch now? s: through Steam, a: standalone, Enter: not now: ").lower()
                given = {"s": "steam", "steam": "steam", "a": "standalone", "standalone": "standalone"}.get(answer)
            elif self.yes("Launch it now?", default=False):
                given = "standalone"
        if given in (None, "no"):
            return
        if given == "steam":
            if not steam:
                self.failed("launch", "Launch: there is no Steam shortcut to launch.",
                            f"leptron run {self.package}")
                return
            if self.actions.launch_steam(self.appid):
                self.done("launch", "Launch: asked Steam to start it.")
            else:
                self.failed("launch", "Launch: Steam could not be asked to start it.", "start it from Steam")
            return
        if self.actions.launch_standalone(self.package):
            self.done("launch", "Launch: finished.")
        else:
            self.failed("launch", "Launch: the game did not start or ended with an error.",
                        f"leptron run {self.package}")

    # Whole guide ---------------------------------------------------------

    def run(self):
        for step in (self.runtime, self.steam_shortcut, self.menu_shortcut, self.launch):
            try:
                step()
            except (Exception, SystemExit) as error:  # noqa: BLE001 - one step never undoes the install
                self.failed(step.__name__.replace("_", " "), f"{step.__name__.replace('_', ' ').capitalize()}: "
                            f"{error or type(error).__name__}.")
            if step == self.runtime and self.tool_id is None:
                self.no_runtime = True  # no shortcut or launch is offered without a tool
        problems = [r for r in self.results if not r[1]]
        if problems:
            self.out(f"{self.package} is installed. {len(problems)} optional step(s) did not complete:")
            for step, _, message, retry in problems:
                self.out(f"  - {message}" + (f" Retry with: {retry}" if retry else ""))
        return 0


def interactive_for(args):
    return terminal() and not getattr(args, "no_guide", False)


def tool_needed(args, interactive):
    """For a new game installed without a terminal: the refusal when several
    tools are installed and --runtime names none, else None."""
    if interactive or getattr(args, "runtime", None):
        return None
    try:
        count = len(lepton_steam.manage_module().valid_installs(read_only=True))
    except (SystemExit, ValueError, OSError):
        return None
    if count > 1:
        return ("Several Lepton compatibility tools are installed: choose the one this game uses with "
                "--runtime TOOL_ID (see leptron tools list). Nothing was changed.")
    return None


def guide(root, package, args, interactive=None, actions=None, ask=input, out=None, new=False):
    interactive = interactive_for(args) if interactive is None else interactive
    interactive = interactive and not getattr(args, "no_guide", False)
    if not wanted(args, interactive, new):
        return None
    guide = Guide(root, package, args, interactive, actions, ask, out)
    if not interactive and not requested(args):
        guide.runtime()  # a new game without a terminal: its tool only
        return 0
    return guide.run()
