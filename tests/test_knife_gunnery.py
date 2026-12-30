"""In-process DD battery, authority, and slot transitions. No OS input."""
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock

from tests.test_knife_cycle import (full,lens,info,permitted,nav,ROOT,Clock,FakeBackend)
from wows_autopilot.ship_identity import KLEBER_FAMILY
from tests.test_knife_duty import (boat,contact,sea,mounts,OBJECTIVE,FULL,KLEBER)
from wows_autopilot.knife_director import KnifeDirector
from wows_autopilot.knife_gunnery import attach_gunnery
from wows_autopilot.knife_runtime import KnifeRuntime
from wows_autopilot.fleet_weapons import battery,reload_validation
from wows_autopilot.main_ammunition import selected_shell
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.ship_roles import role_for
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.observation_expiry import ObservationExpired
from wows_autopilot.windows_input import BoundedInput,InputPreconditionRejected
from wows_autopilot.coarse_aim_points import ShipDimensions
from wows_autopilot.destroyer_he import profiles,region

ACTIONS=('navigation','camera','torpedo_trial','weapon_selection','main_he','fire')


def scope(pid=KLEBER,actions=ACTIONS):
    return permitted(info(True),pid,allowed_actions=actions,
        max_clicks=8,max_fire_events=4,fire_modes=('salvo',))


def fixture(pid=KLEBER,*,slot=0,far=False,scoped=False,shell='HE'):
    model,kit,own=boat(pid)
    q=contact(42,.75,7. if far else 1.8)
    armed=mounts(kit,cam=26.)
    snap=lens(kit,own,[q],100.,26.,slot,q.id,armed)
    snap['camera']['isBinocular']=scoped
    world,frame=full(kit,snap,1,100.,info(True),[q])
    fc=frame['own_ship']['fire_control']
    he=battery(pid)['shells'][shell]
    fc['selected_ammo_ids']['main']=he['id']
    fc['ammo_parameters']={'main':dict(he)}
    world=replace(world,ships=tuple(replace(s,hp=50000.,max_hp=62000.) if not s.own else s for s in world.ships))
    family=NS(base=NS(equipment=[]),proof=dict(learned_skills=[]),for_world=lambda w:(model,None))
    direct=KnifeDirector(ROOT,dict(nav.arena(40.,40.),mapName=world.map_name),
        motion_bundle=dict(identity=model.identity),offline_terrain_report={'synthetic':True})
    direct.configure(family,support_fire=True)
    direct.field_binding=NS(field=sea().field,source='field',observe=lambda *a:'field',contact=lambda *a,**k:None)
    clock=Clock();clock.now=10.
    gate=TrainingExecutionGate(scope(pid),clock=lambda:clock.now)
    backend=FakeBackend()
    io=gate.wrap(BoundedInput(backend,lambda:clock.now,clock.sleep))
    gate.observe(world,frame,100.001,clock.now)
    foundation=direct.observe(world,frame,own,FULL,None,OBJECTIVE,None)
    proposal=foundation['proposal']
    body=proposal['strategy']['knife']
    subject=foundation['focus_id']
    report=dict(orders=[dict(weapon='main',target_id=subject,expires_at=101.)],
                view_task=dict(weapon='main',target_id=subject))
    decision=dict(focus_id=subject,world=world,foundation=foundation,
                  weapon_preparation=report,navigation=dict(control=foundation['suggested_controls']))
    gate.accept(decision)
    control=NS(training_gate=gate,decision_provider=direct,independent_controls=True,
               main_executor=Mock(core=NS(battery_parameter=pid,select_observation=lambda *_:None)),
               weapons=Mock(),arena=None)
    rt=KnifeRuntime(control,Mock(), 'knife',lambda *a:None,lambda *a:None,allow_fire=True,
                    clock=lambda:clock.now,fire_mode='salvo')
    rt.world=world;rt.frame=frame;rt.decision=decision
    rt.identity=(world.source_session,world.battle_serial,world.sequence)
    rt.anchor_mono=clock.now;rt.anchor_game=100.001
    rt.actor.moving=False;rt.actor.pending=None;rt.actor.candidate=None
    rt.actor.max_shots=4;rt.actor.shots=[];rt.actor.active_shot=None
    rt._drive_main_battery=Mock()
    rt.knife_view.tick_view=Mock()
    return NS(rt=rt,ctrl=control,gate=gate,io=io,backend=backend,direct=direct,world=world,frame=frame,
              clock=clock,decision=decision,body=body,own=own,q=q,kit=kit,racks=armed)


class SightTests(TestCase):
    def rig(self,*args,**kwargs):
        f=fixture(*args,**kwargs)
        self.addCleanup(f.rt.worker.close)
        return f

    def test_all_kleber_variants_bind_the_shared_he_projectile(self):
        for pid in KLEBER_FAMILY:
            mm=23
            self.assertEqual(role_for(pid).main_ammunition,'HE')
            self.assertFalse(reload_validation(pid)['live_verified'])
            am=battery(pid)['shells']
            ui=NS(parameter_id=pid,ammo_id=am['AP']['id'])
            we,actor,acq=load_main_pipeline(ROOT,max_shots=4,formal_ui=ui,require_fast_weapon=True)
            self.assertTrue(actor.core.destroyer_he)
            self.assertTrue(we.require_fast_weapon)
            self.assertTrue(actor.core.observe_ammunition(self.rig(pid).frame))
            self.assertEqual(actor.core.ammo_id,am['HE']['id'])
            self.assertEqual(profiles()[f'{pid}:{actor.core.ammo_id}']['penetration_mm'],mm)
            self.assertIs(we.structured_main,actor.core)
            pose=dict(aspect_degrees=43.,exposed_end='bow',range_km=6.4)
            for kind,ship in (('Destroyer',KLEBER),('Cruiser',3750672112),('Battleship',4074714928)):
                m=actor.core.model=actor.core.models[ship]
                anchor=actor.core._region(kind,pose,None)
                self.assertEqual(anchor['method'],'destroyer_he')
                self.assertFalse(anchor['coarse_dimensions_only'])
                self.assertFalse(anchor['weapon_release_authorized'])
                x,y,z=anchor['anchor_m']
                self.assertEqual((x,z),(0.,0.))
                if kind=='Destroyer':
                    self.assertGreater(y,m.dimensions.deck_height*.4)
                    self.assertLess(y,m.dimensions.deck_height)
                else:self.assertGreaterEqual(y,m.dimensions.deck_height*.8)

    def test_te_retains_its_own_dispersion_and_torpedo_data(self):
        from wows_autopilot.knife_observation import knife_kit
        base,skin,tournament = (knife_kit(p,[],[]) for p in KLEBER_FAMILY)
        self.assertEqual(base.weapons,skin.weapons)
        self.assertNotEqual(tournament.ammo,base.ammo)
        self.assertEqual([k.reach for k in (base,skin,tournament)],[8.01,8.01,12.0])
        self.assertEqual({w.fan for w in base.weapons},{(3.6,12.)})
        self.assertEqual({w.fan for w in tournament.weapons},{(2.4,3.6)})
        he = [battery(p)['shells']['HE']['id'] for p in KLEBER_FAMILY]
        self.assertEqual(len(set(he)),1)
        tables = [profiles()[f'{p}:{he[0]}']['fits'] for p in KLEBER_FAMILY]
        self.assertTrue(tables[0]==tables[1])
        self.assertFalse(tables[0]==tables[2])

    def test_unknown_hull_or_fit_stays_geometric(self):
        dim=ShipDimensions(245.,8.,parameter_id=98888)
        for end in ('bow','stern'):
            aim=region('Cruiser',dict(aspect_degrees=58,exposed_end=end,range_km=11),
                dim,ammo_id=4234134352,fit='unbound',build='13699633')
            self.assertTrue(aim['coarse_dimensions_only'])
            self.assertGreater(aim['anchor_m'][1],dim.deck_height)
            self.assertFalse(aim['weapon_release_authorized'])

    def test_no_independent_retarget_when_a_different_ship_is_closer(self):
        f=self.rig(far=True)
        body=dict(phase='search',courseTarget=42,side=None)
        same=contact(42,-.8,7.)
        other=contact(99,.65,1.)
        target,side=attach_gunnery({},body,None,[other,same],f.own,f.racks,
                   f.direct.salvos.snapshot(),f.kit,sea(),f.frame,100.)
        self.assertEqual((target,side),(42,-1))
        for item in (dict(phase='search',courseTarget=None),dict(phase='search',courseTarget=123),
                     dict(phase='search',courseTarget=42,depthCharge={'state':'approach'})):
            self.assertEqual(attach_gunnery({},item,None,[same,other],f.own,f.racks,
                    f.direct.salvos.snapshot(),f.kit,sea(),f.frame,100.),(None,None))

    def test_main_during_approach_and_explicit_torpedo_handoff(self):
        for far in (True,False):
            f=self.rig(far=far)
            self.assertEqual(f.body.get('mainTarget'),42)
            old=dict(f.decision['navigation']['control'])
            f.rt._drive_weapon(f.io,None,False,True)
            self.assertEqual(f.rt._drive_main_battery.called,far)
            self.assertEqual(f.rt.knife_view.tick_view.called,not far)
            self.assertEqual(f.decision['navigation']['control'],old)
            if far:
                f.gate.require('fire',io=f.io,fire_mode='salvo')
            else:
                with self.assertRaises(ObservationExpired):
                    f.gate.require('fire',io=f.io,fire_mode='salvo')

    def test_pending_launcher_cancels_candidate_and_guarded_fire(self):
        f=self.rig(far=True)
        f.rt.mode='aim'
        f.rt.exchange.pending={'test':'old'}
        f.rt.actor.candidate={'target':42}
        f.direct.salvos.submitted(100.01,[f.racks[0].key],42)
        f.rt._drive_weapon(f.io,None,False,True)
        f.rt.actor.interrupt.assert_called_once()
        self.assertIsNone(f.rt.exchange.pending)
        f.rt._drive_main_battery.assert_not_called()
        with self.assertRaises(ObservationExpired):f.gate.require('fire',io=f.io,fire_mode='salvo')

    def test_slot_two_requests_he_once_and_does_not_act_on_the_key_as_a_receipt(self):
        f=self.rig(slot=2,far=True)
        for _ in range(3):f.rt._drive_weapon(f.io,None,False,True)
        self.assertEqual([x[0] for x in f.backend.events],['key_down','key_up'])
        self.assertEqual(f.gate.input_events[-1]['key'],'1')
        f.rt._drive_main_battery.assert_not_called()
        f.rt.knife_view.tick_view.assert_not_called()
        with self.assertRaises(ObservationExpired):f.gate.require('fire',io=f.io,fire_mode='salvo')

    def test_slot_change_refused_when_order_changes_before_press(self):
        f=self.rig(slot=2,far=True)
        answers=iter((True,False))
        with self.assertRaises(InputPreconditionRejected):
            f.io.knife_restore_main(check=lambda now:next(answers))
        self.assertFalse(f.backend.events)

    def test_ap_and_manual_input_never_release_he(self):
        f=self.rig(far=True,shell='AP')
        self.assertEqual(selected_shell(f.frame,KLEBER),'AP')
        with self.assertRaises(ObservationExpired):f.gate.require('fire',io=f.io,fire_mode='salvo')
        f.rt._operator_helm_only=True
        f.rt._drive_weapon(f.io,None,False,True)
        self.assertFalse(f.backend.events)
        f.rt._drive_main_battery.assert_not_called()

    def test_scope_requires_both_weapon_domains_and_no_secondary(self):
        for action in ('main_he','weapon_selection','torpedo_trial','camera','navigation'):
            with self.assertRaises(ValueError):scope(actions=set(ACTIONS)-{action})
        with self.assertRaises(ValueError):scope(actions=set(ACTIONS)|{'secondary_lock'})
        with self.assertRaises(ValueError):permitted(info(False),KLEBER,allowed_actions=ACTIONS,
            max_clicks=2,max_fire_events=1,fire_modes=('salvo',))
