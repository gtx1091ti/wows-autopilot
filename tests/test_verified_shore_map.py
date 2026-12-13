"""Validated map scope and recovery access for the archived Shards training room."""
from datetime import datetime,timezone
from pathlib import Path
from copy import deepcopy
import json
import unittest
from wows_autopilot.island_training_binding import VerifiedShoreMap,bind_island_navigation
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.training_profile import FULL,ASYMMETRIC
from wows_autopilot.world_state import WorldBuilder

ROOT=Path(__file__).resolve().parents[1]

class ShoreMapScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p=ROOT/'evidence/telemetry/trials/director-training-20261206T200802Z/probe-journal-full.jsonl'
        with p.open(encoding='utf8') as f:cls.frame=json.loads(next(f))
        frame=cls.frame
        utc=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        cls.world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,utc)
        cls.env,receipt=bind_island_navigation(ROOT,cls.world,frame)
        cls.plan=dict(room=dict(mapName=cls.world.map_name),map_identity=receipt['frozen_map_identity'])
    def identity(self,plan):
        return VerifiedShoreMap(ROOT,plan,self.world,self.frame)
    def scope(self,name,**overrides):
        kw=dict(capture_id='fixture',session=self.world.source_session,battle_serial=self.world.battle_serial,build='13699633',
                own_parameter_id=4074714928,own_entity_id=self.world.own_id,map_name=name,start_monotonic=0,
                duration_seconds=60,allowed_actions=('navigation',),max_navigation_inputs=8,profile=FULL,
                capture_purpose=FULL,island_training_scenario='domination_3point')
        return BoundedTrainingScope(**dict(kw,**overrides))
    def test_real_shards_frame_and_frozen_fingerprint(self):
        binding=self.identity(self.plan)
        self.scope(self.world.map_name,shore_map=binding)
        for plan in (dict(self.plan,map_identity='0'*64),dict(self.plan,room=dict(mapName='IDS_SPACES/22_TIERRA_DEL_FUEGO'))):
            with self.assertRaises(ValueError):self.identity(plan)
        frame=deepcopy(self.frame);frame['session']='different'
        with self.assertRaises(ValueError):binding.check(self.world,frame)
    def test_scope_rejects_unverified_name_wrong_mode_and_weapons(self):
        name=self.world.map_name;binding=self.identity(self.plan)
        for overrides in ({},{'shore_map':name},{'shore_map':binding,'profile':ASYMMETRIC,'capture_purpose':ASYMMETRIC},
                          {'shore_map':binding,'allowed_actions':('fire',)},
                          {'shore_map':binding,'island_training_scenario':'ST_Test'}):
            with self.assertRaises(ValueError):self.scope(name,**overrides)
        self.scope('IDS_SPACES/22_TIERRA_DEL_FUEGO')
