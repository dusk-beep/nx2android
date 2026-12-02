"""The rewriter's stubs (STUBS of the per-build patch files: code a fix of the game's own code needs in the patch area, branched to from its sites;
nxnative/dm/tools/patch_nso.py "Stubs"): the helpers the tool gives a stub (site, put, address), its three encoders (BL, CBNZW, MOVX) and what it refuses,
over an image that holds the original words at a site. No game files needed."""
import ast
import re
import struct
import sys
import types
import unittest
from pathlib import Path
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM, CS_GRP_JUMP

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'nxnative/dm/tools')); sys.path.insert(0, str(REPO / 'nxnative/dm/games'))
import nso_asm   # noqa: E402

TOOL = REPO / 'nxnative/dm/tools/patch_nso.py'
PATCH_OFF, SITE, SLOT_PAGE = 0x4000000, 0x1000, 0x12345000
MASK64, FRONT = (1 << 64) - 1, -0x2000000   # a module over 112 MB (patch_nso.py FAR) gets its patch area 32 MB before its base
SITE_ADRP = nso_asm.ADRP(8, SITE, SLOT_PAGE)   # the original adrp at the site, to the page of a type-information slot
SITE_LOW = nso_asm.ADDI(8, 8, 0x456)           # add x8, x8, #0x456: the slot's address


def tool(img):
    """patch_nso.py's stub helpers (site, put, address) over an image, assembled from its source: the script itself rewrites a module when imported"""
    ns = {'struct': struct, 'IMG': img, 'kinds': set(), 'windows': [], 'cuts': [], 'stats': {}}
    ns['stat'] = lambda k: ns['stats'].__setitem__(k, ns['stats'].get(k, 0) + 1)
    keep = [n for n in ast.parse(TOOL.read_text(encoding='utf-8')).body if isinstance(n, ast.FunctionDef) and n.name in ('stub_site', 'stub_put', 'stub_address')]
    assert len(keep) == 3
    exec(compile(ast.Module(body=keep, type_ignores=[]), 'patch_nso.py', 'exec'), ns)
    return ns


def ctx(ns, at=PATCH_OFF):
    """What patch_nso.py hands a stub, over an empty patch area at `at` (PATCH_OFF: after the image, or 32 MB before the base of a large one): the namespace and the area's words"""
    patch = bytearray()
    st = types.SimpleNamespace(here=lambda: at + len(patch), emit=lambda w: patch.extend(struct.pack('<I', w & 0xFFFFFFFF)),
                               site=lambda off, orig: ns['stub_site'](off, orig, 'stub'), put=lambda off, words, why: ns['stub_put'](off, words, why, 'stub'),
                               address=lambda off, lo_off=None: ns['stub_address'](off, 'stub', lo_off))
    return st, patch


def listing(words, at=PATCH_OFF):   # [(mnemonic, operands)] of the stub's words at their addresses
    return [(i.mnemonic, i.op_str) for i in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(bytes(words), at & MASK64)]


def targets(words, at=PATCH_OFF):   # [(mnemonic, target address)] of the branches and the adrp among the words; an address before the base as a 64-bit word
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM); md.detail = True
    return [(i.mnemonic, int(i.op_str.rsplit('#', 1)[1], 16)) for i in md.disasm(bytes(words), at & MASK64) if i.group(CS_GRP_JUMP) or i.mnemonic == 'adrp']


def word(img, off, w): struct.pack_into('<I', img, off, w)


def fix(st):   # a stub of the shape a game's fix takes: a call under a test, a store, the site's adrp made again in the patch area, and branches back into the game
    st.site(SITE, struct.pack('<I', SITE_ADRP).hex())
    slot = st.address(SITE)
    here, emit = st.here, st.emit
    start = here()
    emit(nso_asm.MOVX(0, 31))
    emit(nso_asm.BL(here(), 0x2000))                # a game function that tells whether the first-run step is done
    emit(nso_asm.CBNZW(0, here(), start + 6 * 4))   # done: on to the original code
    emit(nso_asm.STRX(31, 19, 3))                   # yield null
    emit(nso_asm.ADRP(8, here(), slot))             # the site's adrp, from the patch area
    emit(nso_asm.B(here(), SITE + 8))               # the original code after the add
    emit(nso_asm.BEQ(here(), start + 4 * 4))        # a conditional branch reaches 1 MB: a target inside the patch area
    st.put(SITE, [nso_asm.B(SITE, start)], 'to the stub')


class Stubs(unittest.TestCase):
    def test_a_stub_assembles_into_the_patch_area_and_takes_its_site(self):
        img = bytearray(PATCH_OFF + 0x1000); word(img, SITE, SITE_ADRP); word(img, SITE + 4, SITE_LOW)
        ns = tool(img)
        self.assertEqual(ns['stub_address'](SITE, 'test'), SLOT_PAGE + 0x456)
        st, patch = ctx(ns)
        fix(st)
        self.assertEqual(listing(patch), [('mov', 'x0, xzr'), ('bl', '#0x2000'), ('cbnz', f'w0, #{PATCH_OFF + 6 * 4:#x}'), ('str', 'xzr, [x19, #0x18]'),
                                          ('adrp', f'x8, #{SLOT_PAGE:#x}'), ('b', f'#{SITE + 8:#x}'), ('b.eq', f'#{PATCH_OFF + 4 * 4:#x}')])
        self.assertEqual(struct.unpack_from('<I', img, SITE)[0], nso_asm.B(SITE, PATCH_OFF))
        self.assertEqual(ns['cuts'], [(SITE, struct.pack('<I', SITE_ADRP).hex(), struct.pack('<I', nso_asm.B(SITE, PATCH_OFF)).hex(), 'to the stub')])
        self.assertEqual(ns['stats'], {'stub': 1})

    def test_a_stub_in_the_patch_area_before_the_base_reaches_its_site_and_the_game(self):
        """A module over 112 MB has its patch area 32 MB before its base (patch_nso.py FAR): the stub there and a site under 96 MB are in the reach of B, as the encoders check"""
        img = bytearray(PATCH_OFF + 0x1000); word(img, SITE, SITE_ADRP); word(img, SITE + 4, SITE_LOW)
        ns = tool(img); st, patch = ctx(ns, FRONT)
        fix(st)
        self.assertEqual(targets(patch, FRONT), [('bl', 0x2000), ('cbnz', (FRONT + 6 * 4) & MASK64), ('adrp', SLOT_PAGE), ('b', SITE + 8), ('b.eq', (FRONT + 4 * 4) & MASK64)])
        self.assertEqual(targets(struct.pack('<I', struct.unpack_from('<I', img, SITE)[0]), SITE), [('b', FRONT & MASK64)])
        with self.assertRaises(AssertionError): nso_asm.B(0x7000000, FRONT)   # a site 112 MB up is out of the reach of B from the front area (128 MB at most)

    def test_a_site_must_hold_its_original_words_and_be_no_rewrite_site(self):
        img = bytearray(PATCH_OFF + 0x1000); word(img, SITE, nso_asm.NOP); word(img, SITE + 4, SITE_LOW)
        ns = tool(img); st, _ = ctx(ns)
        with self.assertRaisesRegex(AssertionError, 'stub original bytes mismatch 0x1000: 1f2003d5'): fix(st)
        word(img, SITE, SITE_ADRP); ns['kinds'].add(SITE)
        with self.assertRaisesRegex(AssertionError, 'stub site is a rewrite site 0x1000'): fix(st)
        self.assertEqual((ns['cuts'], ns['stats']), ([], {}))

    def test_address_reads_an_adrp_and_its_low_instruction(self):
        img = bytearray(PATCH_OFF + 0x1000)
        for low, want in ((nso_asm.ADDI(8, 8, 0x456), 0x456), (nso_asm.LDRX(9, 8, 0x123), 0x123 * 8), (0x3dc01100, 4 * 16)):   # add, a 64-bit load of x9, a 128-bit load (ldr q0, [x8, #4]: scaled by 16)
            word(img, SITE, SITE_ADRP); word(img, SITE + 4, low)
            self.assertEqual(tool(img)['stub_address'](SITE, 'test'), SLOT_PAGE + want)
        word(img, SITE, nso_asm.ADRP(8, SITE, 0)); word(img, SITE + 4, nso_asm.ADDI(8, 8, 0x10))   # an adrp that reaches back below its own page
        self.assertEqual(tool(img)['stub_address'](SITE, 'test'), 0x10)
        word(img, SITE, SITE_ADRP); word(img, SITE + 8, nso_asm.ADDI(8, 8, 0x77))                  # a low instruction that is not the next word
        self.assertEqual(tool(img)['stub_address'](SITE, 'test', SITE + 8), SLOT_PAGE + 0x77)
        word(img, SITE, nso_asm.NOP)
        with self.assertRaisesRegex(AssertionError, 'test: no adrp at 0x1000'): tool(img)['stub_address'](SITE, 'test')
        word(img, SITE, SITE_ADRP); word(img, SITE + 4, nso_asm.ADDI(9, 9, 1))
        with self.assertRaisesRegex(AssertionError, 'test: the low instruction at 0x1004 does not use the adrp register'): tool(img)['stub_address'](SITE, 'test')
        word(img, SITE + 4, nso_asm.BLR(8))
        with self.assertRaisesRegex(AssertionError, 'test: no add, load or store after the adrp at 0x1000'): tool(img)['stub_address'](SITE, 'test')
        with self.assertRaisesRegex(AssertionError, 'test: invalid address instruction offsets'): tool(img)['stub_address'](SITE, 'test', SITE)

    def test_the_encoders(self):
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        def dec(w): i = next(md.disasm(struct.pack('<I', w), 0x1000)); return i.mnemonic, i.op_str
        self.assertEqual(dec(nso_asm.BL(0x1000, 0x2000)), ('bl', '#0x2000'))
        self.assertEqual(dec(nso_asm.CBNZW(3, 0x1000, 0xff8)), ('cbnz', 'w3, #0xff8'))   # backwards
        self.assertEqual(dec(nso_asm.MOVX(22, 20)), ('mov', 'x22, x20'))
        self.assertEqual(nso_asm.MOVX(0, 31), 0xAA1F03E0)
        with self.assertRaises(AssertionError): nso_asm.CBNZW(3, 0x1000, 0x1002)   # not word-aligned
        with self.assertRaises(AssertionError): nso_asm.BL(0x1000, 0x1000 + (1 << 27) + 4)   # out of reach


class Tool(unittest.TestCase):
    def test_the_tool_reads_the_registry_and_hands_a_stub_its_ctx(self):
        src = TOOL.read_text(encoding='utf-8')
        self.assertIn("tables, where = {'CUTS': {}, 'OBS': {}, 'FRAME_STEP': {}, 'STUBS': {}}, {}", src)
        # Only comment lines stand between the registry test and the ctx: no refusal for a module whose patch area sits before its base (a stub needs no state page)
        self.assertRegex(src, r"(?s)\nSTUBS = PATCHES\['STUBS'\]\nif BUILD_ID in STUBS:\n(?:    #[^\n]*\n)*    st = types\.SimpleNamespace\(here=here, emit=emit, site=lambda off, orig: stub_site\(off, orig, 'stub'\), put=lambda off, words, why: stub_put\(off, words, why, 'stub'\),.*?address=lambda off, lo_off=None: stub_address\(off, 'stub', lo_off\)\)\n    STUBS\[BUILD_ID\]\(st\)\n")
        self.assertRegex(src, r"(?s)def stub_address\(off, what, lo_off=None\):.*?\nif BUILD_ID in FRAME_STEP and NAME == 'main':\n.*?fs_site = lambda off, orig: stub_site\(off, orig, 'frame step'\)\n.*?fs_put = lambda off, words, why: stub_put\(off, words, why, 'frame_step'\)\n")


class GRIMEII(unittest.TestCase):
    """The first user of STUBS: GRIME II 1.3.19000's first-run fix (nxnative/dm/games/010003402954C000/patches.py), over the original words at its two sites"""
    BUILD = '84f418985659f64a9a056a212ca8d5ed'
    LOAD_SITE, RESUME_SITE, SLOT = 0x2d31dd8, 0x2d31128, 0xa867918   # the Addressables type slot the load site reads

    def patches(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('grime2_patches', REPO / 'nxnative/dm/games/010003402954C000/patches.py')
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    @staticmethod
    def image():
        img = bytearray(PATCH_OFF + 0x1000)
        word(img, GRIMEII.LOAD_SITE, 0xd003d9a8); word(img, GRIMEII.LOAD_SITE + 4, 0xf9448d08)   # adrp x8, 0xa867000; ldr x8, [x8, #0x918]
        word(img, GRIMEII.RESUME_SITE, 0x7100151f)                                                   # cmp w8, #5
        return img

    def test_the_first_run_fix_takes_its_two_sites(self):
        patches = self.patches()
        self.assertEqual(list(patches.STUBS), [self.BUILD])
        img = self.image(); ns = tool(img); st, patch = ctx(ns)
        self.assertEqual(ns['stub_address'](self.LOAD_SITE, 'test'), self.SLOT)
        patches.STUBS[self.BUILD](st)
        load, wait, resume = PATCH_OFF + 0x20, PATCH_OFF + 0xc, PATCH_OFF + 0x28
        self.assertEqual(len(patch), 16 * 4)
        self.assertEqual(listing(patch), [('mov', 'x0, xzr'), ('bl', '#0x2b0e760'), ('cbnz', f'w0, #{load:#x}'), ('ldrb', 'w8, [x22, #0x48]'),
                                          ('cbnz', f'w8, #{load:#x}'), ('str', 'xzr, [x19, #0x18]'), ('mov', 'w8, #6'), ('b', '#0x2d31f54'),
                                          ('adrp', f'x8, #{self.SLOT & ~0xfff:#x}'), ('b', f'#{self.LOAD_SITE + 4:#x}'), ('cmp', 'w8, #6'),
                                          ('b.eq', f'#{resume + 4 * 4:#x}'), ('cmp', 'w8, #5'), ('b', f'#{self.RESUME_SITE + 4:#x}'), ('mov', 'x22, x20'), ('b', f'#{wait:#x}')])
        self.assertEqual(ns['cuts'], [(self.LOAD_SITE, 'a8d903d0', struct.pack('<I', nso_asm.B(self.LOAD_SITE, PATCH_OFF)).hex(), 'finish the first-run license before queuing the inactive menu scene'),
                                      (self.RESUME_SITE, '1f150071', struct.pack('<I', nso_asm.B(self.RESUME_SITE, resume)).hex(), 'resume first-run preload after its license wait')])
        self.assertEqual(ns['stats'], {'stub': 2})
        self.assertEqual([struct.unpack_from('<I', img, o)[0] for o in (self.LOAD_SITE, self.RESUME_SITE)], [nso_asm.B(self.LOAD_SITE, PATCH_OFF), nso_asm.B(self.RESUME_SITE, resume)])

    def test_the_fix_also_reaches_from_the_patch_area_before_the_base(self):
        """A main over 112 MB gets its patch area 32 MB before its base (patch_nso.py FAR): the fix's sites are 45 MB up, within the reach of B from there"""
        img = self.image(); ns = tool(img); st, patch = ctx(ns, FRONT)
        self.patches().STUBS[self.BUILD](st)
        load, wait, resume = FRONT + 0x20, FRONT + 0xc, FRONT + 0x28
        self.assertEqual(len(patch), 16 * 4)
        self.assertEqual(targets(patch, FRONT), [('bl', 0x2b0e760), ('cbnz', load & MASK64), ('cbnz', load & MASK64), ('b', 0x2d31f54), ('adrp', self.SLOT & ~0xfff),
                                                 ('b', self.LOAD_SITE + 4), ('b.eq', (resume + 4 * 4) & MASK64), ('b', self.RESUME_SITE + 4), ('b', wait & MASK64)])
        for off, to in ((self.LOAD_SITE, FRONT), (self.RESUME_SITE, resume)):   # the sites branch to the stub wherever it is
            self.assertEqual(targets(struct.pack('<I', struct.unpack_from('<I', img, off)[0]), off), [('b', to & MASK64)])

    def test_the_fix_refuses_a_build_whose_sites_differ(self):
        img = self.image(); word(img, self.LOAD_SITE, 0xd003d9a9)   # another adrp page: not the build the fix is bound to
        st, patch = ctx(tool(img))
        with self.assertRaisesRegex(AssertionError, 'stub original bytes mismatch 0x2d31dd8: a9d903d0'): self.patches().STUBS[self.BUILD](st)
        self.assertEqual((patch, tool(img)['cuts']), (bytearray(), []))


if __name__ == '__main__':
    unittest.main()
