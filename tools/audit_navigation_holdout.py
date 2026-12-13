"""Check a completed run against frozen forecast bounds and normal-stop rules."""
import argparse,json,hashlib
from pathlib import Path


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('log',type=Path)
    ap.add_argument('--forecast',type=Path,required=True);ap.add_argument('--envelope',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True);ap.add_argument('--forecast-only',action='store_true');args=ap.parse_args()
    records=[json.loads(l) for l in args.log.read_text(encoding='utf8').splitlines()]
    forecast=json.loads(args.forecast.read_text(encoding='utf8'));envelope=json.loads(args.envelope.read_text(encoding='utf8'))
    if forecast['physics_signature']!=envelope['physics_signature'] or forecast['model_code_sha256']!=envelope['model_code_sha256']:
        raise ValueError('forecast/envelope model mismatch')
    run=next(r for r in forecast['runs'] if Path(r['source']).resolve()==args.log.resolve())
    if run['sha256']!=hashlib.sha256(args.log.read_bytes()).hexdigest():raise ValueError('forecast/log source mismatch')
    fields={'longitudinal_km':('longitudinal_m',.001),'lateral_km':('lateral_m',.001),'heading_deg':('heading_deg',1),'speed_knots':('speed_knots',1)}
    checks=[]
    for row in envelope['bounds']:
        h=row['horizon_seconds'];observed=run['windows'][str(int(h))]['sampled_excursion_max']
        for key,(source,scale) in fields.items():
            limit=row['error_bounds'][key];value=observed[source]*scale
            checks.append({'horizon_s':h,'quantity':key,'observed_max':value,'frozen_bound':limit,'inside':value<=limit})
    samples=[r for r in records if r['kind']=='sample'];braking=[r for r in samples if (r.get('heading_control') or {}).get('stopping')]
    if not braking and not args.forecast_only:raise ValueError('recorded normal braking phase required')
    began=braking[0] if braking else None
    post=[r for r in records if began and r['kind']=='input' and r['game_clock']>=began['game_clock']]
    forward_after_brake=[r['sequence'] for r in post if r['key'].lower()=='w']
    requests=[r['sequence'] for r in samples if began and r['game_clock']>=began['game_clock'] and r['desired']['telegraph']>0]
    observed_range=run['observed_speed_range_knots'];supported_range=envelope['supported_speed_range_knots']
    speed_covered=supported_range[0]<=observed_range[0]<=observed_range[1]<=supported_range[1]
    gears_covered=set(run['observed_telegraph_states']).issubset(envelope['supported_telegraph_states'])
    report={'source':str(args.log),'source_sha256':run['sha256'],'envelope_sha256':hashlib.sha256(args.envelope.read_bytes()).hexdigest(),
            'forecast_checks':checks,'all_sampled_excursions_within_frozen_bounds':all(c['inside'] for c in checks),
            'all_observed_states_within_validated_scope':speed_covered and gears_covered,
            'observed_speed_range_knots':observed_range,'supported_speed_range_knots':supported_range,
            'normal_braking_audited':began is not None,'normal_braking_start_elapsed':began['elapsed'] if began else None,'forward_inputs_after_braking':forward_after_brake,
            'positive_throttle_requests_after_braking':requests,'native_inputs':0,
            'scope':'Recorded control sequence and sampled-frame forecast errors; not a guarantee over unseen controls, speeds, ships or between observations.'}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in report.items() if k!='forecast_checks'},indent=2))


if __name__=='__main__':main()
