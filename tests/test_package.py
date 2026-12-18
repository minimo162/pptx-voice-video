import hashlib
import json
import re
import sys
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
    def test_archive(self):
        name = 'PptxVoiceVideo.zip'
        path = ROOT / 'dist' / name
        with ZipFile(path) as archive:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(path.with_suffix('.zip.sha256').read_text(encoding='ascii'),
                             f'{digest}  {name}\n')
            names = archive.namelist()
            self.assertEqual([n for n in names if not n.startswith('app/')], [CMD])
            self.assertTrue({'app/' + SCRIPT, 'app/index.html', 'app/runtime/Local.dll',
                             'app/runtime/vv-tts.exe'} <= set(names))
            self.assertEqual(archive.read('app/dictionary.json'), b'[]')
            for source in ('index.html', SCRIPT):
                self.assertEqual(archive.read('app/' + source), (ROOT / source).read_bytes())
            cmd = archive.read(CMD)
            self.assertTrue(cmd.isascii())
            self.assertNotRegex(cmd.replace(b'\r\n', b''), rb'[\r\n]')
            # ZIP local time has two-second granularity. Allow time for compression.
            built = datetime.fromtimestamp(path.stat().st_mtime)
            for entry in archive.infolist():
                age = built - datetime(*entry.date_time)
                self.assertTrue(0 <= age.total_seconds() < 300, (entry.filename, age))

    def test_public_update(self):
        folder = ROOT / 'dist/public-update'
        asset = 'PptxVoiceVideo-app.zip'
        self.assertCountEqual([p.name for p in folder.iterdir()],
                              [asset, 'manifest.json', 'SHA256SUMS.txt'])
        names = ['app/' + SCRIPT, 'app/index.html', 'app/runtime/Local.dll', 'app/runtime/vv-tts.exe']
        with ZipFile(folder / asset) as archive, ZipFile(ROOT / 'dist/PptxVoiceVideo.zip') as full:
            self.assertCountEqual(archive.namelist(), names)
            for name in names:
                self.assertTrue(archive.read(name))
                self.assertEqual(archive.read(name), full.read(name))
        hashes = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                  for name in [asset, 'manifest.json']}
        self.assertCountEqual((folder / 'SHA256SUMS.txt').read_text('ascii').splitlines(),
                              [f'{digest}  {name}' for name, digest in hashes.items()])
        manifest = json.loads((folder / 'manifest.json').read_bytes())
        self.assertEqual(manifest, dict(version='0.0.5', minRuntime=1, asset=asset,
                                        sha256=hashes[asset], size=(folder / asset).stat().st_size))

    def test_version_source_and_public_scan(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tests') as tmp:
            base = Path(tmp)
            with ZipFile(ROOT / 'dist/PptxVoiceVideo.zip') as full:
                for name in full.namelist():
                    target = base / name.removeprefix('app/')
                    target.parent.mkdir(exist_ok=True, parents=True)
                    target.write_bytes(full.read(name) if not name.startswith('app/runtime/') else b'x')
            script = base / SCRIPT
            source, count = re.subn(rb"(?m)^(\$AppVersion\s*=\s*['\"])0\.0\.5(?=['\"])", rb"\g<1>2.3.4",
                                    script.read_bytes())
            self.assertEqual(count, 1)
            source, count = re.subn(rb"(?m)^(\$RuntimeEpoch\s*=\s*)1\b", rb"\g<1>7", source)
            self.assertEqual(count, 1)
            script.write_bytes(source)
            command = [sys.executable, '-X', 'utf8', ROOT/'dev/package.py']
            subprocess.run(command, cwd=base, check=True, capture_output=True)
            manifest = json.loads((base/'dist/public-update/manifest.json').read_bytes())
            self.assertEqual((manifest['version'], manifest['minRuntime']), ('2.3.4', 7))
            script.write_bytes(source.replace(b'2.3.4', b'invalid'))
            self.assertNotEqual(subprocess.run(command, cwd=base, capture_output=True).returncode, 0)
            script.write_bytes(source)
            for name in (SCRIPT, 'index.html', 'runtime/Local.dll', 'runtime/vv-tts.exe'):
                with self.subTest(name=name):
                    target = base/name
                    clean = target.read_bytes()
                    target.write_bytes(clean + rb'C:\Users\fixture\private')
                    self.assertNotEqual(subprocess.run(command, cwd=base, capture_output=True).returncode, 0)
                    target.write_bytes(clean)

    def test_publish_whatif(self):
        # Resolve gh locally and record calls even if the publisher catches errors.
        script = r"""
        $ErrorActionPreference = 'Stop'
        function gh {
            $global:LASTEXITCODE = 0
            if ($args[0] -eq 'api' -and $args[1] -eq 'repos/minimo162/vpack/releases/latest') {
                return 'allin-test-public'
            }
            if ($args[0] -eq 'release' -and $args[1] -eq 'view') {
                $global:LASTEXITCODE = $global:viewExit
                return
            }
            $global:unexpected = $true
            throw 'Unexpected gh invocation'
        }
        $global:unexpected = $false
        foreach ($global:viewExit in 0,1) {
            & ./dev/Publish-PublicUpdate.ps1 -WhatIf
            if ($global:unexpected) {exit 1}
        }
        """
        subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', script],
                       cwd=ROOT, check=True)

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
