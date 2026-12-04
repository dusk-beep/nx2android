"""The shader bundle builder's use of spv_sbuf_addr (the profile key android_sbuf_addr, nxnative/dm/games/README.md): which storage buffers a port
converts, what the bundle's reflection then tells the host, and what a shader that keeps its descriptors reports"""
import ast
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'nxnative/dm/android/tools'
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT))
from tests.test_spv_sbuf_addr import module


def game(mode):
    """The profile as the builder reads it: the row's value, else the default"""
    return SimpleNamespace(get=lambda key, default=None: mode if key == 'android_sbuf_addr' else default)


def binding(kind, type_, set_, number, **more):
    """A classified binding, as classify() makes it: the SPIR-V binding's fields and the kind's"""
    e = dict(name=f'x_s{number}', type=type_, set=set_, binding=number, count=0, kind=kind, rw=False)
    e.update(more)
    return e


def builder(functions, mode):
    """The builder's functions `functions` and its kind, descriptor and sampler tables, read from shader_vk.py, in a namespace of stand-ins"""
    source = TOOLS / 'shader_vk.py'; tree = ast.parse(source.read_text()); nodes = []
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name in functions: nodes.append(n); continue
        if not isinstance(n, ast.Assign): continue
        names = [t.id for t in (n.targets[0].elts if isinstance(n.targets[0], ast.Tuple) else n.targets) if isinstance(t, ast.Name)]
        if names and names[0] in ('KIND', 'DESC', 'SAMP_NONE'): nodes.append(n)
    env = dict(struct=struct, os=os, GAME=game(mode), STAGES={'cs': 5})
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), env)
    return env


def memory_model(spv):
    """The OpMemoryModel operands of a module"""
    w = struct.unpack(f'<{len(spv) // 4}I', spv); i = 5
    while i < len(w):
        if w[i] & 0xffff == 14: return w[i + 1], w[i + 2]
        i += w[i] >> 16
    return None


def reflection_record(blob, which):
    """One binding of a binary reflection (dm/android/gfx_vk.h dmsv_refl): kind, desc, dim, flags, binding, count, reg, samp, fmt, off, samp_arg"""
    return struct.unpack_from('<BBBBHHhBBii', blob, 20 + 20 * which)


class StorageBufferAddressInTheBundle(unittest.TestCase):
    def setUp(self):
        self.convert = builder(('sbuf_addr',), 'on')['sbuf_addr']
        self.cbuf = binding('cbuf', 'ubo', 0, 0, reg=0)
        self.sbuf = binding('sbuf', 'ssbo', 0, 1, rw=True, reg=3)
        self.tex = binding('tex', 'sampled', 0, 2, dim=1)
        self.cl = [self.cbuf, self.sbuf, self.tex]

    def test_on_converts_every_storage_buffer(self):
        spv, cl, why = self.convert(module(), self.cl, 'on', 'cs')
        self.assertIsNone(why)
        self.assertIs(cl, self.cl)
        # the host still finds the game's buffer by the kind, the binding and the register; the descriptor it binds is the address block
        self.assertEqual((self.sbuf['kind'], self.sbuf['type'], self.sbuf['addr']), ('sbuf', 'ubo', True))
        self.assertEqual((self.sbuf['binding'], self.sbuf['rw'], self.sbuf['reg']), (1, True, 3))
        self.assertNotIn('addr', self.cbuf); self.assertNotIn('addr', self.tex)
        self.assertEqual((self.cbuf['type'], self.tex['type']), ('ubo', 'sampled'))
        self.assertEqual(memory_model(spv), (5348, 1))   # PhysicalStorageBuffer64, GLSL450

    def test_a_read_only_converted_bind_is_reported_read_only(self):
        """A converted bind the module never stores through: its written flag (4) says read-only -- the rewrite's own answer, which the
        host's copy-back record asks per bind (the game's reflection said written, MIO's read-only whole-pool mesh binds of writing computes
        were recorded, and one 650 MB merge a frame held the game to one frame a second)"""
        ro = binding('sbuf', 'ssbo', 0, 1, rw=True, reg=3)   # the game's own translated reflection says written...
        cl = [self.cbuf, ro, self.tex]
        spv, cl, why = self.convert(module(readonly=True), cl, 'on', 'cs')
        self.assertIsNone(why)
        self.assertEqual((ro['addr'], ro['rw']), (True, False))   # ...the module it became stores nothing through it

    def test_large_leaves_a_small_declared_buffer_its_descriptor(self):
        small = module(runtime=False)   # an array of 64 elements of 4 bytes
        spv, cl, why = self.convert(small, self.cl, 'large', 'cs')
        self.assertEqual(spv, small)
        self.assertIsNone(why)
        self.assertEqual((self.sbuf['type'], 'addr' in self.sbuf), ('ssbo', False))
        self.assertEqual(memory_model(spv), (0, 1))

    def test_large_converts_a_buffer_the_game_sizes_at_run_time(self):
        spv, cl, why = self.convert(module(runtime=True), self.cl, 'large', 'cs')
        self.assertIsNone(why)
        self.assertTrue(self.sbuf['addr'])
        self.assertEqual(self.sbuf['type'], 'ubo')

    def test_a_shader_the_pass_cannot_rewrite_keeps_its_descriptors(self):
        kept = module(escape=True)   # the buffer's pointer escapes
        spv, cl, why = self.convert(kept, self.cl, 'on', 'cs')
        self.assertEqual(spv, kept)
        self.assertEqual((self.sbuf['type'], 'addr' in self.sbuf), ('ssbo', False))
        self.assertIn('does not rewrite', why)

    def test_a_geometry_shader_keeps_its_descriptors(self):
        spv, cl, why = self.convert(module(), self.cl, 'on', 'gs')
        self.assertEqual(memory_model(spv), (0, 1))
        self.assertEqual((self.sbuf['type'], 'addr' in self.sbuf), ('ssbo', False))
        self.assertIn('geometry shader', why)

    def test_a_binding_the_module_does_not_have_is_left_alone(self):
        elsewhere = binding('sbuf', 'ssbo', 0, 5)
        spv, cl, why = self.convert(module(), [elsewhere], 'on', 'cs')
        self.assertEqual((spv, why), (module(), None))
        self.assertNotIn('addr', elsewhere)

    def test_the_reflection_tells_the_host_how_to_bind_it(self):
        refl = builder(('sbuf_addr', 'refl_bin'), 'on')['refl_bin']
        before = reflection_record(refl(list(self.cl), b'', [8, 4, 1]), 1)
        self.convert(module(), self.cl, 'on', 'cs')
        blob = refl(self.cl, b'', [8, 4, 1])
        self.assertEqual(struct.unpack_from('<5I', blob), (3, 0, 8, 4, 1))
        # kind sbuf (4), descriptor uniform buffer (0) instead of storage buffer (1), written (4) and by device address (16)
        self.assertEqual(before[:5], (4, 1, 255, 4, 1))
        self.assertEqual(reflection_record(blob, 1)[:5], (4, 0, 255, 4 | 16, 1))
        self.assertEqual(reflection_record(blob, 0)[:4], (1, 0, 255, 0))   # the constant buffer
        self.assertEqual(reflection_record(blob, 2)[:4], (7, 2, 1, 0))     # the texture

    def end_of_the_build(self, mode):
        """_final_one as the port runs it for a compute shader with one written storage buffer: (the reflection, the module file's name)"""
        tmp = tempfile.TemporaryDirectory(prefix='nx2a_sbuf_addr_'); self.addCleanup(tmp.cleanup)
        same = lambda spv: spv
        env = builder(('_final_init', '_final_one', 'sbuf_addr', 'refl_bin'), mode)
        env.update(
            shader_products=SimpleNamespace(output=lambda w, k, stage: (module(), {}), validate_bindings=lambda binds, res: None),
            spv_precise=SimpleNamespace(lower=same), spv_half=SimpleNamespace(lower=same), spv_texture_offsets=SimpleNamespace(lower=same),
            spirv_bindings=lambda spv: ([dict(name='x_s0', type='ssbo', set=0, binding=1, count=0)], [2, 1, 1], {1: [0, 0, 0], 3: [0, 0, 0]}),
            classify=lambda stage, b, res: dict(b, kind='sbuf', rw=True, reg=0))
        env['_final_init'](tmp.name)
        key16, got, err = env['_final_one'](('k1', 'cs', b'', 7, None, None, None, None))
        self.assertIsNone(err)
        st, k, cl, refl, path, why = got
        self.assertEqual((st, k), ('cs', 'k1'))
        return why, reflection_record(refl, 0), os.path.relpath(path, tmp.name)

    def test_the_end_of_the_build_applies_the_profile_key(self):
        why, record, name = self.end_of_the_build('on')
        self.assertIsNone(why)
        self.assertEqual(record[:5], (4, 0, 255, 4 | 16, 1))
        self.assertEqual(name, 'k1.bundle.spv')   # the module changed: the bundle reads the adjusted file

    def test_without_the_profile_key_the_module_is_the_translator_s(self):
        why, record, name = self.end_of_the_build('off')
        self.assertIsNone(why)
        self.assertEqual(record[:5], (4, 1, 255, 4, 1))
        self.assertEqual(name, 'k1.spv')


if __name__ == '__main__':
    unittest.main()
