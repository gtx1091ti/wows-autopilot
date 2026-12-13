import copy,json,unittest
from pathlib import Path
from wows_autopilot.fire_trial_validation import inspect_capture

ROOT=Path(__file__).resolve().parents[1]
class FireTrialTests(unittest.TestCase):
    def setUp(self):
        self.schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
        with (ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8') as src:base=json.loads(next(src))
        self.ship_id=base['own_ship']['parameter_binding']['parameter_id'];self.frames=[]
        for i in range(3):
            f=copy.deepcopy(base);f.update(session='synthetic',battle_serial=1,sequence=i+1,game_clock=100+i*.5,
                field_config_revision='trial-1',probe_sampling={'capture_limits':{'id':'trial-1','wall_seconds':90,'samples':180},
                    'capture_elapsed_wall_seconds':i*.5,'capture_samples_before_frame':i})
            f['own_ship']['fire_control']={'selected_ammo_ids':{'main':42},'ammo_parameters':{'main':{'id':42}},
                 'hoop':{'isReady':True,'gunPos':{'x':0,'y':1,'z':0},'hitPos':{'x':0,'y':0,'z':100*(i+1)},'gunDir':{'x':0,'y':.1,'z':1}}}
            f['components']['global']['aimAssist'][0]['data']['collisionTime']=1+i
            f['components']['global']['aimAssist'][0]['data']['distance']=3*(i+1)
            f['visible_ships'].append({'uiId':99999,'teamId':1,'alive':1})
            f['components']['visible_entities']['99999']={'target':{'flags':0 if i==0 else 1,'atbaPriorityTarget':False}}
            self.frames.append(f)
        self.pause={'session':'synthetic','state':'paused','sampling_active':False,'captured_samples':3,
                    'capture_limits':{'id':'trial-1','wall_seconds':90,'samples':180}}
        self.actions=[{'kind':'main_lock_toggle','key':'X','modifiers':[],'source':'synthetic input note',
                       'context':'synthetic/1','before_sequence':1,'after_sequence':2,'expected_after_target_id':99999}]

    def inspect(self,**kwargs):
        return inspect_capture(self.frames,self.schema,capture_id='trial-1',ship_parameter_id=self.ship_id,
                               allowed_ammo_ids={42},pause_status=kwargs.pop('pause_status',self.pause),actions=kwargs.pop('actions',self.actions),**kwargs)

    def test_complete_fields_and_logged_transition_still_do_not_authorize_fire(self):
        result=self.inspect();self.assertTrue(result['ready_for_field_review']);self.assertTrue(result['trial_steps_supported'])
        self.assertFalse(result['main_lock_semantics_verified']);self.assertFalse(result['ballistic_accuracy_verified'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_readiness_without_3d_landing_point_is_not_complete_query(self):
        for f in self.frames:f['own_ship']['fire_control']['hoop'].pop('hitPos')
        result=self.inspect();self.assertEqual(result['missing_field_counts']['hit_position_3d'],3)
        self.assertFalse(result['ready_for_field_review'])

    def test_wrong_capture_battle_ship_or_client_invalidates_protocol(self):
        original=copy.deepcopy(self.frames)
        for mutate in (lambda f:f.update(session='other'),lambda f:f.update(field_config_revision='old-trial'),
                       lambda f:f.update(game_version='wrong-build'),
                       lambda f:f['own_ship']['parameter_binding'].update(parameter_id=999)):
            self.frames=copy.deepcopy(original);mutate(self.frames[-1])
            self.assertFalse(self.inspect()['ready_for_field_review'])

    def test_old_pause_receipt_does_not_prove_trial_stopped(self):
        result=self.inspect(pause_status=dict(self.pause,session='old-session'))
        self.assertFalse(result['pause_ack_bound_to_capture']);self.assertFalse(result['ready_for_field_review'])

    def test_duplicate_frames_and_overrun_are_not_extra_evidence(self):
        self.frames.append(copy.deepcopy(self.frames[-1]))
        self.assertIn('duplicate_or_out_of_order_sequence',self.inspect()['protocol_issues'])
        self.frames.pop();self.frames[-1]['probe_sampling']['capture_elapsed_wall_seconds']=90
        self.assertIn('invalid_capture_wall_time',self.inspect()['protocol_issues'])

    def test_flags_alone_or_secondary_input_is_not_controlled_main_lock_test(self):
        self.assertFalse(self.inspect(actions=[])['trial_steps_supported'])
        self.actions[0]['modifiers']=['CTRL']
        self.assertFalse(self.inspect()['trial_steps_supported'])

    def test_ammo_identity_and_component_owners_must_match(self):
        for f in self.frames:f['own_ship']['fire_control']['ammo_parameters']['main']['id']=43
        self.assertFalse(self.inspect()['ready_for_field_review'])
        for f in self.frames:
            f['own_ship']['fire_control']['ammo_parameters']['main']['id']=42
            f['components']['global']['aimAssist'][0]['entity_id']=99999
        self.assertFalse(self.inspect()['ready_for_field_review'])

    def test_malformed_limit_values_are_reported(self):
        self.frames[-1]['probe_sampling']['capture_limits']['wall_seconds']=None
        self.assertIn('invalid_capture_wall_time',self.inspect()['protocol_issues'])
