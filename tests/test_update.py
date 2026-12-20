"""After Build-Release.ps1 run python -X utf8 tests/test_update.py on Windows."""
import hashlib
import io
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import unittest
import warnings
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT/'dist/public-update'
ASSET = 'PptxVoiceVideo-app.zip'
SCRIPT = 'Invoke-PptxVoiceVideo.ps1'
FILES = (SCRIPT, 'index.html', 'runtime/Local.dll', 'runtime/vv-tts.exe')
RULES = [dict(word='DX', reading='ディーエックス')]


def worker_pids():
    output = subprocess.check_output(['tasklist.exe', '/FI', 'IMAGENAME eq vv-tts.exe', '/FO', 'CSV', '/NH'])
    return set(re.findall(rb'(?im)^"vv-tts\.exe","(\d+)"', output))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        fixture = self.server.fixture
        self.server.paths.append(self.path)
        for prefix, target in (('/releases/latest/download/', '/releases/download/v0.0.7/'),
                               ('/releases/download/v0.0.7/', '/release/')):
            if self.path.startswith(prefix):
                self.send_response(302)
                self.send_header('Location', target + self.path.removeprefix(prefix))
                self.end_headers()
                return
        if self.path == '/release/manifest.json':
            fixture.cache = self.headers.get('Cache-Control', '')
            fixture.requested.set()
            if fixture.slow:
                time.sleep(3.8)
            if fixture.redirect and self.server is fixture.origin:
                self.send_response(302)
                self.send_header('Location', fixture.redirect)
                self.end_headers()
                return
            if fixture.missing:
                self.send_error(404)
                return
            data = json.dumps(fixture.manifest).encode() + fixture.padding
        elif self.path == '/release/' + ASSET:
            fixture.downloading.set()
            fixture.resume.wait(10)
            data = fixture.payload
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except ConnectionError:
            if not fixture.slow:
                raise


class Update(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = json.loads((PUBLIC/'manifest.json').read_bytes())
        cls.payload = (PUBLIC/ASSET).read_bytes()
        with ZipFile(io.BytesIO(cls.payload)) as archive:
            cls.new = {name: archive.read('app/' + name) for name in FILES}

    def server(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.fixture = self
        server.paths = []
        thread = threading.Thread(target=server.serve_forever, args=(0.05,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        out = ROOT/'out'
        out.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=out)))
        with ZipFile(ROOT/'dist/パワポ読み上げ動画.zip') as full:
            full.extractall(self.root)
        self.app = self.root/'app'
        self.manifest = self.release.copy()
        self.assertEqual(self.manifest['version'], '0.0.7')
        self.old = {}
        for name in FILES:
            target = self.app/name
            data = target.read_bytes()
            self.assertEqual(data, self.new[name])
            if name == SCRIPT:
                data, count = re.subn(rb"(?m)^(\$AppVersion\s*=\s*['\"])0\.0\.7(?=['\"])",
                                      rb"\g<1>0.0.2", data)
                self.assertEqual(count, 1)
            else:
                # Distinguish skipped replacements even for unchanged PE files.
                data += b'\r\n '
            target.write_bytes(data)
            self.old[name] = data
        dictionary = self.app/'dictionary.json'
        dictionary.write_text(json.dumps(RULES, ensure_ascii=False, indent=2), encoding='utf8')
        self.keep = {p: p.read_bytes() for p in (dictionary, self.root/'動画をつくる.cmd')}
        self.requested = threading.Event()
        self.downloading = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        self.redirect = None
        self.missing = False
        self.slow = False
        self.padding = b''
        self.origin = self.server()

    def api(self, action):
        conn = HTTPConnection(self.address, timeout=45)
        try:
            body = b'{}' if action == 'update' else None
            conn.request('GET' if action == 'status' else 'POST', '/api/' + action, body,
                         {'X-Token': self.token})
            response = conn.getresponse()
            data = response.read()
            return response.status, json.loads(data) if data and response.status == 200 else {}
        finally:
            conn.close()

    def stop(self):
        try:
            if self.process.poll() is None and self.address:
                self.assertEqual(self.api('close')[0], 200)
            self.assertEqual(self.process.wait(10), 0)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
        self.assertFalse(worker_pids() - self.before)
        for path, data in self.keep.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list(self.app.glob('_update_*')), [])
        self.assertEqual(list(self.root.glob('pptx_vv_*')), [])

    def launch(self, compatible=True, prefix='/release/'):
        url = f'http://127.0.0.1:{self.origin.server_port}{prefix}manifest.json'
        env = dict(os.environ, PPTX_VV_UPDATE_URL=url, TEMP=str(self.root), TMP=str(self.root))
        self.before = worker_pids()
        self.address = None
        self.process = subprocess.Popen(
            ['powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass',
             '-File', self.app/SCRIPT, '-NoBrowser'], cwd=self.root, env=env, stdout=subprocess.PIPE)
        self.addCleanup(self.stop)
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(self.process.stdout.readline()), daemon=True).start()
        endpoint = urlsplit(lines.get(timeout=15).decode('ascii').strip())
        self.assertEqual(endpoint.hostname, '127.0.0.1')
        self.address, self.token = endpoint.netloc, endpoint.fragment
        self.assertTrue(self.requested.wait(5))
        deadline = time.monotonic() + 4
        while True:
            code, state = self.api('status')
            self.assertEqual(code, 200)
            self.assertFalse(state['error'])
            self.assertEqual(state['rules'], RULES)
            if 'update' in state or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        self.assertIn('no-cache', self.cache.lower())
        expected = ['/release/manifest.json']
        if prefix != '/release/':
            expected[:0] = [prefix + 'manifest.json', '/releases/download/v0.0.7/manifest.json']
        self.assertEqual(self.origin.paths, expected)
        if compatible is None:
            self.assertNotIn('update', state)
            self.check_files(self.app, self.old)
        else:
            self.assertEqual(state['update'], dict(available=True, version=self.manifest['version'],
                                                   compatible=compatible))

    def check_files(self, folder, expected):
        for name, data in expected.items():
            self.assertEqual((folder/name).read_bytes(), data, name)

    def reject(self):
        code, state = self.api('update')
        if code == 200:
            self.assertTrue(state['error'])
        else:
            self.assertIn(code, (400, 409, 422))
        self.check_files(self.app, self.old)
        self.assertEqual(list(self.app.glob('_update_*')), [])
        return state

    def test_apply(self):
        for name in FILES:
            previous = self.app/'_backup'/name
            previous.parent.mkdir(parents=True, exist_ok=True)
            previous.write_bytes(b'previous')
        self.launch()
        self.resume.clear()
        with ThreadPoolExecutor() as pool:
            pending = pool.submit(self.api, 'update')
            try:
                self.assertTrue(self.downloading.wait(5))
                self.assertEqual(self.api('update')[0], 409)
            finally:
                self.resume.set()
            self.assertEqual(pending.result()[0], 200)
        self.assertEqual(self.process.wait(10), 0)
        self.assertIn(b'UPDATED 0.0.7', self.process.stdout.read().splitlines())
        self.check_files(self.app, self.new)
        self.check_files(self.app/'_backup', self.old)

    def test_latest_redirects(self):
        prefix = '/releases/latest/download/'
        url = 'https://github.com/minimo162/pptx-voice-video' + prefix + 'manifest.json'
        self.assertIn(url.encode('utf-16-le'), self.new['runtime/Local.dll'])
        self.launch(prefix=prefix)
        self.assertEqual(self.api('update')[0], 200)
        self.assertEqual(self.process.wait(10), 0)
        self.assertEqual(self.origin.paths[3:], [prefix + ASSET, '/releases/download/v0.0.7/' + ASSET,
                                                '/release/' + ASSET])
        self.check_files(self.app, self.new)

    def test_hash(self):
        self.manifest['sha256'] = '0'*64
        self.launch()
        self.reject()
        self.assertTrue(self.downloading.is_set())

    def test_size(self):
        self.manifest['size'] += 1
        self.launch()
        self.reject()

    def test_incompatible(self):
        self.manifest['minRuntime'] = 99
        self.launch(False)
        self.reject()
        self.assertFalse(self.downloading.is_set())

    def test_missing(self):
        self.missing = True
        self.launch(None)

    def test_same_version(self):
        self.manifest['version'] = '0.0.2'
        self.launch(None)

    def test_numeric_version(self):
        self.manifest['version'] = '0.0.10'
        self.launch()

    def test_manifest_timeout(self):
        self.slow = True
        self.launch(None)

    def test_asset_limit(self):
        self.manifest['size'] = 5*1024*1024 + 1
        self.launch(None)
        self.assertFalse(self.downloading.is_set())

    def test_asset_name(self):
        self.manifest['asset'] = '../other.zip'
        self.launch(None)

    def test_manifest_limit(self):
        self.padding = b' ' * 16384
        self.launch(None)

    def test_redirect_port(self):
        other = self.server()
        self.redirect = f'http://127.0.0.1:{other.server_port}/release/manifest.json'
        self.launch(None)
        self.assertEqual(other.paths, [])

    def bad_zip(self, name, data):
        entries = [('app/'+key, value) for key, value in self.new.items()]
        if not data:
            entries[-1] = (name, data)
        else:
            entries.append((name, data))
        buf = io.BytesIO()
        with ZipFile(buf, 'w') as archive, warnings.catch_warnings():
            warnings.filterwarnings('ignore', message='Duplicate name:')
            for entry, content in entries:
                archive.writestr(entry, content)
        self.payload = buf.getvalue()
        self.manifest.update(size=len(self.payload), sha256=hashlib.sha256(self.payload).hexdigest())
        self.launch()
        self.reject()
        self.assertTrue(self.downloading.is_set())
        self.assertFalse((self.app/'unexpected').exists())
        self.assertFalse((self.root/'unexpected').exists())

    def test_extra(self):
        self.bad_zip('app/unexpected', b'x')

    def test_duplicate(self):
        self.bad_zip('app/index.html', b'x')

    def test_traversal(self):
        self.bad_zip('app/../unexpected', b'x')

    def test_empty(self):
        self.bad_zip('app/runtime/vv-tts.exe', b'')

    def test_rollback(self):
        self.launch()
        # A normal Windows read handle permits backup reads but denies delete/replace.
        with (self.app/'runtime/vv-tts.exe').open('rb'), ThreadPoolExecutor() as pool:
            pending = pool.submit(self.api, 'update')
            replaced = False
            while not replaced and not pending.done():
                try:
                    replaced |= (self.app/SCRIPT).read_bytes() == self.new[SCRIPT]
                # Windows can return a transient missing name during File.Replace.
                except (PermissionError, FileNotFoundError):
                    pass
                time.sleep(0.01)
            code, state = pending.result()
        self.assertTrue(replaced, 'No intermediate replacement observed')
        self.assertEqual(code, 200)
        self.assertIn('更新に失敗したため元の版に戻しました', state['error'])
        self.check_files(self.app, self.old)


if __name__ == '__main__':
    unittest.main()
