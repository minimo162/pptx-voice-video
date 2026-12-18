from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import hashlib, shutil, tempfile, time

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
    stage.replace(target)
VERSION = '1.1.0'
versioned = dist/f'PptxVoiceVideo-v{VERSION}.zip'
shutil.copyfile(target, versioned)
digest = hashlib.sha256(target.read_bytes()).hexdigest()
for archive in (target, versioned):
    archive.with_suffix('.zip.sha256').write_text(digest+'  '+archive.name+'\n', encoding='ascii')
print('PASS ZIP CRC', len(files)+1, target.stat().st_size, digest)
