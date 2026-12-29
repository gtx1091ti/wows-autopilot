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
        hits=holders('AutoTaskSettingHit')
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
        self.assertIn("'hitTest'; !apPlan && apDCollect",bindings(parents[strip],'style'))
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

    def test_same_modal_one_plan_and_four_options(self):
        names = bindings(self.modal, 'instance')
        self.assertEqual(len([s for s in names if "'AutoTaskTab'" in s]), 2)
        fields = self.modal.findall(".//block[@className='text_input_stepper']")
        self.assertEqual(len(fields), 1)
        self.assertEqual(bindings(fields[0],'name'), ["'AutoTaskPlanCountInput'"])
        self.assertEqual([s.split("_title: ")[1].split(',')[0] for s in names if "'AutoTaskTab'" in s],
                         ["'每日计划'","'基本设置'"])
        self.assertEqual(sum("AutoTaskSettingHit" in n for n in names),4)
        self.assertEqual(sum("'AutoTaskBoxOption'" in n for n in names),4)
        removals = [n for n in names if 'btn_remove_mode_' in n]
        self.assertEqual(len(removals), 2)
        for n in removals:
            self.assertIn("? '移除' : '撤销'", n)
            self.assertIn("_width: '68px'", n)
        self.assertFalse(any('全部移除' in n or '撤销移除' in n for n in names))
        self.assertFalse(any('快捷值守' in n for n in names))
        for f in fields:
            self.assertEqual(bindings(f,'maxValue'), ['999'])
            self.assertIn(bindings(f,'text')[0], bindings(f,'sync')[0])
        self.assertTrue(any('Number(pvInput) > 1' in b for b in names))
        self.assertTrue(any('apRunning || apCanStart' in b for b in names))

    def test_footer_geometry_and_labels(self):
        bar, = [block for block in self.modal.iter('block') if any(
            'btn_ap_start' in b.get('value','') for b in block.findall('block/bind'))]
        cells = bar.findall('block')
        self.assertEqual(len(cells),4)  # text followed by exactly three buttons
        buttons = [bindings(c, 'instance')[0] for c in cells[1:]]
        for b, name, caption in zip(buttons, ['start','save','cancel'], ['开始','保存','关闭']):
            self.assertIn('btn_ap_'+name, b)
            self.assertIn("'"+caption+"'", b)
        def px(block, name):
            tag = block.find('style/'+name)
            return int(tag.get('value').removesuffix('px')) if tag is not None else 0
        self.assertEqual([px(c,'width') for c in cells[1:]], [139]*3)
        self.assertEqual([px(c,'marginRight') for c in cells[1:]], [16,16,0])
        self.assertEqual(sum(px(c,'width')+px(c,'marginRight') for c in cells), px(bar,'width'))
        self.assertNotIn('清空',str(buttons))
        self.assertIn('apCanStart && apOnline',buttons[0])
        self.assertIn("apOnline ? 'apStart' : 'apOffline'",buttons[0])
        self.assertFalse(any(s.startswith("'apOffline';") for s in bindings(self.modal,'dispatch')))
        self.assertTrue(any('Start.cmd' in s for s in bindings(self.modal,'text')))

    def test_live_preference_isolation(self):
        events = bindings(self.modal, 'action')
        writes = [a for a in events if a.startswith("'apSave';") and "'gtxap_plan_" in a]
        # Two modes × (15 ships + any + two reserved cells) and six settings.
        self.assertEqual(len(writes), 42)
        for event in ('apSave', 'apStart'):
            for key in ('collect', 'box'):
                self.assertEqual(len([s for s in events if s.startswith("'"+event+"';") and
                                      "'gtxap_plan_"+key+"'" in s]), 1)
        for mode in (1,2):
            for slot in range(1,19):
                self.assertEqual(sum(f"'gtxap_plan_c{mode}{slot}'" in a for a in writes),1)
                if slot in (8,9):
                    self.assertTrue(any(f"'gtxap_plan_c{mode}{slot}', value: 0" in a for a in writes))
        self.assertTrue(all("'gtxap_plan_" in a and "'setUserPref'" in a for a in writes))
        self.assertFalse(any("'gtxap_" in a and a.startswith("'pv") for a in events))
        self.assertEqual(len([w for w in events if "'gtxap_run'" in w]), 1)
        self.assertTrue(any('apCanStart && apDLogin' in w for w in events))
        self.assertEqual(len([w for w in events if "'gtxap_halt'" in w]), 1)
        for prefix in ('apSave', 'apStart'):
            for key in ('count','ship','guard','login','exit'):
                self.assertTrue(any(a.startswith("'"+prefix+"';") and "'gtxap_"+key+"'" in a for a in events))

    def test_two_independent_native_drag_surfaces(self):
        row = self.parts['AutoTaskPlanRow']
        self.assertEqual(sum('AutoTaskPlanFace' in v for v in bindings(row,'instance')),16)
        for block, group in [(row, 'apPlanMode'), (self.parts['AutoTaskPlanCard'],'apPlanFleet')]:
            drag, = bindings(block, 'draggable')
            self.assertIn(group, drag)
            self.assertIn('origin: _key', drag)
            receiver = self.parts['AutoTaskPlanHead'] if block is row else self.parts['AutoTaskPlanDrop']
            self.assertIn('dropResult', bindings(receiver, 'droppable')[0])
            commits = [d for d in bindings(receiver, 'dispatch') if "'pvMove'" in d]
            self.assertEqual(len(commits),1)
            self.assertIn("dropResult == 'accept'", commits[0])
            self.assertIn("dropResultData['origin']", commits[0])
            self.assertFalse(any('pvMove' in d and 'mouseUp' in d for d in bindings(block, 'dispatch')))
        zones = [n for n in bindings(self.modal, 'instance') if "'AutoTaskPlanDrop'" in n]
        self.assertEqual(len(zones),6)
        self.assertFalse(bindings(row, 'droppable'))
        self.assertEqual(self.parts['AutoTaskPlanHead'].find('style/width').get('value'), '216px')
        self.assertFalse(bindings(self.parts['AutoTaskPlanCard'], 'droppable'))
        self.assertFalse(bindings(self.parts['AutoTaskPlanDrop'], 'draggable'))
        self.assertIn("dropResultData['lane'] == _lane", commits[0])
        self.assertFalse(bindings(self.parts['AutoTaskPlanPick'],'draggable'))
        self.assertFalse(bindings(self.parts['AutoTaskPlanFace'],'action'))

    def test_stage_animation_and_hit_surfaces(self):
        for widget in ('AutoTaskTab','AutoTaskPlanMode','AutoTaskPlanCard','AutoTaskPlanRow','AutoTaskPlanPick'):
            part = self.parts[widget]
            self.assertIsNotNone(part.find('style/backgroundColor'), widget)
            self.assertTrue(bindings(part,'controller'))
        self.assertGreaterEqual(sum('startHide' in x for x in bindings(self.modal,'appear')), 3)
        self.assertTrue(any('pvSheet' in x and 'height' in x for x in bindings(self.modal,'transition')))
        self.assertTrue(any('pvSeat' in x and 'left: 232' in x for x in bindings(self.modal,'transition')))
        self.assertTrue(any('pvRow1' in x and 'top: 84' in x for x in bindings(self.modal,'transition')))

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
                                cwd=ROOT, timeout=15, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf8', 'replace')[-1500:])

    @unittest.skipUnless(shutil.which('node'), 'node is needed to evaluate the generated bindings')
    def test_nineteen_ship_position_bindings_and_state(self):
        from tools import auto_task_plan_ui as ui
        from unittest.mock import patch
        import re

        slots = {**ui.SLOTS, **{s: 10000+s for s in range(4, 20)}}
        # The synthetic IDs are not playable. Supply only mock tier and
        # class metadata so all 19 independent drag positions are exercised.
        from types import SimpleNamespace
        catalog={'ships':{str(k):dict(level=10) for k in slots.values() if k}}
        with patch.object(ui,'catalogue',return_value=catalog), patch.object(
                ui,'role_for',return_value=SimpleNamespace(label='副炮巡洋舰')), patch.object(ui, 'SLOTS', slots), patch.object(ui, 'CELLS', {
                ui.cell_id(m, s): (m, s) for m in ui.MODES for s in slots}):
            self.assertEqual(len(ui.CELLS), 38)
            xml = ('<test>' + ui.plan_fields() + ui.events() + ui.drop_zone()
                   + ui.order_row(1) + ui.order_row(2) + '</test>')
            doc = ET.fromstring(xml)
        fields = [(x.get('name'), x.get('value')) for x in doc.findall('bind')]
        zones = {1:{}, 2:{}}
        for instance in bindings(doc, 'instance'):
            if "'AutoTaskPlanDrop'" in instance:
                match = re.search(r'_key: (.+?), _lane: (\d), _seat: (\d),', instance)
                self.assertIsNotNone(match)
                expr, lane, seat = match.groups()
                zones[int(lane)][int(seat)] = expr
        self.assertEqual([len(v) for v in zones.values()], [3, 3])
        action, = [s for s in bindings(doc, 'dispatch') if "'pvMove'" in s]
        contract = dict(bindings=fields, action=action, places=zones, count=len(slots))
        result = subprocess.run(['node', str(ROOT/'tests/native_long_queue.cjs')],
                                input=json.dumps(contract).encode(), cwd=ROOT,
                                timeout=20, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf8','replace')[-1100:])
