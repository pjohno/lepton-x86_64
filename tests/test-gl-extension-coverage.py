#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""gl_extension_coverage.py against small synthetic trees; no AOSP checkout."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'image-14/leptronator/gl_extension_coverage.py'
PATCH = ROOT / 'image-14/patches/0010-egl-hide-untranslatable-gl-extensions.patch'
spec = importlib.util.spec_from_file_location('gl_extension_coverage', SCRIPT)
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)

HEADER = '''
// GL_ANGLE_logic_op
ANGLE_EXPORT void GL_APIENTRY GL_LogicOpANGLE(GLenum opcode);

// GL_ANGLE_multi_draw
ANGLE_EXPORT void GL_APIENTRY GL_MultiDrawArraysANGLE(GLenum mode, const GLint *firsts);

// GL_ANGLE_base_vertex_base_instance
ANGLE_EXPORT void GL_APIENTRY GL_DrawArraysInstancedBaseInstanceANGLE(GLenum mode);

// GL_EXT_disjoint_timer_query
ANGLE_EXPORT void GL_APIENTRY GL_BeginQueryEXT(GLenum target, GLuint id);
ANGLE_EXPORT void GL_APIENTRY GL_GetInteger64vEXT(GLenum pname, GLint64 *data);
'''
REGISTRY = '''<registry><extensions>
<extension name="GL_ANGLE_multi_draw"><require>
  <command name="glMultiDrawElementsANGLE"/></require></extension>
<extension name="GL_ANGLE_robust_fragment_shader_output"/>
</extensions></registry>'''
UPSTREAM = '''
{"glBeginQueryEXT", GetTrampolineFunc<void(uint32_t, uint32_t)>(),[](GuestAddr pc) {}},
{"glGetInteger64vEXT", nullptr, nullptr},
{"glLogicOpANGLE", nullptr, nullptr},
'''
FALLBACK = '''
const AngleProc kAngleProcs[] = {
    {"glMultiDrawArraysANGLE", WrapAs<void (*)(GLenum_t, const void*)>},
    {"glMultiDrawElementsANGLE", WrapAs<void (*)(GLenum_t, const void*)>},
%s
};
'''


def patch(names):
    body = ''.join(f'+        "{name}",\n' for name in names)
    return ('+constexpr const char* kUntranslatableGlExtensions[] = {\n' + body + '+};\n')


class CoverageTests(unittest.TestCase):
    def run_check(self, hidden, fallback_extra=''):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp)
            for relative, text in ((coverage.ANGLE_HEADER, HEADER),
                                   (coverage.ANGLE_REGISTRY, REGISTRY),
                                   (coverage.UPSTREAM_TABLE, UPSTREAM),
                                   (coverage.FALLBACK_TABLE, FALLBACK % fallback_extra)):
                (tree / relative).parent.mkdir(parents=True, exist_ok=True)
                (tree / relative).write_text(text)
            (tree / 'p.patch').write_text(patch(hidden))
            return coverage.check(tree, tree / 'p.patch')

    def test_exact_list_passes(self):
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance',
                                 'GL_ANGLE_base_vertex_base_instance_shader_builtin',
                                 'GL_ANGLE_logic_op', 'GL_EXT_disjoint_timer_query'])
        self.assertEqual(result['not_hidden'], [])
        self.assertEqual(result['hidden_unnecessarily'], [])

    def test_missing_function_requires_hiding(self):
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance',
                                 'GL_ANGLE_base_vertex_base_instance_shader_builtin',
                                 'GL_ANGLE_logic_op'])
        self.assertEqual(result['not_hidden'], ['GL_EXT_disjoint_timer_query'])
        self.assertEqual(result['required']['GL_EXT_disjoint_timer_query'], ['glGetInteger64vEXT'])

    def test_fallback_wrapper_lets_extension_show(self):
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance',
                                 'GL_ANGLE_base_vertex_base_instance_shader_builtin',
                                 'GL_ANGLE_logic_op'],
                                '    {"glGetInteger64vEXT", WrapAs<void (*)(GLenum_t, void*)>},')
        self.assertEqual(result['not_hidden'], [])

    def test_forwarded_extension_must_not_be_hidden(self):
        # GL_ANGLE_multi_draw: header and registry functions are all wrapped.
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance',
                                 'GL_ANGLE_base_vertex_base_instance_shader_builtin',
                                 'GL_ANGLE_logic_op', 'GL_EXT_disjoint_timer_query',
                                 'GL_ANGLE_multi_draw'])
        self.assertEqual(result['hidden_unnecessarily'], ['GL_ANGLE_multi_draw'])

    def test_companion_follows_parent(self):
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance', 'GL_ANGLE_logic_op',
                                 'GL_EXT_disjoint_timer_query'])
        self.assertEqual(result['not_hidden'], ['GL_ANGLE_base_vertex_base_instance_shader_builtin'])

    def test_function_less_extension_is_never_required(self):
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance',
                                 'GL_ANGLE_base_vertex_base_instance_shader_builtin',
                                 'GL_ANGLE_logic_op', 'GL_EXT_disjoint_timer_query',
                                 'GL_ANGLE_robust_fragment_shader_output'])
        self.assertEqual(result['hidden_unnecessarily'], ['GL_ANGLE_robust_fragment_shader_output'])

    def test_fallback_must_not_shadow_upstream(self):
        result = self.run_check(['GL_ANGLE_base_vertex_base_instance',
                                 'GL_ANGLE_base_vertex_base_instance_shader_builtin',
                                 'GL_ANGLE_logic_op', 'GL_EXT_disjoint_timer_query'],
                                '    {"glBeginQueryEXT", WrapAs<void (*)(GLenum_t, GLuint_t)>},')
        self.assertEqual(result['fallback_shadows_upstream'], ['glBeginQueryEXT'])

    def test_repository_patch_parses(self):
        names = coverage.patch_list(PATCH.read_text())
        self.assertGreater(len(names), 0)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(name.startswith('GL_') for name in names))
        for companion, parent in coverage.COMPANIONS.items():
            self.assertEqual(companion in names, parent in names)


if __name__ == '__main__':
    unittest.main()
