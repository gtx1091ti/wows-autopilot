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
        slots=[1,2,4,11,18,10,17,16,25,5,6,7,15,14,13,12,26,21,22,23,24,9,19,20]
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
            mine = next(v for v in self.bindings(self.panel,'watchDH') if v.startswith(f"'apMine{slot}'"))
            self.assertIn(f'apOwn{slot} != null',mine)
            self.assertNotIn('isLocked',mine)
            expected=f'(pvEdit == 2 ? apHas{slot} : false)' if ship in (4179507024,3445503824,3435018064) else f'apHas{slot}'
            self.assertIn(f"'pvHas{slot}'; {expected}",self.bindings(self.panel,'watch'))
            self.assertEqual(self.bindings(items[i],'visible'),[f'pvShow{slot}'])
            self.assertTrue(any(v.startswith(f"'pvShow{slot}'; pvHas{slot} &&") for v in self.bindings(self.panel,'watch')))
            item, = self.bindings(items[i],'instance')
            self.assertIn(f'_param: {ship}.0',item)
            tier=catalogue()['ships'][str(ship)]['level']
            self.assertIn("_tier: '"+{6:'VI',7:'VII',8:'VIII',9:'IX',10:'X'}[tier]+"'",item)
            self.assertNotIn("_role:",item)
            self.assertIn(f"_press: 'pvPick{slot}'",item)
        any_ship=next(q for q in self.bindings(self.panel,'watch') if q.startswith("'pvHas3';"))
        self.assertIn("pvEdit == 2",any_ship)
        self.assertEqual(any_ship.count("apHas9"),1)
        self.assertIn("_title: '任意舰船'",self.bindings(items[-1],'instance')[0])

    def test_role_captions_once_per_group_not_on_cards_or_queue(self):
        for role in ('副炮战列舰','副炮巡洋舰','公海火炮驱逐舰','刺刀驱逐舰'):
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
        self.assertTrue(any(v.startswith("'apCanStart'; pvReady && (pvTotal > 0 ? pvTotal == (") for v in self.bindings(self.panel,'watch')))
        saves = [v for v in self.bindings(self.panel,'action') if 'gtxap_ship' in v]
        self.assertEqual(len(saves),2)
        self.assertTrue(all('value: apDShip' in v and 'apCanStart' in v for v in saves))

    def test_original_caption_rail_and_one_scroll_axis(self):
        def px(node,attr):
            return int(node.find('style/'+attr).get('value').removesuffix('px'))
        areas = [b for b in self.panel.iter('block')
                 if b.find("styleClass[@value='$DefaultScrollBar']") is not None]
        self.assertEqual([self.bindings(a,'scrollController')[0].split(';')[0] for a in areas],
                         ["'pvFleet'","'rsLines'","'rsMen'"])
        fleet = areas[0]
        self.assertEqual(self.bindings(fleet,'scrollController'),["'pvFleet'; 68; 1"])
        self.assertIn("'height'; (pvViewHeight) + 'px'",self.bindings(fleet,'style'))
        self.assertIn("'height'; (pvPoolRows * 68) + 'px'",self.bindings(fleet,'style'))
        self.assertIn("'hitTest'; pvSheet && pvMatches > 0",self.bindings(fleet,'style'))
        grid,=fleet.findall('./block')
        self.assertEqual(grid.find('style/flow').get('value'),'vertical')
        self.assertEqual(len(grid.findall('block')),5)
        for i,group in enumerate(grid.findall('block'),1):
            self.assertEqual(group.find("bind[@name='visible']").get('value'),f'pvGroupSize{i} > 0')
            caption,tiles=group.findall('block')
            self.assertEqual(caption.find('style/position').get('value'),'absolute')
            self.assertEqual(px(caption,'height'),60)
            self.assertGreaterEqual(px(tiles,'left')-px(caption,'width'),8)
            self.assertEqual(tiles.find('style/flow').get('value'),'htile')
            card=tiles.find('block')
            self.assertEqual([px(card,'width'),px(card,'height'),px(card,'marginRight'),px(card,'marginBottom')],
                             [222,60,8,8])
            self.assertEqual(px(tiles,'width')//230,3)
            self.assertLessEqual(px(tiles,'left')+px(tiles,'width'),px(grid,'width'))
            height=f"'height'; (pvGroupRows{i} * 68) + 'px'"
            self.assertIn(height,self.bindings(group,'style'))
            self.assertIn(height,self.bindings(tiles,'style'))
        self.assertLess(px(grid,'width'),px(fleet,'width'))
        self.assertFalse(any('AutoTaskPool' in x for x in self.bindings(fleet,'instance')))
        parent=next(b for b in self.panel.iter('block') if fleet in list(b))
        buttons=[b for b in parent.findall('block')
                 if any(v.get('value')=='pvSheet && pvOverflow' for v in b.findall('bind'))]
        self.assertEqual(len(buttons),2)
        # Screenshot at 125%: the thumb centre is 4 logical pixels inside the
        # stock viewport. At no scale may a button cover either track end.
        center=px(fleet,'left')+px(fleet,'width')-4
        self.assertEqual(center,904)
        self.assertEqual(px(fleet,'top'),24)
        self.assertIn("'height'; (pvPoolHeight) + 'px'",self.bindings(parent,'style'))
        for target,name,step,anchor in zip(buttons,('AutoTaskPoolUp','AutoTaskPoolDown'),
                                          ('Prev','Next'),('top','bottom')):
            command,=self.bindings(target,'instance')
            self.assertIn(name,command)
            self.assertIn("_press: 'pvFleetScroll"+step+"'",command)
            self.assertIn('!pvSheet || !pvOverflow || pvDrag > 0',command)
            part=self.views[name]
            self.assertEqual(px(part,'width'),px(target,'width'))
            self.assertEqual(px(part,'height'),px(target,'height'))
            self.assertTrue(self.bindings(part,'controller'))
            click,=self.bindings(part,'dispatch')
            self.assertIn("'click'; (!_blocked) ? _press",click)
            self.assertFalse(self.bindings(part,'action'))
            self.assertFalse(self.bindings(part,'draggable'))
            self.assertLessEqual(px(target,'left')+px(target,'width'),924)
            self.assertGreater(px(target,'left'),px(fleet,'left')+px(tiles,'left')+2*230+222)
            for scale in (.67,.75,1.,1.25,1.5,1.75,2.,3.):
                x=(px(target,'left')+px(target,'width')/2)*scale
                self.assertEqual(x,center*scale)
                self.assertLess((px(target,'height')+px(target,anchor))*scale,px(fleet,'top')*scale)

    def test_each_filter_centers_the_whole_row_and_never_offsets_the_type(self):
        for key in ('Tier','Class','Weapon','Style'):
            control=self.views['AutoTaskFilter'+key]
            line,=[b for b in control.findall('block') if b.find("style/align[@value='center|middle']") is not None]
            self.assertEqual(line.find('style/flow').get('value'),'horizontal')
            for prop in ('width','height'):
                self.assertEqual(control.find('style/'+prop).get('value'),line.find('style/'+prop).get('value'))
            title,=line.findall(".//block[@type='text']")
            self.assertEqual(self.bindings(title,'text'),['_title'])
            self.assertIn(title.find('styleClass').get('value'),('$TextDefaultNM','$TextDefaultBoldNM'))
            for prop in ('left','top','width','height','marginTop'):
                self.assertIsNone(title.find('style/'+prop))
            image=next(b for b in line.findall('block') if b.find('style/backgroundSize') is not None)
            self.assertIsNone(image.find('style/position'))
            self.assertIsNone(image.find('style/top'))
            self.assertIsNone(image.find('style/left'))
            self.assertNotIn('check',ElementTree.tostring(control,encoding='unicode').lower())

    def test_filter_and_mode_changes_reset_scroll_but_card_clicks_do_not(self):
        events=self.bindings(self.panel,'dispatch')
        resets=[x.split(';')[0] for x in events if 'pvFleetScrollToTop' in x]
        self.assertEqual(len(resets),28)
        self.assertIn("'pvOpen1'",resets)
        self.assertIn("'pvOpen2'",resets)
        self.assertIn("'pvToggleStyle1'",resets)
        self.assertIn("'pvFilterReset'",resets)
        self.assertFalse(any('pvPick' in x and 'ScrollTo' in x for x in events))
        self.assertTrue(all('pvShow' in x for x in events if 'pvFleetScrollToIndex' in x))

    def test_native_filter_facets_and_knife_role(self):
        from tools import auto_task_plan_ui as ui
        from wows_autopilot.ship_identity import KNIFE_SHIPS,MARCEAU,PORT_SHIPS,GUNBOATS
        self.assertIn(MARCEAU,GUNBOATS)
        for ship in GUNBOATS:
            self.assertEqual(ui.picker_tags(ship),dict(Tier='X',Class='驱逐舰',Weapon='高爆主炮',Style='公海'))
        for ship in KNIFE_SHIPS:
            self.assertEqual(ui.picker_tags(ship),dict(Tier='X',Class='驱逐舰',Weapon='鱼雷',Style='公海'))
        # Torpedo tubes and HE shells on other hulls are not a duty role.
        for ship in set(PORT_SHIPS)-KNIFE_SHIPS-GUNBOATS:
            self.assertEqual(ui.picker_tags(ship)['Weapon'],'副炮')
            self.assertIsNone(ui.picker_tags(ship)['Style'])
        for key,size in [('Tier',11),('Class',4),('Weapon',4),('Style',2)]:
            name='AutoTaskFilter'+key
            view=self.views[name]
            self.assertFalse(self.bindings(view,'action'))
            self.assertFalse(self.bindings(view,'draggable'))
            self.assertIn('_active',str(self.bindings(view,'transition')))
            self.assertNotIn('check',ElementTree.tostring(view,encoding='unicode').lower())
            items=[x for x in self.bindings(self.panel,'instance') if x.startswith(repr(name)+';')]
            self.assertEqual(len(items),size)
            for i,item in enumerate(items):
                label=ui.FILTERS[key][1][i]
                self.assertIn('_title: '+repr(label),item)
                self.assertIn(f"_press: 'pvToggle{key}{i}'",item)
                self.assertIn(f'_active: pv{key}On{i}',item)
                if label in ui.FILTER_ART:
                    self.assertIn('url:../'+ui.FILTER_ART[label],item)
        self.assertNotIn('航母',str(ui.FILTERS))
        self.assertEqual(ui.FILTERS['Style'][1],('阵地','公海'))
        self.assertIn('潜艇',ui.FILTERS['Class'][1])
        self.assertEqual(ui.FILTERS['Weapon'][1],('副炮','穿甲主炮','高爆主炮','鱼雷'))

    def test_count_input_and_buttons_share_one_numeric_preference(self):
        field = self.panel.find(".//block[@className='text_input_stepper']")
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
