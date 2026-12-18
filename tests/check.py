import io, json, struct, subprocess, sys, wave
from pathlib import Path
from urllib.request import Request, urlopen
from pptx import Presentation

root = Path(sys.argv[1])
with subprocess.Popen(['cmd.exe','/d','/c',str(root/'動画をつくる.cmd'),'-NoBrowser'],
                      cwd=root, stdout=subprocess.PIPE) as app:
    base, token = app.stdout.readline().decode('ascii').strip().split('#')
    assert base.startswith('http://127.0.0.1:')
    try:
        html = urlopen(base, timeout=5).read().decode('utf-8')
        assert 'X-Token' in html
        assert 'フォルダ内の『動画をつくる』（動画をつくる.cmd）をダブルクリックして起動してください' in html
    finally:
        urlopen(Request(base+'api/close', data=b'', headers={'X-Token':token}), timeout=5).close()
        assert app.wait(25)==0
print('PASS extracted launcher HTTP')

buf = io.BytesIO()
with wave.open(buf,'wb') as w:
    w.setparams((1,2,24000,0,'NONE','NONE'))
    w.writeframes(bytes(48000))
raw = buf.getvalue()
(root/'odd.wav').write_bytes(raw[:4]+struct.pack('<I',len(raw)+4)+raw[8:12]+b'JUNK\x03\0\0\0abc\0'+raw[12:])
phrase = 'これは動画の読み上げテストです。'
with subprocess.Popen([root/'app/runtime/vv-tts.exe','--worker'], stdin=subprocess.PIPE,
                      stdout=subprocess.PIPE, stderr=root.joinpath('worker.log').open('wb')) as p:
    def speech(key, speed, text=phrase):
        path = root/(key+'.wav')
        request = dict(id=key, speed=speed, text=text, pause=.7, out=str(path))
        p.stdin.write((json.dumps(request)+'\n').encode())
        p.stdin.flush()
        line = p.stdout.readline()
        assert line.startswith(b'VVJSON:'), line
        reply = json.loads(line[7:])
        assert reply['ok'] and reply['id']==key, reply
        with wave.open(str(path)) as wav:
            assert wav.getframerate()==24000 and wav.getsampwidth()==2 and wav.getnchannels()==1
            return wav.readframes(wav.getnframes())
    normal = speech('first',1)
    fast = speech('fast',1.1)
    pair = speech('pair',1.1,phrase+'\n\n'+phrase)
    assert 0 < len(fast) < len(normal)
    assert len(pair)==2*len(fast)+33600 and not any(pair[len(fast):-len(fast)])
    p.stdin.close()
    assert p.wait(15)==0
print('PASS worker first, 1.1x, 0.7s silence',len(normal)/48000,len(fast)/48000)
deck = Presentation()
slide = deck.slides.add_slide(deck.slide_layouts[0])
slide.shapes.title.text = '動画テスト'
slide.notes_slide.notes_text_frame.text = phrase
deck.core_properties.author = 'Test'
deck.core_properties.last_modified_by = 'Test'
deck.save(root/'demo.pptx')
