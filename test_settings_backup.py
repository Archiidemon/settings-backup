import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
import zipfile

from settings_backup import restore, save, sources, safe_name


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        (self.source / 'settings.txt').write_text('original ✓', encoding='utf-8')
        (self.source / 'nested').mkdir()
        (self.source / 'nested' / 'binary.dat').write_bytes(bytes(range(256)))
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({'app': str(self.source)}), encoding='utf-8')
        self.archive = self.root / 'backup.zip'
        self.dest = self.root / 'restored'

    def test_preview_and_round_trip(self):
        self.assertEqual([name for _, name in sources(self.config)],
                         ['app/nested/binary.dat', 'app/settings.txt'])
        self.assertFalse(self.archive.exists())
        self.assertEqual(save(self.config, self.archive), 2)
        self.assertEqual(restore(self.archive, self.dest), 2)
        for path in self.source.rglob('*'):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (self.dest / 'app' / path.relative_to(self.source)).read_bytes())

    def test_existing_files_require_confirmation(self):
        save(self.config, self.archive)
        restore(self.archive, self.dest)
        target = self.dest / 'app/settings.txt'
        target.write_text('keep me')
        self.assertEqual(restore(self.archive, self.dest), 0)
        self.assertEqual(target.read_text(), 'keep me')
        restore(self.archive, self.dest, lambda _: False)
        self.assertEqual(target.read_text(), 'keep me')
        approved = []
        restore(self.archive, self.dest, lambda p: approved.append(p) or p == target)
        self.assertIn(target, approved)
        self.assertEqual(target.read_text(encoding='utf-8'), 'original ✓')

    def test_existing_backup_is_not_overwritten(self):
        self.archive.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):
            save(self.config, self.archive)
        self.assertEqual(self.archive.read_bytes(), b'keep')

    def test_cli_eof_declines_overwrite(self):
        save(self.config, self.archive)
        restore(self.archive, self.dest)
        target = self.dest / 'app/settings.txt'
        target.write_text('keep')
        result = subprocess.run([sys.executable, str(Path(__file__).with_name('settings_backup.py')),
                                 'restore', str(self.archive), str(self.dest)],
                                input='', text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Restored 0 files', result.stdout)
        self.assertEqual(target.read_text(), 'keep')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows junction test')
    def test_destination_junction_is_rejected(self):
        save(self.config, self.archive)
        outside = self.root / 'outside'
        outside.mkdir()
        self.dest.mkdir()
        junction = self.dest / 'app'
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(outside)],
                       check=True, capture_output=True)
        try:
            with self.assertRaises(ValueError):
                restore(self.archive, self.dest)
            self.assertEqual(list(outside.iterdir()), [])
        finally:
            junction.rmdir()

    def test_unsafe_archive_paths(self):
        for name in ('../escape', '/absolute', 'C:/escape', 'app/a:stream',
                     'app/CON.txt', 'app/trailing.'):
            with self.subTest(name=name):
                with zipfile.ZipFile(self.archive, 'w') as z:
                    z.writestr(name, 'bad')
                with self.assertRaises(ValueError):
                    restore(self.archive, self.dest)
                self.assertFalse(self.dest.exists())
        # ZipFile normalizes backslashes when building ZIPs on Windows.
        with self.assertRaises(ValueError):
            safe_name('app\\escape')

    def test_case_collisions(self):
        with zipfile.ZipFile(self.archive, 'w') as z:
            z.writestr('app/A.txt', 'a')
            z.writestr('app/a.txt', 'b')
        with self.assertRaises(ValueError):
            restore(self.archive, self.dest)

    def test_file_appearing_after_preflight_is_preserved(self):
        from unittest.mock import patch
        save(self.config, self.archive)
        original_read = zipfile.ZipFile.read
        def create_conflict(z, info, *args, **kwargs):
            target = self.dest / info.filename
            target.write_bytes(b'created meanwhile')
            return original_read(z, info, *args, **kwargs)
        with patch.object(zipfile.ZipFile, 'read', create_conflict):
            self.assertEqual(restore(self.archive, self.dest), 0)
        self.assertEqual((self.dest / 'app/settings.txt').read_bytes(), b'created meanwhile')


if __name__ == '__main__':
    unittest.main()
