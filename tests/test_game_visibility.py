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
