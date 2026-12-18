"""Verify the generated native task panel without launching the game."""
from pathlib import Path
from unittest import TestCase
from xml.etree import ElementTree

from wows_autopilot.ship_identity import SCHLIEFFEN, VON_ZUCKERHOFF, SHIP_CHOICES


class ShipPickerTests(TestCase):
    @classmethod
    def setUpClass(cls):
        xml = Path(__file__).resolve().parents[1]/'sandbox/AutoTask/gui/unbound/mods/AutoTask/port.xml'
        doc = ElementTree.parse(xml)
        cls.views = {v.get('className'):v for v in doc.findall('./block')}
        cls.panel = cls.views['AutoTaskWindowContent']

    @staticmethod
    def bindings(node, name):
        return [v.get('value') for v in node.iter('bind') if v.get('name')==name]

    def test_each_row_requires_ownership_and_unlocked_ship(self):
        items = [b for b in self.panel.iter('block') if any('AutoTaskPlanPick' in v.get('value','')
                 for v in b.findall('./bind'))]
        self.assertEqual(len(items),len(SHIP_CHOICES))
        for i,ship in enumerate(SHIP_CHOICES[1:]):
            slot=i+1 if i<2 else i+2
            self.assertIn(f"'apOwn{slot}'; CC.ownShip; {ship}.0",self.bindings(self.panel,'primaryEntityDH'))
            lock = next(v for v in self.bindings(self.panel,'watchDH') if v.startswith(f"'apHas{slot}'"))
            self.assertIn(f'apOwn{slot} != null',lock)
            self.assertIn(f'apOwn{slot}.ownShip.isLocked == false',lock)
            self.assertIn('evUpdateLock',lock)
            self.assertIn(f"'pvHas{slot}'; apHas{slot}",self.bindings(self.panel,'watch'))
            self.assertEqual(self.bindings(items[i],'visible'),[f'pvHas{slot}'])
            item, = self.bindings(items[i],'instance')
            self.assertIn(f'_param: {ship}.0',item)
            self.assertIn(f"_press: 'pvPick{slot}'",item)
        self.assertIn("'pvHas3'; apHasFleet",self.bindings(self.panel,'watch'))
        self.assertIn("_title: '任意舰船'",self.bindings(items[-1],'instance')[0])

    def test_picker_uses_native_art_and_does_not_select_reward_items(self):
        face = self.views['AutoTaskPlanFace']
        self.assertTrue(any('NationFlagsSmall' in v for v in self.bindings(face,'instance')))
        self.assertTrue(any('pathTinyIcon' in v for v in self.bindings(face,'style')))
        self.assertFalse(self.bindings(face,'action'))
        self.assertTrue(any('apRunning || apCanStart' in v for v in self.bindings(self.panel,'instance')))
        self.assertTrue(any(v.startswith("'apCanStart'; apHasFleet") for v in self.bindings(self.panel,'watch')))
        saves = [v for v in self.bindings(self.panel,'action') if 'gtxap_ship' in v]
        self.assertEqual(len(saves),2)
        self.assertTrue(all('value: apDShip' in v and 'apCanStart' in v for v in saves))

    def test_count_input_and_buttons_share_one_numeric_preference(self):
        field, = self.panel.findall(".//block[@className='text_input_stepper']")
        params = {item.get('name'):item.get('value') for item in field.findall('params/param')}
        self.assertEqual((params['restrict'],params['maxChars']),('0-9','3'))
        self.assertEqual(self.bindings(field,'maxValue'),['999'])
        self.assertIn('pvInput',self.bindings(field,'sync')[0])
        buttons=self.bindings(self.panel,'instance')
        for name,condition,change in [('pvDecrease','> 1','- 1'),('pvIncrease','< 999','+ 1')]:
            button, = [b for b in buttons if name in b]
            self.assertIn('Number(pvInput) '+condition,button)
            handler, = [h for h in self.bindings(self.panel,'catch') if name in h]
            self.assertIn('pvCount '+change,handler)
        writes=[a for a in self.bindings(self.panel,'action') if 'gtxap_count' in a]
        self.assertEqual(len(writes),2)
        self.assertTrue(all('value: Number(apDCount)' in a for a in writes))

    def test_setting_descriptions_share_their_caption_edge(self):
        rows=[]
        for block in self.panel.iter('block'):
            texts=block.findall("./block[@type='text']")
            if len(texts)!=2 or texts[1].find("styleClass[@value='$TextDefault13NM']") is None:
                continue
            self.assertEqual([t.find('style/marginLeft') for t in texts],[None,None])
            rows.extend(self.bindings(texts[0],'text'))
        self.assertEqual(rows,["'登录后自动值守'","'完成后退出游戏'","'前台守护'"])

    def test_quantity_control_uses_a_single_contiguous_armory_row(self):
        field, = (f for f in self.panel.findall(".//block[@className='text_input_stepper']")
                  if self.bindings(f, 'name') == ["'AutoTaskPlanCountInput'"])
        row, = [node for node in self.panel.iter('block') if any(
            'btn_pv_decrease' in item.get('value','') for item in node.findall('./block/bind'))]
        self.assertEqual([b.find('style/width').get('value') for b in row.findall('block')],
                         ['32px','68px','32px'])
        self.assertEqual(row.find('style/width').get('value'),'132px')
        self.assertEqual(row.find('style/height').get('value'),'32px')
        # The smaller outer Armory strip must not shrink the native editor's font box.
        self.assertEqual(field.find('style/height').get('value'),'42px')
        self.assertEqual(field.find('style/top').get('value'),'-6px')
        for cell in row.findall('block'):
            self.assertIsNone(cell.find('style/marginRight'))
            self.assertIsNone(cell.find('style/marginLeft'))
        self.assertTrue(any("'focusOut'" in v for v in self.bindings(field,'catch')))
        self.assertIsNotNone(row.find(".//textAlign[@value='center']"))
        self.assertIsNotNone(row.find(".//bind[@name='ubFocus']"))
        self.assertEqual(len(self.bindings(row,'instance')),2)
        self.assertFalse(any("DefaultButton" in item for item in self.bindings(row,'instance')))
        self.assertIn('pvInput', self.bindings(field, 'sync')[0])
        self.assertTrue(any('_enabled' in v and '_stepEvent' in v
                            for v in self.bindings(self.views['AutoTaskCountKey'],'dispatch')))
