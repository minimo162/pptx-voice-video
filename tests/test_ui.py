"""Run separately with python -X utf8 tests/test_ui.py (Playwright and Edge)."""
import secrets
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

HTML = Path(__file__).resolve().parents[1] / 'index.html'
URL = 'http://127.0.0.1/'
HINT = 'ここでは文章を直接編集できません。PowerPoint 下部の『ノート』欄で修正して上書き保存すると、すぐに再読込できます'
EMPTY = 'すべてのスライドで発表者ノートが空欄です。PowerPoint 下部の『ノート』欄に読み上げたい文章を入力して保存してください'
CONFIRM = 'すべてのスライドにノートがないため、無音の動画が出力されます。このまま書き出しますか？'


def deck(notes):
    slides = [dict(id=i, note=text, png=f'1-{i}.png',
                   yomi=dict(text=text, pieces=[dict(text=text)] if text else []))
              for i, text in enumerate(notes, 1)]
    return dict(name='demo.pptx' if slides else '', slides=slides, version='1' if slides else '',
                speed=1, busy=False, changed=False, message='', error='', output=r'C:\demo.mp4',
                rules=[], counts=[], audio='', syntheses=0)


class Screen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(channel='msedge')
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(3000)
        self.get = self.page.locator
        self.token = secrets.token_hex(32).upper()
        self.posts = []
        self.held = {}
        self.addCleanup(self.release_requests)
        self.page.route('http://**/*', self.respond)

    def release_requests(self):
        for route in self.held.values():
            route.abort()
        self.page.unroute_all(behavior='wait')

    def respond(self, route):
        req = route.request
        path = urlsplit(req.url).path
        if path == '/':
            return route.fulfill(path=HTML)
        if req.headers.get('x-token') != self.token:
            return route.fulfill(status=403)
        if path.endswith('.png'):
            return route.fulfill(content_type='image/svg+xml',
                                 body='<svg xmlns="http://www.w3.org/2000/svg" width="16" height="9"/>')
        if path == '/api/heartbeat':
            return route.fulfill(body='{}')
        if req.method == 'POST':
            self.posts.append(path)
            if path == '/api/dict':
                rules = req.post_data_json['rules']
                self.state.update(rules=rules, counts=[0]*len(rules))
            else:
                self.held[path] = route
                return
        route.fulfill(json=self.state)

    def start(self, notes, rules=()):
        self.state = deck(notes)
        self.state.update(rules=list(rules), counts=[0]*len(rules))
        self.page.goto(URL + '#' + self.token)
        self.get('#note' if notes else '#choose').wait_for()

    def press(self, button, action):
        with self.page.expect_request(URL + 'api/' + action):
            button.click()
        if action != 'dict':
            expect(button).to_be_disabled()

    def test_update(self):
        self.start(['原文'])
        notice = self.get('#update')
        button = self.get('#update-run')
        expect(notice).to_be_hidden()
        self.state['update'] = dict(available=True, version='0.0.4', compatible=True)
        expect(notice).to_be_visible()
        expect(notice).to_contain_text('新しい版（v0.0.4）があります')
        expect(button).to_have_text('更新して再起動')
        self.state['busy'] = True
        expect(button).to_be_disabled()
        self.state['busy'] = False
        expect(button).to_be_enabled()
        self.assertEqual(self.page.evaluate('shifts'), [])
        self.press(button, 'update')
        expect(button).to_contain_text('更新しています…')
        self.assertEqual(self.posts, ['/api/update'])

    def test_update_long_title(self):
        self.page.set_viewport_size(dict(width=1024, height=760))
        self.state = deck(['原文'])
        self.state['name'] = '長い資料名' * 25 + '.pptx'
        self.page.goto(URL + '#' + self.token)
        self.get('#note').wait_for()
        bounds = self.get('#meta').bounding_box()
        self.state['update'] = dict(available=True, version='0.0.4', compatible=True)
        expect(self.get('#update-run')).to_be_visible()
        self.assertEqual(self.get('#meta').bounding_box(), bounds)
        self.page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
        self.assertEqual(self.page.evaluate('shifts'), [])

    def test_incompatible_update(self):
        self.start([])
        expect(self.get('#update')).to_be_hidden()
        self.state['update'] = dict(available=True, version='0.0.4', compatible=False)
        warning = '新しい版（v0.0.4）は音声エンジンの更新が必要です。配布元の ZIP を入れ直してください'
        expect(self.page.get_by_text(warning, exact=True)).to_be_visible()
        expect(self.get('#update-run')).to_be_hidden()
        self.page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
        self.assertEqual(self.page.evaluate('shifts'), [])

    def test_unlaunched(self):
        self.page.clock.install()
        self.page.add_init_script("""window.calls = []
            const send = window.fetch
            window.fetch = (...args) => { calls.push(args[0]); return send(...args) }""")
        for url in (HTML.as_uri() + '#' + self.token, URL):
            with self.subTest(url=url.split('#')[0]):
                self.page.goto(url)
                self.page.clock.run_for(6500)
                self.page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide'))")
                self.assertEqual(self.page.evaluate('calls'), [])
                expect(self.get('body')).to_have_text(
                    'フォルダ内の『動画をつくる』（動画をつくる.cmd）をダブルクリックして起動してください',
                    use_inner_text=True)
                expect(self.get('.app')).not_to_be_visible()

    def test_note_and_reload(self):
        self.start(['原文'])
        expect(self.get('.script-head')).to_contain_text('文章・空行の修正は PowerPoint のノート欄で保存 → 再読込')
        self.get('#note').click()
        self.assertIn(HINT, self.get('body').inner_text())
        for button in (self.get('#warning-reload'), self.get('#reload')):
            self.state.update(changed=True, message='資料が更新されました。')
            expect(self.get('#warning')).to_contain_text('資料が更新されました。')
            expect(self.get('#export')).to_be_disabled()
            expect(self.get('#warning-reload')).to_have_text('今すぐ再読込')
            expect(self.get('#warning-reload')).to_be_visible()
            self.press(button, 'load')
            expect(button).to_contain_text('読み込んでいます…')
            self.state = deck(['修正済み'])
            self.state['version'] = str(len(self.posts)+1)
            self.held.pop('/api/load').fulfill(json=self.state)
            expect(self.get('#export')).to_be_enabled()
            expect(self.get('#note')).to_have_text('修正済み')
            expect(self.get('#warning')).not_to_be_visible()
        self.assertEqual(self.posts, ['/api/load']*2)

    def test_keyboard(self):
        self.start(['原文'])
        self.get('#note').focus()
        self.page.keyboard.press('a')
        self.assertIn(HINT, self.get('body').inner_text())
        expect(self.get('#note')).to_have_text('原文')

    def test_open(self):
        self.start([])
        button = self.get('#choose')
        self.press(button, 'open')
        expect(button).to_contain_text('選択ウィンドウを開いています…', timeout=1200)
        for msg in ('読み込んでいます…', '読み込んでいます… (1 枚)'):
            self.state.update(busy=True, message=msg)
            expect(button).to_contain_text(msg)
        self.held.pop('/api/open').fulfill(json=deck(['原文']))
        self.get('#note').wait_for()

    def test_audio(self):
        self.start(['試聴'])
        button = self.get('#play')
        label = button.inner_text()
        seek = self.get('#seek').bounding_box()
        self.press(button, 'audio')
        expect(button).to_contain_text('音声を作成中…', timeout=1200)
        self.assertEqual(self.get('#seek').bounding_box(), seek)
        self.held.pop('/api/audio').fulfill(json=dict(self.state, error='音声合成に失敗しました。'))
        expect(button).to_be_enabled()
        expect(button).to_have_text(label, use_inner_text=True)

    def test_progress(self):
        self.start(['原文', '', '三', '四', '五'])
        self.assertNotIn(EMPTY, self.get('body').inner_text())
        dialogs = []
        self.page.on('dialog', lambda d: (dialogs.append(d.message), d.accept()))
        button = self.get('#export')
        label = button.inner_text()
        bounds = button.bounding_box()
        self.assertLessEqual(bounds['x'] + bounds['width'], self.page.viewport_size['width'])
        self.press(button, 'export')
        self.assertEqual(dialogs, [])
        for msg in ('音声準備中 (2/5)…', '動画書き出し中 (12秒)…', '動画書き出し中 (13秒)…'):
            self.state.update(busy=True, message=msg)
            expect(button).to_contain_text(msg, timeout=2000)
            expect(button).to_be_disabled()
            self.assertEqual(button.bounding_box(), bounds)
        self.state.update(busy=False, message='書き出しました')
        self.held.pop('/api/export').fulfill(json=self.state)
        expect(button).to_be_enabled()
        expect(button).to_have_text(label)

    def test_empty(self):
        dialogs = []
        self.page.on('dialog', lambda d: (dialogs.append(d.message),
                                          d.dismiss() if len(dialogs)==1 else d.accept()))
        self.start(['', ''])
        self.assertIn(EMPTY, self.get('body').inner_text())
        self.assertEqual(dialogs, [])
        button = self.get('#export')
        button.click()
        self.assertEqual(dialogs, [CONFIRM])
        self.assertEqual(self.posts, [])
        self.press(button, 'export')
        self.assertEqual(dialogs, [CONFIRM, CONFIRM])
        self.assertEqual(self.posts, ['/api/export'])
        self.held.pop('/api/export').fulfill(json=self.state)
        expect(self.get('#done')).to_be_visible()

    def drag_wind(self):
        note = self.get('#note')
        note.scroll_into_view_if_needed()
        left, right, y = note.evaluate("""note => {
            const text = note.querySelector('ruby')?.firstChild || note.firstChild
            const i = text.data.indexOf('風')
            const range = document.createRange()
            range.setStart(text, i)
            range.setEnd(text, i+1)
            const box = range.getBoundingClientRect()
            return [box.left+1, box.right-1, box.top+box.height/2]
        }""")
        mouse = self.page.mouse
        mouse.move(left, y)
        mouse.down()
        mouse.move(right, y, steps=6)
        mouse.up()
        self.assertTrue(self.get('#quick').is_visible())
        self.assertEqual(self.get('#term').input_value(), '風')

    def test_preview_rule_impact(self):
        notes = ['春の風', '和風のデザイン', '風邪対策']
        for texts, words, candidate, hits, slides in [
            (notes, [], '風', 3, [1, 2, 3]),
            (notes, ['春の風'], '風', 2, [2, 3]),
            (['東京都と東京', '東京都'], ['東京', '東京都'], '東京', 1, [1]),
            (['ABCD', 'ab', 'ABAB'], ['BCD'], 'AB', 3, [1, 3]),
            (['AAA'], [], 'AA', 1, [1]),
        ]:
            with self.subTest(candidate=candidate, words=words):
                self.page.goto('about:blank')
                self.start(texts, [dict(word=w, reading='よみ') for w in words])
                expect(self.get('#note')).to_have_text(texts[0])
                before = self.page.evaluate('state')
                result = self.page.evaluate('word => previewRuleImpact(word)', candidate)
                self.assertEqual(result, dict(totalHits=hits, slideCount=len(slides), slides=slides))
                self.assertEqual(self.page.evaluate('state'), before)

    def test_quick_impact_registered_phrase(self):
        phrase = dict(word='春の風', reading='はるのかぜ')
        self.start(['春の風', '和風のデザイン', '風邪対策'], [phrase])
        self.state['slides'][0]['yomi'] = dict(text=phrase['reading'], hits=1,
                                               pieces=[dict(text='春の風', reading=phrase['reading'])])
        self.state['counts'] = [1]
        self.page.evaluate('next => render(next)', self.state)
        self.drag_wind()
        self.assertIn('全 2箇所（スライド 2, 3）に効きます', self.get('#quick').inner_text())

    def test_quick_impact_local_repetition(self):
        self.start(['春の風と風', '夏'])
        self.drag_wind()
        impact = self.get('#term-impact')
        self.assertIn('このスライドの 2箇所に効きます', impact.inner_text())
        self.assertIn('読み分けたいときは前後の文字ごと選びます', impact.inner_text())
        self.get('#term').fill('雪')
        self.assertEqual(impact.inner_text().strip(), '')

    def test_quick_impact_many_slides(self):
        self.start(['春の風'] * 5)
        self.drag_wind()
        impact = self.get('#term-impact')
        self.assertTrue(impact.is_visible())
        self.assertIn('全 5箇所（スライド 1, 2 ほか計5枚）に効きます', impact.inner_text())
        self.get('#term').fill('春の風')
        self.assertEqual(impact.inner_text().strip(), '全 5箇所（スライド 1, 2 ほか計5枚）に効きます')

    def test_word_impact(self):
        self.start([])
        word = self.get('#word')
        impact = self.get('#word-impact')
        word.fill('風')
        self.assertEqual(impact.text_content().strip(), '')
        self.state = deck(['春の風と風', '和風'])
        self.page.evaluate('next => render(next)', self.state)
        self.assertEqual(impact.inner_text(), 'この資料で 3箇所（スライド 1, 2）に該当')
        word.fill('春の風')
        self.get('#reading').fill('はるのかぜ')
        self.press(self.get('#save'), 'dict')
        expect(word).to_have_value('')
        self.assertEqual(impact.text_content().strip(), '')
        word.fill('風')
        self.assertEqual(impact.inner_text(), 'この資料で 2箇所（スライド 1, 2）に該当')
        self.get('#rules').get_by_role('button', name='編集').click()
        self.assertEqual(impact.inner_text(), 'この資料で 1箇所（スライド 1）に該当')
        self.get('#cancel').click()
        self.assertEqual(impact.text_content().strip(), '')

    def assert_contrast(self, locator):
        self.assertTrue(locator.is_visible())
        ratio = locator.evaluate(r"""el => {
            const rgb = value => value.match(/[\d.]+/g).map(Number)
            const luminance = color => {
                const [r,g,b] = color.map(v => v/255).map(v =>
                    v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4)
                return .2126*r + .7152*g + .0722*b
            }
            let bg = [255,255,255]
            const ancestors = []
            for(let node=el; node; node=node.parentElement) ancestors.unshift(node)
            const blend = ([r,g,b,a=1]) => [r,g,b].map((v,i) => a*v+(1-a)*bg[i])
            for(const node of ancestors) bg = blend(rgb(getComputedStyle(node).backgroundColor))
            const fg = blend(rgb(getComputedStyle(el).color))
            const a = luminance(fg), b = luminance(bg)
            return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)
        }""")
        self.assertGreaterEqual(ratio, 4.5)
        return ratio

    def test_impact_display(self):
        warning = '読み分けたいときは前後の文字ごと選びます'
        summary = '全 3箇所（スライド 1, 2, 3）に効きます'
        for width in (375, 480, 780, 781, 959, 960, 1024, 1280, 1920):
            with self.subTest(width=width):
                self.page.goto('about:blank')
                self.page.set_viewport_size(dict(width=width, height=900))
                self.start(['春の風', '和風のデザイン', '風邪対策'])
                expect(self.get('#note')).to_have_text('春の風')
                self.get('#note').scroll_into_view_if_needed()
                self.page.evaluate("""async () => {
                    await document.fonts.ready
                    window.painted = () => new Promise(resolve =>
                        requestAnimationFrame(() => requestAnimationFrame(() => resolve())))
                    await painted()
                    if(!PerformanceObserver.supportedEntryTypes.includes('layout-shift'))
                        throw Error('layout-shift unsupported')
                    window.shifts = []
                    window.observer = new PerformanceObserver(list => shifts.push(...list.getEntries()))
                    observer.observe({type:'layout-shift'})
                }""")
                self.drag_wind()
                quick = self.get('#quick')
                self.assertIn(summary, quick.inner_text())
                if width <= 780:
                    box = quick.bounding_box()
                    self.assertLessEqual(box['y'] + box['height'], self.get('.dict').bounding_box()['y'])
                self.assertIn(warning, quick.inner_text())
                hint = quick.get_by_text(warning, exact=True)
                self.assertTrue(hint.evaluate("""el => {
                    const probe = document.createElement('span')
                    probe.style.color = 'var(--warn)'
                    el.append(probe)
                    const same = getComputedStyle(el).color === getComputedStyle(probe).color
                    probe.remove()
                    return same
                }"""))
                ratios = [self.assert_contrast(quick.get_by_text(summary, exact=True)),
                          self.assert_contrast(hint)]
                term = self.get('#term')
                impact = self.get('#term-impact')
                for value, expected in [('春の風', 'このスライドの 1箇所に効きます'),
                                        ('春', 'このスライドの 1箇所に効きます'),
                                        ('', '')]:
                    term.fill(value)
                    self.assertEqual(impact.inner_text().strip(), expected)
                    self.page.evaluate('painted()')
                term.fill('風邪')
                self.assertIn(warning, impact.inner_text())
                self.page.evaluate('painted()')
                self.page.keyboard.press('Escape')
                self.page.evaluate('painted()')
                manual = self.get('#word-impact')
                for value, expected in [('風', 'この資料で 3箇所（スライド 1, 2, 3）に該当'),
                                        ('雪', 'この資料での該当 0箇所（次回以降も共通適用）'),
                                        ('', '')]:
                    self.get('#word').fill(value)
                    self.assertEqual(manual.inner_text().strip(), expected)
                    if expected:
                        ratios.append(self.assert_contrast(manual))
                    self.page.evaluate('painted()')
                shift = self.page.evaluate("""() => {
                    shifts.push(...observer.takeRecords())
                    observer.disconnect()
                    return shifts.reduce((sum, entry) => sum+entry.value, 0)
                }""")
                print(f'{width}px CLS={shift:.4f} min contrast={min(ratios):.2f}')
                self.assertEqual(shift, 0)

    def test_selection(self):
        cases = [(' •-「BS/PL」、', 'BS/PL'), ('（『.NET』）。', '.NET'),
                 ('【(C#)】，．', 'C#'), ('社内-用語,', '社内-用語')]
        self.start([raw for raw, _ in cases])
        for i, (_, word) in enumerate(cases):
            with self.subTest(word=word):
                self.get('#rail button').nth(i).click()
                self.get('#note').evaluate("""note => {
                    getSelection().selectAllChildren(note)
                    note.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}))
                }""")
                expect(self.get('#quick')).to_be_visible()
                self.assertNotIn(HINT, self.get('body').inner_text())
                term = self.get('#term')
                self.assertEqual(term.evaluate("el => el.value ?? el.innerText"), word)
                expect(term).to_be_editable()
                term.fill('変更語')
                self.get('#pronounce').fill('へんこうご')
                self.press(self.get('#quick button.btn-tonal'), 'dict')
                expect(self.get('#rules b')).to_have_text('変更語')
                self.assertEqual(self.state['rules'], [dict(word='変更語', reading='へんこうご')])

    def test_undo(self):
        rules = [dict(word='東京', reading='とうきょう'), dict(word='大阪', reading='おおさか')]
        self.start(['原文'], rules)
        undo = self.page.get_by_text('元に戻す', exact=True)
        for i, rule in enumerate(rules):
            entry = self.get('#rules .entry').filter(has_text=rule['word'])
            self.press(entry.get_by_text('削除', exact=True), 'dict')
            expect(entry).to_have_count(0)
            self.assertEqual(self.state['rules'], rules[i+1:])
            self.assertIn(rule['word']+' を削除しました', self.get('body').inner_text())
            expect(undo).to_be_visible()
        self.press(undo, 'dict')
        expect(undo).not_to_be_visible()
        expect(self.get('#rules b')).to_have_text('大阪')
        self.assertEqual(self.state['rules'], rules[1:])
        self.press(self.get('#rules').get_by_text('削除', exact=True), 'dict')
        expect(undo).to_be_visible()
        self.get('#word').fill('京都')
        self.get('#reading').fill('きょうと')
        self.press(self.get('#save'), 'dict')
        expect(self.get('#rules b')).to_have_text('京都')
        expect(undo).not_to_be_visible()


if __name__ == '__main__':
    unittest.main()
