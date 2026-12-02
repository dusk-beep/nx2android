"""The loader's two patch areas (patch_nso.py TWO: a text longer than a b reaches gets its patch area before the base for the sites under SPLIT and a second one after the image,
at BACK_OFF / BACK_LEN of the fixups header): read_layout takes the two keys and refuses a wrong pair; map_image (Android host) copies the front area before the base, as before,
and the back area to the end of the image, sealed read-only + execute like the text. The core functions are cut out of loader.c and compiled with stubs. No game files needed."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402
import host_cc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LOADER = 'nxnative/dm/host/loader.c'

HARNESS_HEAD = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <setjmp.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

// module_t as loader.c's functions use it (dm.h)
typedef struct {
    char name[16];
    uint8_t *base;
    size_t size;
    uint64_t text_end, ro_off, data_off, key_page_off, key_page_size;
    uint64_t fps_state_off;
    int64_t patch_off;
    uint64_t image_size, file_image_len, patch_len;
    uint64_t back_off, back_len;
    char build_id[33];
    unsigned key_idx[4];
} module_t;
enum { KEY_N = 4 };

static char died[1024];
static jmp_buf resume;
static int dying;   // a die outside a setjmp is a failure of the harness itself
static void die(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt); vsnprintf(died, sizeof died, fmt, ap); va_end(ap);
    if (!dying) { fprintf(stderr, "unexpected die: %s\n", died); exit(1); }
    longjmp(resume, 1);
}
static void install_key_page(module_t *m) { memset(m->base + m->key_page_off, 0xAB, m->key_page_size); }
'''

HARNESS_MAIN = r'''
#define IMAGE 0x30000ul          // text + ro + data in the file (FILE_IMAGE_LEN)
#define BSS 0x10000ul
#define KEY_PAGE 0x40000ul       // (IMAGE + BSS) rounded to 16 KB
#define BACK 0x50000ul           // the second patch area: the key page rounded up to 64 KB
#define BACK_LEN 0x4000ul
#define PRE 0x10000ul            // the front area before the base
#define FRONT 0x180ul            // code in the front area; the rest of its 16 KB is padding

static uint8_t image[IMAGE], front[FRONT], backcode[0x40];
static int failed;
static void check(int ok, const char *what) { if (!ok) { failed++; printf("FAIL %s\n", what); } }

static void write_layout(const char *dir, const char *name, int64_t patch_off, uint64_t image_size, uint64_t file_len, uint64_t back_off, uint64_t back_len, int two) {
    char path[1024]; snprintf(path, sizeof path, "%s/%s.fixups.tsv", dir, name);
    FILE *f = fopen(path, "w"); assert(f);
    fprintf(f, "# PATCH_OFF\t%s%#llx\n# KEY_PAGE_OFF\t%#llx\n# KEY_PAGE_SIZE\t0x4000\n# TEXT_END\t0x10000\n# RO_OFF\t0x10000\n# DATA_OFF\t0x18000\n",
            patch_off < 0 ? "-" : "", (unsigned long long)(patch_off < 0 ? -patch_off : patch_off), (unsigned long long)KEY_PAGE);   // as the rewriter prints it: -0x10000
    fprintf(f, "# IMAGE_SIZE\t%#llx\n# FILE_IMAGE_LEN\t%#llx\n", (unsigned long long)image_size, (unsigned long long)file_len);
    if (two) fprintf(f, "# BACK_OFF\t%#llx\n# BACK_LEN\t%#llx\n", (unsigned long long)back_off, (unsigned long long)back_len);
    fprintf(f, "# KEY_K18_IDX\t0\n# KEY_KTLS_IDX\t1\n# KEY_KTLR_IDX\t2\n# KEY_KGATE_IDX\t3\n# TARGET\tandroid\n# BUILD_ID\t00112233445566778899aabbccddeeff\n");
    fclose(f);
}
static void write_module(const char *dir, const char *name, size_t front_bytes, size_t back_bytes) {
    char path[1024]; snprintf(path, sizeof path, "%s/%s.patched.bin", dir, name);
    FILE *f = fopen(path, "wb"); assert(f);
    fwrite(image, 1, sizeof image, f);
    fwrite(front, 1, front_bytes, f);   // the front area, padded to 16 KB in the file (TWO) or ending the file (one area)
    static uint8_t zero[0x4000];
    if (back_bytes) { fwrite(zero, 1, 0x4000 - front_bytes, f); fwrite(backcode, 1, sizeof backcode, f); fwrite(zero, 1, BACK_LEN - sizeof backcode, f); }
    fclose(f);
}
// A child writes or reads at p: 1 when it crashed with SIGSEGV (the page is sealed), 0 when it went on, -1 on another outcome
static int crashes(void *p, int write) {
    pid_t pid = fork();
    if (pid == 0) { if (write) *(volatile uint8_t *)p = 1; else (void)*(volatile uint8_t *)p; _exit(0); }
    int st; waitpid(pid, &st, 0);
    if (WIFSIGNALED(st) && WTERMSIG(st) == SIGSEGV) return 1;
    return WIFEXITED(st) && WEXITSTATUS(st) == 0 ? 0 : -1;
}
static int refuse(module_t *m, const char *dir, void (*fn)(module_t *, const char *)) {
    dying = 1;
    if (setjmp(resume) == 0) { fn(m, dir); dying = 0; return 0; }
    dying = 0; return 1;
}

int main(int argc, char **argv) {
    const char *dir = argv[1];
    for (size_t i = 0; i < sizeof image; i++) image[i] = (uint8_t)(i * 7 + 1);
    for (size_t i = 0; i < sizeof front; i++) front[i] = (uint8_t)(i * 3 + 2);
    for (size_t i = 0; i < sizeof backcode; i++) backcode[i] = (uint8_t)(i * 5 + 3);

    // ---- a module with two patch areas ----
    module_t m; memset(&m, 0, sizeof m); strcpy(m.name, "main");
    write_layout(dir, "main", -(int64_t)PRE, BACK + BACK_LEN, IMAGE, BACK, BACK_LEN, 1); write_module(dir, "main", sizeof front, sizeof backcode);
    read_layout(&m, dir);
    check(m.patch_off == -(int64_t)PRE && m.back_off == BACK && m.back_len == BACK_LEN && m.image_size == BACK + BACK_LEN && m.file_image_len == IMAGE, "read_layout takes PATCH_OFF, BACK_OFF, BACK_LEN, IMAGE_SIZE and FILE_IMAGE_LEN");
    if (setjmp(resume) == 0) { dying = 1; map_image(&m, dir); dying = 0; } else { printf("FAIL map_image died: %s\n", died); return 1; }
    uint8_t *base = m.base;
    check(m.size == BACK + BACK_LEN && m.patch_len == 0x4000, "the image runs to the end of the back area; the front area is one 16 KB page");
    check(!memcmp(base, image, IMAGE), "the image part is at the base");
    check(!memcmp(base - PRE, front, sizeof front), "the front area is PATCH_OFF before the base");
    int zeros = 1; for (uint64_t i = sizeof front; i < 0x4000; i++) if ((base - PRE)[i]) zeros = 0;
    check(zeros, "the front area's padding to 16 KB is zero");
    check(!memcmp(base + BACK, backcode, sizeof backcode), "the back area is at BACK_OFF");
    zeros = 1; for (uint64_t i = sizeof backcode; i < BACK_LEN; i++) if (base[BACK + i]) zeros = 0;
    zeros = zeros && !memcmp(base + IMAGE, (uint8_t[KEY_PAGE - IMAGE]){0}, KEY_PAGE - IMAGE);
    for (uint64_t i = KEY_PAGE + 0x4000; i < BACK; i++) if (base[i]) zeros = 0;
    check(zeros, "bss, the gap after the key page and the back area's padding are zero");
    check(base[KEY_PAGE] == 0xAB && base[KEY_PAGE + 0x3FFF] == 0xAB && base[KEY_PAGE + 0x4000] == 0, "the key page lies between bss and the back area");
    base[IMAGE + 0x100] = 5; check(base[IMAGE + 0x100] == 5, "bss is writable");
    check(crashes(base - PRE, 1) == 1 && crashes(base - PRE, 0) == 0, "the front area is read-only + execute");
    check(crashes(base + BACK, 1) == 1 && crashes(base + BACK, 0) == 0, "the back area is read-only + execute");
    check(crashes(base + 0x8000, 1) == 1 && crashes(base + 0x8000, 0) == 0, "the text is read-only + execute");
    check(crashes(base - PRE + 0x4000, 0) == 1, "the gap between the front area and the base is inaccessible");

    // ---- a module with one patch area before the base: the file ends with the patch area (no back keys) ----
    module_t o; memset(&o, 0, sizeof o); strcpy(o.name, "sub");
    write_layout(dir, "sub", -(int64_t)PRE, BACK, IMAGE, 0, 0, 0); write_module(dir, "sub", sizeof front, 0);
    read_layout(&o, dir);
    check(o.back_off == 0 && o.back_len == 0, "no back keys: no back area");
    if (setjmp(resume) == 0) { dying = 1; map_image(&o, dir); dying = 0; } else { printf("FAIL map_image died: %s\n", died); return 1; }
    check(o.size == BACK && o.patch_len == 0x4000 && !memcmp(o.base - PRE, front, sizeof front) && !memcmp(o.base, image, IMAGE), "one area: mapped as before");

    // ---- what read_layout refuses ----
    module_t r; memset(&r, 0, sizeof r); strcpy(r.name, "bad");
    struct { uint64_t off, len, image; int64_t patch; const char *what; } bad[] = {
        {BACK, 0x4001, BACK + 0x4000, -(int64_t)PRE, "BACK_LEN not a multiple of 16 KB"},
        {BACK + 0x1000, 0x4000, BACK + 0x5000, -(int64_t)PRE, "BACK_OFF not a multiple of 16 KB"},
        {KEY_PAGE, 0x4000, KEY_PAGE + 0x4000, -(int64_t)PRE, "BACK_OFF inside the key page's place (before its end)"},
        {BACK, 0x8000, BACK + 0x4000, -(int64_t)PRE, "the back area runs past IMAGE_SIZE"},
        {BACK, 0x4000, BACK + 0x4000, 0x100000, "a back area without the patch area before the base"},
    };
    for (size_t i = 0; i < sizeof bad / sizeof *bad; i++) {
        write_layout(dir, "bad", bad[i].patch, bad[i].image, IMAGE, bad[i].off, bad[i].len, 1);
        check(refuse(&r, dir, read_layout) && strstr(died, "second patch area"), bad[i].what);
    }
    // ---- what map_image refuses ----
    write_layout(dir, "short", -(int64_t)PRE, BACK + BACK_LEN, IMAGE, BACK, BACK_LEN, 1); write_module(dir, "short", sizeof front, 0);   // a file without the back area
    module_t s; memset(&s, 0, sizeof s); strcpy(s.name, "short"); read_layout(&s, dir);
    check(refuse(&s, dir, map_image) && strstr(died, "shorter than FILE_IMAGE_LEN"), "a file shorter than FILE_IMAGE_LEN + BACK_LEN");
    if (failed) { printf("%d check(s) failed\n", failed); return 1; }
    printf("ok\n"); return 0;
}
'''


@unittest.skipUnless(shutil.which('cc') and host_cc.posix(), 'a POSIX host C compiler is required (mmap, mprotect, fork)')
class LoaderTwoAreas(unittest.TestCase):
    def test_the_back_area_is_mapped_at_the_end_of_the_image(self):
        src = csrc.read(LOADER)
        cut = csrc.function(src, 'static void read_layout(module_t *m, const char *dir) {', LOADER) + '\n'
        cut += csrc.between(src, 'static uint8_t *slurp(const char *path, size_t *n) {', '#endif\n\nvoid load_modules(', LOADER)    # slurp, module_slack and the Android map_image (cut from inside the loader's non-Apple branch)
        self.assertIn('m->back_off, raw + sz - back, back', cut)
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'data').mkdir()
            c = Path(d, 'harness.c'); exe = Path(d, 'harness')
            c.write_text(HARNESS_HEAD + cut + HARNESS_MAIN, encoding='utf-8')
            build = subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wno-unused-function', str(c), '-o', str(exe)], capture_output=True, text=True, timeout=120)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe), str(Path(d, 'data'))], capture_output=True, text=True, timeout=120)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn('ok', run.stdout)


if __name__ == '__main__':
    unittest.main()
