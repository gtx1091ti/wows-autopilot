"""Greece 1104: restore the captured motion on the game grid, without client input."""
from dataclasses import replace
from types import SimpleNamespace
from pathlib import Path
import hashlib
import json
import math
import unittest
import numpy as np
from PIL import Image
from tests.test_navigation_validation import arena,frame,ship,world
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.terrain_field import TerrainBinding,ShoreEdges,OccupiedShore
from wows_autopilot.shore_escape import ShoreEscape

ROOT=Path(__file__).resolve().parents[1]


class GreeceRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest=json.loads((ROOT/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
        entry=next(m for m in manifest if m['map']=='IDS_SPACES/51_GREECE')
        path=ROOT/entry['field']
        if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:
            raise ValueError('map checksum mismatch')
        with np.load(path) as f:
            field=SimpleNamespace(field=f['field'],**{k:float(f[k]) for k in ('width','height','x0','n0','dx','dn')})
        with Image.open(ROOT/'assets/maps/13699633/51_Greece/minimap.png') as im:
            mask=np.asarray(im.getchannel('A'))>0
        edges=ShoreEdges(mask,dict(x=0,y=0,width=1,height=1),42,42)
        cls.binding=TerrainBinding(source='field',field=field,edges=edges,field_id=entry['sha256'],last_seq=1104)
        cls.binding.occupied=OccupiedShore(cls.binding,(7.63279,-.63162,259.209))
        cls.model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
        cls.motion=MotionState(28.621986,20.358449,259.046,.314,-1,.0217,1.77155,4,False,-2.798,1.,False,
                               'five_point',5,True,(.314,40.))
    def check(self,gear,order,*,confirmed=True,hud=.193,warning=4,others=()):
        s=self.motion
        w=world(ship(xy=(s.x/42,1-s.north/42),heading=s.heading_deg),width=42,height=42,
                speed=hud,gear=gear,rudder=-2,others=others)
        w=replace(w,collision_warning_level=warning,rudder_radians=-math.pi/6,sequence=1104)
        return validate_navigation(w,frame(w),s,order,self.model.parameters,arena(42,42),[],w.game_clock+.2235,
            dynamics=self.model,confirmed_contact=confirmed,terrain_binding=self.binding)
    def test_each_unloading_step_is_admissible_at_captured_pose(self):
        for gear in (4,3,2,1):
            order,_=ShoreEscape().choose(0.,Controls(gear,-2),lambda c:self.check(gear,c))
            self.assertEqual(order,Controls(0,-2))
            proof=self.check(gear,order)
            self.assertEqual(proof['proposed_key'],'s')
            self.assertEqual(proof['post_pulse_controls'],dict(telegraph=gear-1,rudder=-2))
        self.assertTrue(self.check(0,Controls(-1,-2))['allowed'])
    def test_cannot_borrow_unloading_rule_elsewhere(self):
        for opts in (dict(confirmed=False),dict(hud=2.),dict(warning=3)):
            self.assertFalse(self.check(4,Controls(0,-2),**opts)['allowed'])
        for order in (Controls(-1,-2),Controls(0,0),Controls(3,-2)):
            self.assertFalse(self.check(4,order)['allowed'])
    def test_early_new_segment_still_denies(self):
        from unittest.mock import patch
        original=self.binding.occupied.intersections
        def nearby(binding,poses):
            data=original(binding,poses)
            if len(poses)==5:data['new']=[1000000]
            return data
        with patch.object(self.binding.occupied,'intersections',side_effect=nearby):
            self.assertFalse(self.check(4,Controls(0,-2))['allowed'])
