#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise reporting, terminal isolation and cleanup using actual child processes."""
import contextlib
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class WorkflowRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'tests').mkdir()
        (self.root / 'image-14/tests').mkdir(parents=True)
        self.runner = self.root / 'tests/run-workflow-tests.py'
        shutil.copyfile(ROOT / 'tests/run-workflow-tests.py', self.runner)
        self.selection = self.root / 'image-14/tests/workflow-tests.txt'
        self.names = []
        self.logs = self.root / 'logs'

    def fixture(self, name, text):
        path = self.root / 'tests' / name
        path.write_text(text)
        self.names.append('tests/' + name)
        self.selection.write_text('\n'.join(self.names) + '\n')
        return path

    def command(self, *args):
        return [sys.executable, '-B', str(self.runner), '--logs', str(self.logs), *args]

    def report(self):
        return json.loads((self.logs / 'summary.json').read_text())

    def test_failure_continues_and_expected_errors_and_skips_are_distinct(self):
        self.fixture('negative.sh', 'echo "ERROR: expected refusal" >&2\nexit 0\n')
        self.fixture('failure.sh', 'echo "deliberate unexpected failure" >&2\nexit 7\n')
        self.fixture('skip.py', 'import unittest\n@unittest.skip("fixture prerequisite absent")\nclass T(unittest.TestCase):\n def test_skip(self): pass\nunittest.main()\n')
        self.fixture('last.sh', 'echo last-ran\n')
        result = subprocess.run(self.command(), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = self.report()
        self.assertEqual(report['counts'], {'PASS': 2, 'FAIL': 1, 'SKIP': 1})
        self.assertEqual(report['skipped_cases'], 1)
        self.assertEqual(report['results'][1]['exit_code'], 7)
        self.assertIn('deliberate unexpected failure', result.stdout)
        self.assertNotIn('ERROR: expected refusal', result.stdout)
        self.assertIn('ERROR: expected refusal', Path(report['results'][0]['log']).read_text())
        self.assertIn('last-ran', Path(report['results'][-1]['log']).read_text())

    def test_stopped_and_timed_out_suites_fail_and_detached_children_are_reaped(self):
        self.fixture('stopped.sh', 'kill -STOP $$\nsleep 60\n')
        child = self.root / 'child.pid'
        runtime = self.root / 'runtime'
        self.fixture('timeout.py', 'import os,subprocess,time\nfrom pathlib import Path\n'
                     'p=subprocess.Popen(["sleep","60"],start_new_session=True)\n'
                     'Path({!r}).write_text(str(p.pid))\n'
                     'Path({!r}).write_text(os.environ["TMPDIR"])\ntime.sleep(60)\n'.format(str(child), str(runtime)))
        self.fixture('last.sh', 'exit 0\n')
        result = subprocess.run(self.command('--timeout', '1'), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('stopped by SIGSTOP', result.stdout)
        self.assertIn('timeout after 1.0s', result.stdout)
        self.assertEqual(self.report()['counts'], {'PASS': 1, 'FAIL': 2, 'SKIP': 0})
        self.assertFalse(Path('/proc/' + child.read_text()).exists())
        self.assertFalse(Path(runtime.read_text()).exists())

    def test_interruption_cleans_children_and_reports_not_run(self):
        child = self.root / 'child.pid'
        self.fixture('hold.py', 'import subprocess,time\nfrom pathlib import Path\n'
                     'p=subprocess.Popen(["sleep","60"],start_new_session=True)\n'
                     'Path({!r}).write_text(str(p.pid))\ntime.sleep(60)\n'.format(str(child)))
        self.fixture('not-run.sh', 'exit 0\n')
        process = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 5
            while not child.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(child.exists())
            process.send_signal(signal.SIGTERM)
            out, err = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 143, out + err)
            self.assertEqual(self.report()['not_run'], 1)
            self.assertEqual(self.report()['interrupted'], signal.SIGTERM)
            self.assertFalse(Path('/proc/' + child.read_text()).exists())
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate()

    def test_background_terminal_never_reads_or_changes_callers_terminal(self):
        # A controlling terminal plus a different process group reproduces the
        # environment where pty.spawn's tcsetattr used to stop the test job.
        self.fixture('terminal.sh', 'test ! -t 0\nbash ' + str(ROOT / 'tests/test-podman-attach-env.sh') + '\n')
        record = self.root / 'terminal.json'
        pid, master = pty.fork()
        if pid == 0:
            try:
                import termios
                before = termios.tcgetattr(0)
                process = subprocess.Popen(self.command(), preexec_fn=os.setpgrp)
                code = process.wait(timeout=10)
                record.write_text(json.dumps({'code': code, 'unchanged': before == termios.tcgetattr(0)}))
                os._exit(0)
            except BaseException:
                os._exit(1)
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], .1)
                if ready:
                    try:
                        os.read(master, 65536)
                    except OSError:
                        break
                ended, status = os.waitpid(pid, os.WNOHANG)
                if ended:
                    pid = None
                    self.assertEqual(os.waitstatus_to_exitcode(status), 0)
                    break
            self.assertTrue(record.exists(), 'background terminal probe did not finish')
            self.assertEqual(json.loads(record.read_text()), {'code': 0, 'unchanged': True})
        finally:
            os.close(master)
            if pid is not None:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)


if __name__ == '__main__':
    unittest.main()
