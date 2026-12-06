"""Storage buffers addressed by their device address: the rewrite the Android shader bundle makes for buffers above a device's storage buffer range
(nxnative/dm/android/tools/spv_sbuf_addr.py). The module is built as the translator emits a storage buffer (Ryujinx.Graphics.Shader GetStoragePointer)."""
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'nxnative/dm/android/tools'))
import spv_sbuf_addr as S

VOID, FN, U32, S32, ELEM, BLOCK, BLOCK_PTR, VAR, ELEM_PTR, C_MEMBER, C_ONE, C_ZERO, C_LEN, FN_PTR, IDX_VAR, C_FIVE, U64, C_U64_ZERO = range(1, 19)
MAIN, LABEL, IDX, P1, V, ADD, P2, OLD = range(19, 27)
WIDE, V4, INNER, OTHER = 80, 81, 82, 83
ATOMIC_I_ADD = 234
SC_FUNCTION = 7


def ins(opc, *rest):
    return [(len(rest) + 1) << 16 | opc, *rest]


def module(runtime=True, escape=False, elem=(), pointee=U32, offset=0, stride=4, nested=False, chain_pointee=None, readonly=False):
    """A compute shader reading, writing and adding atomically to one storage buffer at set 0, binding 1: its member holds `stride`-byte elements
    (readonly: it reads the buffer and writes nothing of it, as MIO's whole-pool mesh binds do)"""
    pointed = chain_pointee or pointee
    outer = [ins(S.OP_TYPE_RUNTIME_ARRAY, ELEM, INNER if nested else pointee)] if runtime else [ins(S.OP_TYPE_ARRAY, ELEM, pointee, C_LEN)]
    inner_type = [ins(S.OP_TYPE_ARRAY, INNER, pointee, C_LEN)] if nested else []
    inner_deco = [ins(S.OP_DECORATE, INNER, S.DEC_ARRAY_STRIDE, stride)] if nested else []
    second = [C_FIVE] if nested else []
    body = [ins(S.OP_FUNCTION, VOID, MAIN, 0, FN), ins(S.OP_LABEL, LABEL), ins(S.OP_VARIABLE, FN_PTR, IDX_VAR, SC_FUNCTION),
            ins(S.OP_LOAD, S32, IDX, IDX_VAR), ins(S.OP_ACCESS_CHAIN, ELEM_PTR, P1, VAR, C_MEMBER, IDX, *second), ins(S.OP_LOAD, pointed, V, P1)]
    if not readonly: body += [ins(S.OP_I_ADD, pointed, ADD, V, C_ONE), ins(S.OP_STORE, P1, ADD)]
    if escape: body.append(ins(S.OP_COPY_OBJECT, ELEM_PTR, 90, P1))   # the pointer escapes
    body += [ins(S.OP_ACCESS_CHAIN, ELEM_PTR, P2, VAR, C_MEMBER, C_FIVE, *second), ins(ATOMIC_I_ADD, pointed, OLD, P2, C_ONE, C_ZERO, C_ONE)] if not readonly \
        else [ins(S.OP_ACCESS_CHAIN, ELEM_PTR, P2, VAR, C_MEMBER, C_FIVE, *second), ins(S.OP_LOAD, pointed, OLD, P2)]
    body += [ins(S.OP_RETURN), ins(S.OP_FUNCTION_END)]
    code = [ins(S.OP_CAPABILITY, 1), ins(S.OP_MEMORY_MODEL, 0, 1),
            ins(S.OP_DECORATE, ELEM, S.DEC_ARRAY_STRIDE, stride * 64 if nested else stride), *inner_deco,
            ins(S.OP_MEMBER_DECORATE, BLOCK, 0, S.DEC_OFFSET, offset), ins(S.OP_DECORATE, BLOCK, S.DEC_BUFFER_BLOCK),
            ins(S.OP_DECORATE, VAR, S.DEC_DESCRIPTOR_SET, 0), ins(S.OP_DECORATE, VAR, S.DEC_BINDING, 1), ins(S.OP_DECORATE, VAR, S.DEC_NONWRITABLE),
            ins(S.OP_TYPE_VOID, VOID), ins(S.OP_TYPE_FUNCTION, FN, VOID), ins(S.OP_TYPE_INT, U32, 32, 0), ins(S.OP_TYPE_INT, S32, 32, 1),
            *elem, *inner_type, *outer, ins(S.OP_TYPE_STRUCT, BLOCK, ELEM), ins(S.OP_TYPE_STRUCT, OTHER, U32), ins(S.OP_TYPE_POINTER, BLOCK_PTR, S.SC_UNIFORM, BLOCK),
            ins(S.OP_VARIABLE, BLOCK_PTR, VAR, S.SC_UNIFORM),   # the translator sorts types and variables by id: types the pass may need come later
            ins(S.OP_TYPE_POINTER, ELEM_PTR, S.SC_UNIFORM, pointed), ins(S.OP_CONSTANT, S32, C_MEMBER, 0), ins(S.OP_CONSTANT, U32, C_ONE, 1),
            ins(S.OP_CONSTANT, U32, C_ZERO, 0), ins(S.OP_CONSTANT, U32, C_LEN, 64), ins(S.OP_TYPE_POINTER, FN_PTR, SC_FUNCTION, S32),
            ins(S.OP_CONSTANT, S32, C_FIVE, 5), ins(S.OP_TYPE_INT, U64, 64, 0), ins(S.OP_CONSTANT, U64, C_U64_ZERO, 0, 0)] + body
    return struct.pack('<5I', 0x07230203, 0x00010300, 0, 91, 0) + b''.join(struct.pack(f'<{len(x)}I', *x) for x in code)


class StorageBufferAddress(unittest.TestCase):
    def converted(self, data, want={(0, 1)}, min_bytes=0):
        out, done, wrote, why = S.lower(data, want, min_bytes)
        self.assertIsNone(why)
        self.assertEqual(done, {(0, 1)})
        self.assertEqual(wrote, {(0, 1)})   # the module stores and adds atomically through the buffer
        return S.Module(out)

    def test_the_module_becomes_a_physical_storage_buffer_module(self):
        m = self.converted(module())
        code = m.code
        caps = [i for i, x in enumerate(code) if S.op(x) == S.OP_CAPABILITY]
        self.assertEqual(sorted(x[1] for x in code if S.op(x) == S.OP_CAPABILITY), [1, 11, 5347])
        self.assertEqual(caps, list(range(caps[0], caps[-1] + 1)))   # the capabilities stay together, first
        self.assertEqual(S.op(code[caps[-1] + 1]), S.OP_EXTENSION)
        self.assertEqual(S.string(code[caps[-1] + 1][1:]), b'SPV_KHR_physical_storage_buffer')
        self.assertEqual(next(x for x in code if S.op(x) == S.OP_MEMORY_MODEL)[1:], [5348, 1])
        self.assertEqual((m.header[3], m.next_id), (m.next_id, m.next_id))   # the bound covers every id the pass added
        self.assertGreater(m.header[3], 26)

    def test_the_block_and_its_address(self):
        m = self.converted(module())
        code = m.code
        var = next(x for x in code if S.op(x) == S.OP_VARIABLE and x[2] == VAR)
        block = m.types[m.types[var[1]][3]]
        self.assertEqual(S.op(block), S.OP_TYPE_STRUCT)
        self.assertEqual(len(block), 6)   # four members
        self.assertTrue(all(S.op(m.types[t]) == S.OP_TYPE_INT and m.types[t][2:] == [64, 0] for t in block[2:]))
        self.assertIn(S.DEC_BLOCK, m.deco[block[1]])
        self.assertNotIn(S.DEC_BUFFER_BLOCK, m.deco[block[1]])
        self.assertEqual([m.member[block[1], k][S.DEC_OFFSET] for k in range(4)], [[0], [8], [16], [24]])
        self.assertEqual((m.deco[VAR][S.DEC_DESCRIPTOR_SET], m.deco[VAR][S.DEC_BINDING]), ([0], [1]))
        self.assertNotIn(S.DEC_NONWRITABLE, m.deco[VAR])
        self.assertEqual(m.types[var[1]][2:], [S.SC_UNIFORM, block[1]])
        # the variable now points to the block, and every type it needs is declared before it
        last_type = max(i for i, x in enumerate(code) if 19 <= S.op(x) <= 39)
        self.assertGreater(code.index(var), last_type)
        self.assertLess(m.first_function, len(code))

    def test_load_store_and_atomic_use_the_device_address(self):
        m = self.converted(module())
        body = m.code[m.first_function:]
        load = next(x for x in body if S.op(x) == S.OP_LOAD and x[2] == V)
        store = next(x for x in body if S.op(x) == S.OP_STORE and x[2] == ADD)
        atomic = next(x for x in body if S.op(x) == ATOMIC_I_ADD)
        # Aligned 4 on the load and the store: the mask word, then the literal alignment; the atomic keeps its scope, semantics and value
        self.assertEqual((len(load), load[4:]), (6, [2, 4]))
        self.assertEqual((len(store), store[3:]), (5, [2, 4]))
        self.assertEqual((len(atomic), atomic[4:]), (7, [C_ONE, C_ZERO, C_ONE]))
        for x, sink in ((load, 2), (store, 3), (atomic, 3)):
            pointer = m.defs[x[1] if S.op(x) == S.OP_STORE else x[3]]
            self.assertEqual(S.op(pointer), S.OP_CONVERT_U_TO_PTR)
            self.assertEqual(m.types[pointer[1]][2:], [S.SC_PHYSICAL, U32])
            chosen = m.defs[pointer[3]]
            self.assertEqual((S.op(chosen), m.types[chosen[1]][2:]), (S.OP_SELECT, [64, 0]))
            valid, address, elsewhere = (m.defs[i] for i in chosen[3:6])
            self.assertEqual((S.op(valid), S.op(m.types[valid[1]])), (S.OP_U_LESS_THAN_EQUAL, S.OP_TYPE_BOOL))
            end, size = m.defs[valid[3]], m.defs[valid[4]]
            self.assertEqual((S.op(end), m.const[end[4]][1], S.op(size)), (S.OP_I_ADD, 4, S.OP_LOAD))   # byte + 4 <= ...
            self.assertEqual(m.const[m.defs[size[3]][4]][1], 1)                                        # ... the block's second word
            self.assertEqual(S.op(address), S.OP_I_ADD)                                                # the block's first word + byte
            self.assertEqual(m.const[m.defs[m.defs[address[3]][3]][4]][1], 0)
            self.assertEqual((S.op(elsewhere), m.const[m.defs[elsewhere[3]][4]][1]), (S.OP_LOAD, sink))   # or the sink's word
        # every access chain into the buffer now reads one of its four words, and each is followed by its 64-bit load
        chains = [x for x in body if S.op(x) in (S.OP_ACCESS_CHAIN, S.OP_IN_BOUNDS_ACCESS_CHAIN)]
        self.assertEqual(len(chains), 9)
        members = []
        for x in chains:
            self.assertEqual((len(x), x[3]), (5, VAR))
            self.assertEqual(m.types[x[1]][2:], [S.SC_UNIFORM, U64])
            members.append(m.const[x[4]][1])
            nxt = body[body.index(x) + 1]
            self.assertEqual((S.op(nxt), nxt[3]), (S.OP_LOAD, x[2]))
        self.assertCountEqual(members, [0, 1, 2, 0, 1, 3, 0, 1, 3])

    def test_word_index_is_the_signed_index_zero_extended_times_four(self):
        m = self.converted(module())
        body = m.code[m.first_function:]
        load = next(x for x in body if S.op(x) == S.OP_LOAD and x[2] == V)
        end = m.defs[m.defs[m.defs[m.defs[load[3]][3]][3]][3]]   # convert → select → less → the end of the access
        self.assertEqual(m.const[end[4]][1], 4)                   # the access is one 32-bit word
        byte = m.defs[end[3]]                                      # the member's offset + the index * 4
        self.assertEqual(S.op(byte), S.OP_I_ADD)
        self.assertEqual(m.const[byte[3]][1], 0)
        shifted = m.defs[byte[4]]
        self.assertEqual(S.op(shifted), S.OP_SHIFT_LEFT_LOGICAL)
        self.assertEqual(m.const[shifted[4]][1], 2)
        wide = m.defs[shifted[3]]
        self.assertEqual((S.op(wide), m.types[wide[1]][2:]), (S.OP_U_CONVERT, [64, 0]))
        pattern = m.defs[wide[3]]
        self.assertEqual((S.op(pattern), pattern[3], m.types[pattern[1]][2:]), (S.OP_BITCAST, IDX, [32, 0]))
        atomic = next(x for x in body if S.op(x) == ATOMIC_I_ADD)
        address = m.defs[m.defs[m.defs[atomic[3]][3]][4]]   # convert → select → the first word + byte
        self.assertEqual((S.op(address), m.const[address[4]][1]), (S.OP_I_ADD, 20))   # member 5 of 4 bytes: a constant offset

    def test_an_index_into_a_fixed_array_counts_its_stride(self):
        m = self.converted(module(nested=True))
        body = m.code[m.first_function:]
        load = next(x for x in body if S.op(x) == S.OP_LOAD and x[2] == V)
        end = m.defs[m.defs[m.defs[m.defs[load[3]][3]][3]][3]]
        byte = m.defs[end[3]]                                    # (index * 256) + 5 * 4
        self.assertEqual((S.op(byte), m.const[byte[4]][1]), (S.OP_I_ADD, 20))   # the inner index 5, folded: 5 * 4
        first = m.defs[byte[3]]
        outer = m.defs[first[4]]
        self.assertEqual((S.op(first), S.op(outer), m.const[outer[4]][1], m.const[first[3]][1]),
                         (S.OP_I_ADD, S.OP_SHIFT_LEFT_LOGICAL, 8, 0))   # the member's offset + the outer index * 256

    def test_the_alignment_promise_follows_the_access(self):
        def aligned(elem, pointee, offset, stride):
            code = self.converted(module(elem=elem, pointee=pointee, offset=offset, stride=stride)).code
            body = code[next(i for i, x in enumerate(code) if S.op(x) == S.OP_FUNCTION):]
            load = next(x for x in body if S.op(x) == S.OP_LOAD and x[2] == V)
            return len(load), load[5] if len(load) > 5 else None
        self.assertEqual(aligned([ins(S.OP_TYPE_VECTOR, V4, U32, 4)], V4, 16, 16), (6, 4))   # a vector: the alignment of its component
        self.assertEqual(aligned([ins(S.OP_TYPE_INT, WIDE, 64, 0)], WIDE, 8, 8), (6, 8))
        # a 64-bit scalar at an offset that is a multiple of 4 only: no load of 64 bits is promised that alignment, so the pass loads two 32-bit halves
        m = self.converted(module(elem=[ins(S.OP_TYPE_INT, WIDE, 64, 0)], pointee=WIDE, offset=4, stride=4)); code = m.code
        body = code[next(i for i, x in enumerate(code) if S.op(x) == S.OP_FUNCTION):]
        halves = [x for x in body if S.op(x) == S.OP_LOAD and m.types[x[1]][2:] == [32, 0]]
        self.assertEqual([(len(x), x[4], x[5]) for x in halves], [(6, 2, 4)] * 2)   # each half: Aligned 4 (mask word, then the literal)
        whole = [x for x in body if S.op(x) == S.OP_LOAD and x[2] == V]
        self.assertEqual(len(whole), 0)
        self.assertEqual(S.op(next(x for x in body if len(x) > 2 and x[2] == V)), S.OP_I_ADD)   # the halves put together under the load's result id
        stores = [x for x in body if S.op(x) == S.OP_STORE and m.types[m.defs[x[2]][1]][2:] == [32, 0]]
        self.assertEqual(len(stores), 2)
        self.assertEqual([(len(x), x[3], x[4]) for x in stores], [(5, 2, 4)] * 2)
        self.assertEqual(aligned([ins(S.OP_TYPE_INT, WIDE, 8, 0)], WIDE, 0, 4), (6, 1))

    def test_an_access_without_a_promisable_alignment_keeps_the_descriptor(self):
        for elem, pointee, offset, stride in (
                ([ins(S.OP_TYPE_INT, WIDE, 32, 0)], WIDE, 2, 4),      # a 32-bit value at an offset that is a multiple of 2 only
                ([ins(S.OP_TYPE_VECTOR, V4, U64, 2)], V4, 4, 4)):       # a vector of 64-bit values at an offset that is a multiple of 4 only
            data = module(elem=elem, pointee=pointee, offset=offset, stride=stride)
            self.assertEqual(S.lower(data, {(0, 1)}), (data, set(), set(), 'a storage buffer access whose offset and strides cannot promise the alignment the Vulkan rules ask for'))

    def test_the_converted_module_keeps_the_spirv_layout(self):
        code = self.converted(module(nested=True, escape=False)).code

        def section(x):
            opc = S.op(x)
            if opc == S.OP_CAPABILITY: return 0
            if opc == S.OP_EXTENSION: return 1
            if opc == S.OP_MEMORY_MODEL: return 2
            if opc in (S.OP_DECORATE, S.OP_MEMBER_DECORATE): return 3
            if 19 <= opc <= 39 or opc in (S.OP_CONSTANT, S.OP_VARIABLE): return 4
            return 5

        first = next(i for i, x in enumerate(code) if S.op(x) == S.OP_FUNCTION)
        ranks = [section(x) for x in code[:first]]   # capabilities, extension, memory model, annotations, declarations
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual([S.op(x) for x in code[:5]], [S.OP_CAPABILITY, S.OP_CAPABILITY, S.OP_CAPABILITY, S.OP_EXTENSION, S.OP_MEMORY_MODEL])

    def test_pointer_escape_leaves_the_module_alone(self):
        data = module(escape=True)
        out, done, wrote, why = S.lower(data, {(0, 1)})
        self.assertEqual(out, data)
        self.assertEqual(done, set())
        self.assertIn(str(S.OP_COPY_OBJECT), why)

    def test_a_pointer_to_something_unmeasured_leaves_the_module_alone(self):
        data = module(chain_pointee=OTHER)   # the chain's pointer is typed as a struct the indices never reach
        out, done, wrote, why = S.lower(data, {(0, 1)})
        self.assertEqual((out, done), (data, set()))
        self.assertIn('not the indexed element', why)

    def test_small_buffers_keep_their_descriptor(self):
        data = module(runtime=False)
        self.assertEqual(S.lower(data, {(0, 1)}, S.ADRENO_RANGE), (data, set(), set(), None))
        self.assertEqual(S.Module(module()).extent(ELEM), None)
        self.assertEqual(S.Module(data).extent(BLOCK), 256)
        out, done, wrote, why = S.lower(module(), {(0, 1)}, S.ADRENO_RANGE)
        self.assertEqual((done, why), ({(0, 1)}, None))
        self.assertNotEqual(out, module())

    def test_other_bindings_and_sets(self):
        data = module()
        self.assertEqual(S.lower(data, {(0, 2)}), (data, set(), set(), None))
        self.assertEqual(S.lower(data, {(1, 1)}), (data, set(), set(), None))

    def test_a_read_only_buffer_is_not_reported_written(self):
        """A binding the module only reads: converted, and not among the written pairs, which the host's copy-back record asks per bind
        (a shader-wide answer recorded MIO's read-only whole-pool mesh binds of its writing computes, one 650 MB merge a frame)"""
        out, done, wrote, why = S.lower(module(readonly=True), {(0, 1)})
        self.assertEqual((done, wrote, why), ({(0, 1)}, set(), None))

    def test_a_converted_module_is_left_as_it_is(self):
        first = S.lower(module(), {(0, 1)})[0]
        self.assertEqual(S.lower(first, {(0, 1)}), (first, set(), set(), None))


@unittest.skipUnless(all(shutil.which(t) for t in ('glslc', 'spirv-val')), 'requires SPIR-V tools')
class StorageBufferAddressValidates(unittest.TestCase):
    def test_a_converted_module_validates_for_vulkan_1_2(self):
        source = b"""#version 450
layout(local_size_x=1) in;
layout(set=0, binding=0, std430) buffer Data { uint a[]; } d;
void main() { d.a[gl_LocalInvocationID.x] = d.a[1] + 1u; }
"""
        raw = subprocess.check_output(['glslc', '-fshader-stage=compute', '--target-env=vulkan1.1', '-', '-o', '-'], input=source)
        words = list(struct.unpack(f'<{len(raw) // 4}I', raw))
        i = 5
        while i < len(words):   # the translator's form: the buffer is a BufferBlock in the Uniform storage class
            n, code = words[i] >> 16, words[i] & 0xffff
            if code == S.OP_TYPE_POINTER and words[i + 2] == 12: words[i + 2] = S.SC_UNIFORM
            if code == S.OP_VARIABLE and words[i + 3] == 12: words[i + 3] = S.SC_UNIFORM
            if code == S.OP_DECORATE and words[i + 2] == S.DEC_BLOCK: words[i + 2] = S.DEC_BUFFER_BLOCK
            i += n
        out, done, wrote, why = S.lower(struct.pack(f'<{len(words)}I', *words), {(0, 0)})
        self.assertEqual((done, why), ({(0, 0)}, None))
        subprocess.run(['spirv-val', '--target-env', 'vulkan1.2', '-'], input=out, check=True)


if __name__ == '__main__':
    unittest.main()
