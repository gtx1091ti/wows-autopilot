"""Exercise the common mode handshake using mock input only."""
import copy
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_training_scope, test_impact_aim_policy
from tests.test_fixed_aim import ARNO,MARCEAU,REGULAR,HIGH,HE,HENRI,CASTILLA,shell_frame
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.fleet_weapons import ROOT
from wows_autopilot.main_factory import load_fixed_aim
from wows_autopilot.main_fire_mode import ModeFeedback, active_round, binding, mode_intent
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.section_evidence import SectionEvidence,FRESH,STRUCTURE_REDUCED
from wows_autopilot.training_execution import TrainingExecutionGate,ScopedTrainingInput
from wows_autopilot.training_profile import RAPID,FULL
from wows_autopilot.windows_input import InputPreconditionRejected


def observed(shot=REGULAR,tick=1):
    world,frame=test_training_scope.TrainingScopeTests().observation(tick,100.+.5*(tick-1))
    frame['probe_sampling']['capture_limits'].update(purpose=FULL,wall_seconds=600,samples=1200)
    own=frame['own_ship']
    own.update(shell_frame(shot)['own_ship'],teamId=1,status={'vehicle_id':11})
    own['main_fire_mode']=dict(cmd_name='CMD_TOGGLE_FIRE_MODE',ammo_id=shot.ammo,
        own_parameter_id=shot.ship,command_binding=dict(state='observed',command_id=801,
            keys=[dict(key='k',code=37,entity_id=191,index=0,mods=0,context='switchFireMode')]))
    frame['visible_ships']=[dict(uiId=20,teamId=2,alive=True,
        parameter_binding=dict(parameter_id=CASTILLA,ui_id=20))]
    frame['components']['visible_entities']={'20':dict(vehicle=dict(id=22),health=dict(value=41000.))}
    frame['components']['global']['battleConsumable']=[]
    world.ships[0].team_id=1
    world.ships+=(NS(entity_id=20,own=False,alive=True,team_id=2,parameter_id=CASTILLA),)
    return world,frame


def ready_core():
    core=load_fixed_aim(ROOT,ARNO,REGULAR.ammo)
    core.context=('session-1',1,20)
    core.model=core.models[CASTILLA]
    motion=dict(test_impact_aim_policy.ImpactAimPolicyTests().state(),context=('session-1',1),
        target_id=20,model_kind='full_quadratic_endpoint',sequence=34,history_span_s=6.,
        final_fire_eligible=True)
    fast=dict(schema=1,domain='own_weapon_fast',context=motion['context'],target_id=20,
        own_id=10,full_source_frame=1,capture_id='capture-1',own_parameter_id=ARNO,
        ammo_id=REGULAR.ammo,observed_at=100.,read_finished_at=100.,observation_id='demo/34',
        flight_time_s=4.)
    prep=dict(motion=motion,state='structured_aim_ready',context=motion['context'],source_frame=1,
        target_id=20,target_kind='Cruiser',target_parameter_id=CASTILLA,firing_origin_km=(8.,10.),
        native_unit_km=.03,aim_selection_mode='auto',weapon_observation=fast)
    prep['lead']=core.make_lead(prep,4.,final=True,reselect=True)
    return core,prep


def rapid_scope(**kwargs):
    args=dict(own_parameter_id=ARNO,allowed_actions=('camera','fire','main_fire_mode'),
              max_navigation_inputs=0,fire_modes=('salvo',),max_main_mode_keys=1,
              profile=RAPID,capture_purpose=FULL)
    args.update(kwargs)
    return test_training_scope.TrainingScopeTests().fixture(**args)


class FakeKeys:
    def __init__(self):
        self.keys=[]
        self.before=lambda:None
    def key_pulse(self,key,duration,before_press):
        self.before()
        before_press()
        self.keys.append(key)


def scoped():
    scope,_,_,proposal=rapid_scope()
    w,f=observed()
    gate=TrainingExecutionGate(scope,clock=lambda:50.)
    gate.observe(w,f,100.,50.)
    proposal['execution']['steeringProposal']=dict(gear=0,rudder=0)
    decision=dict(foundation=dict(proposal=proposal),focus_id=20,
        navigation=dict(control=dict(telegraph=0,rudder=0)),
        weapon_preparation=dict(orders=[dict(weapon='main',target_id=20,expires_at=102.)],
                                view_task=dict(weapon='main',target_id=20)))
    gate.accept(decision)
    return gate,ScopedTrainingInput(gate,FakeKeys())


class ModeTests(unittest.TestCase):
    def test_independent_explicit_mode_quota(self):
        scope,_,_,_=rapid_scope()
        self.assertEqual(scope.budget['limits']['main_mode_keys'],1)
        for bad in (dict(own_parameter_id=MARCEAU),dict(profile=FULL),
                    dict(allowed_actions=('camera','fire')),dict(max_main_mode_keys=0),
                    dict(max_main_mode_keys=10),dict(allowed_actions=('fire','main_fire_mode'))):
            with self.assertRaises(ValueError):rapid_scope(**bad)

    def test_old_mode_cannot_rewind_the_new_reload_view(self):
        from wows_autopilot.reload_view_cycle import ReloadViewCycle
        world,_=observed()
        view=ReloadViewCycle(REGULAR.reload_s)
        view.bind(world)
        view.durations.extend([2.6,2.5])
        view._clock_periods[(0,1)]=(99.,2.5)
        prior=dict(context=('session-1',1),input_inserted=True,input_game_clock=99.5,number=1,
            timed_salvo=True,reload_transition_verified=False,aimed_ready_guns_before=[0])
        view.change_main_mode(world,[prior],HIGH.reload_s)
        prior['reload_transition_verified']=True
        view.observe_shots([prior],world,100.)
        self.assertIsNone(view.cycle)
        self.assertFalse(view.durations)
        self.assertFalse(view._clock_periods)
        new=dict(prior,number=2,input_game_clock=100.)
        view.observe_shots([prior,new],world,100.)
        self.assertEqual(view.cycle['estimate'],HIGH.reload_s)
        self.assertEqual(view.preaim_seconds,3.)

    def test_remapped_binding_must_match_verified_context_and_peers(self):
        _,f=observed()
        self.assertEqual(binding(f,REGULAR)['key'],'k')
        ctrl=f['own_ship']['main_fire_mode']
        key=ctrl['command_binding']['keys'][0]
        for bad in (dict(context='rageMode'),dict(mods=1),dict(key='w'),dict(key='escape')):
            with patch.dict(key,bad):self.assertIsNone(binding(f,REGULAR))
        with patch.dict(ctrl,dict(cmd_name='CMD_ACTIVATE_RAGE_MODE')):
            self.assertIsNone(binding(f,REGULAR))
        conflict=copy.deepcopy(ctrl)
        conflict['cmd_name']='CMD_CONSUMABLE_1'
        conflict['command_binding']['keys'][0]['context']='watercraft'
        f['components']['global']['battleConsumable'].append(dict(data=conflict))
        self.assertIsNone(binding(f,REGULAR))

    def test_mode_hold_and_reverse_require_real_new_observation(self):
        core,p=ready_core()
        w,f=observed()
        state=ModeFeedback()
        events=[]
        intent=mode_intent(core,f,w,p,p['lead'],100.)
        self.assertEqual(intent['desired'],HIGH.ammo)
        state.sent(intent,100.)
        self.assertTrue(state.observe(core,f,100.,events))
        self.assertFalse(state.may_request(intent))
        _,later=observed(REGULAR,2)
        self.assertTrue(state.observe(core,later,100.5,events))
        self.assertEqual(core._round().ammo,REGULAR.ammo)
        _,high=observed(HIGH,3)
        self.assertTrue(state.observe(core,high,101.,events))
        contacts=core.contacts
        self.assertTrue(core.observe_ammunition(high))
        self.assertFalse(state.observe(core,high,101.,events))
        self.assertIs(core.contacts,contacts)
        self.assertTrue(events[-1]['confirmed'])
        self.assertEqual(core.visibility.ammo_id,HIGH.ammo)
        p['firing_origin_km']=(0.,6.)
        fresh=core.make_lead(p,4.,final=True,reselect=True)
        mode=fresh['impact_selection']['mode_choice']
        self.assertEqual(mode['desired_ammo'],REGULAR.ammo)
        self.assertNotEqual(fresh['impact_sample'],p['lead']['impact_sample'])
        self.assertFalse(fresh['weapon_release_authorized'])

    def test_failure_cannot_repeat_a_blind_toggle(self):
        core,p=ready_core()
        w,f=observed()
        state=ModeFeedback()
        events=[]
        intent=mode_intent(core,f,w,p,p['lead'],100.)
        state.sent(intent,100.)
        _,later=observed(REGULAR,6)
        self.assertFalse(state.observe(core,later,102.5,events))
        self.assertFalse(events[-1]['confirmed'])
        self.assertFalse(state.may_request(dict(intent,seq=6)))
        self.assertEqual(core.ammo_id,REGULAR.ammo)

    def test_stale_changed_or_mismatched_target_never_toggles(self):
        core,p=ready_core()
        w,f=observed()
        self.assertIsNone(mode_intent(core,f,w,p,p['lead'],100.16))
        for key,value in (('target_id',23),('ammo_id',HIGH.ammo),('own_id',12),('full_source_frame',0),('flight_time_s',4.5)):
            with patch.dict(p['weapon_observation'],{key:value}):
                self.assertIsNone(mode_intent(core,f,w,p,p['lead'],100.))
        with patch.dict(p['motion'],sequence=35):
            self.assertIsNone(mode_intent(core,f,w,p,p['lead'],100.))
        f['own_ship']['fire_control']['selected_ammo_ids']['main']=HIGH.ammo
        self.assertFalse(core.observe_ammunition(f))
        self.assertTrue(core.impact_wait)
        self.assertIsNone(active_round(f,core.sap_modes))
        self.assertIsNone(core.make_lead(p,4.,final=True,reselect=True))

    def test_training_pipeline_reserves_one_pulse_and_cancels_old_lead(self):
        core,p=ready_core()
        gate,io=scoped()
        actor=MainWeaponExecutor(core,max_shots=2,clock=lambda:50.)
        actor.pending={'lead':p['lead']}
        runtime=NS(main_mode=ModeFeedback(),training_gate=gate,world=gate.world,
            decision=gate.decision,frame=gate.frame,actor=actor,allow_fire=True,events=[])
        self.assertTrue(CombatRuntime._switch_main_mode(runtime,io,p))
        self.assertIsNone(actor.pending)
        self.assertIn('main_fire_mode',actor.release_blockers)
        self.assertEqual(io.raw.keys,['k'])
        self.assertEqual(gate.scope.budget['reserved']['main_mode_keys'],1)
        self.assertEqual(gate.scope.budget['reserved']['physical_clicks'],0)
        self.assertFalse(CombatRuntime._switch_main_mode(runtime,io,p))
        self.assertEqual(io.raw.keys,['k'])

    def test_key_ownership_and_last_moment_rebind(self):
        core,p=ready_core()
        for takeover in (True,False):
            gate,io=scoped()
            intent=mode_intent(core,gate.frame,gate.world,p,p['lead'],100.)
            key=gate.frame['own_ship']['main_fire_mode']['command_binding']['keys'][0]
            if takeover:io.raw.operator_control=NS(toggle_vk=ord('K'))
            else:io.raw.before=lambda:key.update(key='f')
            with self.assertRaises(InputPreconditionRejected):
                io.select_main_mode(intent,check=lambda now:True,armed=lambda now:self.fail())
            self.assertEqual(io.raw.keys,[])

    def test_synchronized_final_rejects_same_point_from_older_motion(self):
        from tests import test_structured_main_aim as synthetic
        rig=synthetic.StructuredMainAimTests()
        rig.setUp()
        prep=rig.warmed()['main_preparation']
        core=load_fixed_aim(ROOT,ARNO,REGULAR.ammo)
        core.visibility=None  # Isolate the region check on this synthetic sea.
        core.context=(*prep['context'],prep['target_id'])
        core.model=core.models[CASTILLA]
        prep.update(target_kind='Cruiser',target_parameter_id=CASTILLA,aim_selection_mode='auto')
        lead=core.make_lead(prep,5.,final=True,reselect=True)
        solution=core.project_solution(prep,lead,rig.now)
        rig.frame['own_ship']['fire_control']['hoop']={'hitPos':dict(zip('xyz',solution['position_native']))}
        def release():
            return core.check_release(solution,rig.world,rig.frame,5.,rig.now,trajectory_complete=True,
                    settled_seconds=.04,final_started_at=rig.now,ready_gun_ids=(0,))['conditions']
        first=release()
        self.assertTrue(first['impact_region_consistent'])
        self.assertFalse(first['aim_error'])
        solution['motion']['sequence']+=1
        self.assertFalse(release()['impact_region_consistent'])

    def test_bound_development_pipeline_does_not_authorize_another_battle(self):
        from wows_autopilot.main_factory import load_fixed_training_pipeline
        from wows_autopilot.ship_identity import reviewed_ui_ship,SCHLIEFFEN
        scope,_,_,_=rapid_scope()
        _,f=observed()
        we,actor,acq=load_fixed_training_pipeline(ROOT,f,scope)
        ui=we.ui_schema['fixed_trial']
        self.assertTrue(reviewed_ui_ship(f,SCHLIEFFEN,'13699633',ui))
        self.assertEqual(actor.minimum_ready_guns,16)
        _,observed_high=observed(HIGH,2)
        self.assertTrue(reviewed_ui_ship(observed_high,SCHLIEFFEN,'13699633',ui))
        self.assertTrue(actor.core.observe_ammunition(observed_high))
        self.assertEqual(actor.core.ammo_id,HIGH.ammo)
        observed_high['battle_serial']=2
        self.assertFalse(reviewed_ui_ship(observed_high,SCHLIEFFEN,'13699633',ui))
        f['components']['global']['battleInfo'][0]['data']['battleType']='RandomBattle'
        with self.assertRaises(ValueError):load_fixed_training_pipeline(ROOT,f,scope)
        scope.revoke('done')
        with self.assertRaises(ValueError):load_fixed_training_pipeline(ROOT,observed()[1],scope)

    def test_final_uses_predicted_heading_and_fresh_sample_in_both_paths(self):
        core,p=ready_core()
        initial=p['lead']
        self.assertTrue(initial['impact_selection']['mode_choice']['want_alternate'])
        p['motion'].update(sequence=35,turn_rate_rad_s=math.pi/8)
        fresh=core.make_lead(p,4.,final=True,reselect=True)
        self.assertAlmostEqual(fresh['impact_selection']['impact_pose']['aspect_degrees'],0.)
        self.assertEqual(fresh['aim_part'],'superstructure')
        self.assertFalse(fresh['impact_selection']['mode_choice']['want_alternate'])
        self.assertNotEqual(initial['impact_sample'],fresh['impact_sample'])
        p['motion']['final_fire_eligible']=False
        self.assertIsNone(core.make_lead(p,4.,final=True,reselect=True))


def feedback(f,n,damage=330,material=89,shooter=11,victim=22,ammo=REGULAR.ammo):
    return dict(event='onReceiveShellInfo',sequence=n,payload_truncated=False,game_clock=f['game_clock'],
                session=f['session'],battle_serial=f['battle_serial'],capture_id='capture-1',
                payload=dict(args=[victim,shooter,ammo,material,n,32,damage]))


class DamageTests(unittest.TestCase):
    def test_only_verified_distinct_direct_reductions_count(self):
        ledger=SectionEvidence()
        battery={REGULAR.ammo:REGULAR,HIGH.ammo:HIGH}
        _,f=observed()
        f['battle_feedback']=dict(events=[feedback(f,1,660),feedback(f,2)])
        ledger.observe(f,battery)
        self.assertEqual(ledger.factors(20,CASTILLA),FRESH)
        _,f=observed(tick=2)
        f['battle_feedback']=dict(events=[feedback(f,2),feedback(f,3,0),feedback(f,4,material=101),
            feedback(f,5,material=104),feedback(f,6,shooter=12),feedback(f,7,victim=23),
            feedback(f,8,ammo=HE.ammo),dict(feedback(f,9),payload_truncated=True)])
        ledger.observe(f,battery)
        self.assertEqual(ledger.factors(20,CASTILLA),FRESH)
        _,f=observed(tick=3)
        f['battle_feedback']=dict(events=[feedback(f,10)])
        ledger.observe(f,battery)
        self.assertEqual(ledger.factors(20,CASTILLA),STRUCTURE_REDUCED)
        self.assertEqual(ledger.factors(20,HENRI),FRESH)
        self.assertEqual(ledger.factors(21,CASTILLA),FRESH)
        _,f=observed(tick=4)
        f['components']['visible_entities']['20']['health']['value']+=1500.
        ledger.observe(f,battery)
        self.assertEqual(ledger.factors(20,CASTILLA),FRESH)

    def test_marceau_and_session_bound_repair_or_new_battle(self):
        ledger=SectionEvidence()
        _,f=observed(HE)
        f['battle_feedback']=dict(events=[feedback(f,n,dam,mat,ammo=HE.ammo)
                for n,dam,mat in [(1,611,89),(2,305,90),(3,305,89)]])
        ledger.observe(f,{HE.ammo:HE})
        self.assertEqual(ledger.factors(20,CASTILLA),STRUCTURE_REDUCED)
        _,f=observed(HE,2)
        f['battle_serial']=2
        ledger.observe(f,{HE.ammo:HE})
        self.assertEqual(ledger.factors(20,CASTILLA),FRESH)
