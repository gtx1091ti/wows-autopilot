"""Check terminal lifecycle on recorded poses; not a counterfactual route trial."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
from dataclasses import replace
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters
from wows_autopilot.route_trial import RouteTrial
from wows_autopilot.navigation_receipts import receipt_programs
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.path_following import MetricRoute


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('path',type=Path);ap.add_argument('--journal',type=Path,required=True)
    ap.add_argument('--candidate',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    records=[json.loads(l) for l in args.path.read_text(encoding='utf8').splitlines()];samples=[r for r in records if r['kind']=='sample']
    _,receipts=receipt_programs(records);by_sequence={r['sequence']:r for r in samples};first=samples[0]['sequence'];last=samples[-1]['sequence']
    candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    folder=args.path.parent;design=json.loads((folder/'validation-design.json').read_text(encoding='utf8'))
    p=motion_parameters(json.loads((folder/'source-snapshot/output/live-motion-profile.json').read_text(encoding='utf8')),candidate)
    k=candidate['parameters']
    catalogs=list((folder/'source-snapshot/output').glob('navigation-route-catalog*/'+design['map']+'.json'))
    if len(catalogs)!=1:raise ValueError('one frozen route catalog required')
    trial=RouteTrial(p,k,ROOT,catalogs[0],design['route'],gear=design['gear'],distance_km=design['distance_cap_km'],
                     narrow_proxy=design.get('narrow_proxy',False),transit_gear=design.get('transit_gear'),smooth_reference=design.get('smooth_reference',False))
    recorded_binding=next(r['binding'] for r in records if r['kind']=='route_bound')
    builder=WorldBuilder(static_maps=load_default_static_maps());result=None;terminal_started=False;observations=[]
    with args.journal.open(encoding='utf8') as stream:
        for line in stream:
            f=json.loads(line)
            if f['sequence']<first:continue
            if f['sequence']>last:break
            r=by_sequence.get(f['sequence'])
            if r is None:continue
            world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc));own=next(s for s in world.ships if s.own)
            control=r.get('heading_control') or {}
            if trial.planner is None:trial.update(world,own,frame=f)
            elif terminal_started or r['speed_knots']<1 and control.get('stopping'):
                if not terminal_started:
                    terminal_started=True;trial.planner.stopping=True;trial.planner.progress=control['progress_km']
                    trial.route=MetricRoute(np.array(recorded_binding['route_centered_km']));trial.planner.route=trial.route
                    trial.last_progress=control['progress_km'];trial.last_progress_time=world.game_clock
                phase,desired,review=trial.update(world,own,frame=f)
                observations.append({'elapsed':r['elapsed'],'hud_speed':world.speed_knots,
                                     'native_speed':review.get('native_speed_knots'),'stop_confirmed':review.get('stop_evidence_confirmed'),
                                     'proposed_rudder':desired.rudder,'recorded_proposed_rudder':r['desired']['rudder']})
                if trial.done:result={'elapsed':r['elapsed'],'phase':phase,'result':trial.results[-1]};break
            else:trial.observe(world,own)
            for receipt in receipts:
                if receipt['source_sequence']==r['sequence']:trial.note_control(receipt['at'],receipt['controls'])
            trial.events.clear()
    report={'scope':'Terminal stop/completion replay only. Recorded route progress and braking state restored; no counterfactual whole-route success claimed.',
            'source':str(args.path),'completion':result,'observations':observations,'native_inputs':0}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))


if __name__=='__main__':main()
