"""A synthetic NSO for the rewriter's two patch areas (nxnative/dm/tools/patch_nso.py TWO) and a check of a rewritten one that does not trust the rewriter.
No game files needed: the module is built here.

synth_nso(path, ...) writes an NSO0 whose text is TEXT_MB megabytes in functions of FUNC bytes, each ending in ret + three nop (words a hop may take), with
x18 sites, an exclusive window and a spin wait in a few of them; its unwind tables (MOD0, .eh_frame, .eh_frame_hdr) cover every function, so the rewriter treats
the whole text as code. check(nso, outdir) reads what the rewriter wrote next to it (<name>.patched.bin and the tables) and fails with every problem it finds.
"""
import array
import bisect
import struct
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / 'nxnative/dm/tools'
NOP, RET, B = 0xD503201F, 0xD65F03C0, 0x14000000
GRIME2_BUILD = '84f418985659f64a9a056a212ca8d5ed'   # GRIME II 1.3.19000 main (nxnative/dm/games/010003402954C000/patches.py STUBS)


def LDRX(t, n, imm12): return 0xF9400000 | (imm12 << 10) | (n << 5) | t
def STRX(t, n, imm12): return 0xF9000000 | (imm12 << 10) | (n << 5) | t
def ADDI(d, n, imm12): return 0x91000000 | (imm12 << 10) | (n << 5) | d
def LDAXR(t, n): return 0xC85FFC00 | (n << 5) | t                 # ldaxr xt, [xn]
def STLXR(s, t, n): return 0xC800FC00 | (s << 16) | (n << 5) | t   # stlxr ws, xt, [xn]
def CMP(n, m): return 0x6B00001F | (m << 16) | (n << 5)              # cmp wn, wm
def BCOND(cond, words): return 0x54000000 | cond | ((words & 0x7FFFF) << 5)
def CBNZ(t, words): return 0x35000000 | ((words & 0x7FFFF) << 5) | t


def synth_nso(path, text_mb=150.0, bss_mb=1.0, func=0x25800, sites=0, grime2=False):
    """text_mb: the text's size; bss_mb: its bss; func: a function's size; sites: plain x18 sites spread over the text; grime2: GRIME II's build ID and the words its stubs assert"""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    build_id = '101112131415161718191a1b1c1d1e1f'
    if grime2: build_id = GRIME2_BUILD
    TEXT = int(text_mb * (1 << 20))
    assert TEXT % func == 0 and func % 16 == 0, 'the text must be whole functions, 16-byte aligned'
    NFUN = TEXT // func
    assert 0 <= sites <= NFUN - 1, 'more sites than functions'
    def fun(i): return i * func
    def where(mb): return min(fun(int(mb * (1 << 20) // func)), fun(NFUN - 1))   # the function holding mb megabytes (the last one in a small text)

    x18 = [LDRX(0, 18, 0), ADDI(0, 18, 0x10), STRX(1, 18, 4)]           # every kind of plain x18 operand: a load's base, an add's input, a store's base
    svc = 0xD4000001 | (0x2A << 5); mrs_tpidr = 0xD53BD040; mrs_tpidrro = 0xD53BD060 | 2
    head = [NOP, 0,   # +4: the MOD0 pointer (written below)
            LDRX(0, 18, 0), ADDI(0, 18, 0x10), STRX(1, 18, 4), svc, mrs_tpidr, mrs_tpidrro, RET]   # function 0: one site of each kind
    plain = [LDRX(3, 18, 2), ADDI(5, 18, 4), RET]
    spin = [0xB9400020, 0x35FFFFE0, RET]   # T: ldr w0,[x1]; cbnz w0,T; ret: a poll only another thread ends
    window = [LDAXR(0, 19), CMP(0, 1), BCOND(1, 3), STLXR(2, 18, 19), CBNZ(2, -4), RET]   # ldaxr; cmp; b.ne <the ret>; stlxr w2,x18; cbnz <the load>; ret

    words = array.array('I', [NOP]) * (TEXT // 4)
    def put(addr, ws):
        for k, w in enumerate(ws): words[(addr >> 2) + k] = w
    for i in range(NFUN):   # every function ends in ret + 3 nops: padding a hop may take, after an instruction that ends every path
        words[((fun(i) + func) >> 2) - 4] = RET
    put(0, head)
    used = {}
    for mb, ws in ((105, plain), (115, plain), (120, spin), (140, window)):   # the plain sites, the spin wait and the window, 0x40 apart in the functions holding these offsets
        a0 = where(mb) + used.get(where(mb), 0); used[where(mb)] = used.get(where(mb), 0) + 0x40
        put(a0, ws)
    for i in range(sites):   # plain sites spread over the functions, 0x20 into each (clear of the ones above)
        put(fun(1 + i * (NFUN - 1) // sites) + 0x20, plain)
    if grime2:   # the words order_first_run_loads asserts: adrp x8 + add x8, x8, #0x10 at load_site, cmp w8, #5 at resume_site
        put(0x2d31dd8, [0xD003D9A8, ADDI(8, 8, 0x10)]); put(0x2d31128, [0x7100151F])

    RO, DATA = 0x4000, 0x20000
    m0 = TEXT + RO                       # MOD0 at the start of data
    cie = m0 + 0x100                     # one CIE, then NFUN FDEs
    fde0 = cie + 0x40
    hdr = fde0 + NFUN * 16               # .eh_frame_hdr after them
    data = bytearray(DATA)
    # MOD0: magic, dynamic offset, bss start / end offset, eh_frame_hdr offset / end offset (relative to MOD0), as nso_code reads them
    struct.pack_into('<4sIIIII', data, 0, b'MOD0', 0, m0, m0 + int(bss_mb * (1 << 20)), hdr - m0, hdr + 12 + 8 * NFUN - m0)
    # CIE (id 0): version 1, augmentation zR, code alignment 1, data alignment -4 (sleb 0x7C), return register 30, augmentation data: FDE pointer encoding 0x03 (u32 absolute)
    body = bytes([1]) + b'zR\0' + b'\x01' + b'\x7C' + bytes([30, 1, 0x03])
    struct.pack_into('<II', data, cie - m0, 4 + len(body), 0); data[cie - m0 + 8:cie - m0 + 8 + len(body)] = body
    for i in range(NFUN):   # FDE i: length, CIE pointer (backwards), pc begin, range (image offsets; the data block starts at m0)
        f = fde0 + 16 * i
        struct.pack_into('<IIII', data, f - m0, 12, (f + 4) - cie, fun(i), func)
    struct.pack_into('<BBBB', data, hdr - m0, 1, 0x3B, 0x03, 0x3B)   # eh_frame_ptr: datarel sdata4; count: u32; table: datarel sdata4 (start, FDE)
    struct.pack_into('<iI', data, hdr - m0 + 4, cie - hdr, NFUN)
    for i in range(NFUN): struct.pack_into('<ii', data, hdr - m0 + 12 + 8 * i, fun(i) - hdr, fde0 + 16 * i - hdr)
    img = bytearray(words.tobytes() + bytes(RO) + bytes(data))
    struct.pack_into('<I', img, 4, m0)   # the MOD0 pointer

    nso = bytearray(0x100) + img
    nso[0:4] = b'NSO0'
    struct.pack_into('<III', nso, 0x10, 0x100, 0, TEXT)
    struct.pack_into('<III', nso, 0x20, 0x100 + TEXT, TEXT, RO)
    struct.pack_into('<III', nso, 0x30, 0x100 + TEXT + RO, m0, DATA)
    struct.pack_into('<I', nso, 0x3C, int(bss_mb * (1 << 20)))
    nso[0x40:0x50] = bytes.fromhex(build_id)
    struct.pack_into('<III', nso, 0x60, TEXT, RO, DATA)
    path.write_bytes(nso)
    return {'window': where(140), 'spin': where(120), 'plain': (where(105), where(115))}


def image_of(nso):
    """The original image (text + ro + data) and the segment table of an uncompressed NSO"""
    raw = Path(nso).read_bytes()
    assert raw[:4] == b'NSO0'
    segs = [struct.unpack_from('<III', raw, 0x10 + i * 0x10) for i in range(3)]
    img = bytearray(segs[2][1] + segs[2][2])
    for fo, mo, sz in segs: img[mo:mo + sz] = raw[0x100 + mo:0x100 + mo + sz] if fo == 0x100 else raw[fo:fo + sz]
    return img, segs


def fixups_of(outdir, name='main'):
    keys = {}
    for line in Path(outdir, f'{name}.fixups.tsv').read_text(encoding='utf-8').splitlines():
        if line.startswith('# ') and not line.startswith(('# BUILD_ID', '# TARGET')):
            k, v = line[2:].split(); keys[k] = int(v, 0)
    return keys


def check(nso, outdir, name='main'):
    """The rewritten module against its original: the file layout, that only sites, cuts and hops differ in the text, and that every branch reaches.
    Returns what it found: the two areas (offset, bytes), the changed words by kind and the number of branches checked"""
    import sys
    if str(TOOLS) not in sys.path: sys.path.insert(0, str(TOOLS))
    import nso_code
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    img0, segs = image_of(nso)
    TEXT_END = segs[0][2]
    fix = fixups_of(outdir, name)
    out = Path(outdir, f'{name}.patched.bin').read_bytes()
    PATCH_OFF, FILE_IMAGE_LEN = fix['PATCH_OFF'], fix['FILE_IMAGE_LEN']
    BACK_OFF, BACK_LEN = fix.get('BACK_OFF', 0), fix.get('BACK_LEN', 0)
    bad = []

    # ---- the file: the image part (FILE_IMAGE_LEN), the front area padded to 16 KB, the back area (BACK_LEN) ----
    if len(out) < FILE_IMAGE_LEN: raise AssertionError(f'the file is shorter than FILE_IMAGE_LEN {FILE_IMAGE_LEN:#x}')
    patch = out[FILE_IMAGE_LEN:]
    if BACK_LEN:
        if len(patch) % 0x4000 or BACK_OFF % 0x4000 or BACK_LEN % 0x4000: bad.append(f'front {len(patch) - BACK_LEN:#x} / BACK_OFF {BACK_OFF:#x} / BACK_LEN {BACK_LEN:#x}: not multiples of 16 KB')
        if fix['IMAGE_SIZE'] != BACK_OFF + BACK_LEN: bad.append(f'IMAGE_SIZE {fix["IMAGE_SIZE"]:#x} != BACK_OFF + BACK_LEN {BACK_OFF + BACK_LEN:#x}')
        if BACK_OFF < fix['KEY_PAGE_OFF'] + fix['KEY_PAGE_SIZE']: bad.append(f'BACK_OFF {BACK_OFF:#x} before the end of the key page')
    front, back = (patch[:-BACK_LEN], patch[-BACK_LEN:]) if BACK_LEN else (patch, b'')
    areas = [(PATCH_OFF, front)] + ([(BACK_OFF, back)] if BACK_LEN else [])
    if len(img0) > FILE_IMAGE_LEN: bad.append('the image is longer than the image part')
    if out[TEXT_END:len(img0)] != bytes(img0[TEXT_END:]): bad.append('ro / data differ from the original')
    if out[len(img0):FILE_IMAGE_LEN].strip(b'\0'): bad.append('non-zero padding between the image and the front area')

    # ---- the text: only sites (sites.tsv), cuts (cuts.tsv) and hops differ ----
    a0, a1 = array.array('I', img0[:TEXT_END]), array.array('I', out[:TEXT_END])
    changed = []
    for c in range(0, len(a0), 1 << 16):
        if a0[c:c + (1 << 16)] != a1[c:c + (1 << 16)]: changed += [(c + i) * 4 for i in range(min(1 << 16, len(a0) - c)) if a0[c + i] != a1[c + i]]
    sites = {}   # the words the rewriter replaced by a b: the rewrite sites, a window's first word, a spin wait's back-edges
    for line in Path(outdir, f'{name}.sites.tsv').read_text(encoding='utf-8').splitlines():
        p = line.split()
        if p[1] == 'S': sites.update({int(x, 0): 'S' for x in p[2:]})
        else: sites[int(p[0], 0)] = p[1]
    cuts = set()
    for line in Path(outdir, f'{name}.cuts.tsv').read_text(encoding='utf-8').splitlines():
        if line.startswith('#'): continue
        off, ob = line.split('\t')[:2]
        cuts |= set(range(int(off, 0), int(off, 0) + len(bytes.fromhex(ob)), 4))
    hops = [a for a in changed if a not in sites and a not in cuts]
    if len(changed) != len(sites) + len(cuts) + len(hops) or any(s not in changed for s in sites): bad.append(f'{len(changed)} changed words are not the {len(sites)} sites + {len(cuts)} cuts + {len(hops)} hops')
    starts = sorted(set(s for s, e in nso_code.fde_ranges(img0)))
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    def decodes_as(w, names):
        ins = next(md.disasm(struct.pack('<I', w), 0), None); return ins is not None and ins.mnemonic in names
    for h in hops:   # a hop lies in alignment padding: nop / zero words after an instruction that ends every path, before a 16-byte-aligned unwind entry
        w = a1[h >> 2]
        if w >> 26 != B >> 26: bad.append(f'hop {h:#x} is not a b'); continue
        if a0[h >> 2] not in (0, NOP): bad.append(f'hop {h:#x} replaced {a0[h >> 2]:#x}, which is not padding')
        i = bisect.bisect_right(starts, h)
        if i >= len(starts) or starts[i] & 15 or starts[i] - h > 16: bad.append(f'hop {h:#x} is not right before a 16-byte-aligned unwind entry')
        k = h
        while k >= 4 and a0[(k - 4) >> 2] in (0, NOP): k -= 4
        if not (k >= 4 and decodes_as(a0[(k - 4) >> 2], ('b', 'br', 'ret', 'brk'))): bad.append(f'hop {h:#x}: the word before its padding does not end every path')

    # ---- the branches: every direct branch of the areas and every site reaches; the hops are used ----
    MASK = (1 << 64) - 1
    def signed(x): return ((x + (1 << 63)) % (1 << 64)) - (1 << 63)
    md.detail = True
    LIMITS = {'tbz': 1 << 14, 'tbnz': 1 << 14, 'b': 1 << 27, 'bl': 1 << 27}
    def in_area(t): return any(base <= t < base + len(a) for base, a in areas)
    def reaches(frm, m, t, what):
        limit = LIMITS.get(m, 1 << 19)
        if not -limit <= t - frm < limit: bad.append(f'{what}: {m} at {frm:#x} -> {t:#x} is out of range')
        if not (0 <= t < TEXT_END or in_area(t)): bad.append(f'{what}: {m} at {frm:#x} -> {t:#x}: neither in the text nor in a patch area')
    nbranch, sources = 0, []   # sources: every b that may go through a hop (from, target)
    for base, a in areas:
        for ins in md.disasm(bytes(a), base & MASK):
            if ins.mnemonic in ('b', 'bl', 'cbz', 'cbnz', 'tbz', 'tbnz') or ins.mnemonic.startswith('b.'):
                nbranch += 1; t = signed(ins.operands[-1].imm); reaches(signed(ins.address), ins.mnemonic, t, f'area {base:#x}')
                if ins.mnemonic == 'b': sources.append((signed(ins.address), t))
    def target(at): return at + (((a1[at >> 2] & 0x3FFFFFF) ^ (1 << 25)) - (1 << 25)) * 4
    for off, kind in sorted(sites.items()):
        if a1[off >> 2] >> 26 != B >> 26: bad.append(f'site {off:#x} ({kind}) is not a b'); continue
        t = target(off); reaches(off, 'b', t, f'site {kind} {off:#x}')
        if not in_area(t) and t not in hops: bad.append(f'site {off:#x} ({kind}) branches neither into a patch area nor to a hop: {t:#x}')
        sources.append((off, t))
    for h in hops:
        t = target(h); reaches(h, 'b', t, 'hop')
        if not (in_area(t) or 0 <= t < TEXT_END): bad.append(f'hop {h:#x} leads neither into a patch area nor into the text ({t:#x})')
        if not any(tt == h for f, tt in sources): bad.append(f'hop {h:#x} is not branched to')
    if bad: raise AssertionError('\n'.join(bad))
    return {'front': (PATCH_OFF, front), 'back': (BACK_OFF, back), 'sites': len(sites), 'cuts': len(cuts), 'hops': len(hops), 'branches': nbranch}
