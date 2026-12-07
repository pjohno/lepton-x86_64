#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Inspect and exercise an extracted package with no checkout on sys.path.

Run with -I. Only disposable package trees and mocked container calls are used.
"""
import ast
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

payload, repo = map(Path, sys.argv[1:3])
tools = payload / 'compat_tool/tools'
modes = json.loads((repo / 'image-14/scripts/lib/host-tools.json').read_text())
# New modules and executable helpers must be deliberately added to the manifest.
expected = {str(p.relative_to(repo / 'compat_tool/tools'))
            for p in (repo / 'compat_tool/tools').rglob('*')
            if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.c'}
assert set(modes) == expected, ('Host manifest drift', set(modes) ^ expected)
for name, mode in modes.items():
    mode = int(mode, 8)
    path = tools / name
    assert path.is_file(), 'Missing packaged host tool: ' + name
    assert path.read_bytes() == (repo / 'compat_tool/tools' / name).read_bytes(), name
    assert path.stat().st_mode & 0o777 == mode, name
    text = path.read_text()
    if name.endswith('.py') or text.startswith('#!/usr/bin/env python3'):
        ast.parse(text, filename=str(path), feature_version=(3, 9))

# Resolve every local Python module from the package, including lazy imports.
sys.path.insert(0, str(tools))
local = {p.stem for p in (repo / 'compat_tool/tools').glob('*.py')}
for name in local:
    module = importlib.import_module(name)
    assert Path(module.__file__).parent == tools, module.__file__
for name in modes:
    path = tools / name
    text = path.read_text()
    if name.endswith('.py') or text.startswith('#!/usr/bin/env python3'):
        for node in ast.walk(ast.parse(text)):
            imports = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            for dependency in imports:
                if dependency.split('.')[0] in local:
                    assert (tools / (dependency.split('.')[0] + '.py')).is_file(), (name, dependency)

# Exercise the launch-time recovery path with an absent container and no users.
# No Podman, Android, Steam, or actual profile operations are performed.
import lepton_session_recovery as recovery
with patch.object(recovery.containers, 'podman', side_effect=[
        subprocess.CompletedProcess([], 125, '', 'missing'),
        subprocess.CompletedProcess([], 1, '', '')]), \
        patch.object(recovery.containers, 'inventory', return_value=[]), \
        patch.object(sys, 'argv', ['recovery', '--name', 'lepton-steamlaunch-123',
                                  '--data', str(payload / 'unused-profile'), '--check']):
    assert recovery.main() == 0
# CLI help must work without any host executables or GUI tools on PATH.
cli_probe = ('import runpy,sys; sys.path.insert(0,sys.argv[1]); '
             'p=sys.argv[2]; sys.argv=[p,"--help"]; runpy.run_path(p,run_name="__main__")')
# Manage Games is a GUI, with no --help parser. Exercise its real main loop
# with a cancelled first choice, and fail if it tries to invoke a dialog.
gui_probe = """import runpy,sys
from unittest.mock import Mock,patch
sys.path.insert(0,sys.argv[1])
namespace=runpy.run_path(sys.argv[2])
choose=Mock(return_value=None)
with patch.dict(namespace['main'].__globals__,
                dialog_tool=Mock(return_value='zenity'), choose=choose,
                run_dialog=Mock(side_effect=AssertionError('Unexpected host GUI invocation'))):
    assert namespace['main']() == 0
    choose.assert_called_once()
"""
for name in ('lepton_session_recovery.py', 'lepton_lifecycle.py', 'leptron', 'lepton-manage-games'):
    result = subprocess.run([sys.executable, '-I', '-c',
        gui_probe if name == 'lepton-manage-games' else cli_probe,
        str(tools), str(tools / name)], capture_output=True, text=True, cwd=payload,
        env={**os.environ, 'PATH': ''}, timeout=30)
    assert result.returncode == 0, (name, result.stderr)
print('PASS: packaged host manifest, Python 3.9 syntax, isolated imports and recovery/lifecycle entrypoints under ' + sys.version.split()[0])
