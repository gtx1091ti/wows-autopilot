import copy,json,unittest
from pathlib import Path
from wows_autopilot.weapon_ui import decode_main_ui


ROOT=Path(__file__).resolve().parents[1]
class WeaponUITests(unittest.TestCase):
    def setUp(self):
        self.schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
        with (ROOT/'evidence/telemetry/integrated-combat-frames.jsonl').open(encoding='utf-8') as stream:
            self.frame=json.loads(next(stream))
        self.main=next(r for r in self.frame['components']['global']['gun'] if r['data']['type']==0)
        self.target=next(r for r in self.frame['components']['global']['gunTarget'] if r['entity_id']==self.main['entity_id'])

    def decode(self):return decode_main_ui(self.frame,self.schema)

    def test_real_archive_joins_own_guns_and_keeps_reload_separate_from_hp(self):
        result=self.decode();self.assertEqual(result['state'],'decoded_ui_observation')
        self.assertEqual(len(result['guns']),4)
        self.assertEqual({g['ui_gun_id'] for g in result['guns']},{0,256,512,768})
        self.assertTrue(all(g['state_name']=='RELOAD' and g['reload_ready_from_ui'] is False for g in result['guns']))
        self.assertFalse(result['weapon_release_authorized'])

    def test_ready_and_aiming_are_independent(self):
        self.main['data']['state']=1;self.main['data']['status']=0
        self.target['data'].update(rotated=False,invalid=False,unreachable=False)
        gun=next(g for g in self.decode()['guns'] if g['ui_gun_id']==self.main['data']['id'])
        self.assertTrue(gun['reload_ready_from_ui']);self.assertFalse(gun['aim_ready_from_ui'])
        self.target['data']['rotated']=True
        self.assertIn(self.main['data']['id'],self.decode()['ui_ready_and_aimed_gun_ids'])
        self.target['data']['invalid']=True
        self.assertNotIn(self.main['data']['id'],self.decode()['ui_ready_and_aimed_gun_ids'])

    def test_unknown_enum_and_missing_target_component_remain_unknown(self):
        self.main['data']['state']=999
        self.frame['components']['global']['gunTarget'].remove(self.target)
        gun=next(g for g in self.decode()['guns'] if g['ui_gun_id']==self.main['data']['id'])
        self.assertIsNone(gun['reload_ready_from_ui']);self.assertIsNone(gun['aim_ready_from_ui'])

    def test_other_ship_spectator_and_version_do_not_bind_own_battery(self):
        saved=copy.deepcopy(self.frame)
        for changes in ({'observing':True},{'observedShipId':123}):
            self.frame=copy.deepcopy(saved);self.frame['components']['global']['camera'][0]['data'].update(changes)
            self.assertEqual(self.decode()['state'],'unavailable')
        self.frame=saved;self.frame['game_version']='different-build'
        self.assertIn('schema_build_mismatch',self.decode()['missing'])

    def test_duplicate_entity_join_is_rejected(self):
        self.frame['components']['global']['gunTarget'].append(copy.deepcopy(self.target))
        self.assertEqual(self.decode()['state'],'unavailable')

    def test_secondary_priority_and_torpedo_bit_are_not_main_lock(self):
        own=self.frame['own_ship'];enemy={'uiId':99,'teamId':1-own['teamId'],'alive':1}
        self.frame['visible_ships'].append(enemy)
        data={'flags':4,'atbaPriorityTarget':True}
        self.frame['components']['visible_entities']['99']={'target':data}
        self.assertEqual(self.decode()['main_lock_candidate_ids'],[])
        data['flags']=1
        result=self.decode();self.assertEqual(result['main_lock_candidate_ids'],[99])
        self.assertFalse(result['main_lock_semantics_live_verified'])
        self.frame['visible_ships'].remove(enemy)
        self.assertEqual(self.decode()['main_lock_candidate_ids'],[])
