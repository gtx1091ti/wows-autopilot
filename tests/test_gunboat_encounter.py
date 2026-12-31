"""Synthetic CQC checks, no client, mouse, or keyboard."""
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock

from tests import test_knife_cycle as cycle, test_fleet_runtime as base
from tests.test_knife_duty import sea, contact, mounts, FULL, ANCHOR, boat
from tests.test_knife_gunnery import scope
from wows_autopilot.gunboat_encounter import gunboat_kit, CloseEncounters
from wows_autopilot.fleet_motion import FleetModels, bind_motion_profile
from wows_autopilot.fleet_loadout import fire_profile
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.ship_identity import BARBIANO,MARCEAU,KHABAROVSK,DELNY
from wows_autopilot.knife_policy import Salvos, aiming_bank
from wows_autopilot.knife_observation import full_racks
from wows_autopilot.knife_fire import plan_release
from wows_autopilot.knife_view import fast_read
from wows_autopilot.knife_runtime import GunboatRuntime
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.windows_input import BoundedInput
from wows_autopilot.torpedo_hud import torpedo_ui_snapshot

SHIPS=(MARCEAU,KHABAROVSK,DELNY)


def fixture(pid=MARCEAU,sign=1,distance=1.177,*,slot=2):
    initial=base.frame(pid,[])
    family=FleetModels(bind_motion_profile(initial))
    model=family.for_world(None)[0]
    _,_,pose=boat(speed=0.)
    pose=replace(pose,engine_power=0.)
    target=replace(contact(22,x=sign*distance,y=0.,angle=0.,kn=0.),hp=70000,max_hp=90000)
    ammo=battery(pid)['shells']['HE']
    initial['components']={'global':{}}
    base.armed(initial,pid,'HE')
    kit=gunboat_kit(pid,fire_profile(family.proof,initial)['torpedo'])
    raw=tuple(replace(r,barrels=m.barrels)for m,r in zip(kit.weapons,mounts(kit,cam=90*sign)))
    snapshot=cycle.lens(kit,pose,[target],100.,(90*sign)%360,slot,22,raw)
    world,frame=cycle.full(kit,snapshot,8,100.,cycle.info(True),[target])
    world=replace(world,ships=tuple(replace(s,hp=target.hp,max_hp=target.max_hp) if not s.own else s for s in world.ships))
    frame['game_version']='1,0,13699633'
    own=frame['own_ship']
    own['fire_control']['selected_ammo_ids']['main']=ammo['id']
    own['fire_control']['ammo_parameters']={'main':ammo}
    own['alive']=1
    own['teamId']=1
    frame['components']['visible_entities']['1']=dict(mapPosition=dict(yaw=0))
    for g in frame['components']['global']['gun']:g['data']['shipDollIconName']='torp'
    binding=NS(source='field',field=sea().field)
    session=CloseEncounters(family)
    return NS(**locals())


class EncounterTests(TestCase):
    def test_sharing_a_centreline_bank_does_not_duplicate_shots_or_authorize_ramming(self):
        self.assertRaises(ValueError,gunboat_kit,BARBIANO,{})
        for pid in SHIPS:
            for sign in (1,-1):
                with self.subTest(ship=pid,side=sign):
                    f=fixture(pid,sign)
                    f.frame['own_ship']['torpedo_modules'].reverse()
                    owner=f.world.ships[0]
                    _,racks=full_racks(f.frame,f.kit,owner)
                    self.assertEqual(len(racks),len(f.kit.weapons))
                    self.assertEqual(len(torpedo_ui_snapshot(f.frame,8,None)['ready_launchers']),len(racks))
                    ledger=f.session.salvos
                    state=ledger.observe(100.,racks)
                    self.assertEqual(state.sides(racks),{-1,1})
                    keys=[r.key for r in aiming_bank(racks,sign) if r.side==sign]
                    self.assertEqual(len(keys),2)
                    for i,item in enumerate(keys):
                        ledger.submitted(100.+i,[item],22)
                        racks=tuple(replace(r,state=3) if r.key==item else r for r in racks)
                        state=ledger.observe(100.5+i,racks)
                        self.assertFalse(state.ram)
                        self.assertNotIn(item,state.ready)
                    self.assertEqual(state.sides(racks),{-sign} if pid==MARCEAU else set())
                    self.assertFalse(ledger.observe(104.,f.raw).ram)
                    self.assertEqual(len(ledger.snapshot().ready),len(f.raw))

    def test_same_fan_lock_and_water_proof_on_three_and_five_rail_groups(self):
        for pid in SHIPS:
            for sign in (1,-1):
                with self.subTest(ship=pid,side=sign):
                    f=fixture(pid,sign)
                    chosen=aiming_bank(f.raw,sign)
                    def check(lock=True,water=None,friends=()):
                        return plan_release(f.kit,f.pose,f.model,FULL,f.target,sign,chosen,90*sign,
                            water or sea(),friends,lock=lock,selected=True,angular=True)
                    shot=check()
                    self.assertTrue(shot.fire,shot)
                    self.assertEqual(shot.coverage,3 if pid==MARCEAU else 5)
                    self.assertFalse(check(lock=False).fire)
                    self.assertFalse(check(water=NS(clear=lambda *a,**kw:False)).fire)
                    self.assertFalse(check(friends=[(f.target.pos,f.target.velocity,.15)]).fire)

    def test_authority_only_for_surprise_and_only_while_ready(self):
        for pid in SHIPS:
            with self.subTest(ship=pid):
                f=fixture(pid)
                data=f.session.observe(f.binding,f.world,f.frame,f.pose)
                self.assertIsNotNone(data)
                self.assertEqual(data['id'],'22')
                self.assertEqual(data['side'],1)
                self.assertEqual(data['indices'],[1,3] if pid==MARCEAU else [0,1])
                self.assertTrue(data['full'])
                for row in f.frame['components']['global']['gun']:
                    row['data']['state']=3
                changed=replace(f.world,sequence=9,game_clock=100.5)
                self.assertIsNone(f.session.observe(f.binding,changed,f.frame,f.pose))
                self.assertFalse(f.session.salvos.snapshot().ram)
                old=fixture(pid,distance=4.3)
                fresh=fixture(pid,distance=3.8)
                self.assertIsNone(old.session.observe(old.binding,old.world,old.frame,old.pose))
                self.assertIsNone(old.session.observe(old.binding,replace(fresh.world,sequence=9,
                    game_clock=100.5),fresh.frame,fresh.pose))
                self.assertIsNotNone(fresh.session.observe(fresh.binding,fresh.world,fresh.frame,fresh.pose))

    def rig(self,pid,slot):
        f=fixture(pid,slot=slot)
        offer=f.session.observe(f.binding,f.world,f.frame,f.pose)
        self.assertIsNotNone(offer)
        clock=cycle.Clock()
        clock.now=10.
        gate=TrainingExecutionGate(scope(pid),clock=lambda:clock.now)
        backend=cycle.FakeBackend()
        io=gate.wrap(BoundedInput(backend,lambda:clock.now,clock.sleep))
        gate.observe(f.world,f.frame,100.001,clock.now)
        proposal=dict(status='planning_proposal',battleId='session/1',sourceSequence=8,
                      issuedAt=100.,expiresAt=101.25,strategy={'closeEncounter':f.session.order},
                      tactical=dict(side=1,heading=0.,gear=4),integrationVetoes=[],
                      execution=dict(fireTarget='22',steeringProposal=dict(gear=4,rudder=0)))
        decision=dict(focus_id=22,world=f.world,foundation={'proposal':proposal},
                      navigation={'control':dict(telegraph=4,rudder=0)},
                      weapon_preparation=dict(orders=[dict(weapon='main',target_id=22,expires_at=101.)],
                                              view_task=dict(weapon='main',target_id=22)))
        gate.accept(decision)
        control=NS(training_gate=gate,decision_provider=NS(close_encounters=f.session),independent_controls=True,
                   main_executor=Mock(core=NS(battery_parameter=pid,select_observation=lambda *_:None)),
                   weapons=Mock(),arena=None)
        rt=GunboatRuntime(control,Mock(),'knife',lambda *_:None,lambda *_:None,allow_fire=True,
                          allow_navigation=True,clock=lambda:clock.now,fire_mode='salvo')
        self.addCleanup(rt.worker.close)
        rt.world=f.world;rt.frame=f.frame;rt.decision=decision
        rt.identity=(f.world.source_session,f.world.battle_serial,f.world.sequence)
        rt.anchor_mono=clock.now;rt.anchor_game=100.001
        rt.actor.moving=False;rt.actor.pending=None;rt.actor.candidate=None
        rt.actor.max_shots=4;rt.actor.shots=[];rt.actor.active_shot=None
        rt._drive_main_battery=Mock()
        rt._motion_sample=NS(state=f.pose)
        f.rt=rt;f.gate=gate;f.io=io;f.backend=backend;f.clock=clock;f.decision=decision
        return f

    def test_fresh_shared_sight_spends_one_group_and_awaits_the_bound_receipt(self):
        from datetime import timedelta
        for pid in SHIPS:
            f=self.rig(pid,2)
            for at in (98.32,98.85,99.37,99.93):
                track=replace(f.target,pos=f.target.pos+cycle.unit(0)*((at-100)*.005))
                f.rt.knife_view.contacts.update(at,(track,))
            for tick in range(14):
                f.clock.now=10+tick*.05
                now=f.clock.now+90.001
                f.snapshot['targets'][0]['y']-=.00000625
                pkt=cycle.packet(f.snapshot,f.world,now,tick+1)
                f.rt._gunboat_weapons(f.io,pkt,tick==0,cycle.WALL+timedelta(seconds=now),False,False)
            ledger=f.session.salvos
            self.assertEqual(f.gate.scope.budget['reserved']['torpedo_clicks'],1)
            self.assertEqual(len(ledger.snapshot().pending),2)
            spent=ledger.snapshot().pending[0]
            reloading=tuple(replace(r,state=3) if r.key==spent else r for r in f.raw)
            receipt=ledger.observe(100.7,reloading)
            self.assertEqual(receipt.spent,{spent})
            self.assertFalse(receipt.pending or receipt.ram)
            self.assertNotIn(spent,receipt.ready)
            self.assertTrue(any(e.get('state')=='intercept_ready' for e in f.rt.events))

    def test_shared_slot_handoff_and_return_with_no_combat_inputs(self):
        from datetime import timedelta
        from wows_autopilot.observation_expiry import ObservationExpired
        for pid in SHIPS:
            with self.subTest(ship=pid):
                f=self.rig(pid,0)
                rt=f.rt
                # Identical high-frequency reads must not invent a track.
                repeated=cycle.packet(f.snapshot,f.world,100.001,1)
                rt._gunboat_weapons(f.io,repeated,True,cycle.WALL+timedelta(seconds=100.001),False,False)
                self.assertEqual(f.backend.events,[])
                rt.knife_view.discard()
                for at in (98.32,98.85,99.37,99.93):
                    track=replace(f.target,pos=f.target.pos+cycle.unit(0)*((at-100)*.005))
                    rt.knife_view.contacts.update(at,(track,))
                for tick in range(2):
                    now=f.clock.now+90.001
                    pkt=cycle.packet(f.snapshot,f.world,now,tick+2)
                    rt._gunboat_weapons(f.io,pkt,tick==0,cycle.WALL+timedelta(seconds=now),False,False)
                self.assertIsNone(rt.slot_trial)
                self.assertEqual(rt._view_bank,(22,1))
                rt._drive_main_battery.assert_not_called()
                self.assertEqual([x.get('key')for x in f.gate.input_events if x.get('key')],['3'])
                with self.assertRaises(ObservationExpired):
                    f.gate.require('fire',io=f.io,fire_mode='salvo')
                self.assertEqual(f.gate.scope.budget['reserved']['torpedo_clicks'],0)
                active=self.rig(pid,2)
                active.decision['foundation']['proposal']['strategy'].clear()
                for _ in range(2):active.rt._gunboat_weapons(active.io,None,True,cycle.WALL,False,False)
                self.assertEqual([x.get('key')for x in active.gate.input_events if x.get('key')],['1'])
                active.rt._drive_main_battery.assert_not_called()
