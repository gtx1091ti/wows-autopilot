"""Replay S3's observed near-shore slip, with explicitly hypothetical acknowledged gear changes."""
from dataclasses import asdict,replace
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import Controls
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.shore_escape import ShoreEscape

def run():
    folder=ROOT/'evidence/telemetry/trials/wp6-s3-shards-20261207T070622Z'
    arena=json.loads((folder/'actual-map.json').read_bytes())['public_map'];model,_=load_shared_motion(ROOT)
    observer=MotionObserver(model.parameters,42,42,allow_moving_start=True,dynamics=model)
    builder=WorldBuilder(static_maps=load_default_static_maps());selector=ShoreEscape()
    output=[];applied=None;pending=None;feedback=ControlFeedback(replan_missed_input=True)
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
        for frame in map(json.loads,fp):
            seq=frame['sequence']
            if seq>700:break
            w=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
            state,observed=observer.update(w)
            if seq<692:continue
            if applied is None:applied=observed
            if pending:
                applied=after_key(applied,pending);pending=None
            w=replace(w,telegraph=applied.telegraph,rudder_command=applied.rudder)
            feedback.acknowledge(applied,seq,w.game_clock);proofs={}
            def check(c):
                proof=validate_navigation(w,frame,state,c,model.parameters,arena,[],w.game_clock,dynamics=model,confirmed_contact=True)
                proofs[c]=proof;return proof
            desired,audit=selector.choose(w.game_clock,applied,check)
            proof=proofs.get(desired) or check(desired)
            if proof['allowed']:
                pending=feedback.next_key(applied,desired,seq,w.game_clock)
            output.append(dict(seq=seq,observed=asdict(observed),assumed=asdict(applied),desired=asdict(desired),
                observed_speed_hud=w.speed_knots,fitted_speed_kn=state.speed_knots,guard_speed_kn=proof['observed_motion']['speed_knots'],
                measured_slip_deg=proof['observed_motion']['course_slip_deg'],reason=audit['reason'],
                allowed=proof['allowed'],candidate_checks=audit['trials'],key=pending,
                comparisons=proof.get('shore_relief'),hazards=proof['hazards']))
    (ROOT/'output/wp-reports/WP6-S3-passive-replay.json').write_text(json.dumps(output,indent=2))
    for r in output:print(r['seq'],r['reason'],r['desired'],r['allowed'],r['key'],round(r['guard_speed_kn'],2))

if __name__=='__main__':run()
