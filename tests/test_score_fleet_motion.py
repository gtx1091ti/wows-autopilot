from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace as NS
from unittest import TestCase
from tools.score_fleet_motion import evaluate
from tools.evaluate_fleet_trials import run
from tests.test_fleet_motion import frame, LAT, HEAVY, ENGINE, FLAG
from wows_autopilot.fleet_motion import bind_motion_profile, FleetModels
from wows_autopilot.control_rollout import MotionState, Controls


class FleetScoreTests(TestCase):
    def setUp(self):
        self.family=FleetModels(bind_motion_profile(frame(LAT,[ENGINE,HEAVY],[FLAG])))
        self.normal=self.family.for_world(NS(mobility=(39.123,8.662,False)))[0]
        self.fast=self.family.for_world(NS(mobility=(46.063,8.662,True)))[0]
        self.initial=MotionState(15.,16.,359.,24.,0.,0.,engine_power=1.,engine_previous_gear=4)

    def records(self):
        helm=Controls(4,0)
        records=[]
        for i in range(11):
            actual=run(self.normal,self.initial,[(0.,i*.5,helm)])
            seed=dict(sequence=i,clock=i*.5,controls=asdict(helm),initial=asdict(actual),
                      profile_sha256=self.normal.identity['candidate_sha256'],
                      motion_recipe=deepcopy(self.normal.replay_recipe))
            records.append(dict(capture_id='one',source_frame=i,game_clock=i*.5,motion_seed=seed,
                       motion_observation=dict(native_xz=[(actual.x-12)/.03,(actual.north-12)/.03],native_unit_km=.03),
                       observed=dict(heading_deg=actual.heading_deg)))
        return records

    def test_only_initial_effect_is_used_and_future_effect_is_a_label(self):
        records=self.records()
        v=evaluate(records)
        self.assertEqual(v['windows']['5s_all']['position_m'],[0.,0.])
        f=records[3]['motion_seed']
        f.update(motion_recipe=self.fast.replay_recipe,profile_sha256=self.fast.identity['candidate_sha256'])
        later=evaluate(records)
        self.assertEqual(later['windows']['5s_effect_changed'],v['windows']['5s_all'])
        self.assertNotIn('5s_steady_effects',later['windows'])

    def test_both_helm_axes_and_repeated_deltas(self):
        records=self.records()
        r=deepcopy(records[2])
        r['operations']=[dict(kind='navigation_key',input_inserted=True,now_game=1.1,key=key)
                         for key in ['s','e']]
        records[3:3]=[r,r]
        pred=run(self.normal,self.initial,[(0,1.25,Controls(4,0)),(1.25,5,Controls(3,1))])
        records[-1]['motion_observation']['native_xz']=[(pred.x-12)/.03,(pred.north-12)/.03]
        records[-1]['observed']['heading_deg']=pred.heading_deg
        out=evaluate(records)
        self.assertEqual(out['unique_helm_inputs'],2)
        self.assertEqual(out['windows']['5s_reordered']['position_m'],[0.,0.])
        self.assertEqual(out['windows']['5s_reordered']['heading_deg'],[0.,0.])

    def test_interruption_and_bad_identity_do_not_generate_ordinary_forecasts(self):
        for change in ('manual','fault','gap','old'):
            r=self.records()
            if change=='manual':r[6]['operator_control']={'manual':True}
            elif change=='fault':r[6]['motion_seed']['jammed_axes']=['rudder']
            elif change=='gap':del r[6]
            else:
                for f in r:del f['motion_seed']['motion_recipe']
            self.assertEqual(evaluate(r)['windows'],{})
        r=self.records()
        r[7]['motion_seed']['motion_recipe']['candidate_sha256']='wrong'
        with self.assertRaises(ValueError):evaluate(r)
        r=self.records()
        r[4]['capture_id']='two'
        with self.assertRaises(ValueError):evaluate(r)
