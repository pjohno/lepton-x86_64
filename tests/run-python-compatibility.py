#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Lightweight, offline host Python suite. Invoke with the interpreter to test."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
TESTS=('test-python-compatibility.py','test-android-upload.py','test-progress-subprocess.py','test-android-library.py',
       'test-profile-management.py','test-register-tool.py','test-private-storage.py',
       'test-cli-version.py','test-add-game-tool-selection.py','test-release-manager.py',
       'test-google-play-shortcut.py','runtime/test-apkm.py')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-version',help='Fail if the selected interpreter is not this major.minor')
    args=parser.parse_args()
    actual='.'.join(map(str,sys.version_info[:2]))
    if sys.version_info<(3,9):parser.error('Python 3.9 or newer is required')
    if args.expected_version and args.expected_version!=actual:
        parser.error('Expected '+args.expected_version+', executing '+actual+' at '+sys.executable)
    print(json.dumps(dict(python=sys.version,executable=sys.executable,tests=TESTS)),flush=True)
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
        for test in TESTS:
            print('\n== '+test+' / '+actual+' ==',flush=True)
            subprocess.run([sys.executable,'-B',str(ROOT/'tests'/test),'-v'],cwd=ROOT,env=env,check=True,timeout=180)
    print('PASS: Python '+actual+' compatibility, real subprocess uploads and host regressions',flush=True)

if __name__=='__main__':main()
