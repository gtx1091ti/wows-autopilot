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
        from wows_autopilot.ship_identity import PORT_SHIPS
        from wows_autopilot.fleet_motion import catalogue
        # Actual screen order is independent of persisted choices.
        slots=[1,2,4,11,18,10,17,16,5,6,7,15,14,13,12]
        self.assertIn("CC.ownShip; 'apOwnedShips'", self.bindings(self.panel,'collectionDH'))
        self.assertEqual(len(items),len(PORT_SHIPS)+1)
        for i,slot in enumerate(slots):
            ship=SHIP_CHOICES[slot if slot<3 else slot-1]
            self.assertIn(f"'apOwn{slot}'; CC.ownShip; {ship}.0",self.bindings(self.panel,'primaryEntityDH'))
            lock = next(v for v in self.bindings(self.panel,'watchDH') if v.startswith(f"'apHas{slot}'"))
            self.assertIn(f'apOwn{slot} != null',lock)
            self.assertIn(f'apOwn{slot}.ownShip.isLocked == false',lock)
            self.assertIn('evUpdateLock',lock)
            self.assertIn('apOwnedShips.evAdded',lock)
            self.assertIn('apOwnedShips.evRemoved',lock)
            self.assertIn(f"'pvHas{slot}'; apHas{slot}",self.bindings(self.panel,'watch'))
            self.assertEqual(self.bindings(items[i],'visible'),[f'pvHas{slot}'])
            item, = self.bindings(items[i],'instance')
            self.assertIn(f'_param: {ship}.0',item)
            tier=catalogue()['ships'][str(ship)]['level']
            self.assertIn("_tier: '"+{7:'VII',8:'VIII',9:'IX',10:'X'}[tier]+"'",item)
            self.assertNotIn("_role:",item)
            self.assertIn(f"_press: 'pvPick{slot}'",item)
        self.assertIn("'pvHas3'; apHasFleet",self.bindings(self.panel,'watch'))
        self.assertIn("_title: '任意舰船'",self.bindings(items[-1],'instance')[0])

    def test_role_captions_once_per_group_not_on_cards_or_queue(self):
        for role in ('副炮战列舰','副炮巡洋舰'):
            self.assertEqual(self.bindings(self.panel, 'text').count(repr(role)),1)
        self.assertIn("_any ? '⇄' : _tier",self.bindings(self.views['AutoTaskPlanFace'], 'text'))
        for name in ('AutoTaskPlanFace','AutoTaskPlanCard','AutoTaskPlanPick','AutoTaskWindowContent'):
            self.assertNotIn('_role',ElementTree.tostring(self.views[name],encoding='unicode'))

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

    def test_gutter_arrows_control_only_the_native_picker_scroller(self):
        def px(node, attr):
            return int(node.find('style/' + attr).get('value').removesuffix('px'))

        fleet, = [b for b in self.panel.iter('block')
                  if b.find("styleClass[@value='$DefaultScrollBar']") is not None]
        self.assertEqual(self.bindings(fleet, 'scrollController'), ["'pvFleet'; 68; 1"])
        self.assertIn("'height'; (pvRowsShown * 68) + 'px'", self.bindings(fleet, 'style'))
        self.assertIn("'height'; (pvPoolRows * 68) + 'px'", self.bindings(fleet, 'style'))
        self.assertIn("'hitTest'; pvSheet", self.bindings(fleet, 'style'))
        grid, = fleet.findall('./block')
        self.assertEqual(grid.find('style/flow').get('value'), 'vertical')
        self.assertEqual(len(grid.findall('block')),3)
        for i,group in enumerate(grid.findall('block'),1):
            self.assertEqual(group.find("bind[@name='visible']").get('value'),f'pvGroupSize{i} > 0')
            caption,tiles=group.findall('block')
            self.assertEqual(tiles.find('style/flow').get('value'),'htile')
            card=tiles.find('block')
            self.assertEqual(px(card, 'height') + px(card, 'marginBottom'), 68)
            self.assertEqual(px(tiles, 'width') // (px(card, 'width') + px(card, 'marginRight')), 3)
            self.assertLessEqual(px(tiles,'left')+px(tiles,'width'),px(grid,'width'))
            height=f"'height'; (pvGroupRows{i} * 68) + 'px'"
            self.assertIn(height,self.bindings(group,'style'))
            self.assertIn(height,self.bindings(tiles,'style'))
        self.assertLess(px(grid, 'width'), px(fleet, 'width'))
        self.assertFalse(any('AutoTaskPool' in x for x in self.bindings(fleet, 'instance')))

        # 125% reference screenshot: the marked area starts at x=240 and
        # the first ship at x=308. Neither target may overlap a ship card.
        gutter, = [b for b in self.panel.iter('block')
                   if any(v.get('value') == 'pvSheet && pvOverflow' for v in b.findall('bind'))]
        left = px(gutter, 'left')
        right = left + px(gutter, 'width')
        self.assertGreaterEqual(60 + 1.25 * left, 240)
        self.assertLessEqual(60 + 1.25 * right, 300)
        self.assertGreaterEqual(px(fleet,'left')+px(tiles,'left') - right,8)
        self.assertLessEqual(px(fleet,'left')+px(caption,'width'),left)
        self.assertEqual(px(gutter, 'top'), px(fleet, 'top'))
        up, down = gutter.findall('block')
        self.assertLess(px(up, 'top') + px(up, 'height'), px(down, 'top'))
        self.assertEqual(px(down, 'top') + px(down, 'height'), px(card, 'height'))
        for target, name, step in [(up, 'AutoTaskPoolUp', 'Prev'), (down, 'AutoTaskPoolDown', 'Next')]:
            command, = self.bindings(target, 'instance')
            self.assertIn(name, command)
            self.assertIn("_press: 'pvFleetScroll" + step + "'", command)
            self.assertIn('!pvSheet || !pvOverflow || pvDrag > 0', command)
            part = self.views[name]
            self.assertEqual(px(part, 'width'), px(gutter, 'width'))
            self.assertEqual(px(part, 'height'), px(target, 'height'))
            self.assertTrue(self.bindings(part, 'controller'))
            click, = self.bindings(part, 'dispatch')
            self.assertIn("'click'; (!_blocked) ? _press", click)
            self.assertFalse(self.bindings(part, 'action'))
            self.assertFalse(self.bindings(part, 'draggable'))

    def test_picker_grows_with_editor_and_only_resets_on_open(self):
        styles = self.bindings(self.panel, 'style')
        self.assertIn("'top'; 85 + pvPickExtra", styles)
        self.assertIn("'height'; (pvSheetHeight - 7) + 'px'", styles)
        self.assertTrue(any('height: pvSheetHeight' in x for x in self.bindings(self.panel, 'transition')))
        events = self.bindings(self.panel, 'dispatch')
        self.assertEqual([x.split(';')[0] for x in events if 'pvFleetScrollToTop' in x],
                         ["'pvOpen1'", "'pvOpen2'"])
        self.assertFalse(any('pvPick' in x and 'ScrollTo' in x for x in events))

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
            if block.find('style/position[@value="absolute"]') is not None:
                # The role captions live in the fixed-width label rail.
                self.assertEqual([t.find('style/left').get('value') for t in texts],['11px','11px'])
                continue
            self.assertEqual([t.find('style/marginLeft') for t in texts],[None,None])
            rows.extend(self.bindings(texts[0],'text'))
        self.assertEqual(rows,["'登录后自动值守'","'完成后退出游戏'","'前台守护'","'自动收集补给箱'"])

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
