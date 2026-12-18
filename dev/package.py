from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import hashlib, json, re, tempfile, time


def release_info(data):
    source = data.decode('utf-8-sig')
    version, = re.findall(r"(?m)^\$AppVersion='([0-9]+\.[0-9]+\.[0-9]+)'\r?$", source)
    epoch, = re.findall(r'(?m)^\$RuntimeEpoch=([1-9][0-9]*)\r?$', source)
    if max(map(int, [*version.split('.'), epoch])) > 2147483647:
        raise ValueError('Invalid release version')
    return dict(version=version, minRuntime=int(epoch))


def public_update(full, folder):
    forbidden = re.compile(
        rb'(?i)[a-z]:[\\/]+users[\\/]|/home/|/users/|[\w.+-]+@[\w.-]+\.[a-z]{2,}|'
        rb'\.(?:sharepoint|onmicrosoft)\.com|-----BEGIN [A-Z ]*PRIVATE KEY-----|'
        rb'github_pat_|gh[pousr]_[a-z0-9]{20}|(?:password|api[_-]?key|secret|token)["\x27]?\s*[:=]\s*["\x27][\w.-]{12,}')
    members = ['app/'+name for name in (files[1], files[2], 'runtime/Local.dll', 'runtime/vv-tts.exe')]
    asset = folder/'PptxVoiceVideo-app.zip'
    with ZipFile(full) as source, ZipFile(asset, 'w') as archive:
        info = release_info(source.read(members[0]))
        for name in members:
            data = source.read(name)
            if forbidden.search(data.replace(b'\0', b'')):
                raise ValueError('Private data in '+name)
            archive.writestr(ZipInfo(name, built), data, ZIP_DEFLATED)
    with ZipFile(asset) as archive:
        if archive.namelist() != members or archive.testzip() or asset.stat().st_size > 5*1024*1024:
            raise ValueError('Invalid update ZIP')
    manifest = folder/'manifest.json'
    info.update(asset=asset.name, sha256=hashlib.sha256(asset.read_bytes()).hexdigest(), size=asset.stat().st_size)
    manifest.write_text(json.dumps(info, indent=2), encoding='utf8')
    sums = folder/'SHA256SUMS.txt'
    sums.write_text(''.join(f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n'
                            for p in (asset, manifest)), encoding='ascii')
    public = dist/'public-update'
    public.mkdir(exist_ok=True)
    for path in (asset, sums, manifest):
        path.replace(public/path.name)
    print('PASS public update', info)


files = ['動画をつくる.cmd', 'Invoke-PptxVoiceVideo.ps1', 'index.html']
files += ['runtime/'+x for x in (
    'voicevox_core.dll voicevox_onnxruntime.dll onnxruntime.dll 1.vvm '
    'core-license.txt TERMS.txt third-party-notices.html vv-tts.exe Local.dll').split()]
files += ['runtime/open_jtalk_dic_utf_8-1.11/'+x for x in (
    'char.bin COPYING left-id.def matrix.bin pos-id.def rewrite.def right-id.def sys.dic unk.dic').split()]
for f in files:
    if not Path(f).stat().st_size:
        raise ValueError(f)
cmd = Path(files[0]).read_bytes()
if not cmd.isascii() or b'\n' in cmd.replace(b'\r\n', b''):
    raise ValueError('Launcher encoding')
dist = Path('dist')
dist.mkdir(exist_ok=True)
target = dist/'PptxVoiceVideo.zip'
built = time.localtime()[:6]
names = [files[0]] + ['app/'+f for f in files[1:]]
dictionary = 'app/dictionary.json'
with tempfile.TemporaryDirectory(dir=dist) as tmp:
    stage = Path(tmp)/target.name
    with ZipFile(stage,'w') as z:
        for f, name in zip(files, names, strict=True):
            z.writestr(ZipInfo(name, built), Path(f).read_bytes(), ZIP_DEFLATED, 3)
        z.writestr(ZipInfo(dictionary, built), b'[]')
    with ZipFile(stage) as z:
        if z.namelist()!=names+[dictionary] or z.testzip() or z.read(dictionary)!=b'[]':
            raise ValueError('ZIP verification failed')
    public_update(stage, Path(tmp))
    stage.replace(target)
digest = hashlib.sha256(target.read_bytes()).hexdigest()
target.with_suffix('.zip.sha256').write_text(digest+'  '+target.name+'\n', encoding='ascii')
print('PASS ZIP CRC', len(files)+1, target.stat().st_size, digest)
