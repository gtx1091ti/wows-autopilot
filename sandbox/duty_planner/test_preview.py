"""Browser acceptance for the self-contained file. No installed game, user profile or server."""
import json
from pathlib import Path
import tempfile
import unittest
from playwright.sync_api import sync_playwright, expect

from build import build, catalog

A, B = '4074714928', '3319740208'
ANY = 'any'
ASYM, COOP, OPS = 'asymmetric', 'cooperative', 'operations'


def record():
    return {'schema': 1, 'read_only': True, 'at': 1797415200,
            'in_battle': False, 'do_not_embed': 'PRIVATE-MARKER',
            'changes': [{'fields': {'inventory': {
                'ships': [{'id': int(A), 'locked': False},
                          {'id': int(B), 'locked': True},
                          {'id': 1234, 'locked': False}],
                'modes': [{'type': 'CooperativeBattle', 'status': 0},
                          {'type': 'EventBattle', 'event': 'PCVE058', 'status': 0},
                          {'type': 'EventBattle', 'event': 'PCVE027', 'battleTypeGameParamId': 4266503088, 'status': 0}]
            }}}]}


class PlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        base = Path(tmp.name)
        cls.source = base/'inventory.json'
        cls.source.write_text(json.dumps(record()))
        cls.html = build(base/'plan with space.html', cls.source)
        runtime = sync_playwright().start()
        cls.addClassCleanup(runtime.stop)
        cls.browser = runtime.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.p = self.browser.new_page(viewport={'width':1440, 'height':900}, locale='zh-CN')
        self.addCleanup(self.p.close)
        self.p.set_default_timeout(3200)
        self.el=self.p.locator
        self.mouse=self.p.mouse
        self.issues=[]
        self.p.on('pageerror',lambda e:self.issues.append(str(e)))
        self.p.on('request',lambda r:None if r.url.startswith(('file:', 'data:', 'blob:'))
                  else self.issues.append(r.url))

    def tearDown(self):
        self.assertFalse(self.issues)

    def load(self,profile='extended',view='edit'):
        self.p.goto(self.html.as_uri()+'?pool='+profile+'&view='+view)
        expect(self.el('h1')).to_have_text('自动任务')

    def click(self,name):
        self.el(f'button[data-action="{name}"]:visible').first.click()

    def mode(self,name):
        self.el('.mode-tab[data-mode="'+name+'"]').click()

    def card(self,ship):
        return self.el('.pick[data-ship="'+ship+'"]')

    def row(self,mode):
        return self.el('.segment[data-mode="'+mode+'"]')

    def cell(self,mode,ship):
        return self.row(mode).locator('button[data-sort="ship"][data-ship="'+ship+'"]')

    def lineup(self):
        return self.el('ol.groups').evaluate("""ol=>Array.from(ol.children,g=>[g.dataset.mode,
            ...Array.from(g.querySelectorAll('.slot'),s=>[s.dataset.ship,+s.querySelector('.times b').textContent])])""")

    def qty(self,n):
        self.el('#count').fill(str(n))
        self.el('#count').press('Enter')

    def drag(self,a,b,abort=False):
        a.scroll_into_view_if_needed()
        x,y=[n.bounding_box() for n in (a,b)]
        self.mouse.move(x['x']+x['width']/2,x['y']+x['height']/2)
        self.mouse.down()
        self.mouse.move(y['x']+y['width']/2,y['y']+y['height']/2,steps=9)
        if abort:self.p.keyboard.press('Escape')
        self.mouse.up()
        expect(self.el('.drag-copy')).to_have_count(0)

    def test_build_is_anonymized_and_fail_closed(self):
        self.assertNotIn('PRIVATE-MARKER',self.html.read_text(encoding='utf-8'))
        self.assertEqual(catalog(self.source)['owned'],[A])
        for cause in ['duplicate','renamed','inactive','ambiguous','bool_status']:
            sample=record()
            inv=sample['changes'][0]['fields']['inventory']
            event=inv['modes'][-1]
            if cause=='duplicate':inv['modes'].append(event.copy())
            if cause=='renamed':event['event']='UNREVIEWED'
            if cause=='inactive':event['status']=1
            if cause=='bool_status':event['status']=False
            if cause=='ambiguous':inv['ships'].append(inv['ships'][0].copy())
            path=self.html.parent/'changed.json'
            path.write_text(json.dumps(sample))
            if cause=='ambiguous':self.assertEqual(catalog(path)['owned'],[])
            else:self.assertEqual(catalog(path)['modes'],[COOP])

    def test_blank_to_complete_plan_and_restore(self):
        self.load('pair','start')
        expect(self.el('[data-action=save]')).to_be_disabled()
        self.mode(ASYM)
        expect(self.el('#count')).to_have_count(0)
        self.card(A).click()
        expect(self.el('#count')).to_have_value('1')
        self.click('inc');self.click('inc')
        self.card(B).click();self.qty(4)
        self.click('confirm')
        self.mode(COOP);self.card(ANY).click();self.qty(2)
        self.card(A).click();self.qty(1)
        self.click('confirm')
        expect(self.el('[data-total]')).to_have_text('10')
        self.drag(self.cell(ASYM,B),self.cell(ASYM,A))
        self.drag(self.row(ASYM).locator('.mode-lead'),self.row(COOP).locator('.mode-lead'))
        result=[[COOP,[ANY,2],[A,1]],[ASYM,[B,4],[A,3]]]
        self.assertEqual(self.lineup(),result)
        self.click('save')
        expect(self.el('.is-saved')).to_be_visible()
        self.click('review')
        self.assertEqual(self.el('.range').all_text_contents(),['第 1 – 2 局','第 3 局','第 4 – 7 局','第 8 – 10 局'])
        self.click('back')
        self.p.goto(self.html.as_uri()+'?pool=pair')
        self.assertEqual(self.lineup(),result)
        expect(self.el('.is-saved')).to_be_visible()
        self.click('expand')
        self.row(ASYM).locator('.mode-lead').click()
        self.qty(8);self.click('discard')
        self.assertEqual(self.lineup(),result)

    def test_edit_cancel_remove_and_keyboard(self):
        self.load()
        prev=self.lineup()
        self.card('demo-amagi').click()
        self.qty(25);self.click('dec')
        expect(self.card('demo-amagi').locator('.times b')).to_have_text('24')
        self.mode(COOP)
        expect(self.el('dialog')).to_be_visible()
        self.p.keyboard.press('Escape')
        self.assertEqual(self.lineup()[0][-1],['demo-amagi',24])
        self.click('discard')
        self.assertEqual(self.lineup(),prev)
        self.cell(ASYM,A).press('Alt+ArrowRight')
        self.assertEqual(self.lineup()[0][1],[B,4])
        self.row(COOP).locator('.mode-lead').press('Alt+ArrowUp')
        self.assertEqual(self.lineup()[0][0],COOP)
        self.click('undo');self.click('undo')
        self.assertEqual(self.lineup(),prev)
        self.row(ASYM).locator('.row-remove').click()
        self.click('sheet-0');self.assertEqual(self.lineup(),prev)
        self.row(ASYM).locator('.row-remove').click()
        self.click('sheet-1');self.assertEqual(self.lineup(),prev[1:])
        self.click('undo');self.assertEqual(self.lineup(),prev)
        self.row(ASYM).locator('.delete-card').first.click()
        self.assertEqual(self.lineup()[0],[ASYM,[B,4]])
        self.click('undo');self.assertEqual(self.lineup(),prev)

    def test_finite_counts_and_manual_input(self):
        self.load()
        self.qty(0)
        expect(self.el('#count')).to_have_value('1')
        expect(self.el('[data-action=dec]')).to_be_disabled()
        self.qty(999);expect(self.el('[data-action=inc]')).to_be_disabled()
        self.click('dec');expect(self.el('#count')).to_have_value('998')
        self.qty('');expect(self.el('#count')).to_have_value('998')
        self.qty('５');expect(self.el('#count')).to_have_value('5')
        self.el('#count').press('ArrowUp')
        self.assertEqual(self.lineup()[0][1],[A,6])
        self.click('remove-active');expect(self.card(A)).to_have_attribute('aria-pressed','false')
        self.click('remove-active');expect(self.el('#count')).to_have_count(0)
        self.click('discard')
        self.assertEqual(self.lineup()[0],[ASYM,[A,3],[B,4]])

    def test_ship_pool_filter_scroll_wheel_and_drag(self):
        self.load()
        panel=self.el('.fleet');thumb=self.el('.thumb')
        expect(thumb).to_be_visible()
        expect(self.card('demo-akasta')).to_have_count(0)
        panel.hover();self.mouse.wheel(0,900)
        expect(self.el('.scroll-track')).not_to_have_attribute('aria-valuenow','0')
        box=thumb.bounding_box();bar=self.el('.scroll-track').bounding_box()
        self.mouse.move(box['x']+3,box['y']+4);self.mouse.down()
        self.mouse.move(box['x']+3,bar['y']+1,steps=8);self.mouse.up()
        self.assertLess(panel.evaluate('n=>n.scrollTop'),2)
        self.el('#search').fill('大和')
        self.assertEqual(self.el('.pick').count(),1)
        expect(thumb).to_be_hidden()
        self.card('demo-yamato').click()
        self.el('#search').fill('不存在')
        expect(self.el('.zero')).to_be_visible()
        self.el('#search').press('Escape')
        expect(thumb).to_be_visible()
        self.click('confirm')
        self.mode(COOP)
        expect(self.card('demo-akasta')).to_have_count(1)
        self.click('discard')
        self.cell(ASYM,'demo-yamato').click()
        expect(self.card('demo-yamato')).to_be_in_viewport(ratio=.98)

    def test_original_pool_and_no_ship_no_queue(self):
        self.load('port','start')
        self.mode(ASYM)
        expect(self.el('.pick')).to_have_count(2)
        expect(self.card(B)).to_have_count(0)
        expect(self.el('.mode-tab.operations')).to_be_disabled()
        self.card(A).click();self.qty(4);self.click('confirm')
        self.mode(COOP);self.card(ANY).click();self.qty(6);self.click('confirm')
        self.click('save');self.click('pool')
        self.click('switch-empty')
        self.mode(ASYM)
        expect(self.card(ANY)).to_have_count(0)
        expect(self.el('.zero')).to_be_visible()
        expect(self.el('[data-action=save]')).to_be_disabled()
        self.click('pool');self.click('switch-port')
        self.assertEqual(self.lineup(),[[ASYM,[A,4]],[COOP,[ANY,6]]])

    def test_long_queue_scrolls_and_drag_cancellation(self):
        self.load()
        for id in ['demo-amagi','demo-libertad','demo-veneto','demo-richelieu','demo-iowa']:
            self.card(id).click()
        rail=self.row(ASYM).locator('.rail')
        self.assertGreater(rail.evaluate('n=>n.scrollLeft'),200)
        expect(self.cell(ASYM,'demo-iowa')).to_be_in_viewport(ratio=.95)
        prev=self.lineup()
        self.drag(self.cell(ASYM,'demo-richelieu'),self.cell(ASYM,'demo-iowa'),True)
        self.assertEqual(self.lineup(),prev)
        self.drag(self.cell(ASYM,'demo-richelieu'),self.cell(ASYM,'demo-iowa'))
        self.assertEqual(self.lineup()[0][-1],['demo-richelieu',1])
        self.click('confirm');self.click('save')
        self.assertGreater(self.row(ASYM).locator('.slot').count(),5)
        self.assertEqual(self.lineup()[0][-1],['demo-richelieu',1])

    def test_direct_settings_demo_honours_saved_selection(self):
        self.load('pair','settings')
        expect(self.el('.box-choice[aria-pressed=true]')).to_have_attribute('data-type','2')
        self.el('.box-choice').nth(2).click()
        self.click('save')
        self.load('pair','settings')
        expect(self.el('.box-choice[aria-pressed=true]')).to_have_attribute('data-type','3')

    def test_full_width_settings_and_box_picker(self):
        self.load('pair','start')
        self.click('settings')
        expect(self.el('.box-types')).to_be_hidden()
        collect=self.el('[data-pref="collect"]')
        self.el('.settings-row').nth(3).click()
        expect(self.el('.box-types')).to_be_visible()
        for w,h in [(1920,1080),(1600,900),(1024,768),(880,640),(640,480),(390,844)]:
            self.p.set_viewport_size(dict(width=w,height=h))
            self.assertTrue(self.el('.basic-panel').evaluate("""panel=>{
                const width=panel.clientWidth;
                return [...panel.querySelectorAll('.settings-row')].every(row=>row.offsetWidth===width)
                    && [...panel.querySelectorAll('.box-choice')].every(el=>el.scrollWidth<=el.clientWidth+1 &&
                        el.querySelector('span').getBoundingClientRect().right<=el.querySelector('i').getBoundingClientRect().left+1);
            }"""),(w,h))
        for n in (1,4,3,2):
            self.el('.box-choice').nth(n-1).click()
            expect(collect).to_be_checked()
            expect(self.el('.box-choice[aria-pressed=true]')).to_have_attribute('data-type',str(n))
        self.el('.settings-row').nth(3).click()
        expect(self.el('.box-types')).to_be_hidden()
        self.el('.settings-row').nth(3).click()
        expect(self.el('.box-choice[aria-pressed=true]')).to_have_attribute('data-type','2')

    def test_prefs_preview_and_file_roundtrip(self):
        self.load()
        self.click('settings')
        self.el('.settings-row').nth(1).click()
        boxes=self.el('[data-action="box-type"]')
        self.assertEqual(boxes.count(),4)
        expect(boxes.nth(1)).to_be_disabled()
        self.el('.settings-row').nth(3).click()
        boxes.nth(1).click()
        expect(boxes.nth(1)).to_have_attribute('aria-pressed','true')
        self.click('daily')
        self.click('review')
        expect(self.el('.finish')).to_contain_text('退出游戏')
        expect(self.el('.finish')).to_contain_text('更多信号旗')
        with self.p.expect_download() as transfer:
            self.click('export')
        raw=transfer.value.path().read_bytes()
        self.assertTrue(json.loads(raw)['previewOnly'])
        self.click('back')
        before=self.lineup()
        self.click('new-plan');self.click('sheet-1')
        self.assertEqual(self.el('.segment').count(),0)
        self.el('#file').set_input_files(dict(name='plan.json',mimeType='application/json',buffer=raw))
        self.click('sheet-1')
        self.assertEqual(self.lineup(),before)
        self.el('#file').set_input_files(dict(name='bad.json',mimeType='application/json',buffer=b'{}'))
        expect(self.el('#notice')).to_contain_text('不是本原型')
        self.assertEqual(self.lineup(),before)

    def test_small_and_large_displays(self):
        self.load()
        for w,h in [(320,568),(390,844),(640,480),(854,480),(960,540),(1024,768),
                    (1280,720),(1280,1024),(1440,900),(1920,1080),(2560,1440),(3840,2160)]:
            self.p.set_viewport_size(dict(width=w,height=h))
            self.p.wait_for_timeout(70)
            sizes = self.p.evaluate("""()=>Array.from(document.querySelectorAll(
              'body,.surface,.content,.head,.foot,.field,.editor-actions,.mode-tab,.drawer,.fleet,.segment,.mode-lead'
            ),e=>[e.className,e.clientWidth,e.scrollWidth]).filter(x=>x[1]+1<x[2])""")
            self.assertFalse(sizes,(w,h,sizes))
            expect(self.el('[data-action=save]')).to_be_in_viewport(ratio=.98)
            expect(self.el('[data-action=close]')).to_be_in_viewport(ratio=.98)
            if w>=960 and h>=720:
                expect(self.row(COOP)).to_be_in_viewport(ratio=.95)


if __name__=='__main__':
    unittest.main(verbosity=2)
