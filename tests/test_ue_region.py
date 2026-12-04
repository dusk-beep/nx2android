"""Unreal's engine address region (nxnative/dm/tools/ue_region.py): the store of the size nninitStartup reserves the region with, found by the engine's own
code without a build ID, and the defined symbols the finder reads (nso_syms.defined). The module here is built as the finder expects the engine's code: the
region's base variable and the size variable after it, the size in x1 at the call, the AllocateAddressRegion import through a PLT stub."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nxnative/dm/tools'))
import nso_syms
import ue_region

TEXT_END, RO_OFF, DATA_OFF = 0x1000, 0x1000, 0x2000   # the module's text / ro / data segments
MOD0, DYN, SYMTAB, STRTAB, JMPREL, OPTION = 0x1000, 0x1100, 0x1200, 0x1300, 0x1400, 0x1500
GOT, REGION, STUB, NNINIT, NNINIT_SIZE = 0x2800, 0x2400, 0x7F0, 0x400, 0x40   # the GOT slot, the region's base and size variables, the PLT stub, nninitStartup


def adrp(rd, pages):   # adrp xrd, (the page of this instruction) + `pages` pages
    return 0x90000000 | ((pages & 3) << 29) | (((pages >> 2) & 0x7FFFF) << 5) | rd


def module(option=True, nninit=True, allocate=True, x1_after=False, csel=False):
    """A main with Unreal's engine region reservation: nninitStartup stores the region's 16 GB default into the word after its base variable and reserves it with
    nn::os::AllocateAddressRegion. option / nninit / allocate leave a link of the finder's chain out (what it then says); x1_after sets the request's size again
    after the store, from the same constant (TRIANGLE STRATEGY's form: the rewriter then makes that instruction mov x1, xS); csel chooses the size into x1 from the
    default and the option's size (Unreal Engine 4.27 and 5's form)"""
    img = bytearray(0x3000)
    struct.pack_into('<I', img, 4, MOD0)   # the MOD0 offset
    img[MOD0:MOD0 + 4] = b'MOD0'; struct.pack_into('<i', img, MOD0 + 4, DYN - MOD0)
    for k, (t, v) in enumerate(((5, STRTAB), (6, SYMTAB), (10, 43), (20, 7), (2, 24), (23, JMPREL), (0, 0))):   # DT_NULL ends the dynamic table
        struct.pack_into('<qQ', img, DYN + 16 * k, t, v)
    strings = b'\0nninitStartup\0_ZN2nn2os21AllocateAddressRegionEPmm\0'
    img[STRTAB:STRTAB + len(strings)] = strings
    # Elf64_Sym { name, info, other, shndx, value, size }: nninitStartup defined, the import undefined (shndx 0)
    if nninit: struct.pack_into('<IBBHQQ', img, SYMTAB + 24, 1, 0x12, 0, 1, NNINIT, NNINIT_SIZE)
    struct.pack_into('<IBBHQQ', img, SYMTAB + 48, 15, 0x10, 0, 0, 0, 0)
    if allocate:   # the import's JUMP_SLOT relocation on the GOT slot, and its PLT stub: adrp / ldr / add / br
        struct.pack_into('<QQq', img, JMPREL, GOT, (2 << 32) | 1026, 0)
        for i, w in enumerate((adrp(16, 2), 0xF9400000 | (GOT & 0xFFF) // 8 << 10 | 16 << 5 | 17,
                                0x91000000 | (GOT & 0xFFF) << 10 | 16 << 5 | 16, 0xD61F0220)):
            struct.pack_into('<I', img, STUB + 4 * i, w)
    if option: img[OPTION:OPTION + len(ue_region.OPTION) + 1] = ue_region.OPTION + b'\0'
    code = [adrp(19, 2),                                      # x19 = the page of the region's base variable (REGION)
            0x91000000 | 0x400 << 10 | 19 << 5 | 0]            # add x0, x19, #0x400: the base variable's address
    if csel:   # Unreal Engine 4.27 and 5: the default and the option's size rounded up, chosen into x1, then stored
        code += [0xD2A00000 | 1 << 5 | 8, 0xD2800000 | 2 << 5 | 9, 0x9A89C101, 0xF9000000 | 0x408 // 8 << 10 | 19 << 5 | 1]
    elif x1_after:
        code += [0xD2A00000 | 1 << 5 | 8,                       # movz x8, #1, lsl 32: the 16 GB default
                0xF9000000 | 0x408 // 8 << 10 | 19 << 5 | 8,   # str x8, [x19, #0x408]: the size variable
                0xAA0003E0 | 8 << 16 | 1]                      # mov x1, x8: the request's size, set again after the store
    else:
        code += [0xD2A00000 | 1 << 5 | 1,                       # movz x1, #1, lsl 32: the 16 GB default
                0xF9000000 | 0x408 // 8 << 10 | 19 << 5 | 1]   # str x1, [x19, #0x408]: the size variable, the word after the base
    code += [0x94000000 | (STUB - NNINIT - 4 * len(code)) // 4 & 0x3FFFFFF, 0xD65F03C0]   # bl the PLT stub; ret
    if nninit:
        for i, w in enumerate(code): struct.pack_into('<I', img, NNINIT + 4 * i, w)
    return bytes(img)


class UnrealEngineRegion(unittest.TestCase):
    def test_the_store_before_the_reservation_is_found(self):
        img = module()
        self.assertEqual(nso_syms.defined(img), {'nninitStartup': (NNINIT, NNINIT_SIZE)})   # the defined symbols the finder reads
        off, s, x1_mov, call, why = ue_region.find(img, TEXT_END, RO_OFF, DATA_OFF)
        self.assertEqual((off, s, x1_mov, call), (NNINIT + 0xC, 1, None, NNINIT + 0x10))   # the store of x1, the bl after it
        self.assertIn(f"reserved at {NNINIT + 0x10:#x} in nninitStartup's {NNINIT:#x}, its size stored from x1 at {NNINIT + 0xC:#x}", why)

    def test_the_csel_form_of_unreal_engine_4_27_and_5(self):
        off, s, x1_mov, call, why = ue_region.find(module(csel=True), TEXT_END, RO_OFF, DATA_OFF)
        self.assertEqual((off, s, x1_mov, call), (NNINIT + 0x14, 1, None, NNINIT + 0x18))   # the store of the chosen x1, the bl after it
        self.assertIn(f'its size stored from x1 at {NNINIT + 0x14:#x}', why)

    def test_the_size_set_again_after_the_store_is_found_with_it(self):
        off, s, x1_mov, call, why = ue_region.find(module(x1_after=True), TEXT_END, RO_OFF, DATA_OFF)
        self.assertEqual((off, s, x1_mov, call), (NNINIT + 0xC, 8, NNINIT + 0x10, NNINIT + 0x14))   # the store of x8, the mov x1, x8 after it, the bl
        self.assertIn(f'x1 set from it at {NNINIT + 0x10:#x}', why)

    def test_without_the_option_the_symbol_or_the_import_nothing_is_gated(self):
        for img, why in ((module(option=False), 'no engine region option'),
                         (module(nninit=False), "[RED] Unreal's engine region option but no nninitStartup symbol"),
                         (module(allocate=False), "[RED] Unreal's engine region option but no nn::os::AllocateAddressRegion import")):
            self.assertEqual(ue_region.find(img, TEXT_END, RO_OFF, DATA_OFF), (None, None, None, None, why))


if __name__ == '__main__':
    unittest.main()
