"""Offline main-camera timing and a bound two-press salvo with a simulated clock."""
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch
import json
import math

from tests import test_fast_weapon_observation as fast
from tests.test_main_fire_policy import proposal
from tests.test_main_weapon_executor import DecisionStub
from tests.test_windows_input import FakeBackend, Clock
from wows_autopilot.cadenced_aim import CadencedAim
from wows_autopilot.camera_trajectory import CameraTrajectory
from wows_autopilot.fleet_weapons import battery, gun_count
from wows_autopilot.main_reload_edge import ReloadEdgeTracker, TAP_SECONDS
from wows_autopilot.main_reload_observation import decode_main_reload
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.reload_view_cycle import ReloadViewCycle
from wows_autopilot.ship_identity import SCHLIEFFEN, PORT_SHIPS
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.windows_input import BoundedInput


ROOT=Path(__file__).resolve().parents[1]
SCHEMA=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_bytes())


class EdgeCore(DecisionStub):
    """Only the target projection is synthetic. Reapply distance and geometry vetoes."""
    clear=True

    def check_release(self, prepared, world, frame, flight, now, **kw):
        error=math.hypot(*prepared['error_ui_pixels'])
        return dict(conditions=dict(complete_trajectory=kw['trajectory_complete'],
                    settled_inputs=kw['settled_seconds']>=.03,aim_error=error<=4,
                    game_curve_clear=self.clear, verified_mount_clearance=self.clear,
                    aligned=bool(kw.get('due_gun_ids') or kw.get('ready_gun_ids'))),
                    hoop_ray_error_ui_pixels=error,aim_error_ui_pixels=error)


def reading(t,tick,*,due=101.,param=SCHLIEFFEN,loaded=(),off=(),when=None,period=6.468):
    identities=[n*256 for n in range(gun_count(param))]
    own=dict(uiId=10,alive=True,status={'vehicle_id':12},parameter_binding={'parameter_id':param})
    guns=[];targets=[]
    for i in identities:
        left=(when or {}).get(i,due)-t
        progress=dict(state='candidate_observation',entity_id=70+i,gun_id=i,
                      binding='same_main_gun_ui_entity',
                      progress=dict(min=0,max=period,value=period-left if i not in loaded else period))
        guns.append(dict(entity_id=70+i,data=dict(id=i,type=0,state=1 if i in loaded else 3,
            reload_progress=progress,status=0,index=i//256)))
        targets.append(dict(entity_id=70+i,data=dict(rotated=i not in off,invalid=False,unreachable=i in off)))
    global_rows=dict(gun=guns,gunTarget=targets,selfVehicle=[dict(entity_id=10,data={})],
                     camera=[dict(entity_id=100,data=dict(observing=False,observedShipId=12))])
    f=dict(game_version='13699633',session='s',battle_serial=1,sequence=tick,game_clock=t,
           own_ship=own,components={'global':global_rows},fast_weapon_observed_at=t,
           ribbon_capture=dict(registered=True,events=[]))
    u=decode_main_ui(f,SCHEMA)
    u.update(weapon_observation_domain='own_weapon_fast',weapon_observed_at=t,
             weapon_capture_id='cap',weapon_observation_id=f's/{tick}',source_projection_tick=tick,
             weapon_ammo_id=888,weapon_target_id=7)
    return f,u,decode_main_reload(f,SCHEMA,t,fast_ui=u)


class TimerEvidenceTests(TestCase):
    def test_use_own_weapon_time_without_retiming_world(self):
        T=fast.FastWeaponObservationTests
        T.setUpClass()
        case=T()
        f=case.fixture()
        for row in f.payload['components']['global']['gun']:
            g=row['data']
            if g.get('type')!=0:continue
            g.update(state=3,reload_progress=dict(state='candidate_observation',entity_id=row['entity_id'],
                gun_id=g['id'],binding='same_main_gun_ui_entity',progress=dict(min=0,max=27,value=26.98)))
        decoded=case.decode(f)
        self.assertEqual(decoded['state'],'decoded_fast_weapon_observation')
        ui=decoded['ui']
        packet=decoded['weapon_frame']
        r=decode_main_reload(packet,case.schema,f.now,fast_ui=ui)
        self.assertEqual(r['observed_at'],f.payload['read_started_game_clock'])
        self.assertEqual(packet['game_clock'],f.world.game_clock)
        self.assertNotEqual(packet['game_clock'],r['observed_at'])
        self.assertTrue(all(abs(g['remaining_ui_units']-.02)<1e-7 for g in r['progress_by_gun'].values()))
        self.assertFalse(r['weapon_release_authorized'])
        self.assertFalse(decode_main_reload(f.frame,case.schema,f.now,fast_ui=ui)['progress_by_gun'])

    def test_each_hull_and_its_real_number_of_turrets(self):
        for pid in PORT_SHIPS:
            with self.subTest(hull=pid):
                tracker=ReloadEdgeTracker()
                for n,t in enumerate((100.79,100.87,100.98)):
                    _,u,r=reading(t,n,param=pid)
                    edge=tracker.observe(u,r,('s',1,7),10,t)
                    if n<2:self.assertIsNone(edge)
                self.assertEqual(len(edge.ids),gun_count(pid))
                self.assertTrue(edge.current(t))
                self.assertAlmostEqual(edge.due,101.)
                self.assertFalse(edge.current(101.06))
                self.assertFalse(r['unit_semantics_verified'])

    def test_fast_bank_can_finish_without_claiming_a_later_mount(self):
        for period in (2.6334,20.):
            tracker=ReloadEdgeTracker()
            for tick,t in enumerate((100.79,100.88,100.98)):
                _,ui,r=reading(t,tick,period=period,when={256:101.14,512:101.14,768:101.14})
                edge=tracker.observe(ui,r,('s',1,7),10,t)
            if period>5:self.assertIsNone(edge)
            else:self.assertEqual(edge.ids,(0,))

    def test_fast_projection_does_not_spend_the_first_tap_too_early(self):
        tracker=ReloadEdgeTracker()
        for n,t in enumerate((100.90,100.92,100.94,100.96,100.98)):
            _,u,r=reading(t,n)
            edge=tracker.observe(u,r,('s',1,7),10,t,recent_input_delays=(.011,.009,.016))
        self.assertAlmostEqual(edge.lead,.007)
        self.assertFalse(edge.current(100.98))
        self.assertTrue(edge.current(100.995))
        self.assertTrue(edge.current(101.0))

    def test_only_pending_clocks_can_be_omitted_from_fast_timer_evidence(self):
        for period in (2.257,27.):
            for state in ('pending_missing','other_missing','max_tail','zero_reset','receipt'):
                tracker=ReloadEdgeTracker()
                with self.subTest(seconds=period,state=state):
                    for tick,t in enumerate((100.78,100.84,100.90,101.103)):
                        acknowledged=tick==3 and state in ('zero_reset','receipt')
                        pending=() if acknowledged else (0,)
                        loaded=() if acknowledged or (tick==3 and state=='max_tail') else (0,)
                        frame,ui,reload=reading(t,tick,loaded=loaded,due=101.142,period=period)
                        if tick==3:
                            if state in ('pending_missing','other_missing'):
                                ui['guns'][int(state=='other_missing')]['reload_sample']=None
                                strict=decode_main_reload(frame,SCHEMA,t,fast_ui=ui)
                                self.assertEqual(strict['state'],'reload_observation_unavailable')
                            else:
                                value={'max_tail':period,'zero_reset':0.,'receipt':.05}[state]
                                ui['guns'][0]['reload_sample']={'max':period,'value':value}
                            reload=decode_main_reload(frame,SCHEMA,t,fast_ui=ui,pending_gun_ids=pending)
                            self.assertFalse(reload['weapon_release_authorized'])
                        edge=tracker.observe(ui,reload,('s',1,7),10,t,unconfirmed=pending)
                    if state=='other_missing':
                        self.assertIsNone(edge)
                    else:
                        self.assertEqual(edge.ids,(256,512,768))
                        self.assertAlmostEqual(edge.due,101.142)

    def test_discontinuous_or_unbound_timers_cannot_authorize_early_input(self):
        for case in ('gap','swap','ammo','reversed','stall','speed','jitter','alias','one_late',
                     'uncertain','old','frame','clock','stopped','tick','lost','different_guns','single'):
            with self.subTest(case=case):
                tracker=ReloadEdgeTracker()
                for n,t in enumerate((100.69,100.75,100.98) if case=='gap' else (100.79,100.87,100.98)):
                    data={'off':[0]} if case=='different_guns' and n<2 else {}  # newly aligned mount lacks proof
                    if n==2 and case=='single':data['loaded']=[0]
                    if n==2 and case=='one_late':data['when']={0:101.12}
                    if n==2 and case in ('speed','stall','reversed','jitter'):
                        data['due']={'speed':101.06,'stall':101.11,'reversed':101.2,'jitter':101.015}[case]
                    _,u,r=reading(t,n,**data)
                    if n==2:
                        if case=='old':r['source_frame']=0
                        if case=='alias':u['guns'][0]['ui_entity_id']+=1
                        if case=='uncertain':u['guns'][0]['aim_ready_from_ui']=None
                        if case=='stopped':u['guns'][0]['state_code']=5
                        if case=='ammo':u['weapon_ammo_id']=999
                        if case=='frame':u['weapon_observation_id']='unrelated'
                        if case=='lost':u['weapon_target_id']=100
                        if case=='clock':r['observed_at']=t-.05
                        if case=='tick':u['source_projection_tick']=1
                    context=('s',1,8 if case=='swap' and n==2 else 7)
                    edge=tracker.observe(u,r,context,10,t)
                self.assertIsNone(edge)


class TimedInputTests(TestCase):
    def setUp(self,parameter=None):
        self.clock=Clock()
        self.clock.now=100.
        self.io=BoundedInput(FakeBackend(),lambda:self.clock.now,self.clock.sleep)
        core=EdgeCore()
        if parameter:core.battery_parameter=parameter
        self.actor=MainWeaponExecutor(core,max_shots=4,minimum_ready_guns=gun_count(parameter) if parameter else 1,clock=lambda:self.clock.now)
        self.actor.timed_salvos=True
        self.reserved=[]

    def feed(self,t,tick,*,err=0.,target=7,allowed=True,hold=False,continuous=False,full_frame=None,**kwargs):
        self.clock.now=t
        f,u,r=reading(t,tick,**kwargs)
        source=tick if full_frame is None else full_frame
        f['sequence']=u['source_frame']=r['source_frame']=source
        world=NS(source_session='s',battle_serial=1,own_id=10,sequence=source,game_clock=t,
                 ships=[NS(entity_id=target,hp=1000)])
        prop=proposal(source,t,target=target)
        if hold:prop['strategy']['withholdMainForEmergency']=True
        self.actor.refresh_fire_policy(prop,world,u,t,target_id=target,order_expires_at=t+.7,reload_observation=r)
        lead=self.actor.synchronize(('s',1,target),t) or dict(observed_at=t,context=('s',1),target_id=target,
            flight_time_s=4.,final=False,aim_part='upper_belt')
        prepared=dict(context=('s',1),target_id=target,state='structured_aim_ready',
            measurement=dict(observed_game_clock=t,read_started_game_clock=t),lead=lead,
            motion=dict(history_span_s=2.,observed_at=t,final_fire_eligible=True),
            weapon_observation=dict(domain='own_weapon_fast',target_id=target,capture_id='cap',ammo_id=888,
                observation_id=u['weapon_observation_id'],own_parameter_id=u['own_parameter_id'],own_id=10,observed_at=t),
            flight_time_game_s=4.,error_ui_pixels=[err,0.])
        if continuous:
            prepared['motion']['model_kind']='contact_trajectory'
        self.actor.observe(prepared,world,f,u,tick,t,anchor_game=t,anchor_monotonic=t,
                           allow_final=allowed,release_deadline_game_clock=t+.7)
        self.world=world

    def arm(self,*,off=(),loaded=(),**kw):
        for i,t in enumerate((100.70,100.82,100.91),1):
            self.feed(t,i,off=off,loaded=loaded)
            self.assertIsNone(self.actor.candidate)
        self.feed(100.98,4,off=off,loaded=loaded,**kw)

    def fire(self):
        return self.actor.commit(self.io,self.reserved.append,fire_mode='salvo')

    def test_shared_salvo_dispatch_for_every_registered_board(self):
        for pid in PORT_SHIPS:
            with self.subTest(pid=pid):
                self.setUp(pid)
                size=gun_count(pid)
                self.actor.poll_reload_edge=True
                period=battery(pid)['main'][0]['reload']
                for tick,t in enumerate((100.73,100.84,100.947),1):
                    self.feed(t,tick,period=period,param=pid,continuous=True)
                self.assertIsNone(self.actor.candidate)
                self.clock.now=100.990
                self.assertTrue(self.actor.poll_trigger(('s',1,7),3,self.clock.now))
                salvo=self.fire()
                self.assertEqual(salvo['timed_gun_ids'],[i*256 for i in range(size)])
                self.assertLess(salvo['input_game_clock'],101.)
                self.assertGreater(salvo['last_input_game_clock'],101.)
                self.assertFalse(salvo['reload_transition_verified'])

    def test_large_battery_uses_the_bound_catalogue_and_same_trigger_path(self):
        core=EdgeCore()
        core.battery_parameter=SCHLIEFFEN
        with self.assertRaises(ValueError):
            MainWeaponExecutor(core,minimum_ready_guns=16)
        with self.assertRaises(ValueError):
            MainWeaponExecutor(EdgeCore(),minimum_ready_guns=16)
        # Vary the registered board, not the identity or the firing policy.
        for size in (10,16):
            board={'main':[{'barrels':1} for _ in range(size)]}
            with self.subTest(size=size), patch('wows_autopilot.fleet_weapons.battery',return_value=board):
                with self.assertRaises(ValueError):
                    MainWeaponExecutor(core,minimum_ready_guns=size+1)
                self.clock.now=100.
                self.actor=MainWeaponExecutor(core,max_shots=2,minimum_ready_guns=size,clock=lambda:self.clock.now)
                self.actor.timed_salvos=True
                # The one early gun must not have to wait for the other mounts.
                later={i*256:101.145 for i in range(1,size)}
                for tick,t in enumerate((100.72,100.83,100.91,100.98),1):
                    self.feed(t,tick,period=2.257,when=later,continuous=True)
                shot=self.fire()
                self.assertEqual(shot['timed_gun_ids'],[0])
                self.assertEqual(shot['minimum_due_guns'],1)
                self.assertTrue(shot['input_sequence_complete'])
                self.assertFalse(shot['reload_transition_verified'])
                self.assertEqual(len(shot['gun_states_before']),size)

    def test_cross_zero_once_and_require_actual_reload_reset(self):
        self.arm(off=(512,768),loaded=(512,768))
        shot=self.fire()
        presses=[p['checked_game_clock'] for p in shot['input_press_checks']]
        self.assertLess(presses[0],101.)
        self.assertGreater(presses[1],101.)
        self.assertAlmostEqual(presses[1]-presses[0],2*TAP_SECONDS)
        self.assertEqual(shot['timed_gun_ids'],[0,256])
        self.assertEqual(shot['aimed_ready_guns_before'],[])
        self.assertEqual(len(self.reserved),1)
        self.assertEqual(shot['requested_clicks'],2)
        self.assertEqual([v[0] for v in self.io.backend.events],['mouse_down','mouse_up']*2)
        self.assertFalse(shot['reload_transition_verified'])
        view=ReloadViewCycle(6.468)
        for tick,due in ((5,101.12),(6,107.5)):
            f,u,_=reading(101.+tick*.02,tick,due=due,off=(512,768),loaded=(512,768))
            self.world.sequence=tick
            self.world.game_clock=f['game_clock']
            self.actor.observe_frame(self.world,f,u,self.world.game_clock)
            view.observe_shots(self.actor.shots,self.world,self.world.game_clock)
            self.assertEqual(shot['reload_transition_verified'],tick==6)
            self.assertEqual(view.status()['wide_reload'],tick==6)
        self.assertEqual(shot['reload_guns_observed'],[0,256])
        self.assertEqual(shot['reload_feedback_status'],'per_gun_reload_progress_reset')
        self.assertEqual(view.cycle['guns'],{0,256})
        self.assertFalse(self.actor._fire_observation_pending)

    def test_foreign_ship_ammo_or_mount_reset_does_not_acknowledge_salvo(self):
        self.arm()
        shot=self.fire()
        for tick,field in enumerate(('weapon_ammo_id','weapon_own_id','own_parameter_id','mount'),5):
            time=101.+tick*.03
            _,ui,_=reading(time,tick,due=107.4)
            if field=='mount':
                for g in ui['guns']:g['ui_entity_id']+=1
            else:ui[field]+=1
            self.actor._acknowledge_fired_guns(ui,time)
            self.assertFalse(shot['reload_transition_verified'])
            self.assertEqual(len(self.actor._fire_observation_pending[1]['gun_ids']),4)

    def test_vetoes_still_apply_and_expiry_does_not_spend_input(self):
        for reason in ('single','disabled','veto','bad_ray','island','hold','switch','helm','expired'):
            with self.subTest(reason=reason):
                self.setUp()
                if reason=='disabled':self.actor.timed_salvos=False
                if reason=='island':self.actor.core.clear=False
                self.arm(allowed=reason!='veto',err=5. if reason=='bad_ray' else 0.,
                         hold=reason=='hold',target=8 if reason=='switch' else 7)
                if reason=='single':
                    with self.assertRaises(ValueError):self.actor.commit(self.io,self.reserved.append,fire_mode='single')
                elif reason=='helm':self.actor.on_navigation_input()
                elif reason=='expired':
                    self.clock.now+=.07
                    self.assertIsNone(self.fire())
                if reason!='single':self.assertIsNone(self.actor.candidate)
                self.assertFalse(self.reserved)
                self.assertFalse(self.io.backend.events)

    def test_no_progress_never_implies_a_shot_and_ready_can_recover(self):
        self.arm()
        shot=self.fire()
        for tick,time in enumerate((101.11,101.18,101.44),5):
            self.feed(time,tick,loaded=(0,256,512,768))
            if tick<7:self.assertIsNone(self.actor.candidate)
        self.assertFalse(shot['reload_transition_verified'])
        self.assertTrue(shot['ready_without_reload'])
        self.assertIsNone(self.actor.candidate['reload_edge'])
        self.assertTrue(self.fire()['input_inserted'])
        self.assertEqual(len(self.reserved),2)

    def test_cancel_between_presses_does_not_leave_button_down(self):
        self.arm()
        self.clock.callback=lambda:self.actor.set_release_blocker('torpedo','bank handover')
        shot=self.fire()
        self.assertEqual([e[0] for e in self.io.backend.events],['mouse_down','mouse_up'])
        self.assertTrue(shot['input_partial'])
        self.assertEqual(len(self.reserved),1)
        self.assertFalse(self.io.held)
        self.assertFalse(shot['reload_transition_verified'])


class MainCameraTests(TestCase):
    def test_late_recheck_reaches_same_integer_endpoint(self):
        for velocity in ((22.,13.),(1240.,-81.),(-70.,201.)):
            for hz in (30,60,120,240):
                durations=[]
                for cls in (CameraTrajectory,CameraTrajectory.main_view):
                    cam=cls(pixels_per_count=(1.,1.))
                    cam.observe('a',1,velocity,0.,0.,calibrate=False)
                    for tick in range(1,5*hz):
                        at=tick/hz
                        if tick%(hz//2)==0:cam.observe('a',tick,velocity,at,at,calibrate=False)
                        dx=cam.step(at)
                        if dx:
                            self.assertLessEqual(max(map(abs,dx)),80)
                            cam.committed(dx,at)
                        if cam.finished(at) and cam.sent==list(map(round,velocity)):break
                    else:self.fail('unreachable endpoint')
                    durations.append(at)
                self.assertLessEqual(durations[1],durations[0])
                if hz>=120:self.assertLess(durations[1],durations[0])

    def test_precise_last_stroke_switches_only_when_idle(self):
        c=CadencedAim()
        c.observe('a',1,(44.,50.),0.,0.,42.)
        self.assertEqual(c.trajectory.max_speed,1240.)
        self.assertEqual(c.trajectory.min_duration,.10)
        with self.assertRaises(ValueError):c.trajectory.main_timing(calibrated_close=True)
        c.halt()
        c.observe('b',2,(44.,50.),1.,1.,42.,close_final=True)
        self.assertEqual(c.trajectory.max_speed,1100.)
        self.assertEqual(c.trajectory.min_duration,.12)
        c.halt()
        c.observe('b',3,(44.,50.),1.3,1.3,445.)
        self.assertEqual(c.trajectory.max_speed,1240.)

    def test_unsettled_read_cannot_consume_last_stroke(self):
        c=CadencedAim()
        c.observe('target',1,(11.,0.),0.,0.)
        for i in range(1,45):
            now=i/240
            dx=c.step(now)
            if dx:c.committed(dx,now)
            if c.state=='holding':break
        stamp=c.stroke['sent_at']
        self.assertGreaterEqual(stamp+.024,now)
        c.observe('target',2,(3.6,0.),stamp+.024,stamp+.033)
        self.assertIsNotNone(c.stroke)
        action=c.observe('target',3,(7.5,0.),stamp+.14,stamp+.15,fast_review=True)
        self.assertEqual(action['state'],'new_preaim_trajectory')
        self.assertGreater(action['drift_ui'][0],0.)
        self.assertLessEqual(action['drift_ui'][0],6.)

    def test_fast_feedback_is_bounded_and_not_an_aim_override(self):
        c=CadencedAim()
        c.observe('target',1,(22.,0.),0.,0.)
        for i in range(1,80):
            t=i/240
            dx=c.step(t)
            if dx:c.committed(dx,t)
            if c.state=='holding':break
        self.assertEqual(c.trajectory.sent,[0,0])
        self.assertEqual(c.tolerance,4.)
        self.assertEqual(c.stroke['applied'],[round(22./c.reference_scale[0]),0])
        self.assertEqual(c.observe('target',2,(8.,0.),t+.05,t+.06)['state'],'native_lock_hold')
        self.assertEqual(c.observe('target',3,(8.,0.),t+.14,t+.15,fast_review=True)['state'],
                         'new_preaim_trajectory')
