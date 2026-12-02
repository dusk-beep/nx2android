"""The shader split's check against the profile's tables (nxnative/scripts/build_ipa_from_nsp.py split_shaders): a profile with its tables must match the split's, data row
for data row; a profile without its tables yet (one ported from seedds/nxnative, which keeps them for two games) takes the split's into its folder once, with its other tables
started empty. The split itself is replaced: it writes the tables and its log line. No game files needed."""
import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'nxnative/dm/tools')); sys.path.insert(0, str(REPO / 'nxnative/dm/games'))
import game   # noqa: E402

NAMES = ('shader_map.tsv', 'shader_facts.tsv', 'shader_pairs.tsv')
OTHERS = ('shader_map.tsv.conflicts.tsv', 'bf_want.tsv', 'pso_manifest.tsv')
TABLES = {'shader_map.tsv': '# kind: evidence\npackage\tindex\tstage\tdm_ctl_sha16\tsource\ndata\t0\tvs\tabc\tmain\n',
          'shader_facts.tsv': '# Answer table for translation queries\nabc\t{}\n', 'shader_pairs.tsv': '# kind: evidence\nv\tp\n'}


class ProfileTables(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('build_ipa_from_nsp', REPO / 'nxnative/scripts/build_ipa_from_nsp.py')
        self.nsp = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.nsp)
        tmp = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, tmp)
        self.prof = tmp / '010003402954C000'; self.prof.mkdir(); (tmp / 'shader').mkdir(); (tmp / 'logs').mkdir()
        (self.prof / 'game.tsv').write_text('title_id\t010003402954C000\nname\tGRIME II\n', encoding='utf-8')
        self.g = game.Game(self.prof); self.pkg = tmp / 'shader' / 'pkg'; self.logs = tmp / 'logs'
        self.tables = dict(TABLES)
        def run(cmd, log, env=None, cwd=None, on_line=None):   # shader_split.py: its three tables are its last three arguments
            for p, n in zip(cmd[-3:], NAMES): Path(p).write_text(self.tables[n], encoding='utf-8')
            Path(log).write_text('shaders: 12 (8 in main)\n')
        mock.patch.object(self.nsp, 'run', side_effect=run).start()
        for name in ('swap_in', 'PROG'): mock.patch.object(self.nsp, name).start()
        mock.patch.object(self.nsp, 'rmtree', side_effect=lambda p: shutil.rmtree(p, ignore_errors=True)).start()   # the real removal, of the temporary folder only
        mock.patch.object(self.nsp, 'package_key', return_value='key').start()
        self.addCleanup(mock.patch.stopall)

    def split(self): return self.nsp.split_shaders('python3', REPO / 'nxnative', [], [], self.pkg, {}, self.logs, self.g, False)

    def test_a_profile_without_tables_takes_the_splits_once(self):
        self.assertIsNone(self.split())
        for n in NAMES: self.assertEqual(self.g.table(n).read_text(encoding='utf-8'), TABLES[n])
        for n in OTHERS: self.assertEqual(self.g.table(n).read_text(encoding='utf-8'), self.nsp.EMPTY_TABLES[n])
        self.nsp.PROG.end.assert_called_with('12 shaders; the profile had no tables: they are written into ' + str(self.g.dir))
        self.assertEqual(self.split(), 'key')   # the next port checks them: the same game files, so it goes on
        self.nsp.PROG.end.assert_called_with('12 shaders')
        self.tables['shader_map.tsv'] = TABLES['shader_map.tsv'] + 'data\t1\tvs\tdef\tmain\n'
        with self.assertRaisesRegex(self.nsp.BuildError, 'the split shader tables differ from game profile 010003402954C000'): self.split()


if __name__ == '__main__':
    unittest.main()
