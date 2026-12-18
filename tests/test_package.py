import hashlib
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
CMD = '動画をつくる.cmd'
SCRIPT = 'Invoke-PptxVoiceVideo.ps1'


class Package(unittest.TestCase):
    def test_archives(self):
        for name in ('PptxVoiceVideo.zip', 'PptxVoiceVideo-v1.1.0.zip'):
            path = ROOT / 'dist' / name
            with self.subTest(name=name), ZipFile(path) as archive:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertEqual(path.with_suffix('.zip.sha256').read_text(encoding='ascii'),
                                 f'{digest}  {name}\n')
                names = archive.namelist()
                self.assertEqual([n for n in names if not n.startswith('app/')], [CMD])
                self.assertTrue({'app/' + SCRIPT, 'app/index.html', 'app/runtime/Local.dll',
                                 'app/runtime/vv-tts.exe'} <= set(names))
                self.assertEqual(archive.read('app/dictionary.json'), b'[]')
                cmd = archive.read(CMD)
                self.assertTrue(cmd.isascii())
                self.assertNotRegex(cmd.replace(b'\r\n', b''), rb'[\r\n]')
                # ZIP local time has two-second granularity. Allow time for compression and copy.
                built = datetime.fromtimestamp(path.stat().st_mtime)
                for entry in archive.infolist():
                    age = built - datetime(*entry.date_time)
                    self.assertTrue(0 <= age.total_seconds() < 300, (entry.filename, age))

    def test_launcher_priority(self):
        for packaged in (False, True):
            with self.subTest(packaged=packaged), tempfile.TemporaryDirectory(dir=ROOT/'tests') as tmp:
                folder = Path(tmp)
                shutil.copyfile(ROOT / CMD, folder / CMD)
                (folder / SCRIPT).write_text('exit 21', encoding='ascii')
                if packaged:
                    (folder / 'app').mkdir()
                    (folder / 'app' / SCRIPT).write_text('exit 22', encoding='ascii')
                result = subprocess.run(['cmd.exe', '/d', '/c', str(folder / CMD), '-NoBrowser'],
                                        cwd=folder, timeout=15)
                self.assertEqual(result.returncode, 22 if packaged else 21)


if __name__ == '__main__':
    unittest.main()
