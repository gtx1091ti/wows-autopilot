"""Contracts for the shared, native AutoTask port panel. No game process required."""
from pathlib import Path
from unittest import TestCase
from xml.etree import ElementTree as ET
import json
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / 'sandbox/AutoTask/gui/unbound/mods/AutoTask/port.xml'


def bindings(block, name):
    return [b.attrib['value'] for b in block.findall(f".//bind[@name='{name}']")]


class PlanMarkupTests(TestCase):
    @classmethod
    def setUpClass(cls):
        doc = ET.parse(PANEL)
        cls.parts = {b.get('className'): b for b in doc.findall('block')}
        cls.modal = cls.parts['AutoTaskWindowContent']

    def test_settings_hover_and_daily_selector_have_independent_full_width_rows(self):
        parents = {child:parent for parent in self.modal.iter() for child in parent}
        def px(node, dimension):
            return int(node.find('style/'+dimension).get('value').removesuffix('px'))
        def holders(name):
            return [parents[b] for b in self.modal.iter('bind')
                    if b.get('name')=='instance' and b.get('value','').startswith("'"+name+"'")]
        hits=[h for h in holders('AutoTaskSettingHit') if "'apTgl" in bindings(h,'instance')[0]]
        self.assertEqual(len(hits),4)
        for hit in hits:
            self.assertEqual(hit.find('styleClass').get('value'),'$FullsizeAbsolute')
            row=parents[hit]
            panel=parents[parents[row]]
            self.assertEqual(px(panel,'width'),924)
            for node in (row,parents[row]):
                self.assertEqual(px(node,'width'),px(panel,'width'))
                self.assertIsNone(node.find('style/marginLeft'))
                self.assertIsNone(node.find('style/marginRight'))
            content=row.find('block')
            self.assertEqual(px(content,'width')+2*px(content,'marginLeft'),924)
            self.assertNotIn('AutoTaskBoxOption',ET.tostring(row,encoding='unicode'))
        choices=holders('AutoTaskBoxOption')
        self.assertEqual(len(choices),4)
        strip=parents[choices[0]]
        self.assertEqual(sum(px(n,'width') for n in choices),924)
        self.assertEqual(px(strip,'width'),924)
        self.assertEqual(px(strip,'height'),72)
        self.assertIn("'hitTest'; apSet && apDCollect",bindings(parents[strip],'style'))
        for n,(node,icon) in enumerate(zip(choices,('ecoboost','signals','coal','random')),1):
            self.assertIs(parents[node],strip)
            config=bindings(node,'instance')[0]
            self.assertIn("_asset: '"+icon+"'",config)
            self.assertIn('_active: apDBox == '+str(n),config)
            self.assertIn("_press: 'apBox"+str(n)+"'",config)
        card=self.parts['AutoTaskBoxOption']
        self.assertIn('service_kit/lootbox_types/',str(bindings(card,'style')))
        self.assertFalse(bindings(card,'action'))
        radio=[b for b in card.iter('block') if b.find('style/backgroundImage') is not None
               and '/radio_button/' in b.find('style/backgroundImage').get('value')]
        self.assertEqual(len(radio),3)
        for name,layer in zip(('default','over','check'),radio):
            self.assertTrue(layer.find('style/backgroundImage').get('value').endswith('/'+name+'.png'))
            self.assertEqual(layer.find('style/hitTest').get('value'),'false')
            self.assertEqual(px(layer,'width'),25)
        self.assertIn('rollOver',bindings(radio[1],'transition')[0])
        self.assertIn('_active',bindings(radio[2],'transition')[0])

    def test_same_modal_four_pages_and_four_options(self):
        names = bindings(self.modal, 'instance')
        self.assertEqual(len([s for s in names if "'AutoTaskTab'" in s]), 4)
        fields = self.modal.findall(".//block[@className='text_input_stepper']")
        self.assertEqual([bindings(f,'name')[0] for f in fields],
                         ["'AutoTaskPlanCountInput'","'AutoTaskCountCap'","'AutoTaskCountPlay'","'AutoTaskCountRest'"])
        self.assertEqual([s.split("_title: ")[1].split(',')[0] for s in names if "'AutoTaskTab'" in s],
                         ["'每日计划'","'自选任务'","'研发任务'","'基本设置'"])
        self.assertEqual(sum("AutoTaskSettingHit" in n for n in names),6)
        self.assertEqual(sum("'AutoTaskBoxOption'" in n for n in names),4)
        removals = [n for n in names if 'btn_remove_mode_' in n]
        self.assertEqual(len(removals),2)
        for m,b in enumerate(removals,1):
            self.assertIn("'DefaultButton';",b)
            self.assertIn("_width: '68px'",b)
            self.assertIn(f"_name: 'btn_remove_mode_{m}'",b)
            self.assertIn(f"'pvRemoveMode{m}' : 'pvRestoreMode{m}'",b)
            self.assertIn("? '移除' : '撤销'",b)
        self.assertNotIn("_qty > 0 ? '移除' : '撤销'",bindings(self.parts['AutoTaskPlanMode'],'text'))
        self.assertFalse(any('DefaultButton' in n and '全部移除' in n or '撤销移除' in n for n in names))
        self.assertFalse(any('快捷值守' in n for n in names))
        for f in fields:
            self.assertIn(bindings(f,'text')[0], bindings(f,'sync')[0])
        self.assertEqual([bindings(f,'maxValue') for f in fields], [['999'],['999'],['720'],['720']])
        self.assertTrue(any('Number(pvInput) > 1' in b for b in names))
        self.assertTrue(any('apRunning || apCanStart' in b for b in names))

    def test_command_bar_of_every_page(self):
        bar, = [block for block in self.modal.iter('block') if any(
            'btn_ap_start' in b.get('value','') for b in block.findall('block/bind'))]
        def px(block, name):
            return int(block.find('style/'+name).get('value').removesuffix('px'))
        cells = [c for c in bar.findall('block') if bindings(c,'instance')]
        names = [bindings(c,'instance')[0].split("_name: '")[1].split("'")[0] for c in cells]
        self.assertEqual(names,['btn_ap_restart','btn_ap_start','btn_rs_next','btn_rs_save','btn_ap_save','btn_ap_cancel'])
        pages = {'btn_ap_restart':{1},'btn_ap_start':{1},'btn_rs_next':{3},'btn_rs_save':{3},'btn_ap_save':{2,4},'btn_ap_cancel':{1,2,3,4}}
        for page in (1,2,3,4):
            shown = [c for c,n in zip(cells,names) if page in pages[n]]
            for c,n in zip(cells,names):
                rule = bindings(c,'visible')
                self.assertEqual(f'apPage == {page}' in rule[0] if rule else True, page in pages[n], (page,n))
            # Three seats of equal size, never two buttons in one of them.
            self.assertEqual({px(c,'width') for c in shown},{139})
            places = [px(c,'left') for c in shown]
            self.assertEqual(places,sorted(set(places)))
            self.assertLessEqual(set(places),{475,630,785})
        buttons = dict(zip(names,(bindings(c,'instance')[0] for c in cells)))
        self.assertIn("apRunning ? '中断' : dyMore ? '继续' : '开始'",buttons['btn_ap_start'])
        self.assertIn('apCanStart && apOnline',buttons['btn_ap_start'])
        self.assertIn("apOnline ? 'apStart' : 'apOffline'",buttons['btn_ap_start'])
        self.assertIn('_enabled: rsReady && !rsSame',buttons['btn_rs_save'])
        self.assertIn('dyMore && apOnline && apCanStart && !apRunning',buttons['btn_ap_restart'])
        self.assertFalse(any(s.startswith("'apOffline';") for s in bindings(self.modal,'dispatch')))
        self.assertTrue(any('Start.cmd' in s for s in bindings(self.modal,'text')))

    def test_preview_only_writes_to_its_own_preferences(self):
        from unittest.mock import patch
        from sandbox.duty_planner import native
        with patch.object(native.ui,'build',return_value=PANEL.read_text(encoding='utf8')):
            preview=native.isolated_markup('')
        root=ET.fromstring(preview)
        for key in (b'gtxap_',b'CC.mods_DataComponent',b'selectShip',b'setBattleType',
                    b'navigateTo',b"'apStart'",b"'apHalt'"):
            self.assertNotIn(key,preview)
        actions=bindings(root,'action')
        self.assertEqual(len(actions),63)  # 61 of the plan, two of its order
        for action in actions:
            self.assertRegex(action,r"^'(click|apSave|apCommitClose|dyKeep)'; ([^;]+ \? )?'setUserPref'( : null)?; "
                                    r"\{name: 'chatBoxWidth', subName: 'gtxpp_ui_[A-Za-z0-9]+', value: [^;]+\}$")
        start,=[b for b in bindings(root,'instance') if 'btn_ap_start' in b]
        self.assertIn('_enabled: false',start)
        self.assertIn("_dispatch: ''",start)
        self.assertEqual(len([v for v in bindings(root,'instance') if v.startswith("'AutoTaskPlanMode'")]),3)
        self.assertEqual(len([v for v in bindings(root,'instance') if v.startswith("'AutoTaskFilter")]),21)

    def test_live_preference_isolation(self):
        events = bindings(self.modal, 'action')
        writes = [a for a in events if a.startswith("'apSave';") and "'gtxap_plan_" in a]
        self.assertEqual(len(writes),59)
        self.assertEqual(sum("'gtxap_plan_order'" in s for s in writes),1)
        for event in ('apSave', 'apStart'):
            for key in ('collect', 'box'):
                self.assertEqual(len([s for s in events if s.startswith("'"+event+"';") and
                                      "'gtxap_plan_"+key+"'" in s]), 1)
        for mode in (1,2):
            for slot in range(1,21):
                self.assertEqual(sum(f"'gtxap_plan_c{mode}{slot}'" in a for a in writes),1)
        self.assertTrue(all("'gtxap_plan_" in a and "'setUserPref'" in a for a in writes))
        self.assertFalse(any("'gtxap_" in a and a.startswith("'pv") for a in events))
        self.assertEqual(len([w for w in events if "'gtxap_run'" in w]), 1)
        self.assertTrue(any('apCanStart && apDLogin' in w for w in events))
        self.assertEqual(len([w for w in events if "'gtxap_halt'" in w]), 1)
        for prefix in ('apSave', 'apStart'):
            for key in ('count','ship','guard','login','exit'):
                self.assertTrue(any(a.startswith("'"+prefix+"';") and "'gtxap_"+key+"'" in a for a in events))

    def test_two_independent_native_drag_surfaces(self):
        top=self.parts['AutoTaskPlanMode']
        row=self.parts['AutoTaskPlanRow']
        card=self.parts['AutoTaskPlanCard']
        names=bindings(self.modal,'instance')
        tabs=[n for n in names if n.startswith("'AutoTaskPlanMode';")]
        self.assertEqual(len(tabs),3)
        self.assertEqual([t.split('_title: ')[1].split(',')[0] for t in tabs],
                         ["'非对称战斗'","'联合作战'","'行动'"])
        self.assertNotIn('_sortable',str(tabs))
        self.assertFalse(bindings(top,'draggable'))
        self.assertFalse(bindings(top,'droppable'))
        self.assertNotIn('dragging',str(bindings(top,'dispatch')))
        self.assertNotIn('pvMove',str(bindings(top,'dispatch')))
        self.assertIn('_blocked: true',tabs[2])
        for m,t in enumerate(tabs[:2],1):
            self.assertIn(f"pvSheet && pvEdit == {m} ? 'pvApply' : 'pvOpen{m}'",t)
        self.assertEqual(sum(n.startswith("'AutoTaskPlanRow';") for n in names),2)
        self.assertEqual(sum(n.startswith("'AutoTaskPlanHead';") for n in names),2)
        self.assertEqual(sum("'AutoTaskPlanFace';" in v for v in bindings(self.parts['AutoTaskPlanBand'],'instance')),25)
        self.assertTrue(any("'AutoTaskPlanBand';" in v for v in bindings(row,'instance')))
        self.assertFalse(any('_number' in x or '_place' in x for x in bindings(row,'text')))
        for block in (row,card):
            self.assertFalse(bindings(block,'draggable'))
            self.assertEqual(bindings(block,'draggableWindow'),["'this'"])
            self.assertEqual(bindings(block,'catchProperty'),[
                "'dragging' + varChanged; dragging ? null : {x: 0, y: 0}"])
            self.assertTrue(any("'pvLift' + _key" in s for s in bindings(block,'dispatch')))
            self.assertFalse(bindings(block,'droppable'))
            self.assertNotIn('mouseUp',str(bindings(block,'dispatch')))
            self.assertIn('pvWasDrag',str(bindings(block,'dispatch')))
        for key in ('AutoTaskPlanHead','AutoTaskPlanDrop'):
            receiver=self.parts[key]
            self.assertFalse(bindings(receiver,'draggable'))
            self.assertIn('dropResult',bindings(receiver,'droppable')[0])
            action,=[n for n in bindings(receiver,'dispatch') if "'pvMove'" in n]
            self.assertIn("dropResult == 'accept'",action)
            self.assertIn('dropResultData == null',action)
            self.assertIn('_origin > 0',action)
            self.assertIn('_receiving ? [null] : []',bindings(receiver,'droppable')[0])
            self.assertIn('_pair',action)
        self.assertIn("_shipDrag && _key > 0 && _origin != _key",action)
        self.assertNotIn('apPlanFleet',str(bindings(self.parts['AutoTaskPlanHead'],'droppable')))
        self.assertFalse(bindings(self.parts['AutoTaskPlanPick'],'draggable'))
        self.assertFalse(bindings(self.parts['AutoTaskPlanFace'],'action'))

    def test_lift_preserves_the_pressed_point_in_scaled_seats(self):
        # The window binding subtracts the initial grab in stage coordinates,
        # then converts to the fixed parent's local coordinate system. Test
        # the generated seats, including the 2x capture at (43,33)->(141,105).
        for name, count in (('AutoTaskPlanRow',2),('AutoTaskPlanCard',50)):
            part = self.parts[name]
            seats = [el for el in self.modal.findall('.//block')
                     if any(name+"'" in inst.get('value')
                            for inst in el.findall('./bind[@name="instance"]'))]
            self.assertEqual(len(seats),count)
            self.assertEqual(bindings(part,'draggableWindow'),["'this'"])
            for seat in seats:
                css = {e.tag:e.get('value') for e in seat.find('style')}
                self.assertEqual(css['position'],'absolute')
                self.assertEqual((css['left'],css['top']),('0px','0px'))
                for axis in ('width','height'):
                    self.assertEqual(css[axis],part.find('style/'+axis).get('value'))
            w,h = (int(css[k][:-2]) for k in ('width','height'))
            for scale in (.67,1.,1.25,1.5,2.):
                for corner in ((49,36),(w-2,h-1),(1,1)):
                    for start,grip,move in zip((43,33),corner,(111,-74)):
                        press = start+grip*scale
                        if name=='AutoTaskPlanRow' and scale==2. and corner==(49,36):
                            self.assertEqual(press,141 if start==43 else 105)
                        # A plain bitmap drag would start exactly at 'press'.
                        offset = press-start if bindings(part,'draggableWindow') else 0.
                        self.assertAlmostEqual(press-offset,start)
                        local = (press+move-offset-start)/scale
                        self.assertAlmostEqual(local,move/scale)

    def test_plain_row_caption_has_six_dots_and_no_local_fill(self):
        row=self.parts['AutoTaskPlanBand']
        self.assertEqual(row.find('style/width').get('value'),'924px')
        self.assertEqual(row.find('style/height').get('value'),'76px')
        handle,=[b for b in row.findall('block') if any(x.get('value')=='_overview'
                 for x in b.findall("bind[@name='visible']"))]
        dots=handle.findall('block')
        self.assertEqual(len(dots),6)
        self.assertEqual({(dot.find('style/left').get('value'),dot.find('style/top').get('value'))
                          for dot in dots},{(f'{x}px',f'{y}px')for x in (4,10)for y in (30,36,42)})
        for child in row.iter('block'):
            if child.find("style/backgroundColor") is None:
                continue
            width=child.find('style/width').get('value')
            # Full-width row, edge lines and the six dots only.
            self.assertIn(width,('924px','2px','3px'))
        self.assertFalse(any('01' in s or '02' in s for s in bindings(row,'text')))

    def test_upper_and_lower_ship_tiles_share_the_reference_face(self):
        def px(view,name):
            return int(view.find('style/'+name).get('value').removesuffix('px'))
        face=self.parts['AutoTaskPlanFace']
        for part in ['AutoTaskPlanFace','AutoTaskPlanPick','AutoTaskPlanCard']:
            node=self.parts[part]
            self.assertEqual((px(node,'width'),px(node,'height')),(222,60))
        for part in ['AutoTaskPlanPick','AutoTaskPlanCard']:
            node=self.parts[part]
            self.assertEqual(sum(s.startswith("'AutoTaskPlanFace';") for s in bindings(node,'instance')),1)
            self.assertEqual(bindings(node,'text'),[])
        title=next(b for b in face.findall(".//block[@type='text']") if bindings(b,'text')==['_title'])
        self.assertEqual(title.find('styleClass').get('value'),'$TextDefaultBold17NM')
        self.assertEqual((px(title,'right'),px(title,'top')),(10,35))
        self.assertEqual(sum(t.get('value')=='$TextDefaultBold21NM' for t in face.iter('styleClass')),1)
        self.assertEqual(sum('pathTinyIcon' in s for s in bindings(face,'style')),1)
        # Compare the physical columns derived from the markup, including all
        # fixed native drop receivers. No shift between fleet and order rows.
        fleet=next(b for b in self.modal.iter('block') if b.find("styleClass[@value='$DefaultScrollBar']") is not None)
        tiles=fleet.find('block/block').findall('block')[1]
        start=px(fleet,'left')+px(tiles,'left')
        seats=[n for n in self.modal.iter('block')
               if any(x.get('value','').startswith("'AutoTaskPlanDrop'") for x in n.findall("bind[@name='instance']"))]
        self.assertEqual([px(n,'left') for n in seats],[start+i*230 for i in range(3)]*2)
        parents={c:p for p in self.modal.iter() for c in p}
        for r in range(2):
            row=parents[seats[3*r]]
            self.assertEqual(px(row,'top'),r*84)
            self.assertEqual(px(row,'height'),76)
            self.assertEqual(row.find("bind[@name='visible']").get('value'),f'pvLane{r+1} > 0')
            pieces=row.findall('block')
            self.assertEqual([px(item,'width') for item in pieces],[198,230,230,266])
            self.assertEqual(sum(px(item,'width') for item in pieces),924)
            for left,right in zip(pieces,pieces[1:]):
                self.assertEqual(px(left,'left')+px(left,'width'),px(right,'left'))
        cue=self.parts['AutoTaskPlanDrop'].find('block')
        self.assertEqual((px(cue,'top'),px(cue,'width'),px(cue,'height')),(8,222,60))
        self.assertEqual(start,198)

    def test_original_horizontal_selector_and_matching_row_caption(self):
        top=self.parts['AutoTaskPlanMode']
        self.assertEqual(top.find('style/height').get('value'),'64px')
        self.assertEqual(self.parts['AutoTaskPlanHead'].find('style/height').get('value'),'76px')
        self.assertFalse(any('_place' in item for item in bindings(top,'text')))
        def get_text(panel,expr):
            return next(t for t in panel.findall(".//block[@type='text']") if expr in bindings(t,'text'))
        for a,b,font in [('_title','_title','$TextDefaultBold19NM'),
                         ("_blocked ? '待开放' : _qty > 0 ? _qty + ' 局' : '添加舰船'",
                          "_qty + ' 局'",'$TextDefault17NM')]:
            x,y=get_text(top,a),get_text(self.parts['AutoTaskPlanBand'],b)
            for text in [x,y]:
                self.assertEqual(text.find('styleClass').get('value'),font)
                self.assertEqual(text.find('style/left').get('value'),'74px')
            self.assertEqual(int(y.find('style/top').get('value')[:-2])-int(x.find('style/top').get('value')[:-2]),6)
        self.assertEqual({key for key,part in self.parts.items() if bindings(part,'draggableWindow')},
                         {'AutoTaskPlanCard','AutoTaskPlanRow','AutoTaskDutyGrip','AutoTaskDutyPlate'})
        # An empty name stops the client from building the window at all.
        for part in self.parts.values():
            self.assertLessEqual(set(bindings(part,'draggableWindow')),{"'this'"})
        self.assertTrue(any("btn_plan_cancel" in x and "pvBack" in x for x in bindings(self.modal,'instance')))
        self.assertTrue(any("btn_plan_apply" in x and "pvApply" in x for x in bindings(self.modal,'instance')))

    def test_stage_animation_and_hit_surfaces(self):
        for widget in ('AutoTaskTab','AutoTaskPlanMode','AutoTaskPlanCard','AutoTaskPlanPick'):
            part = self.parts[widget]
            self.assertIsNotNone(part.find('style/backgroundColor'), widget)
            self.assertTrue(bindings(part,'controller'))
        self.assertGreaterEqual(sum('startHide' in x for x in bindings(self.modal,'appear')), 3)
        transitions=bindings(self.modal,'transition')
        self.assertTrue(any('pvFilterOpen' in x and 'height: 92' in x for x in transitions))
        self.assertTrue(any('pvSeat' in x and 'left: 230' in x for x in transitions))
        self.assertFalse(any('pvPos' in x for x in transitions))
        self.assertEqual(sum('pvLane2 ==' in x and 'top: 84' in x for x in transitions),4)
        self.assertTrue(any('pvStacked' in x and 'height: 160' in x for x in transitions))
        self.assertNotIn('拖动上方模式',str(bindings(self.modal,'text')))
        doc=ET.tostring(self.modal,encoding='unicode')
        self.assertEqual(doc.count('出航顺序'),1)
        self.assertNotIn('上下拖动整行',doc)
        self.assertLess(doc.index('AutoTaskPlanMode'),doc.index('AutoTaskFilterTier'))
        self.assertLess(doc.index('AutoTaskPlanCountInput'),doc.index('出航顺序'))
        self.assertLess(doc.index('出航顺序'),doc.index('btn_ap_start'))

    @unittest.skipUnless(shutil.which('node'), 'node is needed to evaluate the generated bindings')
    def test_compiled_plan_sequences(self):
        # Test the bindings we ship, not another copy of the sorting algorithm.
        declared = [[b.get('name'), b.get('value')] for b in self.modal.findall('bind')
                    if b.get('name') in ('var', 'watch', 'catch', 'action')]
        declared.extend(['dispatch', src] for src in bindings(self.modal, 'dispatch')
                        if "'pvFleetScrollToIndex'" in src)
        declared.extend(['style', src] for src in bindings(self.modal, 'style')
                        if src.startswith("'height';") and 'pv' in src)
        harness = ROOT / 'tests' / 'native_duty_bindings.cjs'
        result = subprocess.run(['node', str(harness)], input=json.dumps(declared).encode(),
                                cwd=ROOT, timeout=320, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf8', 'replace')[-1500:])

    @unittest.skipUnless(shutil.which('node'), 'node is needed to evaluate the generated bindings')
    def test_nineteen_ship_position_bindings_and_state(self):
        from tools import auto_task_plan_ui as ui
        from unittest.mock import patch

        slots = {**{s:ui.SLOTS[s] for s in (1,2,3)}, **{s: 10000+s for s in range(4, 20)}}
        # The synthetic IDs are not playable. Supply only mock tier and
        # class metadata so all 19 independent drag positions are exercised.
        from types import SimpleNamespace
        catalog={'ships':{str(k):dict(level=10,kind='Cruiser') for k in slots.values() if k}}
        with patch.object(ui,'catalogue',return_value=catalog), patch.object(
                ui,'role_for',return_value=SimpleNamespace(label='副炮巡洋舰',role='secondary_cruiser',ship_class='Cruiser')), patch.object(ui, 'SLOTS', slots), patch.object(ui, 'CELLS', {
                ui.cell_id(m, s): (m, s) for m in ui.MODES for s in slots}):
            self.assertEqual(len(ui.CELLS), 38)
            xml = ('<test>' + ui.plan_fields() + ui.events() + ui.drop_zone() + ui.mode_drop()
                   + ui.order_row(1) + ui.order_row(2) + ui.ship_receivers() + '</test>')
            doc = ET.fromstring(xml)
        fields = [(x.get('name'), x.get('value')) for x in doc.findall('bind')]
        def receivers(key):
            zones=[s.split(';',1)[1] for s in bindings(doc,'instance') if s.startswith(repr(key)+';')]
            part=doc.find("block[@className='"+key+"']")
            action,=[s for s in bindings(part,'dispatch') if "'pvMove'" in s]
            return {'zones':zones,'action':action}
        seats=receivers('AutoTaskPlanDrop')
        heads=receivers('AutoTaskPlanHead')
        self.assertEqual((len(seats['zones']),len(heads['zones'])),(6,2))
        contract=dict(bindings=fields,seats=seats,heads=heads,count=len(slots))
        result = subprocess.run(['node', str(ROOT/'tests/native_long_queue.cjs')],
                                input=json.dumps(contract).encode(), cwd=ROOT,
                                timeout=20, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf8','replace')[-1100:])
