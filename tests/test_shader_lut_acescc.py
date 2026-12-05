"""shader_vk.py unity_acescc_lut: the repair of Unity Post Processing v1's ACEScc LUT generator (Outer Wilds, seedds/nxnative 3736ce6).

Only a pixel shader payload that matches the shipped one byte for byte (4304 bytes from the SPH, sha256 4beffc02...) gets its seven instruction
words; any other payload comes back as it went in. The game's shader is not in the repository, so the matching case runs on a synthetic payload with
a hash that answers the expected digest, and the seven words are decoded with the translator's own instruction table and field layouts
(nxnative/dm/third_party/ryujinx: MOV32I, FFMA with an immediate, FSETP with an immediate).
"""
import ast
import hashlib
import os
import re
import struct
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'nxnative/dm/android/tools/shader_vk.py'
TABLE = ROOT / 'nxnative/dm/third_party/ryujinx/src/Ryujinx.Graphics.Shader/Decoders/InstTable.cs'
KEY = '1336ea8a75a3b653'   # the game's LUT generator (shader_map.tsv: ps_data.bin, Hidden/Post FX/Lut Generator)

WORDS = (   # (offset from the SPH, word): (the table entry's emit, the instruction's predicate, its operands) as the comment beside it says
    (0x148, 0x010378000007F0FE, ('Mov32i', 'PT', 'R254', 2.0 ** -16)),                 # MOV32I R254, 2^-16
    (0x248, 0x32807F3F00070402, ('FfmaI', 'PT', 'R2', 'R4', 0.5, 'R254')),            # FFMA R2, R4, 0.5, R254
    (0x260, 0x36B103B800070407, ('FsetpI', 'PT', 'LT.AND', 'P0', 'PT', 'R4', 2.0 ** -15)),   # FSETP.LT.AND P0, PT, R4, 2^-15, PT
    (0x278, 0x32807F3F00070503, ('FfmaI', 'PT', 'R3', 'R5', 0.5, 'R254')),            # FFMA R3, R5, 0.5, R254
    (0x280, 0x36B103B80007050F, ('FsetpI', 'PT', 'LT.AND', 'P1', 'PT', 'R5', 2.0 ** -15)),   # FSETP.LT.AND P1, PT, R5, 2^-15, PT
    (0x2F8, 0x32807F3F00070503, ('FfmaI', 'PT', 'R3', 'R5', 0.5, 'R254')),            # FFMA R3, R5, 0.5, R254
    (0x348, 0x36B103B800070507, ('FsetpI', 'PT', 'LT.AND', 'P0', 'PT', 'R5', 2.0 ** -15)),   # FSETP.LT.AND P0, PT, R5, 2^-15, PT
)
FCOMP = {0: 'F', 1: 'LT', 2: 'EQ', 3: 'LE', 4: 'GT', 5: 'NE', 6: 'GE'}
BOP = {0: 'AND', 1: 'OR', 2: 'XOR', 3: 'ANDN'}


def load(hashlib_module=hashlib, with_job_for=False):
    """unity_acescc_lut (and job_for with its helpers stubbed) from shader_vk.py's source: importing the module runs the command-line exporter"""
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    names = ('unity_acescc_lut', 'job_for') if with_job_for else ('unity_acescc_lut',)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    env = {'struct': struct, 'os': os, 'hashlib': hashlib_module, 'vertex_ab': lambda key, code, ctl: None, 'xfb_layout': lambda key, ctl: None,
           'FACTS': {}, 'SB_ALIGN': 256, 'SUBGROUP': 128, 'GATHER_BIAS': 8}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), 'exec'), env)
    return env


def digest():
    """the digest the function matches, read from its source"""
    return re.search(r"hexdigest\(\) != '([0-9a-f]{64})'", SOURCE.read_text(encoding='utf-8')).group(1)


class MatchingHash:
    """hashlib for the test: every payload hashes to the digest the function waits for"""
    class _Digest:
        def hexdigest(self): return digest()
    sha256 = staticmethod(lambda data: MatchingHash._Digest())


def payload():
    return bytes((i * 7 + 3) & 0xff for i in range(4304))   # no zero bytes: a word left in place would show


def f32(bits):
    return struct.unpack('<f', struct.pack('<I', bits & 0xffffffff))[0]


def table():
    out = []
    for line in TABLE.read_text(encoding='utf-8').splitlines():
        m = re.search(r'Add\("([01x]+)",\s*InstName\.(\w+),\s*InstEmit\.(\w+)', line)
        if m: out.append(m.groups())
    return out


def decode(word, table_):
    """(the entry the translator's InstTable.cs picks, the instruction's predicate, its operands) by InstDecoders.cs's field layouts"""
    pattern, _, emit = next(p for p in table_ if all(c == 'x' or int(c) == (word >> (63 - i)) & 1 for i, c in enumerate(p[0])))
    pred = ('!' if word >> 19 & 1 else '') + ('PT' if word >> 16 & 7 == 7 else f'P{word >> 16 & 7}')
    sp = ('!' if word >> 42 & 1 else '') + ('PT' if word >> 39 & 7 == 7 else f'P{word >> 39 & 7}')
    if emit == 'Mov32i': ops = (f'R{word & 0xff}', f32(word >> 20))
    else:
        imm20 = ((word >> 37) & 0x80000) | ((word >> 20) & 0x7ffff)   # InstEmitHelper.Imm20ToFloat: the top 20 bits of an f32
        if emit == 'FfmaI': ops = (f'R{word & 0xff}', f'R{word >> 8 & 0xff}', f32(imm20 << 12), f'R{word >> 39 & 0xff}')
        elif emit == 'FsetpI': ops = (f'{FCOMP[word >> 48 & 0xf]}.{BOP[word >> 45 & 3]}', f'P{word >> 3 & 7}', sp, f'R{word >> 8 & 0xff}', f32(imm20 << 12))
        else: ops = ()
    return (emit, pred) + ops


class AcesccLut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real = load()
        cls.matching = load(MatchingHash, with_job_for=True)

    def test_other_payloads_are_left_alone(self):
        f = self.real['unity_acescc_lut']
        for code in (b'', bytes(4303), payload(), bytes(4305), payload()[:-1] + bytes([payload()[-1] ^ 1])):   # the last two have the length; none the bytes
            self.assertIs(f(code), code)

    def test_the_matching_payload_gets_exactly_the_seven_words(self):
        code = payload(); out = self.matching['unity_acescc_lut'](code)
        self.assertIsInstance(out, bytes); self.assertEqual(len(out), len(code))
        expect = bytearray(code)
        for offset, word, _ in WORDS: struct.pack_into('<Q', expect, offset, word)
        self.assertEqual(out, bytes(expect))
        self.assertEqual(code, payload())   # the input is not changed in place

    def test_the_words_are_what_the_comment_says(self):
        t = table()
        for offset, word, want in WORDS:
            self.assertEqual(decode(word, t), want, f'{word:#018x}')
            self.assertEqual((offset - 0x50) % 8, 0)   # an instruction slot: the code after the SPH (0x50 bytes) is a row of 8-byte words
        # RRO.EX2 R5, R5, the instruction whose slot the first word takes (InstEmitMultifunction.cs EmitRro: a copy of its source), is an instruction of that table too
        rro = 0x5C900800007F0505 | (5 << 20)
        self.assertEqual(decode(rro, t)[0], 'RroR')

    def test_job_for_repairs_pixel_shaders_only_after_the_strip(self):
        job_for = self.matching['job_for']; code = payload()
        ctl = bytearray(0x880); ctl[:4] = bytes.fromhex('34127698'); struct.pack_into('<2I', ctl, 0x700, 0, 0)   # no c1 segment
        rec = b'BTCDBTCD' + bytes(0x30) + bytes.fromhex('78563412') + bytes(0x2c) + code + bytes(ctl)            # the code area: the 0x30 header, then the SPH
        with tempfile.TemporaryDirectory() as w:
            for stage in ('ps', 'vs', 'cs'):
                job, c1 = job_for(KEY, stage, rec, w)
                self.assertEqual(c1, b'')
                with open(os.path.join(w, KEY + '.bin'), 'rb') as f: got = f.read()
                if stage == 'ps': self.assertEqual(got, self.matching['unity_acescc_lut'](code))   # the SPH first, repaired
                elif stage == 'vs': self.assertEqual(got, code)                                   # stripped, not repaired
                else: self.assertEqual(got, bytes.fromhex('78563412') + bytes(0x2c) + code)       # compute keeps its 0x30 header


if __name__ == '__main__':
    unittest.main()
