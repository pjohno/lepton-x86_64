# SPDX-License-Identifier: MIT
"""Plain zenity or kdialog dialogs for the runtime (session recovery), so a
launch never loads Leptron's management GUI to ask the player something.
The same dialogs as lepton-manage-games uses, with no other dependency."""
import subprocess


class Dialogs:
    def __init__(self, tool, title, run=None):
        if tool not in ("zenity", "kdialog"):
            raise ValueError("the dialog tool must be zenity or kdialog")
        self.tool, self.title = tool, title
        self.run = run or (lambda args: subprocess.run(args, text=True, stdout=subprocess.PIPE,
                                                       stderr=subprocess.DEVNULL))

    def show(self, kind, text):
        if self.tool == "zenity":
            self.run(["zenity", "--" + kind, "--title=" + self.title, "--no-markup", "--width=640", "--text=" + text])
        else:
            self.run(["kdialog", "--title", self.title, "--error" if kind == "error" else "--msgbox", text])

    def ask(self, text, ok, cancel="Cancel"):
        if self.tool == "zenity":
            args = ["zenity", "--question", "--title=" + self.title, "--no-markup", "--width=640", "--text=" + text,
                    "--ok-label=" + ok, "--cancel-label=" + cancel]
        else:
            args = ["kdialog", "--title", self.title, "--yes-label", ok, "--no-label", cancel, "--yesno", text]
        return self.run(args).returncode == 0

    def choose(self, text, rows, ok="Open"):
        """The tag of the row chosen, or None. ROWS: [(tag, label)]."""
        if not rows:
            return None
        if self.tool == "zenity":
            args = ["zenity", "--list", "--radiolist", "--title=" + self.title, "--text=" + text, "--column=",
                    "--column=Tag", "--column=Choice", "--hide-column=2", "--print-column=2", "--width=760",
                    "--height=460", "--ok-label=" + ok, "--cancel-label=Back"]
            for index, (tag, label) in enumerate(rows):
                args += ["TRUE" if index == 0 else "FALSE", tag, label]
        else:
            args = ["kdialog", "--title", self.title, "--radiolist", text]
            for index, (tag, label) in enumerate(rows):
                args += [tag, label, "on" if index == 0 else "off"]
        result = self.run(args)
        picked = (result.stdout or "").strip().split("|")[0]
        return picked if result.returncode == 0 and picked else None
