#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run each offline suite without borrowing the caller's terminal or processes."""
import argparse
import contextlib
import ctypes
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


class Interrupted(Exception):
    def __init__(self, signum):
        self.signum = signum


def interrupt(signum, frame):
    raise Interrupted(signum)


def descendants():
    """Include children which deliberately created another session/group."""
    found = set()
    pending = [os.getpid()]
    while pending:
        pid = pending.pop()
        try:
            children = Path('/proc/{}/task/{}/children'.format(pid, pid)).read_text()
        except FileNotFoundError:
            continue
        for child in map(int, children.split()):
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def cleanup_children():
    # Linux subreaper adoption below keeps detached grandchildren in our tree.
    # Let fixture traps run first, then bound cleanup even for stopped children.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in descendants():
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sig)
                os.kill(pid, signal.SIGCONT)
        deadline = time.monotonic() + (2 if sig == signal.SIGTERM else 1)
        while time.monotonic() < deadline:
            while True:
                try:
                    pid, _ = os.waitpid(-1, os.WNOHANG)
                except ChildProcessError:
                    break
                if not pid:
                    break
            if not descendants():
                return
            time.sleep(.02)
    if descendants():
        raise RuntimeError('test children survived SIGKILL')


def run_suite(command, log, env, timeout):
    proc = None
    reason = ''
    try:
        with log.open('wb') as output:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output,
                                    stderr=subprocess.STDOUT, env=env, start_new_session=True)
            deadline = time.monotonic() + timeout
            while True:
                pid, status = os.waitpid(proc.pid, os.WNOHANG | os.WUNTRACED)
                if pid:
                    if os.WIFSTOPPED(status):
                        reason = 'stopped by ' + signal.Signals(os.WSTOPSIG(status)).name
                        break
                    proc.returncode = os.waitstatus_to_exitcode(status)
                    return proc.returncode, reason
                if time.monotonic() >= deadline:
                    reason = 'timeout after {}s'.format(timeout)
                    break
                time.sleep(.05)
        return 1, reason
    except OSError as error:
        return 1, str(error)
    finally:
        # Cleanup is mandatory on success too: a passed fixture can leak children.
        cleanup_children()
        if proc is not None and proc.returncode is None:
            proc.returncode = 1  # cleanup_children reaped it


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--logs', type=Path, help='retain full per-suite logs and summary here')
    parser.add_argument('--timeout', type=float, default=600, help='per-suite limit in seconds (default: 600)')
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error('--timeout must be positive')
    # This suite already relies on Linux /proc and Linux runtime behavior.
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), 'cannot enable test child cleanup')
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupt)
    logs = args.logs or Path(tempfile.mkdtemp(prefix='lepton-workflow-logs-'))
    logs = logs.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    selection = [line for line in (ROOT / 'image-14/tests/workflow-tests.txt').read_text().splitlines()
                 if line and not line.startswith('#')]
    results = []
    interrupted = None
    print('Workflow logs: {}'.format(logs), flush=True)
    print('Output is captured per suite, including expected negative-test diagnostics.\n'
          'Only the suite exit status determines PASS/FAIL; failed logs are printed in full.', flush=True)
    try:
        with tempfile.TemporaryDirectory(prefix='lepton-workflow-runtime-', dir='/tmp') as runtime:
            runtime = Path(runtime)
            bindir = runtime / 'bin'
            bindir.mkdir()
            podman = bindir / 'podman'
            podman.write_text('#!/bin/sh\n[ "$1" = unshare ] || { echo "workflow: blocked host Podman: $*" >&2; exit 125; }\n'
                              'shift\n[ "$1" = cat ] || exit 125\nexec "$@"\n')
            podman.chmod(0o755)
            env = {**os.environ, 'XDG_RUNTIME_DIR': str(runtime), 'PATH': str(bindir) + ':' + os.environ['PATH']}
            # Real-container/service tests are a separate opt-in suite. They must
            # never run accidentally with this offline runner's Podman guard.
            env.pop('LEPTON_REAL_PODMAN', None)
            for index, name in enumerate(selection, 1):
                log = logs / ('{:03d}-{}.log'.format(index, Path(name).name))
                print('[{}/{}] RUN {}'.format(index, len(selection), name), flush=True)
                command = ([sys.executable, '-B', str(ROOT / name), '-v'] if name.endswith('.py')
                           else ['bash', str(ROOT / name)])
                started = time.monotonic()
                with tempfile.TemporaryDirectory(prefix='fixture-', dir=runtime) as temp:
                    try:
                        code, reason = run_suite(command, log, {**env, 'TMPDIR': temp}, args.timeout)
                    except Interrupted as error:
                        interrupted = error.signum
                        code, reason = 128 + error.signum, 'interrupted by ' + signal.Signals(error.signum).name
                output = log.read_text(errors='replace') if log.exists() else ''
                # -v unittest reports explicit case skips; do not mistake a
                # negative test's text containing "error" for a failed test.
                skipped = len(re.findall(r'^.* \.\.\. skipped ', output, re.M))
                cases = re.search(r'^Ran (\d+) tests? in ', output, re.M)
                status = 'FAIL' if code else ('SKIP' if cases and int(cases[1]) == skipped else 'PASS')
                row = dict(test=name, status=status, exit_code=code, reason=reason,
                           skipped_cases=skipped, seconds=round(time.monotonic()-started, 3), log=str(log))
                results.append(row)
                print('{}: {}{} (skipped cases: {}; log: {})'.format(
                    status, name, ': ' + reason if reason else '', skipped, log), flush=True)
                if code:
                    print('--- failed suite output: {} ---\n{}\n--- end failed suite output ---'.format(name, output), flush=True)
                elif skipped:
                    for line in output.splitlines():
                        if ' ... skipped ' in line:
                            print('  ' + line, flush=True)
                if interrupted:
                    break
    except Interrupted as error:
        interrupted = error.signum
    finally:
        # Do not let a repeated interrupt prevent bounded cleanup/reporting.
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        cleanup_children()
        counts = {status: sum(row['status'] == status for row in results) for status in ('PASS', 'FAIL', 'SKIP')}
        report = dict(results=results, counts=counts, not_run=len(selection)-len(results), interrupted=interrupted,
                      skipped_cases=sum(row['skipped_cases'] for row in results))
        (logs / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')
        print('SUMMARY: {PASS} passed, {FAIL} failed, {SKIP} skipped suites; {skipped_cases} skipped cases; '
              '{not_run} suites not run'.format(**counts, skipped_cases=report['skipped_cases'], not_run=report['not_run']), flush=True)
        for row in results:
            if row['status'] == 'FAIL':
                print('FAILED: {} (exit {}; {})'.format(row['test'], row['exit_code'], row['log']), flush=True)
        print('Report: {}'.format(logs / 'summary.json'), flush=True)
    return 128 + interrupted if interrupted else int(bool(counts['FAIL'] or report['not_run']))


if __name__ == '__main__':
    sys.exit(main())
