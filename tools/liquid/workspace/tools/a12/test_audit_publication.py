"""Prevent empty mountpoint handling from losing completed audit reports."""
from pathlib import Path
import tempfile
import unittest
from audit_system02 import prepare_publication


class Publication(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        for name in ('a12', 'repaired', 'historical'):
            (self.work/name).mkdir()
        (self.work/'result.log').write_text('synthetic evidence')

    def test_empty_mountpoints_removed_evidence_retained(self):
        prepare_publication(self.work, ('a12', 'repaired', 'historical'))
        self.assertEqual([p.name for p in self.work.iterdir()], ['result.log'])

    def test_nonempty_mountpoint_rejected_without_partial_cleanup(self):
        (self.work/'historical'/'unexpected').write_text('fixture')
        with self.assertRaisesRegex(ValueError, 'mountpoint not empty'):
            prepare_publication(self.work, ('a12', 'repaired', 'historical'))
        self.assertTrue((self.work/'a12').is_dir())
        self.assertTrue((self.work/'result.log').is_file())

    def test_unexpected_directory_rejected(self):
        (self.work/'unexpected').mkdir()
        with self.assertRaisesRegex(ValueError, 'unexpected evidence'):
            prepare_publication(self.work, ('a12', 'repaired', 'historical'))
        self.assertTrue((self.work/'a12').is_dir())

    def test_symlink_evidence_rejected(self):
        (self.work/'redirect.log').symlink_to(self.work/'result.log')
        with self.assertRaisesRegex(ValueError, 'unexpected evidence'):
            prepare_publication(self.work, ('a12', 'repaired', 'historical'))


if __name__ == '__main__':
    unittest.main()
