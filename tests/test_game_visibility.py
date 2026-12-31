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
    def test_recalibration_reuses_grid_but_always_checks_terrain_dimensions(self):
        from wows_autopilot.game_visibility import TerrainColumns
        from unittest.mock import patch
        terrain=TerrainColumns(ROOT,'13699633')
        def bind(w):
            terrain.bind(SimpleNamespace(map_name='IDS_SPACES/00_CO_OCEAN',
                                         map_width_km=w,map_height_km=36.))
        bind(36.)
        grid=terrain.grid
        self.assertIsNotNone(grid)
        with patch('wows_autopilot.game_visibility.zlib.decompress',side_effect=AssertionError):
            bind(36.0001)
            self.assertIs(terrain.grid,grid)
            bind(44.)
            self.assertEqual(terrain.reason,'unverified_dimensions')
            self.assertIsNone(terrain.grid)
            bind(36.)
            self.assertIs(terrain.grid,grid)
        terrain.bind(SimpleNamespace(map_name='missing_map',map_width_km=36.,map_height_km=36.))
        self.assertIsNone(terrain.grid)
        self.assertEqual(terrain.reason,'unknown_map')

    def test_latched_shot_checks_only_the_mounts_that_can_actually_fire(self):
        # Guest 44, 15_NE_NORTH, frames 632, 924, 1014. Outcomes are not
        # inputs to the review. The latter two salvos scored 3 and 6 hits.
        subject,ammo=3539908432,4149199696
        visibility=GameVisibility(ROOT,'13699633',ammo)
        own=SimpleNamespace(parameter_id=subject,own=True,alive=True,heading_degrees=299.056797)
        world=SimpleNamespace(map_name='15_NE_NORTH',map_width_km=48.,map_height_km=48.,
                              speed_knots=21.25936,ships=[own])
        def result(a,b,y,ready):
            r=visibility.review(world,a,b,start_m=19.725,end_m=y)
            self.assertIs(r['clear'],True)
            return visibility.review_mounts(world,a,b,ready,subject,ammo,r)
        a=(-13.129181213,8.078677368)
        b=(-3.631809002,-5.703284282)
        review=result(a,b,17.097845,[512])
        self.assertFalse(review['clear'])
        self.assertEqual(review['reason'],'aligned_mounts_masked')
        self.assertGreater(review['reference_clearance_m'],10)
        self.assertLess(review['clearance_m'],0)
        for ids in ([0,512],[512,256],[512,999],[2],[]):
            self.assertTrue(result(a,b,17.097845,ids)['clear'])
        own.parameter_id=4282332976
        self.assertTrue(result(a,b,17.097845,[512])['clear'])
        own.parameter_id=subject
        own.heading_degrees=None
        self.assertTrue(result(a,b,17.097845,[512])['clear'])
        for h,s,a,b,y in [
            (81.967447,38.22128,(-7.271227569,4.612391052),(10.089590922,-2.836370430),10.857045),
            (113.550652,23.00812,(-3.812680664,5.319228058),(4.528540043,-5.690167042),16.173528),
        ]:
            own.heading_degrees,world.speed_knots=h,s
            self.assertTrue(result(a,b,y,[0,256])['clear'])

    def test_mount_fits_must_bind_the_same_version_and_known_guns(self):
        index=json.loads((ROOT/'assets/fleet/muzzle-geometry.json').read_bytes())
        data=json.loads((ROOT/'assets/fleet/gunnery.json').read_bytes())
        for key in ['build','source_sha256']:
            self.assertEqual(index[key],data[key])
        for ship,ammo in index['ships'].items():
            for code,geometry in ammo.items():
                battery,=[b for b in data['ships'][ship] if int(code) in b['ammo']]
                self.assertEqual(set(geometry['origins']),{str(256*i) for i in range(battery['mounts'])})
                self.assertGreater(geometry['shots'],0)
                self.assertGreater(geometry['barrel_m'],0)
                for distance,height in geometry['origins'].values():
                    self.assertGreater(height,0)
                    self.assertLess(abs(distance),500)
        self.assertEqual(GameVisibility(ROOT,'13699633',4171219760).mounts,{})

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
        self.assertAlmostEqual(result['clearance_m'], 221.533102059, places=6)
        # Reproduce the old physical-height clearance on these same patches.
        table = ROOT/'assets/ballistics/13699633/4172268336.json'
        sight.heights = json.loads(table.read_bytes())['heightsM']
        physical = sight.review(world, (-6.469762161787848, -3.5387563070858086),
                                (-18.45982446343543, -12.983671858347744), end_m=1.44)
        self.assertAlmostEqual(physical['clearance_m'], 291.806824628, places=6)

    def test_faroe_main_battery_scene_contacts(self):
        # Latouche HE, Faroe. Native terminal events: 4/8 hit the ridge
        # on frame 571 and 12/12 on frame 685. Test central rays, not RNG.
        world = SimpleNamespace(map_name='54_FAROE',map_width_km=48.,map_height_km=48.)
        rays = [
            ((5.28696579,-7.85092804),(-.22888338,-1.33165147),11.212875,8.05),
            ((3.17249290,-6.01555847),(-7.47685604,10.12334835),11.493021,33.38),
        ]
        sight = GameVisibility(ROOT,'13699633',4149199696)
        old = GameVisibility(ROOT,'13699633',4149199696)
        old.heights = json.loads((ROOT/'assets/ballistics/13699633/4149199696.json').read_bytes())['heightsM']
        for a,b,h,previous in rays:
            self.assertAlmostEqual(old.review(world,a,b,start_m=19.725,end_m=h)['clearance_m'],previous,delta=.02)
            self.assertFalse(sight.review(world,a,b,start_m=19.725,end_m=h)['clear'])
        self.assertLess(sight.review(world,*rays[1][:2],end_m=rays[1][2])['clearance_m'],-500)
        # Actual clearance can be recovered by a different valid height on
        # the near ridge. No target-level or coordinate-based blacklist.
        self.assertTrue(sight.review(world,*rays[0][:2],start_m=19.725,end_m=28.)['clear'])

    def test_preserve_near_calibration_and_endpoints(self):
        for name,ammo in [('main-ap-arcs',4171219760),('4149199696',4149199696)]:
            sight = GameVisibility(ROOT,'13699633',ammo)
            raw = json.loads((ROOT/'assets/ballistics/13699633'/f'{name}.json').read_bytes())
            for d,row,r in zip(sight.ranges,sight.heights,raw['heightsM']):
                self.assertEqual((row[0],row[-1]),(r[0],r[-1]))
                if d<=6 and name=='main-ap-arcs':
                    self.assertEqual(row,r)
                if d>=16:
                    self.assertLess(max(row),max(r))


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
