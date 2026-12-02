"""The rewriter's two patch areas (nxnative/dm/tools/patch_nso.py TWO): a text longer than a b reaches (128 MB; GRIME II 1.3.19000's main fails with one area) gets its patch
area before the base for the sites under SPLIT and a second one after the image, and where neither area reaches a site, its branches go through hops in function alignment padding.
The script's layout, area, hop and output lines are executed over small stand-ins, as the other rewriter tests do; the whole rewriter over synthetic 150 MB modules runs with
DM_REWRITE_FULL=1 (about two minutes a module). No game files needed."""
import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / 'nxnative/dm/tools'))
import csrc  # noqa: E402
import nso_asm  # noqa: E402
import rewrite_two_areas_fixture as fx  # noqa: E402

TOOL = 'nxnative/dm/tools/patch_nso.py'
SRC = csrc.read(TOOL)
MB = 1 << 20
RO, DATA = 0x4000, 0x20000   # a module's ro and data segments in the layout tests


def pattern(n): return bytes(i % 251 + 1 for i in range(n))   # the bytes of a patch area in the output tests (no run of zeros)


def layout(text, bss, front=None):
    """The script's layout over a module of this text / ro / data / bss size (and DM_PATCH_FRONT = front, as the rerun sets it): its names"""
    segs = [(0x100, 0, text), (0x100 + text, text, RO), (0x100 + text + RO, text + RO, DATA)]
    ns = {'segs': segs, 'bss': bss, 'os': os, 'd': bytes(0x100 + text + RO + DATA), 'csz': (text, RO, DATA), 'flags': 0}
    env = {k: v for k, v in os.environ.items() if k != 'DM_PATCH_FRONT'}
    if front: env['DM_PATCH_FRONT'] = front
    with mock.patch.dict(os.environ, env, clear=True):
        exec(csrc.between(SRC, 'NEAR_PATCH_OFF = ', '\n# ---- Registered patches', TOOL), ns)
    return ns


class Layout(unittest.TestCase):
    def test_small_and_far_modules_keep_one_patch_area(self):
        ns = layout(2 * MB, MB)   # 2 MB of text, 1 MB of bss: the patch area after the image (bss included)
        self.assertEqual((ns['FAR'], ns['BIG_TEXT'], ns['TWO'], ns['BACK_OFF'], ns['SPLIT']), (False, False, False, 0, None))
        self.assertEqual((ns['KEY_PAGE_OFF'], ns['PATCH_OFF']), (0x324000, 0x330000))
        ns = layout(100 * MB, 20 * MB)   # 100 MB of text (Monster Hunter Rise's 125.3 MB sits the same way): the patch area in the gap before the base
        self.assertEqual((ns['FAR'], ns['BIG_TEXT'], ns['TWO'], ns['GAP']), (True, True, False, False))
        self.assertEqual((ns['FRONT'], ns['PATCH_OFF'], ns['BACK_OFF']), (0x1BF0000, -0x1BF0000, 0))   # 127.94 MB - 100 MB, rounded to 64 KB
        self.assertEqual((ns['FILE_IMAGE_LEN'], ns['KEY_PAGE_OFF']), (0x6424000, 0x7824000))
        ns = layout(0x7FE0000, MB)   # 127.875 MB: the smallest gap the one area takes (64 KB)
        self.assertEqual((ns['TWO'], ns['FRONT'], ns['PATCH_OFF']), (False, 0x10000, -0x10000))
        ns = layout(0x7FF0000, MB)   # 127.9375 MB: from here on there is no gap before the base
        self.assertTrue(ns['TWO'])

    def test_a_text_longer_than_a_b_reaches_gets_two_areas(self):
        ns = layout(150 * MB, MB)
        self.assertEqual((ns['TWO'], ns['GAP'], ns['BACK_MIN']), (True, False, 0x1830000))   # BACK_MIN: the image's end + 64 KB, less the reach, plus the margin
        self.assertEqual((ns['FRONT'], ns['PATCH_OFF'], ns['SPLIT']), (0x1000000, -0x1000000, 0x6F00000))   # the front area 16 MB before the base takes the sites under 111 MB: the back area reaches them no better
        self.assertEqual((ns['FILE_IMAGE_LEN'], ns['KEY_PAGE_OFF'], ns['BACK_OFF']), (0x9624000, 0x9724000, 0x9730000))   # the back area: the key page's end rounded up to 64 KB
        self.assertEqual(ns['BACK_OFF'] - 0x8000000 + 0x100000, ns['BACK_MIN'])   # the layout's own check: BACK_OFF and BACK_MIN agree

    def test_a_large_bss_shrinks_the_front_area_so_the_back_area_reaches_its_sites(self):
        ns = layout(130 * MB, 110 * MB)   # the image ends at 240 MB: the back area reaches no site below 113.2 MB
        self.assertEqual((ns['GAP'], ns['BACK_MIN']), (False, 0x7130000))
        self.assertEqual((ns['FRONT'], ns['PATCH_OFF'], ns['SPLIT']), (0xDD0000, -0xDD0000, 0x7130000))   # the front area: what keeps its start within the reach of BACK_MIN

    def test_a_back_area_out_of_every_area_s_reach_is_the_gap_case(self):
        ns = layout(150 * MB, 120 * MB)   # the image ends at 270 MB: the back area is 143.2 MB above the lowest site it would take
        self.assertEqual((ns['GAP'], ns['BACK_MIN']), (True, 0x8F30000))
        self.assertEqual((ns['FRONT'], ns['SPLIT']), (0x1000000, 0x6F00000))   # before "The gap's sites are split" balances it
        self.assertEqual(ns['BACK_OFF'], 0x10E30000)

    def test_the_rerun_with_a_patch_area_too_big_for_the_gap_splits_too(self):
        """The first pass of a 100 MB text tries the 28.9 MB gap; a patch area that does not fit makes the rewriter run again with its size (DM_PATCH_FRONT), and a front area
        that size no longer reaches the text's end from its start: two areas then"""
        ns = layout(100 * MB, 20 * MB, '0x1000000')
        self.assertEqual((ns['TWO'], ns['BACK_OFF']), (False, 0))   # 1 MB more: the area's start still reaches the text's end
        ns = layout(100 * MB, 20 * MB, '0x2000000')
        self.assertEqual((ns['TWO'], ns['FRONT'], ns['PATCH_OFF']), (True, 0x2000000, -0x2000000))
        self.assertEqual((ns['SPLIT'], ns['BACK_OFF']), (0x5F00000, 0x7830000))   # the sites under 95 MB go to the front area


class Areas(unittest.TestCase):
    def load(self, two, split=0x6F00000):
        ns = {'struct': struct, 'PATCH_OFF': -0x1000000, 'BACK_OFF': 0x9730000, 'TWO': two, 'SPLIT': split}
        exec(csrc.between(SRC, 'patch = bytearray(); fix = []; gates = []; stats = {}', "\n# Where a thread's slots are", TOOL), ns)
        return ns

    def test_emit_goes_into_the_area_of_the_site_it_serves(self):
        ns = self.load(True)
        ns['use_area'](0); ns['emit'](0xD503201F); ns['emit'](0x14000000, 'plain')
        self.assertEqual((ns['here'](), bytes(ns['patch']), len(ns['patch_back']), ns['fix']), (-0x1000000 + 8, bytes.fromhex('1f2003d500000014'), 0, [(4, 'plain')]))
        ns['use_area'](ns['SPLIT']); ns['emit'](0xD65F03C0)
        self.assertEqual((ns['here'](), bytes(ns['patch_back']), len(ns['patch_front'])), (0x9730004, bytes.fromhex('c0035fd6'), 8))
        ns['use_area'](ns['SPLIT'] - 4); self.assertEqual(ns['here'](), -0x1000000 + 8)   # back to the front area, where it left off
        self.assertIs(ns['patch'], ns['patch_front'])

    def test_without_two_areas_everything_goes_before_the_base(self):
        ns = self.load(False, None)
        ns['use_area'](0x8BE4800); ns['emit'](0xD65F03C0)
        self.assertEqual((ns['here'](), len(ns['patch_back'])), (-0x1000000 + 4, 0))


class Hops(unittest.TestCase):
    """hop_holes / reach_via / BX over a small text with a shrunk reach (REACH is looked up at every call)"""

    def load(self, text, starts, two=True):
        ns = {'struct': struct, 'TWO': two, 'IMG': bytearray(text), 'ORIG_TEXT': bytes(text), 'DATA_BLOCKS': [], 'starts': starts, 'B': nso_asm.B, 'stats': {}}
        ns['stat'] = lambda k: ns['stats'].__setitem__(k, ns['stats'].get(k, 0) + 1)
        exec(csrc.between(SRC, 'import bisect\nREACH = ', '\n# Take the instruction table per function', TOOL), ns)
        ns['REACH'] = 0x100
        return ns

    def text(self, *tails):
        """functions of 64 bytes, each 16-byte aligned (an unwind entry starts at each); a tail is a function's last words"""
        words = [fx.NOP] * 16 * len(tails)
        for i, tail in enumerate(tails):
            for k, w in enumerate(tail): words[(i + 1) * 16 - len(tail) + k] = w
        return struct.pack('<' + 'I' * len(words), *words), [i * 64 for i in range(len(tails))] + [len(tails) * 64]

    def test_the_padding_words_before_a_function_are_the_holes(self):
        text, starts = self.text([fx.RET, fx.NOP, fx.NOP, fx.NOP],          # ret + 3 nops before a start aligned to 64: three holes
                                 [fx.RET, fx.NOP, fx.NOP, fx.NOP, fx.NOP],  # ret + 4 nops before a start aligned to 128: four holes
                                 [0x91000400, fx.NOP, fx.NOP, fx.NOP],      # after an add, which ends no path: none
                                 [fx.RET, fx.NOP, 0, fx.NOP],               # ret + nop + zero + nop: three holes (a zero word is padding too)
                                 [fx.RET, fx.NOP, fx.NOP])                  # ret + 2 nops: two holes
        ns = self.load(text, starts)
        self.assertEqual(ns['hop_holes'](), [0x34, 0x38, 0x3C, 0x70, 0x74, 0x78, 0x7C, 0xF4, 0xF8, 0xFC, 0x138, 0x13C])
        ns['DATA_BLOCKS'] = [(0x100, 0x140)]   # a data block: its words are no holes
        self.assertEqual(ns['hop_holes'](), [0x34, 0x38, 0x3C, 0x70, 0x74, 0x78, 0x7C, 0xF4, 0xF8, 0xFC])
        t = bytearray(struct.pack('<136I', *([fx.NOP] * 136)))
        struct.pack_into('<II', t, 0x104, fx.RET, fx.NOP); struct.pack_into('<I', t, 0x1E0, fx.RET)   # a nop run of 8 bytes before 0x110, one of 44 bytes before 0x210
        ns = self.load(t, [0x110, 0x114, 0x210])
        self.assertEqual(ns['hop_holes'](), [0x108, 0x10C])   # a run as long as the start's alignment (16 here) is left alone, and a start that is not 16-byte aligned has none

    def test_a_branch_in_reach_goes_straight_and_one_out_of_reach_takes_a_hole(self):
        text, starts = self.text([fx.RET, fx.NOP, fx.NOP, fx.NOP], [fx.RET, fx.NOP, fx.NOP, fx.NOP], [fx.RET, fx.NOP, fx.NOP, fx.NOP], [fx.RET, fx.NOP, fx.NOP, fx.NOP])
        ns = self.load(text, starts)   # holes 0x34..0x3C, 0x70..0x7C, 0xB4..0xBC, 0xF4..0xFC; REACH 0x100
        self.assertEqual(ns['reach_via'](0x100, 0x200), 0x200)                   # within REACH, forwards
        self.assertEqual(ns['reach_via'](0x200, 0xFC), 0xFC)                     # and backwards, up to REACH + 4
        self.assertIsNone(ns['_holes'])                                           # nothing was looked for
        self.assertEqual(ns['reach_via'](0x0, 0x180), 0xB4)                       # 0 -> 0x180: out of reach; the first hole both reach is 0xB4
        self.assertEqual(bytes(ns['IMG'][0xB4:0xB8]), struct.pack('<I', nso_asm.B(0xB4, 0x180)))
        self.assertEqual((ns['stats'], ns['_hops']), ({'hop': 1}, {0x180: [0xB4]}))
        self.assertEqual(ns['reach_via'](0x4, 0x180), 0xB4)                       # a second branch to the same target takes the same hop
        self.assertEqual(ns['reach_via'](0x200, 0x180), 0x180)                    # from here it reaches
        self.assertEqual(ns['reach_via'](0x1C0, 0x40), 0xF4)                      # 0x1C0 -> 0x40: 384 bytes back; the holes in reach of both are 0xF4..0xFC
        self.assertEqual(ns['reach_via'](0x1C4, 0x40), 0xF4)
        self.assertEqual((ns['stats'], ns['_hops']), ({'hop': 2}, {0x180: [0xB4], 0x40: [0xF4]}))
        self.assertEqual(ns['BX'](0x1C8, 0x40), nso_asm.B(0x1C8, 0xF4))

    def test_no_hole_in_reach_of_both_ends_refuses(self):
        text, starts = self.text([fx.RET, fx.NOP, fx.NOP, fx.NOP], [0x91000400] * 4, [fx.RET, fx.NOP, fx.NOP, fx.NOP])
        ns = self.load(text, starts)
        with self.assertRaisesRegex(AssertionError, 'no padding word for a hop from 0x100 to 0x2c0 \\(between 0x1c0 and 0x200\\)'): ns['reach_via'](0x100, 0x2C0)
        self.assertEqual(bytes(ns['IMG']), text)   # nothing written

    def test_a_hole_something_else_wrote_refuses(self):
        text, starts = self.text([fx.RET, fx.NOP])   # one hole, 0x3C
        ns = self.load(text, starts)
        struct.pack_into('<I', ns['IMG'], 0x3C, 0x14000000)   # a site's branch, say, in what was padding
        with self.assertRaisesRegex(AssertionError, 'hop 0x3c was written by something else'): ns['reach_via'](0x128, 0x20)   # 0x128 -> 0x20: 264 bytes back, the hole 0x3C in reach of both

    def test_without_two_areas_nothing_hops(self):
        text, starts = self.text([fx.RET, fx.NOP, fx.NOP, fx.NOP])
        ns = self.load(text, starts, two=False)
        self.assertEqual(ns['reach_via'](0x0, 0x1000000), 0x1000000)
        self.assertEqual(ns['BX'](0x0, 0x1000), nso_asm.B(0x0, 0x1000))


class Output(unittest.TestCase):
    """The script's output lines over a front area and a back area, into a temporary folder"""

    def load(self, two, front_len, back_len, far=True):
        d = Path(tempfile.mkdtemp())
        return d, {'os': os, 'sys': sys, 'NAME': 'main', 'FAR': far, 'BIG_TEXT': far, 'TWO': two, 'FRONT': 0x1000000, 'IMAGE_SIZE': 0x10008000, 'BACK_OFF': 0x10010000, 'PATCH_OFF': -0x1000000,
                   'IMG': bytearray(range(256)) * 3, 'FILE_IMAGE_LEN': 0x400, 'patch': pattern(front_len), 'patch_front': pattern(front_len), 'patch_back': pattern(back_len),
                   'P': lambda ext: os.path.join(str(d), f'main.{ext}')}

    def run_output(self, ns, env, again=False):
        """The script's output lines under this environment; with again the rewriter would run once more (its execve is caught, not run)"""
        block = csrc.between(SRC, 'if FAR:   # patch area before the base', '\nimport hashlib', TOOL)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(os, 'execve') as execve:
            execve.side_effect = SystemExit('ran again')
            if again: self.assertRaises(SystemExit, exec, block, ns)
            else: exec(block, ns); self.assertFalse(execve.called)
        return execve.call_args

    def test_the_file_holds_the_image_then_both_areas(self):
        d, ns = self.load(True, 0x180, 0x40)
        self.run_output(ns, {'DM_PATCH_FRONT': '0x1000000'})
        self.assertEqual((ns['BACK_LEN'], ns['IMAGE_SIZE']), (0x4000, 0x10010000 + 0x4000))
        self.assertEqual((d / 'main.patched.bin').read_bytes(), bytes(ns['IMG']) + bytes(0x400 - len(ns['IMG'])) + pattern(0x180) + bytes(0x4000 - 0x180) + pattern(0x40) + bytes(0x4000 - 0x40))
        exec(csrc.between(SRC, "with open(P('fixups.tsv'), 'w') as f:", "with open(P('gates.tsv')", TOOL), dict(ns, KEY_PAGE_OFF=0x8000, TEXT_END=0x200, RO_OFF=0x200, DATA_OFF=0x300,
                                                                                                                KEY_INDEX={'K18': 0}, FS_STATE_OFF=0, RENDER_SCALE=0, TARGET='android', BUILD_ID='00'))
        text = (d / 'main.fixups.tsv').read_text()
        self.assertTrue(text.startswith('# PATCH_OFF\t-0x1000000\n'), text)   # negative, as the loader's strtoll reads it
        self.assertIn('# IMAGE_SIZE\t0x10014000\n# FILE_IMAGE_LEN\t0x400\n# BACK_OFF\t0x10010000\n# BACK_LEN\t0x4000\n', text)

    def test_without_a_back_area_the_file_is_as_before(self):
        d, ns = self.load(False, 0x180, 0)
        self.run_output(ns, {'DM_PATCH_FRONT': '0x1000000'})
        self.assertEqual((ns['BACK_LEN'], ns['IMAGE_SIZE']), (0, 0x10008000))
        self.assertEqual((d / 'main.patched.bin').read_bytes(), bytes(ns['IMG']) + bytes(0x400 - len(ns['IMG'])) + pattern(0x180))
        exec(csrc.between(SRC, "with open(P('fixups.tsv'), 'w') as f:", "with open(P('gates.tsv')", TOOL), dict(ns, KEY_PAGE_OFF=0x8000, TEXT_END=0x200, RO_OFF=0x200, DATA_OFF=0x300,
                                                                                                                KEY_INDEX={'K18': 0}, FS_STATE_OFF=0, RENDER_SCALE=0, TARGET='android', BUILD_ID='00'))
        self.assertNotIn('BACK_OFF', (d / 'main.fixups.tsv').read_text())
        d, ns = self.load(False, 0x180, 0, far=False)   # a module with its patch area after the image: PATCH_OFF is positive and the back area does not exist
        ns['PATCH_OFF'] = 0x400; self.run_output(ns, {'DM_PATCH_FRONT': '0x1000000'})
        self.assertEqual((d / 'main.patched.bin').read_bytes(), bytes(ns['IMG']) + bytes(0x400 - len(ns['IMG'])) + pattern(0x180))

    def test_a_patch_area_too_big_for_the_front_makes_the_rewriter_run_again(self):
        """The rerun hands the size the patch area needs to DM_PATCH_FRONT, with the same arguments"""
        d, ns = self.load(True, 0xFFD000, 0x40)   # 0xFFC000 would still fit: the front area less its 16 KB of margin
        out = io.StringIO()
        with mock.patch.object(sys, 'argv', ['patch_nso.py', 'main.nso', 'out', 'main']), contextlib.redirect_stdout(out):
            call = self.run_output(ns, {}, again=True)
        self.assertEqual(out.getvalue(), 'main: patch area of 0xffd000 bytes does not fit in 0x1000000 before the base; rewriting again with 0x1010000\n')
        self.assertEqual(call.args[0], sys.executable); self.assertEqual(call.args[1], [sys.executable, 'patch_nso.py', 'main.nso', 'out', 'main'])
        self.assertEqual(call.args[2]['DM_PATCH_FRONT'], '0x1010000')   # 0xFFD000 + the margin, rounded to 64 KB


class Source(unittest.TestCase):
    def test_every_branch_out_of_the_areas_may_hop(self):
        """A branch from a patch area into the text is a BX (through a hop where it must); the branches inside a window's copy stay plain"""
        self.assertNotIn('emit(B(here()', SRC)
        self.assertIn("def put_branch(at, to): struct.pack_into('<I', IMG, at, BX(at, to))", SRC)
        self.assertIn("    if ins.mnemonic == 'b': return BX(pc, tgt)", SRC)
        self.assertIn('memcpy(m->base + m->back_off, raw + sz - back, back)', csrc.read('nxnative/dm/host/loader.c'))


@unittest.skipUnless(os.environ.get('DM_REWRITE_FULL'), 'the whole rewriter over 150 MB modules: about two minutes each (DM_REWRITE_FULL=1)')
class Full(unittest.TestCase):
    """The whole rewriter (DM_TARGET=android) over synthetic modules, checked without trusting it: rewrite_two_areas_fixture"""

    def rewrite(self, **kw):
        d = Path(tempfile.mkdtemp()); fx.synth_nso(d / 'main.nso', **kw)
        run = subprocess.run([sys.executable, str(HERE.parent / TOOL), str(d / 'main.nso'), str(d / 'out'), 'main'], capture_output=True, text=True,
                             env=dict(os.environ, DM_TARGET='android'), timeout=1800)
        self.assertEqual(run.returncode, 0, run.stderr[-3000:])
        return d, run.stdout + run.stderr

    def test_a_text_of_150_mb_gets_both_areas(self):
        d, log = self.rewrite()
        found = fx.check(d / 'main.nso', d / 'out')
        self.assertEqual((found['front'][0], found['back'][0], found['hops']), (-0x1000000, 0x9730000, 0))
        self.assertRegex(log, r"PATCH_OFF -0x1000000 BACK_OFF 0x9730000 back \d+ ")
        self.assertNotIn('does not fit', log)   # one pass

    def test_a_large_bss_puts_sites_in_the_branch_gap_and_hops(self):
        d, log = self.rewrite(bss_mb=120.0)
        found = fx.check(d / 'main.nso', d / 'out')
        self.assertEqual((found['back'][0], found['hops']), (0x10E30000, 8))
        self.assertRegex(log, r'main: 3 sites in the branch gap, split at 0x8be4800 \(\d+ front and \d+ back padding words\)')

    def test_a_patch_area_too_big_for_the_gap_splits_in_the_rerun(self):
        d, log = self.rewrite(text_mb=127.875, func=0x10000, sites=1100)
        found = fx.check(d / 'main.nso', d / 'out')
        self.assertEqual((found['front'][0], found['back'][0], found['sites']), (-0x20000, 0x8110000, 2212))
        self.assertIn('patch area of 0x17c58 bytes does not fit in 0x10000 before the base; rewriting again with 0x20000', log)

    def test_grime_iis_stubs_go_into_the_front_area(self):
        d, log = self.rewrite(grime2=True)
        found = fx.check(d / 'main.nso', d / 'out')
        self.assertEqual((found['cuts'], found['hops']), (2, 0))
        cuts = [l.split('\t') for l in (d / 'out/main.cuts.tsv').read_text().splitlines() if not l.startswith('#')]
        self.assertEqual([(int(c[0], 16), c[1]) for c in cuts], [(0x2D31DD8, 'a8d903d0'), (0x2D31128, '1f150071')])
        base, front = found['front']
        for c in cuts:   # each site branches into the front area, 16 MB before the base
            w = int(c[2], 16); self.assertEqual(w >> 26, 5)
            self.assertTrue(base <= int(c[0], 16) + (((w & 0x3FFFFFF) ^ (1 << 25)) - (1 << 25)) * 4 < base + len(front), c)


if __name__ == '__main__':
    unittest.main()
