#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Syntax/API/dependency inventory of shipped Python, including suffixless tools."""
import ast
import importlib.util
from pathlib import Path
import re
import sys
import textwrap
import unittest

ROOT=Path(__file__).resolve().parents[1]

def python_sources():
    for directory in (ROOT/'compat_tool',ROOT/'tests/runtime'):
        for path in sorted(directory.rglob('*')):
            if not path.is_file() or path.is_symlink() or '__pycache__' in path.parts:continue
            with path.open('rb') as stream:
                head=stream.read(100)
            if path.suffix=='.py' or (head.startswith(b'#!') and b'python' in head.splitlines()[0]):
                yield str(path.relative_to(ROOT)),path.read_text()
                tree=ast.parse(path.read_text())
                for node in ast.walk(tree):
                    if isinstance(node,ast.Constant) and isinstance(node.value,str) and re.match(r'\s*(?:import [A-Za-z_]\w*(?:[.,;\n ]|$)|from [A-Za-z_][\w.]* import )',node.value):
                        yield str(path.relative_to(ROOT))+':embedded:'+str(node.lineno),textwrap.dedent(node.value).strip()+'\n'
            elif path.suffix=='.sh' or (head.startswith(b'#!') and b'bash' in head.splitlines()[0]):
                lines=path.read_text().splitlines()
                pattern=r"\bpython3(?:[ \t]+-[A-Za-z]+)*[ \t]+-c[ \t]+'([^']*)'"
                for match in re.finditer(pattern,path.read_text(),re.S):
                    yield str(path.relative_to(ROOT))+':-c:'+str(path.read_text()[:match.start()].count('\n')+1),match[1]
                for i,line in enumerate(lines):
                    match=re.search(r'\bpython3\b.*?<<-?\s*[\'"]?([A-Za-z_][A-Za-z_0-9]*)[\'"]?',line)
                    if not match:continue
                    end=next((j for j in range(i+1,len(lines)) if lines[j].strip()==match[1]),None)
                    if end is None:raise AssertionError('Unclosed Python heredoc: '+str(path))
                    text='\n'.join(lines[i+1:end])+'\n'
                    if '<<-' in line:text='\n'.join(l.lstrip('\t') for l in text.splitlines())+'\n'
                    yield str(path.relative_to(ROOT))+':'+str(i+2),text

class CompatibilityAudit(unittest.TestCase):
    def test_shipped_sources_compile_on_python_39_and_selected_interpreter(self):
        sources=list(python_sources())
        self.assertTrue(any(name.endswith('/android-library-runtime') for name,_ in sources))
        self.assertTrue(any('lepton-install-bundle:' in name for name,_ in sources))
        for name,text in sources:
            with self.subTest(source=name):
                ast.parse(text,filename=name,feature_version=(3,9))
                compile(text,name,'exec')
        print('Audited',len(sources),'Python modules/scripts/heredocs under',sys.executable,flush=True)

    def test_ci_matrix_and_selected_interpreter_are_required(self):
        workflow=(ROOT/'.github/workflows/python-compatibility.yml').read_text()
        matrix=ast.literal_eval(re.search(r"python: (\[[^\n]+\])",workflow)[1])
        self.assertEqual(matrix,['3.'+str(i) for i in range(9,16)])
        self.assertNotIn('--suite',workflow)
        self.assertNotIn('--test ',workflow)
        for required in ('fail-fast: false','pull_request:', 'branches: [main]', 'workflow_dispatch:',
                         'release:', 'steps.python.outputs.python-path', '--expected-version',
                         'if: always()', 'needs.python.result'):
            self.assertIn(required,workflow)

    def test_no_newer_stdlib_apis_or_external_python_dependencies(self):
        internal={p.stem for p in (ROOT/'compat_tool/tools').glob('*.py')}
        internal.update(p.stem for p in (ROOT/'tests/runtime').glob('*.py'))
        # Optional host modules: the tool checks for them and switches its feature off without them.
        optional={('compat_tool/tools/lepton-media-controls','gi')}
        newer={'file_digest','tomllib','is_junction','walk_up','add_note','getmembers_static','TypeAliasType','pairwise','batched','TypeAlias','TypeGuard','ParamSpec','Self'}
        for name,text in python_sources():
            if name.startswith('tests/runtime/test-'):continue  # tests are compiled, not shipped dependency requirements
            tree=ast.parse(text)
            with self.subTest(source=name):
                future=any(isinstance(n,ast.ImportFrom) and n.module=='__future__' and any(a.name=='annotations' for a in n.names) for n in tree.body)
                for node in ast.walk(tree):
                    if isinstance(node,ast.Attribute):self.assertNotIn(node.attr,newer,name)
                    if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
                        annotations=[node.returns]+[a.annotation for a in node.args.args+node.args.kwonlyargs]
                        if not future:
                            for annotation in annotations:
                                if annotation:
                                    self.assertFalse(any(isinstance(n,ast.BinOp) and isinstance(n.op,ast.BitOr) for n in ast.walk(annotation)),name)
                    if isinstance(node,ast.Call):
                        for keyword in node.keywords:
                            if isinstance(node.func,ast.Name) and node.func.id=='zip':self.assertNotEqual(keyword.arg,'strict')
                            if isinstance(node.func,ast.Attribute) and node.func.attr in ('write_text','read_text'):
                                self.assertNotEqual(keyword.arg,'newline')
                    imports=[]
                    if isinstance(node,ast.Import):imports=[a.name.split('.')[0] for a in node.names]
                    if isinstance(node,ast.ImportFrom) and node.module and node.level==0:imports=[node.module.split('.')[0]]
                    for module in imports:
                        if module in internal or module in sys.builtin_module_names or module=='__future__':continue
                        if (name,module) in optional:
                            self.assertIn('except ImportError',text,(name,module))
                            continue
                        spec=importlib.util.find_spec(module)
                        self.assertIsNotNone(spec,(name,module))
                        origin=spec.origin or ''
                        self.assertFalse('site-packages' in origin or 'dist-packages' in origin,(name,module,origin))

if __name__=='__main__':unittest.main()
