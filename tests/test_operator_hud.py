"""HUD-only regressions. No game input, foreground changes or real overlay windows."""
from dataclasses import replace
from math import ceil
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
import tempfile

from tests import test_telemetry_probe as fixtures
from wows_autopilot import operator_control as hud
from wows_autopilot.windows_input import WindowBinding


def geometry(width=1920, height=1083, scale=1.25, dpi=144):
    return (dict(width=ceil(width/scale), height=ceil(height/scale), scale=scale,
                 widthNotScaled=width, heightNotScaled=height),
            WindowBinding(100, 7, 'D:/Game/WorldOfWarships64.exe', width, height,
                          dpi=dpi, coordinate_space='physical_client_pixels'))


def captured_panel():
    # Anonymised fields of frame 530 on Prinz Adalbert, client 13699633.
    # The ATBA group has two batteries, one slot, plus a separate P lamp.
    stage, binding = geometry()
    groups = dict(stage=[dict(data=stage)], shipATBA=[dict(data=dict(enabled=1))],
                  weapon=[dict(data=dict(type=t,groupsCount=n)) for t,n in [(12,0),(0,0),(2,0),(1,2)]],
                  battleConsumable=[dict(data=dict(index=i,ownerSquadronId=-1,type=t,state=s))
                                    for i,(t,s) in enumerate([(0,3),(8,4),(10,3)])])
    return dict(sequence=530,battle_serial=1,session='fixture',battle_started=True,
                own_ship=dict(combat_instruction=None,alive=1),components={'global':groups}),binding


class NativeBarTests(TestCase):
    def test_missing_atba_group_caused_reference_badge_to_overlap_shell_one(self):
        f,b=captured_panel()
        g=hud.hud_layout(f,b)
        self.assertEqual(g['source'],'weapon_groups')
        self.assertEqual((g['weapon_cells'],g['group_ends'],g['angle_selectors']),(5,4,1))
        self.assertEqual((g['panel_width_ui'], g['panel_left']),(546,619))
        self.assertEqual((g['icon_right'],g['slot_top'],g['slot_bottom']),(549,973,1048))
        self.assertEqual(g['icon_right']-15*g['scale'],530.25)
        self.assertGreater(hud.layout(1083,1920)['icon_right'],g['panel_left'])
        # P off or on, reload, damage and weapon selection do not move the panel.
        groups=f['components']['global']
        groups['shipATBA'][0]['data']['enabled']=False
        groups['weapon'][0]['data']['state']=7
        groups['weapon'].reverse()
        groups['battleConsumable'].append(dict(data=dict(index=3,ownerSquadronId=41)))
        self.assertEqual(hud.hud_layout(f,b),g)

    def test_native_slots_override_group_count_and_torpedo_spread_heuristic(self):
        f,b=captured_panel()
        n=dict(slot_types=[0,0,1,2,12],group_ends=4,angle_selectors=1,rage_count=0,fire_count=0)
        f['own_ship']['weapon_panel']=n
        self.assertEqual(hud.hud_layout(f,b)['source'],'weapon_slots')
        self.assertEqual(hud.hud_layout(f,b)['panel_left'],619)
        n.update(angle_selectors=0)
        self.assertEqual(hud.hud_layout(f,b)['panel_width_ui'],515)
        n.update(rage_count=1,fire_count=1)
        self.assertEqual(hud.hud_layout(f,b)['panel_width_ui'],655)
        n.update(slot_types=[0,1,2,12])  # native single-ammunition group
        self.assertEqual(hud.hud_layout(f,b)['panel_width_ui'],590)
        n.update(group_ends=99)
        self.assertEqual(hud.hud_layout(f,b)['source'],'weapon_groups')

    def test_scales_and_odd_clients_change_grid_once_and_preserve_native_p(self):
        f,_=captured_panel()
        for width,height in [(640,480),(1024,768),(1280,720),(1366,768),(1440,900),(1600,900),
                             (1920,1083),(1921,1081),(2400,1350),(2560,1600),(3840,2160),(7680,4320)]:
            for scale in (0.8,1.,1.1,1.25,1.5,1.75,2.):
                stage,b=geometry(width,height,scale)
                f['components']['global']['stage'][0]['data']=stage
                g=hud.hud_layout(f,b)
                for dpi in (96,120,144,192):
                    self.assertEqual(hud.hud_layout(f,replace(b,dpi=dpi)),g)
                expected=546 if stage['height']<900 else 586
                self.assertEqual(g['panel_width_ui'],expected)
                self.assertEqual(g['panel_left'],round((width-scale*expected)/2))
                self.assertAlmostEqual(g['slot_bottom']-g['slot_top'],60*scale)
                self.assertGreaterEqual(g['icon_right']-45*scale,0)
                if g['anchor']=='before_atba':
                    self.assertAlmostEqual(g['slot_bottom'],height-28*scale)
                    self.assertAlmostEqual(g['panel_left']-g['icon_right'],56*scale)
                else:
                    self.assertLess(g['slot_bottom']+20*scale,height-88*scale)

    def test_no_reference_fallback_and_no_stale_input_on_resize_or_death(self):
        now=[0.]
        f,b=captured_panel()
        op=hud.OperatorControl(100,user=NS(),show_badge=False,clock=lambda:now[0])
        self.assertIsNone(op.receipt()['hud_layout'])
        op.observe_hud(f,b)
        initial=op.receipt()['hud_layout']
        op.observe_hud({'sequence':531},b)
        self.assertEqual(op.receipt()['hud_layout'],initial)
        now[0]+=hud.HUD_MAX_AGE+.01
        self.assertIsNone(op.receipt()['hud_layout'])
        op.observe_hud(f,b)
        op.observe_hud({'battle_serial':2},b)
        self.assertIsNone(op.receipt()['hud_layout'])
        op.observe_hud(f,b)
        op.observe_hud(f,replace(b,width=1999))
        self.assertIsNone(op.receipt()['hud_layout'])
        op.observe_hud(f,b)
        f['own_ship']['alive']=False
        op.observe_hud(f,b)
        self.assertIsNone(op.receipt()['hud_layout'])
        f['own_ship']['alive']=True
        f['components']['global']['weapon'][0]['data']['type']=999
        op.observe_hud(f,b)
        self.assertIsNone(op.receipt()['hud_layout'])
        self.assertTrue(op.toggle('test'))

    def test_physical_window_origin_relocation_and_hidden_click_region(self):
        f,b=captured_panel()
        now=[0.]
        user=NS(IsIconic=lambda h:False,GetForegroundWindow=lambda:100,GetAsyncKeyState=lambda v:0)
        def rect(hwnd,out):
            out._obj.right=b.width
            out._obj.bottom=b.height
            return True
        def position(hwnd,out):
            out._obj.x,out._obj.y=-1912,43
            return True
        user.GetClientRect=rect
        user.ClientToScreen=position
        op=hud.OperatorControl(100,user=user,clock=lambda:now[0])
        op.observe_hud(f,b)
        shown,draws=[],[]
        window=NS(hwnd=8,show=shown.append,close=lambda:None)
        def draw(image,x,y):
            draws.append((image.size,x,y))
        def pump():
            now[0]+=.25
            if len(shown)==2:
                op.observe_hud(dict(f,battle_started=False),b)
            if len(shown)==3:
                op._click()
                op._stop.set()
        window.draw=draw
        window.pump=pump
        with patch.object(hud,'_LayeredWindow',return_value=window), patch.object(hud.C,'windll',NS()):
            op._run_indicator()
        self.assertFalse(op.manual)
        self.assertEqual(shown,[True,True,False,False])
        self.assertTrue(draws)
        self.assertEqual(draws[-1],((120,238),-1442,960))


class PanelProbeTests(TestCase):
    def test_native_slot_enum_and_optional_groups_are_bounded(self):
        class Entity(dict):
            pass
        entities=[]
        for i,k in enumerate((0,0,2,12,1)):
            e=Entity(weaponSlot=NS(type=k,tail=(i!=0)))
            if k==2:e['slotOptions']=NS(type=2,showItemsSelector=True,items=(1,2))
            e.id=200+i
            entities.append(e)
        collections={'weaponSlot':entities,'rageMode':[NS()],'fireModeSlot':[NS()]}
        with tempfile.TemporaryDirectory() as tmp:
            scope=fixtures.TelemetryProbeTests().load(tmp,data_hub=NS(
                getEntityCollections=lambda name:collections.get(name,[])),
                components=NS(weaponSlot='weaponSlot',slotOptions='slotOptions'))
            read=scope['own_weapon_panel']
            self.assertEqual(read(),dict(slot_types=[0,0,2,12,1],group_ends=4,
                                         angle_selectors=1,rage_count=1,fire_count=1))
            entities[2]['slotOptions'].showItemsSelector=False
            self.assertEqual(read()['angle_selectors'],0)
            entities[2]['slotOptions'].showItemsSelector=True
            entities[2]['slotOptions'].items=(1,)
            self.assertEqual(read()['angle_selectors'],0)
            entities[0].id=201
            self.assertIsNone(read())
            scope['FRAME_COLLECTIONS'].clear()
            collections['weaponSlot']=entities*5
            self.assertIsNone(read())

    def test_unavailable_slot_component_does_not_block_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope=fixtures.TelemetryProbeTests().load(tmp)
            self.assertIsNone(scope['own_weapon_panel']())
