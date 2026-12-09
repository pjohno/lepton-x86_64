#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Test instrumentation must retain real execution, fixtures and failure status."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]

class RunnerTests(unittest.TestCase):
    def test_timing_includes_setup_and_teardown_and_preserves_failures(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);script=root/'fixture.py';records=root/'times.jsonl'
            script.write_text('''import subprocess,sys,time,unittest
class Fixture(unittest.TestCase):
 def setUp(self):time.sleep(.02)
 def tearDown(self):time.sleep(.02)
 def test_real(self):
  subprocess.run([sys.executable,'-c','pass'],check=True)
  time.sleep(.02)
 def test_failure(self):self.fail('deliberate test failure')
if __name__=='__main__':unittest.main()
''')
            env={**os.environ,'LEPTON_TEST_CASE_TIMINGS':str(records)}
            result=subprocess.run([sys.executable,str(ROOT/'tests/run-timed-python-test.py'),str(script),'-v'],env=env,capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('deliberate test failure',result.stderr)
            rows=[json.loads(line) for line in records.read_text().splitlines()]
            self.assertEqual(len(rows),2)
            row=next(r for r in rows if r['test'].endswith('test_real'))
            self.assertGreaterEqual(row['seconds'],.05)
            self.assertEqual(row['direct_child_processes'],1)
            self.assertGreaterEqual(row['phases']['setup'],.015)
            self.assertGreaterEqual(row['phases']['teardown'],.015)

    def test_parallel_suites_report_every_case_and_keep_full_default(self):
        with tempfile.TemporaryDirectory() as temp:
            report=Path(temp)/'timings.json'
            result=subprocess.run([sys.executable,str(ROOT/'tests/run-python-compatibility.py'),
                '--test','test-cli-version.py','--test','test-python-compatibility.py',
                '--jobs','2','--timings',str(report)],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('focused development',result.stdout)
            self.assertNotIn('full compatibility selection',result.stdout)
            self.assertNotIn('real subprocess uploads',result.stdout)
            data=json.loads(report.read_text())
            self.assertEqual({s['suite'] for s in data['suites']},{'test-cli-version.py','test-python-compatibility.py'})
            self.assertTrue(all(s['exit_code']==0 for s in data['suites']))
            # Every case of both sample suites, however many they have.
            expected=sum(text.count('\n    def test_') for text in
                         ((ROOT/'tests'/name).read_text() for name in ('test-cli-version.py','test-python-compatibility.py')))
            self.assertEqual(len(data['tests']),expected)

    def test_named_case_runs_exactly_one_real_test(self):
        with tempfile.TemporaryDirectory() as temp:
            report=Path(temp)/'timings.json'
            case='VersionTests.test_aliases_symlink_renaming_and_executing_version_ignore_default'
            result=subprocess.run([sys.executable,str(ROOT/'tests/run-python-compatibility.py'),
                '--test','test-cli-version.py','--case',case,'--timings',str(report)],capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            data=json.loads(report.read_text())
            self.assertEqual(data['selected_cases'],[case])
            self.assertEqual(len(data['tests']),1)
            self.assertTrue(data['tests'][0]['test'].endswith(case))

    def test_explicit_selection_and_invalid_interpreter_do_not_claim_full_pass(self):
        result=subprocess.run([sys.executable,str(ROOT/'tests/run-python-compatibility.py'),'--expected-version','0.0'],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('Expected 0.0',result.stderr)
        self.assertNotIn('PASS:',result.stdout)

if __name__=='__main__':unittest.main()
