#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check libEGL patch 0010's hidden GL extensions against the translator.

ARM64 apps get GL extension functions from eglGetProcAddress through the
translator, which can only return functions it has wrappers for. Patch 0010
hides, from translated processes, the extensions whose functions it cannot
forward. That list must change whenever the translator pins or ANGLE change.

The required list is every GLES extension ANGLE has entry points for (from
ANGLE's generated entry-point header and its extension registry) with at least
one function in neither the upstream kOpenGLTrampolines table nor the
Leptronator eglGetProcAddress fallback table, plus the function-less
companions of hidden extensions. Whether a particular GPU advertises an
extension does not matter: the list must hold on every GPU.

Usage: gl_extension_coverage.py --tree AOSP --patch PATCH [--json]
Also checks that no function is in both tables: the translator answers
fallback functions without asking upstream.

Exit status 1 when the patch hides too much or too little.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

ANGLE_HEADER = 'external/angle/src/libGLESv2/entry_points_gles_ext_autogen.h'
ANGLE_REGISTRY = 'external/angle/scripts/gl_angle_ext.xml'
UPSTREAM_TABLE = ('frameworks/libs/native_bridge_support/android_api/libEGL/proxy/'
                  'opengl_trampolines-inl.h')
FALLBACK_TABLE = ('frameworks/libs/binary_translation/android_api/digitalis_extra_proxy/'
                  'digitalis_extra_libegl_trampolines.cc')
# Extensions without functions of their own that only make sense with their
# parent: hidden exactly when the parent is.
COMPANIONS = {
    'GL_ANGLE_base_vertex_base_instance_shader_builtin': 'GL_ANGLE_base_vertex_base_instance',
    'GL_ANGLE_shader_pixel_local_storage_coherent': 'GL_ANGLE_shader_pixel_local_storage',
}


def angle_extensions(header, registry):
    """{extension: set of functions} from the header and the registry."""
    functions = {}
    current = None
    for line in header.splitlines():
        group = re.match(r'\s*// (GL_\w+)\s*$', line)
        if group:
            current = group.group(1)
            continue
        entry = re.search(r'\bGL_APIENTRY GL_(\w+)\(', line)
        if current and entry and 'ANGLE_EXPORT' in line:
            functions.setdefault(current, set()).add('gl' + entry.group(1))
    for extension in ET.fromstring(registry).iter('extension'):
        names = {command.get('name') for command in extension.iter('command')}
        if names:
            functions.setdefault(extension.get('name'), set()).update(names)
    return functions


def upstream_wrapped(table):
    """Functions the upstream table can wrap (entries with a marshaller)."""
    wrapped = set()
    for line in table.splitlines():
        entry = re.match(r'\{"(\w+)", (\w[^,]*?)\s*,', line)
        if entry and not entry.group(2).startswith(('nullptr', 'NULL', 'DoBad')):
            wrapped.add(entry.group(1))
    return wrapped


def fallback_wrapped(source):
    """Names in the Leptronator fallback table (kAngleProcs)."""
    start = source.find('kAngleProcs[]')
    if start < 0:
        raise ValueError('kAngleProcs not found in the fallback table source')
    end = source.find('\n};', start)
    return set(re.findall(r'\{"(\w+)",', source[start:end]))


def patch_list(patch):
    """The extensions patch 0010 hides, in order (its added lines)."""
    lines = patch.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if 'kUntranslatableGlExtensions[] = {' in line)
    except StopIteration:
        raise ValueError('kUntranslatableGlExtensions not found in the patch') from None
    names = []
    for line in lines[start + 1:]:
        if line.startswith('+};'):
            return names
        entry = re.match(r'\+\s*"(GL_\w+)",\s*$', line)
        if not entry:
            raise ValueError(f'Unexpected line in the hidden extension list: {line}')
        names.append(entry.group(1))
    raise ValueError('Unterminated hidden extension list in the patch')


def required(functions, wrapped):
    """{extension: sorted missing functions} that must be hidden."""
    result = {}
    for extension, names in sorted(functions.items()):
        missing = sorted(name for name in names if name not in wrapped)
        if missing:
            result[extension] = missing
    for companion, parent in COMPANIONS.items():
        if parent in result:
            result[companion] = []
    return result


def check(tree, patch_path):
    tree = Path(tree)
    functions = angle_extensions((tree / ANGLE_HEADER).read_text(),
                                 (tree / ANGLE_REGISTRY).read_text())
    upstream = upstream_wrapped((tree / UPSTREAM_TABLE).read_text())
    fallback = fallback_wrapped((tree / FALLBACK_TABLE).read_text())
    wrapped = upstream | fallback
    need = required(functions, wrapped)
    hidden = patch_list(Path(patch_path).read_text())
    return {
        'required': need,
        'hidden': hidden,
        'not_hidden': sorted(set(need) - set(hidden)),
        'hidden_unnecessarily': sorted(set(hidden) - set(need)),
        'duplicates': sorted({name for name in hidden if hidden.count(name) > 1}),
        # The translator answers fallback procs without asking upstream, so a
        # proc in both tables would bypass the upstream wrapper.
        'fallback_shadows_upstream': sorted(fallback & upstream),
        'extensions_checked': len(functions),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--tree', required=True, help='prepared AOSP checkout at the translator pins')
    parser.add_argument('--patch', required=True, help='0010-egl-hide-untranslatable-gl-extensions.patch')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = check(args.tree, args.patch)
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f'[FAIL] GL extension coverage: {exc}', file=sys.stderr)
        return 2
    ok = not (result['not_hidden'] or result['hidden_unnecessarily'] or result['duplicates'] or
              result['fallback_shadows_upstream'])
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for name in result['not_hidden']:
            print(f"[FAIL] {name} has functions the translator cannot forward "
                  f"({', '.join(result['required'][name]) or 'companion'}); add it to patch 0010")
        for name in result['hidden_unnecessarily']:
            print(f'[FAIL] {name} is forwarded completely; remove it from patch 0010')
        for name in result['duplicates']:
            print(f'[FAIL] {name} is listed more than once in patch 0010')
        for name in result['fallback_shadows_upstream']:
            print(f'[FAIL] {name} is in both the upstream table and the Leptronator fallback '
                  'table; remove it from the fallback table')
        if ok:
            print(f"[PASS] Patch 0010 hides exactly the {len(result['hidden'])} extensions the "
                  f"translator cannot forward ({result['extensions_checked']} ANGLE extensions checked)")
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
