"""Summarize empirical prediction error separately from tactical allowances."""
import argparse,hashlib,json
from pathlib import Path


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('reviews',type=Path,nargs='+');ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--margin-factor',type=float,default=1.25);args=ap.parse_args()
    if not 1<=args.margin_factor<=2:raise ValueError('explicit bounded empirical margin required')
    reviews=[json.loads(p.read_text(encoding='utf8')) for p in args.reviews]
    identity=reviews[0]['candidate_sha256'];code=reviews[0]['model_code_sha256'];profile=reviews[0]['motion_profile_sha256']
    if any(r['candidate_sha256']!=identity or r['model_code_sha256']!=code or r['motion_profile_sha256']!=profile for r in reviews):
        raise ValueError('one exact model/profile revision per envelope')
    horizons=sorted({float(h) for r in reviews for run in r['runs'] for h in run['windows']});envelope=[];previous={}
    fields={'longitudinal_km':('longitudinal_m',.001),'lateral_km':('lateral_m',.001),'heading_deg':('heading_deg',1),'speed_knots':('speed_knots',1)}
    for h in horizons:
        rows=[run['windows'][str(int(h))] for r in reviews for run in r['runs'] if str(int(h)) in run['windows']]
        values={key:max(previous.get(key,0),max(row['sampled_excursion_max'][source]*scale for row in rows)*args.margin_factor) for key,(source,scale) in fields.items()}
        envelope.append({'horizon_seconds':h,'error_bounds':values,'windows':sum(r['windows'] for r in rows)});previous=values
    speeds=[v for r in reviews for run in r['runs'] for v in run['observed_speed_range_knots']]
    import math
    result={'candidate_sha256':identity,'physics_signature':reviews[0]['physics_signature'],'model_code_sha256':code,'motion_profile_sha256':profile,'empirical_margin_factor':args.margin_factor,
            'observed_speed_range_knots':[min(speeds),max(speeds)],
            'supported_speed_range_knots':[math.floor(min(speeds)*2)/2,math.ceil(max(speeds)*2)/2],
            'supported_telegraph_states':sorted({g for r in reviews for run in r['runs'] for g in run['observed_telegraph_states']}),
            'bounds':envelope,'tactical_allowances':None,'runtime_deployed':False,'universal_guarantee':False,
            'bound_basis':'maximum excursion at all recorded frames in each forecast window',
            'source_reviews':[{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in args.reviews],
            'validation_sources':[run['source'] for r in reviews for run in r['runs']],
            'limitations':['Observed maxima plus an explicit margin are empirical bounds, not a proof over unseen states.',
                          'Scenario/regime coverage and tactical allowances must be checked separately before live use.',
                          'Arrival-time uncertainty is not inferred from fixed-horizon position errors.'],
            'native_inputs':0}
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8');print(json.dumps({'bounds':envelope,'tactical_allowances':None,'runtime_deployed':False},indent=2))


if __name__=='__main__':main()
