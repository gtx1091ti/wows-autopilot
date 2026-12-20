import json
from pathlib import Path
import random
import subprocess
from types import SimpleNamespace
import unittest

from wows_autopilot.game_visibility import GameVisibility
from tests import test_fast_weapon_observation as observations

ROOT = Path(__file__).resolve().parents[1]


class GameVisibilityTests(unittest.TestCase):
    def test_final_projected_point_ignores_old_indicator(self):
        f, prep = observations.FastWeaponCoreTests().fixture()
        prep['lead'] = f.core.make_lead(prep, 5., final=True)
        calls = []
        def review(world, origin, point):
            calls.append((origin, point))
            return {'source':'shell_arc_terrain_boxes','clear':len(calls)<=3}
        f.core.visibility = SimpleNamespace(review=review)
        prep['weapon_observation']['hoop']['gunPos'] = dict(x=12.,z=50.)
        g = f.frame['components']['global']
        for value in (True,False,None,False):
            if value is None:
                g.pop('terrainAim',None)
            else:
                g['terrainAim']=[{'entity_id':1,'data':{'value':value}}]
            result=f.core.check_release(prep,f.world,f.frame,5.,f.now,
                trajectory_complete=True,settled_seconds=.2,final_started_at=f.now-.1,ready_gun_ids=[0])
            self.assertEqual(result['conditions']['game_curve_clear'],len(calls)<=3)
            self.assertEqual(calls[-1],((.36,1.5),tuple(prep['position_native'][i]*.03 for i in (0,2))))
            evidence=result['game_visibility']
            self.assertEqual(evidence['source_frame'],f.world.sequence)
            self.assertEqual(evidence['target'],str(prep['target_id']))
            self.assertEqual(evidence['origin_game_km'],list(calls[-1][0]))
            self.assertEqual(evidence['endpoint_game_km'],list(calls[-1][1]))
        self.assertEqual(len(calls),4)

    def test_short_hit_requires_mapped_land_on_intended_ray(self):
        import numpy as np
        model=GameVisibility(ROOT,'13699633')
        model.lower=0.
        model.cell=.1
        model.grid=np.zeros((16,16),dtype=np.uint16)
        model.grid[2,5]=100
        model.review=lambda *args,**kwargs:dict(clear=True,range_km=1.,**kwargs)
        def check(x,z,h):
            return model.review_solution(SimpleNamespace(native_unit_km=.03),(.1,.25),(1.1,.25),
                {'gunPos':{'y':.6},'hitPos':{'x':x/.03,'z':z/.03,'y':h/30}},(1.1/.03,.5,.25/.03))
        result=check(.55,.25,20.)
        self.assertFalse(result['clear'])
        self.assertAlmostEqual(result['short_land_contact_km'],.45)
        self.assertAlmostEqual(result['start_m'],18.)
        self.assertAlmostEqual(result['end_m'],15.)
        for point in ((.55,.25,35.),(.3,.25,20.),(.55,.5,10.),(.55,.25,0.)):
            self.assertTrue(check(*point)['clear'])

    def test_libertad_hawke_same_horizontal_line_across_ridge(self):
        # 28_naval_mission, frames 774/778. The second water-level line
        # intersects the sampled ridge. Neither shot needs a lateral offset.
        world = SimpleNamespace(map_name='28_naval_mission', map_width_km=42., map_height_km=42.)
        sight = GameVisibility(ROOT, '13699633', 4255105360)
        rays = [
            ((9.295482186305982, -14.059004575200495),
             (3.900422262549167, -3.49107314313266), .15, 27.27),
            ((9.285818315479814, -14.144254339825505),
             (3.9000601817120915, -3.489506018377139), -.41, 26.71),
        ]
        for origin, aim, low, high in rays:
            with self.subTest(aim=aim):
                water = sight.review(world, origin, aim, end_m=0.)
                above = sight.review(world, origin, aim, end_m=28.2)
                self.assertAlmostEqual(water['clearance_m'], low, delta=.01)
                self.assertAlmostEqual(above['clearance_m'], high, delta=.01)
                self.assertEqual(water['clear'], low > 0.)
                self.assertTrue(above['clear'])
        blocked = sight.review(world, (9.348035805954835, -13.468842283899297),
                               (3.3325674564152132, -3.212063807033865), end_m=28.2)
        self.assertFalse(blocked['clear'])


    def test_low_coast_between_zero_height_crossings(self):
        # Two clipped patches with high corners outside the crossings.
        world = SimpleNamespace(map_name='52_Britain', map_width_km=42., map_height_km=42.)
        sight = GameVisibility(ROOT, '13699633', 4172268336)
        sight.bind(world)
        result = sight.review(world, (-6.469762161787848, -3.5387563070858086),
                              (-18.45982446343543, -12.983671858347744), end_m=1.44)
        self.assertTrue(result['clear'])
        self.assertAlmostEqual(result['clearance_m'], 291.806824628, places=6)


    def test_two_runtime_readers_agree(self):
        cases={}
        rng=random.Random(1337)
        for name in ('14_ATLANTIC','38_CANADA','54_FAROE','22_TIERRA_DEL_FUEGO','19_OC_PREY','00_CO_OCEAN'):
            cases[name]=[]
            for i in range(420):
                x,n = rng.uniform(-10,10),rng.uniform(-10,10)
                d = rng.uniform(.2,5.99) if i<340 else rng.uniform(6,12)
                dx = rng.uniform(-d,d)
                dn = (d*d-dx*dx)**.5*(1 if i%2 else -1)
                cases[name].append([x,n,x+dx,n+dn])
        code = """
        const cases=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const {loadBallisticLine}=require('./wows_autopilot/ballistic_line.js');
        for(const [map,rows] of Object.entries(cases)){
          const line=loadBallisticLine(map);
          cases[map]=rows.map(([x,n,u,v])=>{
            const r=line.arc({x,n},{x:u,n:v});
            return [r.clear,r.clearanceM];
          });
        }
        console.log(JSON.stringify(cases));
        """
        ref=json.loads(subprocess.check_output(['node','-e',code],cwd=ROOT,input=json.dumps(cases).encode()))
        dims=json.loads((ROOT/'assets/maps/13699633/static-map-dimensions.json').read_bytes())['maps']
        model=GameVisibility(ROOT,'13699633')
        for name,rows in cases.items():
            m=dims['spaces/'+name.lower()]
            world=SimpleNamespace(map_name='IDS_SPACES/'+name,map_width_km=m['width_km'],map_height_km=m['height_km'])
            for coords,(clear,gap) in zip(rows,ref[name]):
                result=model.review(world,coords[:2],coords[2:])
                self.assertEqual(result['clear'],clear)
                if gap is None:
                    self.assertIsNone(result['clearance_m'])
                else:
                    self.assertAlmostEqual(result['clearance_m'],gap,places=6)
        world.map_width_km += 1
        self.assertIsNone(model.review(world,(0.,0.),(1.,0.))['clear'])
        world.map_name='unknown'
        self.assertIsNone(model.review(world,(0.,0.),(1.,0.))['clear'])
