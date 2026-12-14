#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Lightweight, offline host Python suite. Invoke with the interpreter to test."""
import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT=Path(__file__).resolve().parents[1]
TESTS=('test-maintenance-packaging.py','test-session-recovery.py','test-signal-teardown.py','test-container-shutdown.py','test-v042.py','test-test-runner.py','test-python-compatibility.py','test-android-upload.py','test-progress-subprocess.py','test-android-library.py','test-install-existing.py','test-install-game-gui.py',
       'test-profile-management.py','test-retained-data.py','test-game-management.py','test-leptron-completion.py','test-manage-games-gui.py','test-register-tool.py','test-private-storage.py',
       'test-cli-version.py','test-add-game-tool-selection.py','test-release-manager.py',
       'test-google-play-shortcut.py','test-runtime-layout.py','test-install-permissions.py','test-base-preservation.py','runtime/test-apkm.py')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-version',help='Fail if the selected interpreter is not this major.minor')
    parser.add_argument('--suite',choices=('all','upload','retention','profiles','cli'),default='all',help='Focused development selection; default all is required for CI/release')
    parser.add_argument('--test',action='append',choices=TESTS,help='Run selected existing suite(s), repeatable; development only')
    parser.add_argument('--case',action='append',metavar='CLASS[.METHOD]',help='Named unittest case(s); requires exactly one --test suite')
    parser.add_argument('--jobs',type=int,default=1,help='Independent suite processes with separate homes/runtime directories (default 1)')
    parser.add_argument('--timings',type=Path,help='Write per-suite and per-test elapsed times as JSON')
    args=parser.parse_args()
    if args.jobs<1:parser.error('--jobs must be positive')
    groups={'all':TESTS,'upload':('test-android-upload.py','test-progress-subprocess.py'),
            'retention':('test-retained-data.py',),'profiles':('test-profile-management.py',),
            'cli':('test-cli-version.py','test-add-game-tool-selection.py')}
    selected=tuple(dict.fromkeys(args.test or groups[args.suite]))
    if args.case and (not args.test or len(selected)!=1):parser.error('--case requires exactly one --test suite')
    if args.case and any(not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',case) for case in args.case):parser.error('Invalid unittest case name')
    started=time.perf_counter()
    results=[]
    cases=[]
    actual='.'.join(map(str,sys.version_info[:2]))
    if sys.version_info<(3,9):parser.error('Python 3.9 or newer is required')
    if args.expected_version and args.expected_version!=actual:
        parser.error('Expected '+args.expected_version+', executing '+actual+' at '+sys.executable)
    print(json.dumps(dict(python=sys.version,executable=sys.executable,tests=selected,jobs=args.jobs)),flush=True)
    with tempfile.TemporaryDirectory(prefix='lepton-python-compat-') as temp:
        work=Path(temp);shim=work/'bin';shim.mkdir();home=work/'home';home.mkdir()
        for name in ('python','python3','python'+actual):
            (shim/name).symlink_to(sys.executable)
        # Every Python child that inherits this environment must use the same
        # interpreter, even when launched by a shell helper or a python3 shebang.
        guard=work/'guard';guard.mkdir()
        (guard/'sitecustomize.py').write_text('''import os,sys
from pathlib import Path
expected=os.environ.get('LEPTON_COMPAT_PYTHON')
if expected and Path(sys.executable).resolve()!=Path(expected).resolve():
    sys.stderr.write('WRONG PYTHON INTERPRETER: '+sys.executable+'; expected '+expected+'\\n')
    os._exit(97)
''')
        env={**os.environ,'HOME':str(home),'XDG_CONFIG_HOME':str(home/'.config'),
             'XDG_DATA_HOME':str(home/'.local/share'),'XDG_CACHE_HOME':str(home/'.cache'),
             'XDG_RUNTIME_DIR':str(work),'PYTHONDONTWRITEBYTECODE':'1',
             'PATH':str(shim)+os.pathsep+os.environ.get('PATH',''),
             'PYTHONPATH':str(guard)+os.pathsep+str(ROOT/'compat_tool/tools'),
             'LEPTON_COMPAT_PYTHON':sys.executable}
        probe=subprocess.check_output(['python3','-c','import sys; print(sys.executable)'],env=env,text=True).strip()
        assert Path(probe).resolve()==Path(sys.executable).resolve(),probe
        wrong=subprocess.run([sys.executable,'-c','pass'],env={**env,'LEPTON_COMPAT_PYTHON':str(work/'wrong-interpreter')},capture_output=True)
        assert wrong.returncode==97, 'Interpreter guard was not applied to child Python processes'
        def execute(test):
            print('START '+test+' / '+actual,flush=True)
            suite_work=work/test.replace('/','-').replace('.','-')
            suite_work.mkdir(mode=0o700)
            suite_home=suite_work/'home';suite_home.mkdir()
            case_file=suite_work/'cases.jsonl'
            suite_env={**env,'HOME':str(suite_home),'XDG_CONFIG_HOME':str(suite_home/'.config'),
                       'XDG_DATA_HOME':str(suite_home/'.local/share'),'XDG_CACHE_HOME':str(suite_home/'.cache'),
                       'XDG_RUNTIME_DIR':str(suite_work),'LEPTON_TEST_CASE_TIMINGS':str(case_file)}
            log=suite_work/'output.log'
            command=[sys.executable,'-B',str(ROOT/'tests'/test),'-v']
            if args.timings:
                command=[sys.executable,'-B',str(ROOT/'tests/run-timed-python-test.py'),str(ROOT/'tests'/test),'-v']
            command.extend(args.case or [])
            begin=time.perf_counter()
            with log.open('w') as stream:
                try:
                    result=subprocess.run(command,cwd=ROOT,env=suite_env,stdout=stream,stderr=subprocess.STDOUT,timeout=180)
                    status=result.returncode
                except subprocess.TimeoutExpired:
                    status=124
                    stream.write('FAIL: suite exceeded the unchanged 180-second limit\n')
            details=[json.loads(line) for line in case_file.read_text().splitlines()] if case_file.exists() else []
            return dict(suite=test,seconds=time.perf_counter()-begin,exit_code=status),details,log.read_text()
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for future in as_completed([pool.submit(execute,test) for test in selected]):
                result,details,output=future.result()
                results.append(result);cases.extend(details)
                print('\n== '+result['suite']+' / '+actual+' ==',flush=True)
                print(output,end='',flush=True)
                print('TIMING '+json.dumps(result),flush=True)
    if args.timings:
        args.timings.parent.mkdir(parents=True,exist_ok=True)
        args.timings.write_text(json.dumps(dict(python=sys.version,executable=sys.executable,jobs=args.jobs,
            wall_seconds=time.perf_counter()-started,selected_cases=args.case,suites=results,
            tests=sorted(cases,key=lambda row:row['seconds'],reverse=True)),indent=2)+'\n')
    if args.timings:
        print('Slowest individual tests (including setup/teardown):',flush=True)
        for row in sorted(cases,key=lambda item:item['seconds'],reverse=True)[:10]:
            print('  %.3fs  %s  [%s]' % (row['seconds'],row['test'],row['suite']),flush=True)
    if any(result['exit_code'] for result in results):
        raise SystemExit('FAIL: one or more suites failed; every selected suite was attempted')
    print('PASS: Python '+actual+' '+('full compatibility' if selected==TESTS else 'focused development')+' selection ('+str(len(selected))+' suites)',flush=True)

if __name__=='__main__':main()
