import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import sources


def change(old, new, context='untouched'):
    return f'--- a/value\n+++ b/value\n@@ -1,2 +1,2 @@\n {context}\n-{old}\n+{new}\n'


class PatchStackTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # This is the common CI layout: build workspace INSIDE the fork. A
        # naive `git apply` can return success while skipping every hunk.
        subprocess.run(['git', 'init', '-q', self.root], check=True)
        self.linux = self.root / 'work' / 'linux'
        self.linux.mkdir(parents=True)
        self.target = self.linux / 'value'
        self.target.write_text('untouched\nbase\n')
        self.t2 = self.root / 't2'
        self.t2.mkdir()
        self.local = self.root / 'patches'
        self.local.mkdir()
        self.first = self.t2 / 'z.patch'
        self.first.write_text(change('base', 'step1'))
        self.last = self.local / 'a.patch'
        self.last.write_text(change('step1', 'step2'))
        self.series = self.local / 'series'
        self.series.write_text('t2/z.patch\na.patch\n')

    def apply(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return sources.apply_series(self.linux, sources.collect_series(self.local, self.t2))

    def test_series_order_overrides_names_inside_checkout(self):
        result = self.apply()
        self.assertEqual(self.target.read_text(), 'untouched\nstep2\n')
        self.assertEqual([e['name'] for e in result], ['t2/z.patch', 'a.patch'])

    def test_conflicting_context_stops_series_without_fuzz(self):
        self.last.write_text(change('step1', 'wrong', 'changed context'))
        after = self.local / 'later.patch'
        after.write_text(change('step1', 'should-not-run'))
        self.series.write_text('t2/z.patch\na.patch\nlater.patch\n')
        with self.assertRaisesRegex(ValueError, 'patch conflict: a.patch'):
            self.apply()
        self.assertEqual(self.target.read_text(), 'untouched\nstep1\n')

    def test_new_upstream_patch_cannot_be_silently_skipped(self):
        (self.t2 / 'extra.diff').write_text(change('base', 'different'))
        with self.assertRaisesRegex(ValueError, 'unlisted=.*extra.diff'):
            self.apply()
        self.assertEqual(self.target.read_text(), 'untouched\nbase\n')

    def test_archive_keeps_nested_patch_but_not_local_private_files(self):
        nested = self.local / 'debian'
        nested.mkdir()
        self.last.rename(nested / self.last.name)
        self.series.write_text('t2/z.patch\ndebian/a.patch\n')
        (nested / 'firmware.bin').write_bytes(b'private')
        dest = self.root / 'exported'
        sources.export_local(self.local, sources.collect_series(self.local, self.t2), dest)
        self.assertEqual({p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file()},
                         {'series', 'debian/a.patch'})
        self.assertEqual((dest / 'debian/a.patch').read_bytes(), (nested / 'a.patch').read_bytes())

    def test_duplicate_cannot_substitute_for_missing_input(self):
        self.series.write_text('a.patch\na.patch\n')
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.apply()


if __name__ == '__main__':
    unittest.main()
