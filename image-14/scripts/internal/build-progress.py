#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Readable progress lines for long build steps (#55).

  build-progress.py tty [--label TEXT] [--every S] [--stall S] -- COMMAND...
      Run COMMAND on a pseudo-terminal, so that tools which only report
      progress to a terminal (repo) do so, and turn their one-line redraws
      (carriage return + erase) into ordinary timestamped lines that read the
      same on a terminal, under tee or tmux, and in a log. Other output passes
      through unchanged. Exits with COMMAND's status (128+N after signal N).

  build-progress.py follow --log FILE [--label TEXT] [--every S] [--stall S]
      Until stopped (SIGTERM/SIGINT), print the elapsed time and the latest
      Soong/Ninja progress ("[ 45% 1234/5678 ...]") found in FILE, at most
      every S seconds. Used for builds whose output goes only to a log.

Progress lines go to stdout, which is flushed after every line. Errors and
retries that the tool prints as ordinary lines are never held back.
"""
import argparse
import os
import re
import select
import signal
import sys
import time

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
SEPARATOR = re.compile(r"\r|\n|\x1b\[K")
# repo's progress.py: "Title: 45% [jobs] (12/34) 0:02 | 4 jobs | 0:40 name @ path"
REPO = re.compile(r"^(?P<title>[^:\n]{1,80}): +(?P<pct>\d{1,3})% (?:\[[^\]]*\] )?"
                  r"\((?P<done>\d+)(?P<units>[A-Za-z]*)/(?P<total>\d+)[A-Za-z]*\)(?P<rest>.*)$")
REPO_COUNT = re.compile(r"^(?P<title>[^:\n]{1,80}): (?P<done>\d+),\s*$")
REPO_DONE = re.compile(r"^[^:\n]{1,80}: .*, done in .+$")
# On a terminal git also reports each project's transfer, about twenty
# redraws and a ", done." line per project: activity, not lines to print.
GIT_PROGRESS = re.compile(r"^(?:remote: )?(?:(?:Enumerating|Counting|Compressing|Receiving|Resolving|Writing|"
                          r"Unpacking) objects|Resolving deltas|Updating files|Checking out files|"
                          r"Filtering content|Checking connectivity|Finding sources|Total \d+)\b")
SOONG = re.compile(r"^\[ *(?P<pct>\d{1,3})% (?P<done>\d+)/(?P<total>\d+)(?P<eta>[^\]]*)\](?P<what>.*)$")

DEFAULT_EVERY = 60
DEFAULT_STALL = 600
STEP = 5   # always report when the percentage reaches the next multiple


def stamp(now=None):
    return time.strftime("%H:%M:%SZ", time.gmtime(now))


def minutes(seconds):
    seconds = int(seconds)
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


class Reporter:
    """Decides which progress states are worth a line."""

    def __init__(self, write, label="", every=DEFAULT_EVERY, stall=DEFAULT_STALL, clock=time.monotonic):
        self.write, self.label, self.every, self.stall, self.clock = write, label, every, stall, clock
        self.started = clock()
        self.state = None          # (title, done, total, pct, detail)
        self.shown = None          # state of the last progress line
        self.shown_at = self.started
        self.changed_at = self.started
        self.stall_at = None       # when the last stall warning was printed
        self.activity = None       # latest transfer redraw (git), and when
        self.activity_at = None
        self.activity_shown = None

    def prefix(self):
        return f"[{stamp()}] " + (f"{self.label}: " if self.label else "")

    def line(self, text):
        self.write(text)

    def update(self, title, done, total, pct, detail=""):
        now = self.clock()
        state = (title, done, total, pct, detail)
        old = self.state
        self.state = state
        if old is None or old[:3] != state[:3]:
            self.changed_at, self.stall_at = now, None
        shown = self.shown
        if shown is None or shown[0] != title:
            due = True
        elif pct // STEP > shown[3] // STEP:
            due = True
        else:
            due = self.routine_due(now)
        if due:
            self.show(now)

    def routine_due(self, now):
        """A routine line, at most every EVERY seconds, only when something moved."""
        if self.shown is None or now - self.shown_at < self.every:
            return False
        return self.shown[1:3] != self.state[1:3] or self.activity != self.activity_shown

    def transfer(self, text):
        """A transfer redraw: shown in routine lines, and proof that work goes on."""
        now = self.clock()
        if text != self.activity:
            self.activity, self.activity_at, self.stall_at = text, now, None
        if self.state is not None and self.routine_due(now):
            self.show(now)

    def show(self, now):
        title, done, total, pct, detail = self.state
        count = f"{done}/{total}" if total else str(done)
        text = f"{self.prefix()}[PROGRESS] {title}: {pct}% ({count}), {minutes(now - self.started)} elapsed"
        if detail:
            text += f"; {detail}"
        if self.activity and self.activity_at is not None and now - self.activity_at <= 30:
            text += f"; transfer: {self.activity}"
        self.line(text)
        self.shown, self.shown_at, self.activity_shown = self.state, now, self.activity

    def tick(self):
        """Called regularly: report a stall, at most once per stall period."""
        if self.state is None or not self.stall:
            return
        now = self.clock()
        quiet = now - max(self.changed_at, self.activity_at or self.changed_at)
        if quiet >= self.stall and (self.stall_at is None or now - self.stall_at >= self.stall):
            title, done, total, _, detail = self.state
            count = f"{done}/{total}" if total else str(done)
            text = f"{self.prefix()}[STALL] no progress for {minutes(quiet)} ({title} {count})"
            if detail:
                text += f"; {detail}"
            self.line(text)
            self.stall_at = now

    def finish(self):
        self.state = None


def repo_detail(rest):
    """The part of repo's line after the counts: keep its longest-running job."""
    # "0:02 | 4 jobs | 0:40 platform/foo @ foo": the last part names the
    # longest-running job with its time; "None" and "..working.." do not.
    last = rest.split("|")[-1].strip()
    if re.match(r"^\d+:\d\d(?::\d\d)? \S", last):
        return "longest job " + last
    return ""


class RepoConverter:
    """Splits a terminal byte stream into redraws and lines."""

    def __init__(self, reporter):
        self.reporter = reporter
        self.pending = ""

    def segment(self, text, ended_by_newline):
        text = ANSI.sub("", text).rstrip()
        if not text.strip():
            return
        if GIT_PROGRESS.match(text):
            self.reporter.transfer(text.removeprefix("remote: ").removesuffix(", done."))
            return
        match = REPO.match(text)
        if REPO_DONE.match(text):
            self.reporter.finish()
            self.reporter.line(f"[{stamp()}] " + (f"{self.reporter.label}: " if self.reporter.label else "") + text)
        elif match:
            self.reporter.update(match["title"], int(match["done"]), int(match["total"]), int(match["pct"]),
                                 repo_detail(match["rest"]))
        elif REPO_COUNT.match(text) and not ended_by_newline:
            count = REPO_COUNT.match(text)
            self.reporter.update(count["title"], int(count["done"]), 0, 0)
        else:
            self.reporter.line(text)

    def feed(self, data):
        self.pending += data
        while True:
            # repo ends each redraw with ESC[K (and git may write straight
            # after it), so that ends a segment as \r and \n do. A sequence
            # cut between two reads waits in pending for its last byte.
            match = SEPARATOR.search(self.pending)
            if not match:
                break
            text = self.pending[:match.start()]
            self.pending = self.pending[match.end():]
            self.segment(text, match.group() == "\n")

    def close(self):
        if self.pending:
            self.segment(self.pending, True)
            self.pending = ""


def writer(stream):
    def write(text):
        stream.write(text + "\n")
        stream.flush()
    return write


def exit_code(status):
    code = os.waitstatus_to_exitcode(status)
    return 128 - code if code < 0 else code


def run_tty(command, label, every, stall, columns=250):
    import fcntl
    import pty
    import struct
    import termios

    environ = dict(os.environ, GIT_TERMINAL_PROMPT="0", COLUMNS=str(columns))
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe(command[0], command, environ)
        except OSError as exc:
            os.write(2, f"build-progress: cannot run {command[0]}: {exc}\n".encode())
        os._exit(127)
    # A zero-width terminal makes repo's line shortening fail.
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, columns, 0, 0))

    def forward(signum, _frame):
        try:
            os.killpg(pid, signum)
        except ProcessLookupError:
            pass
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, forward)

    reporter = Reporter(writer(sys.stdout), label, every, stall)
    converter = RepoConverter(reporter)
    decoder = __import__("codecs").getincrementaldecoder("utf-8")("replace")
    while True:
        try:
            ready, _, _ = select.select([fd], [], [], 5)
        except InterruptedError:
            continue
        if ready:
            try:
                data = os.read(fd, 65536)
            except OSError:      # EIO: every writer of the terminal has gone
                data = b""
            if not data:
                break
            converter.feed(decoder.decode(data))
        reporter.tick()
    converter.feed(decoder.decode(b"", final=True))
    converter.close()
    os.close(fd)
    while True:
        try:
            _, status = os.waitpid(pid, 0)
            return exit_code(status)
        except InterruptedError:
            continue


def last_soong(path, size=262144):
    """The last Soong/Ninja progress line in the final SIZE bytes of PATH."""
    try:
        with open(path, "rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - size))
            tail = stream.read().decode("utf-8", "replace")
    except OSError:
        return None
    for text in reversed(re.split(r"[\r\n]", tail)):
        match = SOONG.match(ANSI.sub("", text).strip())
        if match:
            return match
    return None


def run_follow(log, label, every, stall, clock=time.monotonic, sleep=time.sleep, rounds=None):
    stop = []
    def finish(_signum, _frame):
        stop.append(True)
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, finish)
    write = writer(sys.stdout)
    started = clock()
    last, changed_at, stall_at = None, started, None
    count = 0
    while not stop and (rounds is None or count < rounds):
        count += 1
        step = 0.0
        while step < every and not stop:
            sleep(min(1.0, every - step))
            step += 1.0
        if stop:
            break
        now = clock()
        match = last_soong(log)
        prefix = f"[{stamp()}] " + (f"{label}: " if label else "")
        if match is None:
            write(f"{prefix}[PROGRESS] running for {minutes(now - started)}; no compilation progress yet; log: {log}")
            continue
        state = (match["done"], match["total"])
        if state != last:
            last, changed_at, stall_at = state, now, None
        eta = match["eta"].strip()
        text = (f"{prefix}[PROGRESS] {match['pct']}% ({match['done']}/{match['total']} build steps"
                + (f", {eta}" if eta else "") + f"), {minutes(now - started)} elapsed")
        if stall and now - changed_at >= stall and (stall_at is None or now - stall_at >= stall):
            text = (f"{prefix}[STALL] no new build step for {minutes(now - changed_at)} "
                    f"({match['done']}/{match['total']}); log: {log}")
            stall_at = now
        write(text)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("tty", "follow"):
        one = sub.add_parser(name)
        one.add_argument("--label", default="")
        one.add_argument("--every", type=int, default=DEFAULT_EVERY, help="seconds between routine lines")
        one.add_argument("--stall", type=int, default=DEFAULT_STALL, help="seconds without progress (0: never)")
        if name == "tty":
            one.add_argument("command", nargs=argparse.REMAINDER)
        else:
            one.add_argument("--log", required=True)
    args = parser.parse_args(argv)
    if args.every < 1 or args.stall < 0:
        parser.error("--every must be at least 1 and --stall at least 0")
    if args.mode == "tty":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("tty needs a command after --")
        return run_tty(command, args.label, args.every, args.stall)
    return run_follow(args.log, args.label, args.every, args.stall)


if __name__ == "__main__":
    sys.exit(main())
