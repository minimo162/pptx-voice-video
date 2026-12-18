"""Windows session acceptance tests. Run after Build-Release.ps1 with psutil installed."""
import ctypes
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from zipfile import ZipFile

import psutil

ROOT = Path(__file__).resolve().parents[1]
PS = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass']
USER = ctypes.windll.user32

# Signal successful rendering through the window title without polling the server.
# Leave pagehide traffic untouched so a close on reload remains detectable.
PROBE = b"""
<script>
const observeReady = setInterval(() => {
  if (!state || !document.body.classList.contains('ready')) return
  clearInterval(observeReady)
  if (performance.getEntriesByType('navigation')[0].type === 'reload') {
    document.title = 'session-reloaded'
    return
  }
  const send = window.fetch
  window.fetch = (url, options) => url === '/api/close'
    ? send(url, options) : new Promise(() => {})
  document.title = 'session-paused'
  setTimeout(() => location.reload(), 25000)
}, 50)
</script>
"""


def app_window(pid, marker):
    matches = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(handle, _):
        hwnd = ctypes.c_void_p(handle)
        owner = ctypes.c_ulong()
        USER.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and USER.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(512)
            USER.GetWindowTextW(hwnd, title, len(title))
            if marker in title.value:
                matches.append(hwnd)
        return True

    USER.EnumWindows(visit, 0)
    return matches[0] if matches else None


class Session(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT/'tests')))

    def test_edge_session(self):
        existing = [p for p in psutil.process_iter(['name']) if (p.info['name'] or '').lower() == 'powerpnt.exe']
        with ZipFile(ROOT/'dist/PptxVoiceVideo.zip') as archive:
            archive.extractall(self.root)
        app = self.root/'app'
        html = app/'index.html'
        source = html.read_bytes()
        self.assertEqual(source.count(b'</body>'), 1)
        html.write_bytes(source.replace(b'</body>', PROBE + b'</body>'))
        env = dict(os.environ, TMP=str(self.root),
                   PPTX_VV_UPDATE_URL='http://127.0.0.1:1/manifest.json')
        proc = subprocess.Popen(PS + ['-File', app/'Invoke-PptxVoiceVideo.ps1'],
                                env=env, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            parent = psutil.Process(proc.pid)

            def wait_for(check, label):
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline:
                    self.assertIsNone(proc.poll(), label)
                    result = check()
                    if result:
                        return result
                    time.sleep(.1)
                self.fail(label)

            def find_edge():
                for child in parent.children():
                    if child.name() == 'msedge.exe' and any(
                            arg.startswith('--app=') for arg in child.cmdline()):
                        return child

            edge = wait_for(find_edge, 'dedicated Edge did not start')
            wait_for(lambda: app_window(edge.pid, 'session-paused'), 'initial render')
            folders = list(self.root.glob('pptx_vv_*'))
            self.assertEqual(len(folders), 1)
            paused = time.monotonic()
            hwnd = wait_for(lambda: app_window(edge.pid, 'session-reloaded'), 'F5-equivalent reload')
            self.assertGreaterEqual(time.monotonic() - paused, 20)
            self.assertTrue('--disable-background-mode' in edge.cmdline())
            children = parent.children(recursive=True)
            self.assertIn(edge, children)
            self.assertTrue(USER.PostMessageW(hwnd, 0x10, 0, 0))  # WM_CLOSE
            self.assertEqual(proc.wait(timeout=8), 0)
            self.assertFalse(psutil.wait_procs(children, timeout=2)[1])
            self.assertFalse(list(self.root.glob('pptx_vv_*')))
            self.assertTrue(all(p.is_running() for p in existing))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    def run_session(self, script):
        setup = r"""
$ErrorActionPreference = 'Stop'
[void][Reflection.Assembly]::LoadFrom((Resolve-Path runtime/Local.dll).Path)
$s = [VideoSession]::new($env:SESSION_DIR)
$pulse = [VideoSession].GetField('pulse', 'Instance,NonPublic')
try {
    $s.Publish('{}')
"""
        result = subprocess.run(PS + ['-Command', setup + script + '\n} finally { $s.Dispose() }'],
                                cwd=ROOT, env=dict(os.environ, SESSION_DIR=str(self.root)),
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))

    def test_no_browser_api_activity(self):
        self.run_session(r"""
    $url = [uri]$s.Listen('', $true)
    if ($s.Expired -or $pulse.GetValue($s) -lt [datetime]::UtcNow.AddMinutes(9).Ticks) {
        throw 'missing initial grace'
    }
    $client = [Net.WebClient]::new()
    $client.Proxy = $null
    $client.BaseAddress = $url.GetLeftPart('Authority') + '/'
    $pulse.SetValue($s, [datetime]::UtcNow.AddSeconds(-16).Ticks)
    try {
        [void]$client.DownloadString('api/status')
        throw 'missing token accepted'
    } catch [Net.WebException] {
        if ($_.Exception.Response.StatusCode -ne 403) { throw }
    }
    if (!$s.Expired) { throw 'anonymous request extended session' }
    $client.Headers['X-Token'] = $url.Fragment.Substring(1)
    [void]$client.DownloadString('api/status')
    if ($s.Expired) { throw 'authenticated status did not refresh pulse' }
    [void]$client.UploadString('api/close', '')
    if (!$s.Expired) { throw 'close ignored' }
""")

    def test_window_replacement_and_loss(self):
        self.run_session(r"""
    Add-Type -AssemblyName System.Windows.Forms
    [void]$s.Listen('', $false)
    $process = [Diagnostics.Process]::GetCurrentProcess()
    $s.AttachBrowser($process)
    $first = [Windows.Forms.Form]::new()
    $next = [Windows.Forms.Form]::new()
    try {
        $first.Show()
        if ($s.Expired) { throw 'first window rejected' }
        $pulse.SetValue($s, [datetime]::UtcNow.AddHours(-1).Ticks)
        if ($s.Expired) { throw 'captured window expired on stale pulse' }
        $next.Show()
        $first.Close()
        if ($s.Expired) { throw 'replacement window lost' }
        $pulse.SetValue($s, [datetime]::UtcNow.Ticks)
        $next.Close()
        if (!$s.Expired) { throw 'live process outlasted last window' }
    } finally {
        $first.Dispose()
        $next.Dispose()
        $process.Dispose()
    }
""")

    def test_startup_and_handoff(self):
        self.run_session(r"""
    [void]$s.Listen('', $false)
    $info = [Diagnostics.ProcessStartInfo]::new('powershell.exe', '-NoProfile -Command "[Console]::ReadLine()"')
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardInput = $true
    $child = $s.Start($info)
    $s.AttachBrowser($child)
    $attached = [VideoSession].GetField('attached', 'Instance,NonPublic')
    $attached.SetValue($s, [datetime]::UtcNow.AddSeconds(-55).Ticks)
    $pulse.SetValue($s, [datetime]::UtcNow.AddSeconds(-90).Ticks)
    if ($s.Expired) { throw 'startup cut short' }
    $attached.SetValue($s, [datetime]::UtcNow.AddSeconds(-61).Ticks)
    $pulse.SetValue($s, [datetime]::UtcNow.Ticks)
    if (!$s.Expired) { throw 'windowless startup prolonged by pulse' }
    $child.StandardInput.Close()
    if (!$child.WaitForExit(3000)) { throw 'child did not exit' }
    $pulse.SetValue($s, [datetime]::UtcNow.AddSeconds(-55).Ticks)
    if ($s.Expired) { throw 'handoff grace cut short' }
    $attached.SetValue($s, [datetime]::UtcNow.AddHours(-1).Ticks)
    $pulse.SetValue($s, [datetime]::UtcNow.AddHours(-1).Ticks)
    if (!$s.Expired) { throw 'handoff did not expire' }
""")
