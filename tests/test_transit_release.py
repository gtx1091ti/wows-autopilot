"""Replay-bound half-helm releases. No game, service, or input backend."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.fleet_motion import resolve, effective_config, fleet_model, replay_motion_model, hull_capsule
from wows_autopilot.motion_observer import MotionSample, align_yaw_rate

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'tests/fixtures/turn-20-sleeping-giant.json'


class TransitReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case=json.loads(SOURCE.read_text())
        r=cls.case['recipe']
        cls.original=replay_motion_model(r)
        base=resolve(r['ship_parameter_id'],r['equipment'],hull=r['hull'],engine=r['engine'])
        config=effective_config(base,r['mobility'])
        cls.active,cls.bundle=fleet_model(config)
        cls.old=fleet_model(config,legacy_turn_loss=True)[1]

    def test_new_yaw_estimate_uses_one_confirmed_step_only(self):
        def sample(f):
            return MotionSample('session',1,f['seq'],f['seq']*.5,MotionState(**f['initial']),Controls(**f['current']))
        a,b=map(sample,self.case['frames'][:2])
        observed=align_yaw_rate(a,b,self.active)
        calc=self.active.advance(a.state,a.controls,.5)
        self.assertAlmostEqual(observed.state.yaw_rate_deg_s,(b.state.yaw_rate_deg_s+calc.yaw_rate_deg_s)/2)
        self.assertEqual(replace(observed.state,yaw_rate_deg_s=b.state.yaw_rate_deg_s),b.state)
        for other in (replace(b,session='other'),replace(b,battle_serial=2),replace(b,sequence=105),
                      replace(b,state=replace(b.state,obstructed=True)),replace(b,state=replace(b.state,speed_knots=-5.))):
            self.assertIs(align_yaw_rate(a,other,self.active),other)

    @unittest.skipUnless(shutil.which('node'),'requires node')
    def test_current_and_archived_helm_model_keep_an_executable_rudder_release(self):
        r=self.case['recipe']
        self.assertEqual(self.old['identity']['candidate_sha256'],r['candidate_sha256'])
        self.assertNotEqual(self.bundle['identity']['candidate_sha256'],r['candidate_sha256'])
        script="""
const fs=require('fs');
const a=JSON.parse(fs.readFileSync(0,'utf8'));
const {createDynamics}=require('./wows_autopilot/shared_motion');
const {TerrainField}=require('./wows_autopilot/terrain_field');
const {selectPlatformControl,releaseReserve}=require('./wows_autopilot/platform_safety');
const field=new TerrainField('./output/map-distance-fields/packed',
  require('./output/wp-reports/WP14-packed-fields.json')[a.map],a.hull);
const report=a.models.map(bundle=>{
  const m=createDynamics(bundle);
  return a.frames.map(row=>{
    const ctx={...row,forwardTransit:true,terrainField:field,width:field.width,height:field.height,
      fieldBufferKm:.061,ownHull:a.hull,independent_helm:true,existingHazards:[],tracks:[],contacts:[],
      obstacles:[],jammed_axes:[],safeSpeed:row.initial.speed_knots};
    for(const patch of [{forwardTransit:false},{tracks:[{}]},{pending_axes:[{}]},{jammed_axes:['rudder']}]){
      if(releaseReserve(m,{...ctx,...patch},row.order))throw Error('release preempted another owner');
    }
    return {recorded:selectPlatformControl(m,ctx,row.order),
      recovery:selectPlatformControl(m,ctx,{telegraph:4,rudder:-2})}
  })
});
console.log(JSON.stringify(report));
"""
        axis,beam=hull_capsule(r['ship_parameter_id'])
        payload=dict(self.case,hull=dict(axis=axis,beam=beam),models=[self.old,self.bundle])
        results=json.loads(subprocess.check_output(['node','-e',script],cwd=ROOT,input=json.dumps(payload).encode()))
        for f99,f100,f104,f108 in results:
            for early in (f99['recorded'],f100['recorded']):
                self.assertEqual(early['selectionReason'],'preserve_rudder_release')
                self.assertEqual(early['selected'],dict(telegraph=4,rudder=1))
                self.assertLess(early['releaseReserve']['unwindKm'],.061)
                self.assertGreater(early['releaseReserve']['neutralKm'],.061)
            self.assertEqual(f104['recorded']['selected'],dict(telegraph=3,rudder=2))
            # Replanned full-speed turn, as opposed to the recorded 3/4, neutral order.
            recovery=f104['recovery']
            self.assertEqual(recovery['selectionReason'],'recover_helm_with_independent_throttle')
            self.assertEqual(recovery['selected'],dict(telegraph=3,rudder=2))
            self.assertTrue(all(x['minimumKm']>=.061 for x in recovery['releaseReserve']['checks']))
            self.assertNotEqual(f108['recovery'].get('selectionReason'),'recover_helm_with_independent_throttle')
