from dataclasses import asdict
import unittest
import json
import subprocess
from datetime import datetime,timezone
from pathlib import Path

from wows_autopilot.control_rollout import Controls
from wows_autopilot.platform_fallback import select_platform_fallback,authorize_ranked_terrain_choice


def proof(ctrl,clearance,hazards):
    return dict(allowed=not hazards,source_sequence=17,desired_controls=asdict(ctrl),reachable_controls=asdict(ctrl),
                observed_motion=dict(speed_knots=25,obstructed=False),hazards=[dict(kind=h) for h in hazards],
                proposed_key='s',trajectories=[dict(mode='ack_paced_convergence',
                    points=[dict(x=0.,north=0.)],metrics=dict(map_clearance_km=clearance))])


class PlatformFallbackTests(unittest.TestCase):
    def test_real_199_and_predicted_collision_via_current_javascript_and_final_guard(self):
        from wows_autopilot.motion_runtime import load_shared_motion
        from wows_autopilot.motion_observer import MotionObserver
        from wows_autopilot.navigation_validation import steering_context,validate_navigation
        from wows_autopilot.static_map_dimensions import load_default_static_maps
        from wows_autopilot.world_state import WorldBuilder
        root=Path(__file__).resolve().parents[1]
        folder=root/'evidence/telemetry/trials/island-terrain-trial-20261207T010134Z'
        arena=json.loads((folder/'actual-map.json').read_bytes())['public_map']
        model,bundle=load_shared_motion(root)
        observer=MotionObserver(model.parameters,48,48,allow_moving_start=True,dynamics=model)
        builder=WorldBuilder(static_maps=load_default_static_maps())
        with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as stream:
            for f in map(json.loads,stream):
                w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc));s,_=observer.update(w)
                if w.sequence==199:break
        script="""const r=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const model=require('./wows_autopilot/shared_motion.js').createDynamics(r.bundle);
        console.log(JSON.stringify(require('./wows_autopilot/platform_safety.js').selectPlatformControl(model,r.ctx,{telegraph:3,rudder:-2})));"""
        for extra,expected in [(0.,'buffer_degraded'),(.25,'collision_predicted')]:
            geometry=dict(arena,obstacles=[dict(c,radiusKm=c['radiusKm']+extra) for c in arena['obstacles']])
            ctx=steering_context(w,f,s,model.parameters,geometry,[],w.game_clock)
            cert=json.loads(subprocess.run(['node','-e',script],cwd=root,text=True,capture_output=True,check=True,
                input=json.dumps(dict(bundle=bundle,ctx=ctx))).stdout)
            self.assertEqual(cert['state'],expected)
            self.assertEqual(cert['selected'],{'telegraph':4,'rudder':-2})
            check=validate_navigation(w,f,s,Controls(**cert['selected']),model.parameters,geometry,[],w.game_clock,dynamics=model)
            self.assertFalse(check['allowed'])
            final=authorize_ranked_terrain_choice(check,dict(cert,sourceSequence=w.sequence))
            self.assertTrue(final['allowed'])
            self.assertEqual(final['collision_alert'],extra>0)
            self.assertAlmostEqual(cert['worstClearanceKm'],final['ranked_terrain_clearance_km'],places=9)
    def test_least_penetration_and_nonterrain_veto(self):
        order=Controls(3,-2);current=Controls(4,-2)
        def check(ctrl):
            if ctrl==Controls(2,0):return proof(ctrl,.5,['public_obstacle','observed_torpedo_path'])
            return proof(ctrl,-.01 if ctrl==order else -.2,['public_obstacle'])
        choice,checked,audit=select_platform_fallback(current,order,proof(order,.7,[]),check)
        self.assertEqual(choice,order);self.assertEqual(audit['state'],'collision_predicted')
        cert=dict(state=audit['state'],eligible=0,evaluated=25,sourceSequence=17,selected=asdict(choice))
        accepted=authorize_ranked_terrain_choice(checked,cert)
        self.assertTrue(accepted['allowed'] and accepted['collision_alert'])
        self.assertFalse(accepted['normal_envelope_allowed'])
        self.assertFalse(authorize_ranked_terrain_choice(check(Controls(2,0)),dict(cert,selected=asdict(Controls(2,0))))['allowed'])
        self.assertFalse(authorize_ranked_terrain_choice(checked,dict(cert,sourceSequence=16))['allowed'])
        self.assertFalse(authorize_ranked_terrain_choice(checked,dict(cert,state='buffer_degraded'))['allowed'])
        self.assertFalse(authorize_ranked_terrain_choice(checked,cert,shore_release=True)['allowed'])

    def test_all_forbidden_by_ship_never_get_degraded(self):
        c=Controls(2,-2)
        choice,_,audit=select_platform_fallback(c,c,proof(c,2,[]),lambda k:proof(k,2,['visible_ship_path']))
        self.assertIsNone(choice);self.assertEqual(audit['state'],'no_validated_substitute')
