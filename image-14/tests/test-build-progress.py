#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""build-progress.py (#55): repo redraws become lines; real terminal, signals and exit codes."""
import importlib.util
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

HELPER = Path(__file__).resolve().parents[1] / 'scripts/internal/build-progress.py'
spec = importlib.util.spec_from_file_location('build_progress', HELPER)
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)

ESC_K = '\x1b[K'


def redraw(title, done, total, rest=' 0:01 | 4 jobs | 0:12 platform/art @ art'):
    """One redraw exactly as repo 2.74.1's progress.py writes it."""
    return f'\r{title}: {100 * done // total:2d}% ({done}/{total}){rest}{ESC_K}'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ConverterTests(unittest.TestCase):
    def setUp(self):
        self.lines, self.clock = [], Clock()
        self.reporter = P.Reporter(self.lines.append, 'Android sources', every=60, stall=600, clock=self.clock)
        self.converter = P.RepoConverter(self.reporter)

    def progress(self):
        return [line for line in self.lines if '[PROGRESS]' in line]

    def test_a_line_per_five_percent_and_none_in_between(self):
        for done in range(0, 201):
            self.converter.feed(redraw('Syncing', done, 200))
        counts = [line.split('(')[1].split(')')[0] for line in self.progress()]
        self.assertEqual(counts, [f'{n}/200' for n in range(0, 201, 10)])
        self.assertTrue(all('Android sources: [PROGRESS] Syncing:' in line for line in self.progress()))

    def test_a_routine_line_after_a_minute_only_when_counts_change(self):
        self.converter.feed(redraw('Syncing', 1, 1000))
        self.clock.now += 61
        self.converter.feed(redraw('Syncing', 1, 1000))        # elapsed redraw only
        self.assertEqual(len(self.progress()), 1)
        self.converter.feed(redraw('Syncing', 2, 1000))
        self.assertEqual(len(self.progress()), 2)
        self.converter.feed(redraw('Syncing', 3, 1000))        # less than a minute later
        self.assertEqual(len(self.progress()), 2)

    def test_a_new_phase_is_always_shown_and_done_lines_pass(self):
        self.converter.feed(redraw('Fetching', 3, 1000))
        self.converter.feed(redraw('Checking out', 3, 1000))
        self.converter.feed('\rChecking out: 100% (1000/1000), done in 3m2.1s' + ESC_K + '\n')
        self.assertIn('Fetching: 0% (3/1000)', self.lines[0])
        self.assertIn('Checking out: 0% (3/1000)', self.lines[1])
        self.assertTrue(self.lines[2].endswith('Android sources: Checking out: 100% (1000/1000), done in 3m2.1s'))

    def test_messages_and_errors_pass_through_at_once(self):
        self.converter.feed(redraw('Syncing', 5, 100))
        # display_message: erase the line, print the message, redraw.
        self.converter.feed('\r\x1b[2Kerror: Cannot fetch platform/foo (retrying 1/3)\n' + redraw('Syncing', 5, 100))
        self.converter.feed('fatal: unable to access https://example/\n')
        self.assertIn('error: Cannot fetch platform/foo (retrying 1/3)', self.lines)
        self.assertIn('fatal: unable to access https://example/', self.lines)
        self.assertTrue(all('\x1b' not in line and '\r' not in line for line in self.lines))

    def test_output_split_anywhere_gives_the_same_lines(self):
        text = ''.join(redraw('Syncing', n, 40) for n in range(41)) + '\nrepo sync has finished successfully.\n'
        whole = []
        converter = P.RepoConverter(P.Reporter(whole.append, every=60, stall=600, clock=Clock()))
        converter.feed(text)
        for size in (1, 3, 7):
            pieces = []
            converter = P.RepoConverter(P.Reporter(pieces.append, every=60, stall=600, clock=Clock()))
            for start in range(0, len(text), size):
                converter.feed(text[start:start + size])
            converter.close()
            strip = lambda lines: [line.split('] ', 1)[-1] for line in lines]
            self.assertEqual(strip(pieces), strip(whole), size)

    def test_longest_job_is_named_and_placeholders_are_not(self):
        self.converter.feed(redraw('Syncing', 0, 100, ' 0:00 | None'))
        self.converter.feed(redraw('Syncing', 5, 100, ' 0:01 | ..working..'))
        self.converter.feed(redraw('Syncing', 10, 100))
        self.assertNotIn('longest job', self.lines[0] + self.lines[1])
        self.assertTrue(self.lines[2].endswith('; longest job 0:12 platform/art @ art'))

    def test_stall_reported_once_per_period_then_reset_by_progress(self):
        self.converter.feed(redraw('Syncing', 7, 100))
        for _ in range(3):
            self.clock.now += 300
            self.reporter.tick()
        stalls = [line for line in self.lines if '[STALL]' in line]
        self.assertEqual(len(stalls), 1)
        self.assertIn('no progress for 10m00s (Syncing 7/100); longest job 0:12 platform/art @ art', stalls[0])
        self.clock.now += 300
        self.reporter.tick()
        self.assertEqual(len([line for line in self.lines if '[STALL]' in line]), 2)
        self.converter.feed(redraw('Syncing', 8, 100))
        self.clock.now += 599
        self.reporter.tick()
        self.assertEqual(len([line for line in self.lines if '[STALL]' in line]), 2)

    def test_elapsed_redraws_do_not_hide_a_stall(self):
        self.converter.feed(redraw('Syncing', 7, 100))
        for _ in range(11):
            self.clock.now += 60
            self.converter.feed(redraw('Syncing', 7, 100, f' {_}:00 | 4 jobs | 9:00 platform/big @ big'))
            self.reporter.tick()
        self.assertEqual(len([line for line in self.lines if '[STALL]' in line]), 1)

    # Recorded from a real repo sync of AOSP projects on a terminal (AMD, 2026-12-31).
    def git_transfer(self, total=6774):
        text = ''.join(f'Receiving objects: {p:3d}% ({total * p // 100}/{total}), 1.2 MiB | 3.0 MiB/s\r'
                       for p in range(0, 101, 5))
        return text + f'Receiving objects: 100% ({total}/{total}), 4.1 MiB | 3.0 MiB/s, done.\n' \
            'remote: Total 6774 (delta 1655), reused 6774 (delta 1655)\n' \
            'Resolving deltas: 100% (1655/1655), done.\n'

    def test_git_transfer_progress_is_activity_not_lines(self):
        self.converter.feed(redraw('Syncing', 0, 1000))
        for _ in range(50):
            self.converter.feed(self.git_transfer())
        self.assertEqual(len(self.lines), 1)
        self.assertNotIn('Receiving objects', '\n'.join(self.lines))

    def test_git_output_glued_to_a_redraw_is_separated(self):
        self.converter.feed('\rSyncing:  0% (0/5) 0:02 | 4 jobs | 0:00 platform/external/fmtlib @ external/fmtlib'
                            + ESC_K + 'Receiving objects:  84% (3345/3981)\r')
        self.assertEqual(len(self.lines), 1)
        self.assertTrue(self.lines[0].endswith('longest job 0:00 platform/external/fmtlib @ external/fmtlib'))
        # The same split across reads, inside the escape sequence.
        for piece in ('\rSyncing:  5% (50/1000) 0:03 | x\x1b', '[', 'KReceiving objects:  1% (1/99)\r'):
            self.converter.feed(piece)
        self.assertEqual(len(self.lines), 2)
        self.assertIn('Syncing: 5% (50/1000)', self.lines[1])

    def test_a_long_transfer_is_not_a_stall_and_shows_in_routine_lines(self):
        self.converter.feed(redraw('Syncing', 7, 1000))
        for minute in range(1, 16):
            self.clock.now += 60
            self.converter.feed(f'Receiving objects: {minute * 6:3d}% ({minute}/15), {minute} GiB | 9 MiB/s\r')
            self.reporter.tick()
        self.assertFalse([line for line in self.lines if '[STALL]' in line])
        routine = [line for line in self.lines if 'transfer:' in line]
        self.assertEqual(len(routine), 15)
        self.assertTrue(routine[-1].endswith('transfer: Receiving objects:  90% (15/15), 15 GiB | 9 MiB/s'))
        self.clock.now += 600
        self.reporter.tick()
        self.assertEqual(len([line for line in self.lines if '[STALL]' in line]), 1)

    def test_remote_errors_still_pass_through(self):
        self.converter.feed('remote: error: access denied for platform/secret\n')
        self.assertEqual(self.lines, ['remote: error: access denied for platform/secret'])


FAKE_REPO = textwrap.dedent('''\
    import os, signal, sys, time
    mode = sys.argv[1]
    # Like repo: progress only when stderr is a terminal.
    tty = os.isatty(2)
    print('env', os.environ.get('GIT_TERMINAL_PROMPT'), 'tty', tty, flush=True)
    if mode == 'sleep':
        signal.signal(signal.SIGTERM, lambda *a: (print('child got TERM', flush=True), sys.exit(7)))
        time.sleep(30)
    if tty:
        for done in range(0, 21):
            sys.stderr.write('\\rSyncing: %2d%% (%d/20) 0:01 | 4 jobs | 0:03 p%d @ p%d\\x1b[K' % (done * 5, done, done, done))
            sys.stderr.flush()
        sys.stderr.write('\\rSyncing: 100% (20/20), done in 1.2s\\x1b[K\\n')
    print('error: p3: sync failed', flush=True)
    sys.exit(int(mode))
''')


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.fake = Path(self.temp.name) / 'repo.py'
        self.fake.write_text(FAKE_REPO)

    def tearDown(self):
        self.temp.cleanup()

    def run_helper(self, *args, **kwargs):
        return subprocess.run([sys.executable, '-I', '-B', str(HELPER), 'tty', '--label', 'Sources', '--',
                               sys.executable, '-I', str(self.fake), *args],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, **kwargs)

    def test_a_piped_run_shows_progress_lines_and_keeps_the_exit_status(self):
        result = self.run_helper('3')
        self.assertEqual(result.returncode, 3, result.stderr)
        lines = result.stdout.splitlines()
        self.assertIn('env 0 tty True', lines)
        self.assertEqual(len([line for line in lines if '[PROGRESS] Syncing:' in line]), 21)
        self.assertTrue(any(line.endswith('Sources: Syncing: 100% (20/20), done in 1.2s') for line in lines))
        self.assertIn('error: p3: sync failed', lines)
        self.assertNotIn('\x1b', result.stdout)
        self.assertNotIn('\r', result.stdout)
        self.assertEqual(self.run_helper('0').returncode, 0)

    def test_termination_reaches_the_command_and_its_status_is_returned(self):
        process = subprocess.Popen([sys.executable, '-I', '-B', str(HELPER), 'tty', '--',
                                    sys.executable, '-I', str(self.fake), 'sleep'],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        self.assertIn('tty True', process.stdout.readline())
        process.send_signal(signal.SIGTERM)
        out, _ = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 7)
        self.assertIn('child got TERM', out)

    def test_a_missing_command_fails_with_127(self):
        result = subprocess.run([sys.executable, '-I', '-B', str(HELPER), 'tty', '--', '/nonexistent/repo'],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 127)
        self.assertIn('cannot run /nonexistent/repo', result.stdout)

    def test_a_command_is_required(self):
        result = subprocess.run([sys.executable, '-I', '-B', str(HELPER), 'tty', '--'],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 2)


class FollowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.log = Path(self.temp.name) / 'leptronator.log'

    def tearDown(self):
        self.temp.cleanup()

    def follow(self, steps, stall=600):
        """Run follow for len(steps) rounds; each step writes to the log, then a minute passes."""
        clock, out = Clock(), io.StringIO()
        steps = list(steps)

        def sleep(seconds):
            clock.now += seconds
            if steps and clock.now - 1000 >= 60 * (len_steps - len(steps) + 1) - 0.5:
                text = steps.pop(0)
                if text is not None:
                    with self.log.open('a') as stream:
                        stream.write(text)
        len_steps = len(steps)
        with mock.patch.object(sys, 'stdout', out), mock.patch('signal.signal'):
            P.run_follow(str(self.log), 'Translator build', 60, stall, clock=clock, sleep=sleep, rounds=len_steps)
        return out.getvalue().splitlines()

    def test_reports_the_latest_soong_line_once_a_minute(self):
        lines = self.follow(['From /src\n',
                             '[ 10% 30/300 9m remaining] //frameworks:foo clang++ a.cpp\nwarning: x\n',
                             '[ 50% 150/300 4m remaining] //frameworks:foo clang++ b.cpp\n'])
        self.assertEqual(len(lines), 3)
        self.assertIn('Translator build: [PROGRESS] running for 1m00s; no compilation progress yet', lines[0])
        self.assertIn('[PROGRESS] 10% (30/300 build steps, 9m remaining), 2m00s elapsed', lines[1])
        self.assertIn('[PROGRESS] 50% (150/300 build steps, 4m remaining), 3m00s elapsed', lines[2])

    def test_reports_a_stall_when_no_build_step_finishes(self):
        lines = self.follow(['[ 10% 30/300] a\n'] + [None] * 11)
        stalls = [line for line in lines if '[STALL]' in line]
        self.assertEqual(len(stalls), 1)
        self.assertIn('no new build step for 10m00s (30/300)', stalls[0])

    def test_a_terminated_follower_exits_promptly_with_success(self):
        self.log.write_text('[  5% 1/20] x\n')
        process = subprocess.Popen([sys.executable, '-I', '-B', str(HELPER), 'follow', '--log', str(self.log),
                                    '--every', '60'], stdout=subprocess.PIPE, text=True)
        time.sleep(0.5)
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=10)
        self.assertEqual(process.returncode, 0)
        self.assertLess(time.monotonic() - started, 3)


if __name__ == '__main__':
    unittest.main()
