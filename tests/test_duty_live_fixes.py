"""Build-13699633 regression coverage from windowed Co-op and incapacitation events."""
import copy
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from types import SimpleNamespace as NS

from tests import test_asymmetric_consumables as consumables, test_daily_duty as duty
from tests import test_port_preparation as dock
from wows_autopilot.battle_support import BattleSupport
from wows_autopilot.consumable_observation import consumable_trigger, decode_consumable_observation
from wows_autopilot.duty_plan import COOP, ASYM
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.operator_control import hud_layout, OperatorControl, layout
from wows_autopilot.port_observation import inspect_port, known_survey
from wows_autopilot.port_preparation import native_selection
from wows_autopilot.ship_identity import (SHIP_CHOICES, SCHLIEFFEN, VON_ZUCKERHOFF,
                                         LIBERTAD, NAPOLI, NAPOLI_B, LATOUCHE_TREVILLE, IPIRANGA, LOS_ANDES)
from wows_autopilot.training_profile import ASYMMETRIC, consumable_profile_limits
from wows_autopilot.windows_input import WindowBinding

ROOT=Path(__file__).resolve().parents[1]


class BadgeTests(TestCase):
    def frame(self,scale=1.25,w=1920,h=1083,rage=False,consumables=4,torps=True):
        from math import ceil
        f=dict(session='example',battle_serial=1,sequence=1,
               own_ship={'combat_instruction':{'slot_entity_id':1} if rage else None},
               components={'global':dict(
                   stage=[dict(data=dict(width=ceil(w/scale),height=ceil(h/scale),scale=scale,widthNotScaled=w,heightNotScaled=h))],
                   weapon=[dict(data=dict(type=k))for k in ([12,0,2]if torps else [12,0])],
                   battleConsumable=[dict(data=dict(index=i,ownerSquadronId=-1))for i in range(consumables)])})
        binding=WindowBinding(123,456,'D:/Game/WorldOfWarships64.exe',w,h,dpi=144,coordinate_space='physical_client_pixels')
        return f,binding

    def test_native_weapon_panel_uses_game_scale_and_current_slot_groups(self):
        f,w=self.frame()
        p=hud_layout(f,w)
        self.assertAlmostEqual(p['scale'],1.25)
        self.assertEqual((p['slot_top'],p['slot_bottom']),(973.,1048.))
        self.assertEqual((p['panel_width_ui'],p['panel_left'],p['icon_right']),(546,619,549))
        self.assertGreater(layout(1083,1920)['icon_right'],p['panel_left'])
        self.assertEqual(hud_layout(f,replace(w,dpi=96)),p)
        self.assertEqual(hud_layout(*self.frame(rage=True))['panel_width_ui'],621)
        self.assertEqual(hud_layout(*self.frame(rage=True,torps=False,consumables=2))['panel_width_ui'],395)
        self.assertEqual(hud_layout(*self.frame(1.,1920,1080,False,3))['icon_right'],648)
        for w0,h0,scale in [(1280,720,1.),(1600,900,1.),(1440,900,1.25),(2560,1440,1.5),(3840,2160,2.)]:
            g=hud_layout(*self.frame(scale,w0,h0))
            self.assertEqual(g['slot_bottom'],h0-28*scale)
            self.assertAlmostEqual(g['panel_left']-g['icon_right'],56*scale)
            self.assertEqual(g['slot_bottom']-g['slot_top'],60*scale)

    def test_scale_change_redraws_badge_and_invalid_sample_cannot_break_takeover(self):
        op=OperatorControl(123,user=NS(),show_badge=False)
        f,w=self.frame()
        op.observe_hud(f,w)
        before=op.receipt()['hud_layout']
        f2,w2=self.frame(1.0)
        f2['sequence']=2
        op.observe_hud(f2,w2)
        after=op.receipt()['hud_layout']
        self.assertNotEqual(before,after)
        op.observe_hud({'sequence':3},w2)
        self.assertEqual(op.receipt()['hud_layout'],after)
        self.assertTrue(op.toggle('test'))


class DamageTests(TestCase):
    @classmethod
    def setUpClass(cls):
        consumables.AsymmetricConsumableTests.setUpClass()

    def fixture(self):
        f=consumables.AsymmetricConsumableTests().fixture(parameter=LIBERTAD)
        rows=f.frame['components']['global']['battleConsumable']
        next(r['data'] for r in rows if r['data']['type']==0)['ident']='consumable_PCY009_CrashCrewPremium'
        f.fixture.state(f.frame,'damage_control',0,-1)
        f.world=f.fixture.world(f.frame)
        return f

    def test_turret_uses_incapacitation_not_missing_hp(self):
        f=self.fixture()
        frame=f.frame;own=frame['own_ship'];rows=frame['components']['global']
        own['artillery_modules']=[dict(type=1,state=2,currentHP=7247,maxHP=11250)]
        g=dict(type=0,index=0,state=7)
        rows['gun']=[dict(data=g,entity_id=777)]
        def trigger():return consumable_trigger(f.world,frame,'damage_control')
        for pid in (NAPOLI,NAPOLI_B,LIBERTAD,LATOUCHE_TREVILLE,SCHLIEFFEN,VON_ZUCKERHOFF,1234):
            own['parameter_binding']['parameter_id']=pid
            self.assertEqual(trigger()['triggered'],pid in (NAPOLI,NAPOLI_B,LIBERTAD,LATOUCHE_TREVILLE))
        own['parameter_binding']['parameter_id']=LIBERTAD
        for state in range(1,13):
            g['state']=state
            self.assertEqual(trigger()['triggered'],state in (7,11))
        g['state']=7
        own['artillery_modules'][0]['currentHP']=0
        self.assertFalse(trigger()['triggered'])
        own['artillery_modules'][0]['currentHP']=7247
        rows['gun']=[]
        self.assertTrue(trigger()['triggered'])
        own['artillery_modules'][0]['state']=0
        self.assertFalse(trigger()['triggered'])
        g.update(type=2,state=7)
        rows['gun']=[dict(data=g)]
        self.assertFalse(trigger()['triggered'])
        g['type']=0
        f.fixture.state(frame,'damage_control',0,3)
        self.assertFalse(trigger()['triggered'])

    def test_own_unlimited_damage_control_trigger_readiness_and_freshness(self):
        f=self.fixture()
        for axes in [frozenset({'rudder'}),frozenset({'telegraph'}),frozenset()]:
            w=replace(f.world,jammed_axes=axes)
            if not axes:
                f.frame['components']['global']['gun']=[dict(entity_id=777,data=dict(type=0,index=0,state=7))]
            def decoded(when=100.):
                return decode_consumable_observation(w,f.frame,when,'damage_control',battle_binding=f.scope.battle_binding)
            f.fixture.state(f.frame,'damage_control',0,-1)
            self.assertTrue(decoded()['eligible'],decoded())
            self.assertFalse(decoded(102.)['eligible'])
            for phase in (3,4):
                f.fixture.state(f.frame,'damage_control',phase,-1)
                self.assertFalse(decoded()['eligible'])
        self.assertEqual(consumable_profile_limits(ASYMMETRIC,SCHLIEFFEN)['damage_control'],5)
        self.assertGreater(consumable_profile_limits(ASYMMETRIC,LIBERTAD)['damage_control'],5)


class SwitchTests(TestCase):
    def test_closed_survey_with_persistent_entity_is_not_a_second_question(self):
        t=dock.PreparePortTests();t.setUp();self.addCleanup(t.doCleanups)
        t.mode.update(duty.mode_row(1));t.ship(LATOUCHE_TREVILLE)
        t.fields['surveyData']=dict(state='observed',count=1,
            rows=[dict(type='radio',satisfaction_prompt=True,answered=False)])
        t.publish()
        final=dict(copy.deepcopy(t.change),seq=12357,at=110.)
        opened=dict(copy.deepcopy(final),seq=12354,at=109.)
        opened['fields']['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
        packet=dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=5,seq=12358,at=111.,
            transitions=[dict(kind='quit',serial=5,at=107.)],changes=[opened,final],
            ui_incidents=[dict(kind='survey_window',serial=5,in_battle=False,seq=12354,at=109.),
                          dict(kind='survey_entity_only',serial=5,in_battle=False,seq=12357,at=110.)])
        def inspect(current):return inspect_port(current,session=0.,now=111.,build='13699633',duty_mode=1)
        self.assertEqual(inspect(packet)['phase'],'port_candidate')
        self.assertTrue(inspect(packet)['closed_survey_retained'])
        # Guest battle 15, 16068 -> 16269 -> 16278: radio without the
        # usual text. No consent to select a rating, only to dismiss.
        other=copy.deepcopy(packet)
        for c in other['changes']:
            c['fields']['surveyData']['rows'][0]['satisfaction_prompt']=False
        front=dict(other, changes=other['changes'][:1],ui_incidents=other['ui_incidents'][:1])
        self.assertTrue(known_survey(front))
        self.assertFalse(known_survey(dict(front,ui_incidents=[])))
        self.assertFalse(known_survey(dict(front,last_disconnect_seq=12354)))
        self.assertFalse(known_survey(dict(front,battle_serial=6)))
        self.assertFalse(known_survey(dict(front,in_battle=True)))
        self.assertFalse(known_survey(other))
        self.assertTrue(inspect(other)['closed_survey_retained'])
        for bad in (dict(answered=True),dict(type='input')):
            unsafe=copy.deepcopy(front)
            unsafe['changes'][0]['fields']['surveyData']['rows'][0].update(bad)
            self.assertFalse(known_survey(unsafe))
        self.assertEqual(inspect(dict(packet,ui_incidents=[]))['reason'],'surveyData')
        self.assertEqual(inspect(dict(packet,last_disconnect_seq=12355))['reason'],'surveyData')
        self.assertEqual(inspect(dict(packet,battle_serial=6))['reason'],'surveyData')
        self.assertEqual(inspect(dict(packet,changes=[opened]))['reason'],'surveyData')
        changed=copy.deepcopy(packet)
        changed['changes'][0]['fields']['surveyData']['rows'][0]['type']='other'
        self.assertEqual(inspect(changed)['reason'],'surveyData')
        fresh=dict(kind='survey_clear',serial=5,in_battle=False,seq=12358,at=110.5)
        self.assertEqual(inspect(dict(packet,ui_incidents=packet['ui_incidents']+[fresh]))['reason'],'surveyData')

    def test_early_exit_with_an_older_battle_hidden_behind_the_port(self):
        t=dock.PreparePortTests();t.setUp();self.addCleanup(t.doCleanups)
        t.mode.update(duty.mode_row(1));t.ship(NAPOLI)
        results=dict(state='observed',count=1,rows=[dict(shipId=LIBERTAD)])
        t.fields['battleResultsStructured']=copy.deepcopy(results)
        t.publish()
        # Okinawa 4: on the sunk player's exit dialog the previous battle's
        # result for Libertad was already present. No new result arrived.
        old=dict(battle=True,ended=False,own={'alive':False},battleResultsStructured=results,
                 windowManager=dict(count=1,state='observed',rows=[dict(windows={'top':'ConfirmExitBattleModalWindow'})]))
        final=dict(t.change,seq=12,at=110.)
        p=dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=4,seq=13,at=111.,
            transitions=[dict(kind='shown',serial=4,at=99.),dict(kind='quit',serial=4,at=107.)],
            changes=[dict(seq=8,at=105.,fields=old),final])
        def review():
            return inspect_port(p,session=0.,now=111.,build='13699633',duty_mode=1)
        self.assertEqual(review().get('retained_result_basis'),'unchanged_before_early_exit')
        for changes in [{'ended':True},{'own':{'alive':True}},{'battleResultsStructured':{}}]:
            p['changes'][0]['fields']=dict(old,**changes)
            self.assertEqual(review()['phase'],'review')
        p['changes'][0]['fields']=old
        p['last_disconnect_seq']=10
        self.assertEqual(review()['phase'],'review')
        del p['last_disconnect_seq']
        p['changes']=[dict(copy.deepcopy(final),at=107.+i*.4,seq=5+i)for i in range(8)]
        self.assertEqual(review()['phase'],'review')
        first=p['changes'][0]['fields']
        first.update(active_ship=LATOUCHE_TREVILLE)
        first['shipSelection']['rows'][0]['currentShipId']=LATOUCHE_TREVILLE
        self.assertEqual(review().get('retained_result_basis'),'unchanged_across_dock_selections')
        p['changes'][-1]['fields']['windowManager']['rows'][0]['windows']['top']='ResultsScreen'
        self.assertEqual(review()['phase'],'review')

    def test_changing_the_ship_by_hand_never_blocks_the_next_start(self):
        """Report of 2027-01-02: two Ipiranga battles, then Los Andes bought and fitted. Every start
        waited 90 s and ended with "无法确认港口或加入战斗按钮" until the client was restarted."""
        for fought in (IPIRANGA,4288591856):                      # also an own battle in a ship outside the roster
            t=dock.PreparePortTests();t.setUp();self.addCleanup(t.doCleanups)
            t.mode.update(duty.mode_row(1));t.ship(LOS_ANDES)
            t.fields['inventory']=dict(ships=[dict(id=pid,locked=False)for pid in SHIP_CHOICES[1:] if pid],
                                      modes=[duty.mode_row(1),duty.mode_row(2)])
            t.fields['battleResultsStructured']=dict(state='observed',count=1,rows=[dict(shipId=fought)])
            t.publish()
            # Fitting the new ship pushed every record of the previous one out of the ring.
            changes=[dict(copy.deepcopy(t.change),seq=40+i,at=400.+i)for i in range(8)]
            packet=dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=2,seq=60,at=420.,
                        changes=changes,transitions=[dict(kind='shown',serial=2,at=20.),dict(kind='quit',serial=2,at=100.)])
            def row(now=420.):
                packet['at']=now
                return inspect_port(packet,session=0.,now=now,build='13699633',duty_mode=1)
            self.assertEqual((row()['phase'],row()['retained_result_basis']),('port_candidate','settled_dock'))
            self.assertIsNone(native_selection(packet,row(),SHIP_CHOICES.index(LOS_ANDES),1))
            self.assertEqual(native_selection(packet,row(),SHIP_CHOICES.index(IPIRANGA),1),('native_ship',IPIRANGA))
            # Right after a battle its result may still open. Nothing else becomes acceptable either.
            packet['transitions'][-1]['at']=395.
            self.assertEqual(row()['reason'],'battleResultsStructured')
            packet['transitions'][-1]['at']=100.
            final=changes[-1]['fields']
            top=final['windowManager']['rows'][0]['windows']
            top['top']='ResultsScreen'
            self.assertEqual(row()['reason'],'battleResultsStructured')
            top['top']='ChatNotificationsPanel'
            flags=final['port_routes']['flags']
            for name,value in (('main',False),('battle_type_chooser_hide',False),('port',False)):
                kept=flags[name];flags[name]=value
                self.assertNotEqual(row()['phase'],'port_candidate',name)
                flags[name]=kept
            packet['transitions'][-1].update(serial=1)
            self.assertEqual(row()['reason'],'battleResultsStructured')

    def test_previous_closed_results_do_not_block_the_next_ship(self):
        t=dock.PreparePortTests();t.setUp();self.addCleanup(t.doCleanups)
        t.mode.update(duty.mode_row(COOP));t.ship(NAPOLI)
        t.fields['inventory']=dict(ships=[dict(id=pid,locked=False)for pid in SHIP_CHOICES[1:]],
                                  modes=[duty.mode_row(1),duty.mode_row(2)])
        t.fields['battleResultsStructured']=dict(state='observed',count=1,rows=[dict(shipId=NAPOLI)])
        t.publish()
        packet=dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=1,seq=t.seq,
                    at=t.now,changes=[t.change],transitions=[dict(kind='quit',serial=1,at=t.now-1)])
        def row():return inspect_port(packet,session=0,now=t.now,build='13699633',duty_mode=COOP)
        self.assertEqual(native_selection(packet,row(),6,COOP),('native_ship',LATOUCHE_TREVILLE))
        top=t.change['fields']['windowManager']['rows'][0]['windows']
        top['top']='ModalWindowAlmanacs'
        self.assertEqual(row()['phase'],'daily_rewards')
        self.assertIsNone(native_selection(packet,row(),6,COOP))
        top['top']='ChatNotificationsPanel'
        t.ship(LATOUCHE_TREVILLE);t.publish()
        packet.update(seq=t.seq,at=t.now,changes=packet['changes']+[t.change])
        self.assertEqual(row()['phase'],'port_candidate')
        self.assertIsNone(native_selection(packet,row(),6,COOP))
        windows=packet['changes'][-1]['fields']['windowManager']['rows'][0]['windows']
        windows['top']='ResultsScreen'
        self.assertNotEqual(row()['phase'],'port_candidate')
        windows['top']='ChatNotificationsPanel'
        packet['transitions'][0]['serial']=2
        self.assertNotEqual(row()['phase'],'port_candidate')

    def test_ammunition_swap_rebinds_on_confirmed_matching_own_shell_only(self):
        from wows_autopilot.asymmetric_battle_plan import BoundAsymmetricWeaponUI
        duty.BindingTests.setUpClass()
        h,f=duty.BindingTests().fixture(COOP,4)
        ui=BoundAsymmetricWeaponUI(h.bind(f))
        w,actor,_=load_main_pipeline(ROOT,formal_ui=ui)
        core=w.structured_main
        self.assertIs(actor.core,core)
        ap=core.ammo_id;view=core.visibility
        self.assertEqual(core.ammo_type,'AP')
        bad=copy.deepcopy(f.frame);fleet=duty.fleet
        fleet.armed(bad,LIBERTAD,'HE')
        self.assertFalse(core.observe_ammunition(bad))
        fleet.armed(f.frame,NAPOLI,'HE')
        fc=f.frame['own_ship']['fire_control']
        fc['ammo_parameters']['main']['id']=ap
        self.assertFalse(core.observe_ammunition(f.frame))
        fc['ammo_parameters']['main']['id']=fc['selected_ammo_ids']['main']
        self.assertTrue(core.observe_ammunition(f.frame))
        self.assertEqual(core.ammo_type,'HE')
        self.assertIsNot(view,core.visibility)
        self.assertTrue(core.models[SCHLIEFFEN].coarse_dimensions_only)
        self.assertFalse(core.observe_ammunition(f.frame))
        fleet.armed(f.frame,NAPOLI,'AP')
        self.assertTrue(core.observe_ammunition(f.frame))
        self.assertEqual(core.ammo_id,ap)
        self.assertIs(core.visibility,view)
