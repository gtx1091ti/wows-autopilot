import copy
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from tests import test_fast_weapon_probe as probe_fixtures
from wows_autopilot.main_reload_observation import decode_main_reload

ROOT=Path(__file__).resolve().parents[1]

class MainReloadTests(unittest.TestCase):
    def fixture(self):
        path=ROOT/'evidence/telemetry/trials/director-training-20261205T133541Z/director-frames.jsonl'
        frame=json.loads(path.read_text(encoding='utf8').splitlines()[35])
        schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
        for row in frame['components']['global']['gun']:
            gun=row['data']
            if gun['type']==0:
                gun['reload_progress']=dict(state='candidate_observation',entity_id=row['entity_id'],
                    gun_id=gun['id'],binding='same_main_gun_ui_entity',progress=dict(min=0,max=27,value=9))
        return frame,schema

    def test_bound_clone_shares_calibration_only_for_matching_identity(self):
        frame,schema=self.fixture()
        proof=json.loads((ROOT/'assets/ui/13699633/schlieffen-reload-seconds.json').read_bytes())
        frame['own_ship']['parameter_binding']['parameter_id']=3319740208
        for scope,allowed in ((None,False),(NS(matches=lambda _:False),False),(NS(matches=lambda _:True),True)):
            decoded=decode_main_reload(frame,schema,frame['game_clock'],unit_validation=proof,formal_ui=scope)
            self.assertIs(decoded['unit_semantics_verified'],allowed)
            self.assertFalse(decoded['weapon_release_authorized'])
            if allowed:self.assertEqual(decoded['unit_reference_parameter_id'],4074714928)

    def test_raw_ui_units_are_not_seconds_without_independent_validation(self):
        frame,schema=self.fixture();result=decode_main_reload(frame,schema,frame['game_clock'])
        self.assertEqual(result['state'],'reload_progress_candidate')
        self.assertEqual(len(result['progress_by_gun']),4)
        self.assertEqual(result['remaining_seconds_by_gun'],{})
        self.assertFalse(result['weapon_release_authorized'])

    def test_verified_conversion_remains_observation_not_fire_permission(self):
        frame,schema=self.fixture()
        proof=dict(live_verified=True,build='13699633',own_parameter_id=4074714928,evidence_path='synthetic-test-only',
            seconds_per_unit=1.,semantics='same_main_gun_progress_max_minus_value')
        result=decode_main_reload(frame,schema,frame['game_clock'],unit_validation=proof)
        self.assertEqual(set(result['remaining_seconds_by_gun'].values()),{18.})
        self.assertEqual(result['state'],'decoded_reload_observation')
        self.assertFalse(result['weapon_release_authorized'])

    def test_missing_foreign_invalid_or_switching_progress_rejected(self):
        for mutation in ('missing','foreign','nan','switching','stale'):
            frame,schema=self.fixture();gun=next(r['data'] for r in frame['components']['global']['gun'] if r['data']['type']==0)
            if mutation=='missing':gun.pop('reload_progress')
            if mutation=='foreign':gun['reload_progress']['entity_id']=-1
            if mutation=='nan':gun['reload_progress']['progress']['value']=float('nan')
            if mutation=='switching':gun['state']=4
            now=frame['game_clock']+(1 if mutation=='stale' else 0)
            result=decode_main_reload(frame,schema,now)
            self.assertEqual(result['state'],'reload_observation_unavailable',mutation)
            self.assertEqual(result['remaining_seconds_by_gun'],{})

    def test_probe_reads_only_same_entity_progress_and_missing_is_optional(self):
        with tempfile.TemporaryDirectory() as directory,patch('time.monotonic',lambda:0.):
            f=probe_fixtures.FastWeaponProbeTests().fixture(directory,[0.])
            f.scope['constants'].UiComponents.progress='progress'
            gun=f.guns[0];gun['progress']=NS(min=0,max=27,value=9)
            result=f.scope['main_gun_progress'](gun)
            self.assertEqual(result['progress']['value'],9)
            gun['progress'].value=10
            self.assertEqual(f.scope['main_gun_progress'](gun)['progress']['value'],10)
            self.assertNotIn('progress',f.calls)
            self.assertEqual(f.scope['main_gun_progress'](f.guns[1])['state'],'unavailable')
            self.assertFalse(result['units_verified'])
            full=f.scope['component_data'](gun,'gun',['id','type','state'])
            self.assertEqual(full['reload_progress']['progress']['value'],10)
            f.scope['fast_projection_tick'](100.)
            packet=json.loads((Path(directory)/'projection-snapshot.json').read_text())
            fast=packet['own_weapon']['components']['global']['gun']
            self.assertEqual(fast[0]['data']['reload_progress']['progress']['value'],10)
            self.assertEqual(packet['own_weapon']['state'],'observed')

if __name__=='__main__':unittest.main()
