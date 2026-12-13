"""Bind empirically revalidated stopping reserves to a motion model revision."""
import argparse,hashlib,json,math,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_envelope import physics_signature,model_source_hashes


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('reviews',type=Path,nargs='+')
    ap.add_argument('--candidate',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    candidate=json.loads(args.candidate.read_text(encoding='utf8'));reports=[json.loads(p.read_text(encoding='utf8')) for p in args.reviews]
    identity=physics_signature(candidate);code=model_source_hashes();bounds=[];previous=0.
    for report in reports:
        if report['physics_signature']!=identity or report['model_code_sha256']!=code:raise ValueError('stopping report/model mismatch')
        if hashlib.sha256(Path(report['source']).read_bytes()).hexdigest()!=report['source_sha256']:raise ValueError('stopping source changed')
    for ceiling in (18.,32.):
        supported=[r for r in reports if previous<r['brake_start']['speed_knots']<=ceiling]
        if not supported:raise ValueError('stopping speed regime lacks evidence')
        worst=max(r['recorded_controls_stop_prediction_error_m'] for r in supported)
        reserve=math.ceil(worst*1.25/5)*.005
        if bounds:reserve=max(reserve,bounds[-1]['error_bound_km'])
        bounds.append({'up_to_speed_knots':ceiling,'error_bound_km':reserve,'observed_maximum_error_m':worst,'cases':len(supported)})
        previous=ceiling
    candidate['control_validation']={'physics_signature':identity,'model_code_sha256':code,'supported_brake_gears':[0],
        'stopping_position_bounds':bounds,'empirical_margin_factor':1.25,
        'source_reviews':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in args.reviews],
        'scope':'Empirical STOP-command stopping error; unseen regimes and reverse braking remain unverified.'}
    candidate['revision']='controlled-motion-candidate-v8'
    candidate['derived_from']={'path':str(args.candidate),'sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest()}
    candidate['change']='Preserve requested half-turn direction and unwrapped observed heading error; physical parameters unchanged.'
    candidate['runtime_deployed']=False
    args.output.write_text(json.dumps(candidate,indent=2),encoding='utf8')
    print(json.dumps({'output':str(args.output),'stopping_bounds':bounds,'physics_signature':identity}))


if __name__=='__main__':main()
