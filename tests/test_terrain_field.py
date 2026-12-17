"""Verify hashes, non-degrading recovery, midships coverage, local edge scope and cross-language parity."""
from dataclasses import replace
from datetime import datetime,timezone
from wows_autopilot.observation_expiry import ObservationExpired
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
import numpy as np
from wows_autopilot.island_training_binding import bind_island_navigation
from wows_autopilot.land_distance import LandDistance
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.terrain_field import TerrainBinding,ShoreEdges,OccupiedShore,capsule_clearance,export_worker_field
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.field_guard import assess_field_branches
ROOT=Path(__file__).resolve().parents[1]
STAGE_ROOT=Path(__import__('wows_autopilot').__file__).resolve().parents[1]
class TerrainFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder=ROOT/'evidence/telemetry/trials/wp6-s2-shards-20261207T064810Z'
        with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as f:cls.frame=json.loads(next(f))
        f=cls.frame;utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
        cls.world=WorldBuilder(static_maps=load_default_static_maps()).build(f,utc)
        cls.env,_=bind_island_navigation(ROOT,cls.world,f)
        cls.manifest=json.loads((ROOT/'output/wp-reports/C1-field-cache-bindings.json').read_bytes())
    def observe(self,b,frame=None,manifest=None):
        return b.observe(ROOT,self.world,self.frame if frame is None else frame,self.env['report'],self.env['public_map'],
                         self.manifest if manifest is None else manifest)
    def test_kernel_warmup_cannot_bind_a_map_and_matches_the_frozen_mask(self):
        from wows_autopilot.alpha_capsule import warm_readonly_kernel, _gap
        b=TerrainBinding()
        warm_readonly_kernel()
        compiled=set(_gap.signatures)
        self.assertTrue(compiled)
        self.assertEqual(b.source,'unbound')
        self.assertIsNone(b.field_id)
        self.assertEqual(self.observe(b,manifest=[]),'unavailable')
        self.assertEqual(self.observe(b),'field')
        self.assertFalse(b.mask.flags.writeable)
        self.assertEqual(set(_gap.signatures),compiled)

    def test_missing_digest_or_changed_session_never_enables_an_approximate_route(self):
        b=TerrainBinding()
        self.assertEqual(self.observe(b,manifest=[]),'unavailable')
        self.assertIsNone(b.field)
        self.assertEqual(self.observe(b),'field')
        identity,geometry=b.identity,b.field
        self.assertEqual(self.observe(b,dict(self.frame,session='another')),'unavailable')
        self.assertFalse(b.match_worker(dict(source='field',sequence=b.last_seq,field_id=b.field_id),b.last_seq))
        self.assertEqual(self.observe(b),'field')
        self.assertEqual(b.identity,identity)
        self.assertIs(b.field,geometry)

    def test_late_or_old_frames_do_not_change_the_verified_field(self):
        b=TerrainBinding()
        self.assertEqual(self.observe(b),'field')
        before=(b.last_seq,b.field_id,b.identity)
        for stale in [replace(self.world,age_seconds=.795),replace(self.world,age_seconds=-.001),
                      replace(self.world,sequence=self.world.sequence-1)]:
            with self.assertRaises(ObservationExpired):b.recheck(stale,self.frame)
            with self.assertRaises(ObservationExpired):
                b.observe(ROOT,stale,self.frame,self.env['report'],self.env['public_map'],self.manifest)
            self.assertEqual((b.last_seq,b.field_id,b.identity),before)
            self.assertEqual(b.source,'field')
        self.assertEqual(self.observe(b),'field')

    def test_verified_js_field_survives_a_bad_frame_without_reverting_to_circles(self):
        b=TerrainBinding();self.assertEqual(self.observe(b),'field')
        with TemporaryDirectory() as folder:
            descriptor=dict(source='field',**export_worker_field(folder,b))
            script=(
                "const {BattleTerrainBinding}=require('./wows_autopilot/terrain_field.js');"
                "const assert=require('node:assert/strict');"
                "const {dir,b}=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                "const a=new BattleTerrainBinding();"
                "assert.throws(()=>a.observe(dir,'rio',408,{source:'proxy'}));"
                "assert.equal(a.observe(dir,'rio',410,b),'field');const actual=a.field;"
                "for(const [n,x] of [[411,null],[409,b],[412,{...b,sha256:'0'.repeat(64)}]])"
                "{assert.throws(()=>a.observe(dir,'rio',n,x));assert.equal(a.field,actual);}"
                "assert.equal(a.observe(dir,'rio',413,b),'field');assert.equal(a.field,actual);"
                "assert.equal(a.receipt().sequence,413);"
            )
            subprocess.run(['node','-e',script],input=json.dumps(dict(dir=folder,b=descriptor)),
                           cwd=STAGE_ROOT,text=True,capture_output=True,check=True)
    def test_verified_worker_and_python_sweeps_match_on_real_map(self):
        b=TerrainBinding();self.assertEqual(self.observe(b),'field')
        p=np.array([[0.,0.,359.],[.02,.05,1.],[3.,-4.,130.],[20.99,20.99,15.]])
        expected=capsule_clearance(b.field,p)
        with TemporaryDirectory() as tmp:
            descriptor=export_worker_field(tmp,b)
            script="const {TerrainField}=require('./wows_autopilot/terrain_field.js');const a=JSON.parse(require('fs').readFileSync(0,'utf8'));console.log(JSON.stringify(new TerrainField(a.dir,a.d).capsule(a.p)));"
            def run():
                return subprocess.run(['node','-e',script],input=json.dumps(dict(dir=tmp,d=descriptor,p=p.tolist())),
                                      cwd=STAGE_ROOT,text=True,capture_output=True)
            proc=run();self.assertEqual(proc.returncode,0,proc.stderr)
            np.testing.assert_allclose(json.loads(proc.stdout),expected,atol=2e-6,rtol=0)
            packed=Path(tmp)/(descriptor['sha256']+'.bin')
            with packed.open('r+b') as f:f.write(b'0000')
            self.assertNotEqual(run().returncode,0)
    def test_wrong_worker_result_cannot_authorize_this_or_the_next_frame(self):
        b=TerrainBinding();self.assertEqual(self.observe(b),'field')
        seq=self.world.sequence
        self.assertTrue(b.match_worker(dict(sequence=seq,field_id=b.field_id,source='field'),seq))
        self.assertFalse(b.match_worker(dict(sequence=seq-1,field_id=b.field_id,source='field'),seq))
        self.assertFalse(b.match_worker(dict(sequence=seq,source='proxy'),seq))
        self.assertFalse(b.match_worker(dict(sequence=seq,source='field'),seq))
        self.assertEqual(self.observe(b),'field')
        self.assertTrue(b.match_worker(dict(sequence=seq,field_id=b.field_id,source='field'),seq))
    def test_same_island_protrusion_is_a_new_boundary(self):
        mask=np.zeros((100,100),bool);mask[:45,10:90]=True;mask[45:55,65:68]=True
        r=dict(x=0.,y=0.,width=1.,height=1.)
        f=LandDistance(mask,r,10.,10.)
        b=TerrainBinding(source='field',field=f,edges=ShoreEdges(mask,r,10.,10.),field_id='fixture')
        start=(-2.,.35,90.);occupied=OccupiedShore(b,start)
        first=occupied.intersections(b,[start])
        self.assertTrue(first['inherited']);self.assertEqual(first['new'],[])
        poses=[(x,.35,90.) for x in np.arange(-2.,1.65,.05)]
        along=occupied.intersections(b,poses)
        self.assertTrue(along['new']);self.assertEqual(first['initial'],along['initial'])

    def test_open_water_obstruction_grants_no_later_shore_exemption(self):
        rect=dict(x=0.,y=0.,width=1.,height=1.)
        mask=np.zeros((100,100),bool);mask[:12,:]=True
        b=TerrainBinding(source='field',field=LandDistance(mask,rect,10.,10.),
                         edges=ShoreEdges(mask,rect,10.,10.),field_id='fixture')
        b.contact((0,0,0),1,obstructed=True,confirmed=False)
        self.assertEqual(b.occupied.initial,frozenset())
        b.contact((0,0,0),1.5,obstructed=False,confirmed=False)
        self.assertIsNone(b.occupied)
        b.reject('fixture')
        self.assertFalse(b.match_worker(dict(source='proxy',sequence=2),3))
        self.assertFalse(b.match_worker(dict(source='proxy',sequence=3),3))
    def test_midships_one_pixel_is_detected_between_clear_tips(self):
        r=dict(x=0.,y=0.,width=1.,height=1.)
        m=np.zeros((100,100),bool);m[50,50]=True
        f=LandDistance(m,r,4.,4.)
        self.assertGreater(min(f.tips(.02,-.02,90.).values()),.15)
        self.assertLess(capsule_clearance(f,[[.02,-.02,90.]])[0],0.)

    def test_source_oracle_measures_edge_gap_and_bounds_interframe_crossing(self):
        from tools.alpha_hull_oracle import SourceHullOracle
        rect=dict(x=0.,y=0.,width=1.,height=1.)
        mask=np.zeros((100,100),bool)
        mask[50,50]=True  # east [0,.04], north [-.04,0]
        binding=TerrainBinding(field=LandDistance(mask,rect,4.,4.),edges=ShoreEdges(mask,rect,4.,4.))
        oracle=SourceHullOracle(binding,mask,rect)
        self.assertAlmostEqual(oracle.gap(.02,.4,0),.4-.28205)
        self.assertLess(oracle.gap(-.1,-.02,90),0)
        self.assertLess(oracle.gap(.02,-.02,0),0)
        self.assertAlmostEqual(oracle.gap(1.8,1.,90),.2-.28205)
        start=(-.4,-.02,359.);end=(.4,-.02,1.)
        gaps=[oracle.gap(*p) for p in (start,end)]
        self.assertGreater(min(gaps),0)
        self.assertLess(oracle.swept_lower_bound(start,end,*gaps),0)
        self.assertAlmostEqual(oracle.swept_lower_bound((0,0,359),(0,0,1),.5,.5),
                               .5-(.28205-.0336)*np.pi/180)

    def test_new_field_danger_supersedes_clear_proxy_and_preserves_ship_veto(self):
        rect=dict(x=0.,y=0.,width=1.,height=1.)
        mask=np.zeros((100,100),bool);mask[50,50]=True
        b=TerrainBinding(source='field',field=LandDistance(mask,rect,4.,4.),field_id='fixture')
        pose=dict(x=2.02,north=1.98,heading_degrees=90.)
        result=dict(hazards=[],trajectories=[dict(mode='nominal',points=[pose,pose],
             metrics=dict(map_clearance_km=1.5),hazards=[dict(kind='visible_ship_path')])])
        assess_field_branches(result,dict(widthKm=4.,heightKm=4.),b)
        self.assertEqual({h['kind'] for h in result['hazards']},{'public_obstacle','visible_ship_path'})
        self.assertEqual(result['trajectories'][0]['terrain_sources']['proxy_minimum_km'],1.5)
