"""Replay recorded heading trials and plot target, heading and physical rudder."""
import argparse
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def analyze(path):
    rows=[json.loads(line) for line in path.read_text(encoding='utf8').splitlines()]
    samples=[r for r in rows if r['kind']=='sample']
    def identity(r):return r.get('request_id',r['case'])
    superseded={identity(r) for r in rows if r['kind']=='heading_goal_superseded'}
    starts=[r for r in rows if r['kind']=='heading_goal_started' and identity(r) not in superseded]
    completed={identity(r):r for r in rows if r['kind']=='heading_goal_completed'}
    program=next(r['program_name'] for r in rows if r['kind']=='started')
    expected={'heading_capture_v1':3,'heading_quick_v1':3,'heading_retarget_v1':3,'heading_envelope_v1':3}.get(program)
    results=[];segments=[]
    for start in starts:
        end=completed.get(identity(start))
        if end is None:
            results.append({'case':start['case'],'complete':False});continue
        segment=[r for r in samples if start['game_clock']<=r['game_clock']<=start['game_clock']+end['duration_s']+.01]
        t=np.array([r['game_clock']-start['game_clock'] for r in segment])
        raw=np.radians([start['start_heading_deg']]+[r['heading_degrees'] for r in segment])
        heading=np.degrees(np.unwrap(raw))[1:]-start['start_heading_deg']
        centers=[r for r in segment if r['phase']=='heading_center']
        last_heading=segment[-1]['heading_degrees'];first_center=centers[0] if centers else None
        settled=[r for r in segment if r['phase']=='heading_settled']
        result={**end,'complete':True,'initial_speed_knots':segment[0]['speed_knots'],
                'minimum_speed_knots':min(r['speed_knots'] for r in segment),
                'trim_used':any(r['phase']=='heading_trim' for r in segment),
                'time_first_within_one_degree_s':next((float(s) for s,h in zip(t,heading) if abs(h-start['delta_deg'])<=1.),None),
                'accepted_at_observed_tolerance':abs(end['final_error_deg'])<=1 and end['peak_overshoot_deg']<=2,
                'first_center_forecast_remaining_deg':first_center['heading_control']['neutral_prediction']['turn_deg'] if first_center else None,
                'first_center_remaining_error_deg':first_center['heading_control']['error_deg'] if first_center else None,
                'steady_heading_observations':len(settled)}
        results.append(result);segments.append((start,result,t,heading,segment))
    return {'source':str(path),'cases':results,'expected_cases':expected,
            'all_requested_cases_passed':expected is not None and len(results)==expected and all(r.get('accepted_at_observed_tolerance',False) for r in results),
            'all_started_cases_completed':bool(starts) and len(completed)==len(starts),
            'scope':'Observed heading capture only; no fastest-time guarantee, dynamic obstacle clearance or full motion-model validation.',
            'native_inputs_from_analysis':0},segments


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('path',type=Path);p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    report,segments=analyze(args.path);args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.with_suffix('.json').write_text(json.dumps(report,indent=2),encoding='utf8')
    if segments:
        fig,axes=plt.subplots(len(segments),3,figsize=(16,3.5*len(segments)),squeeze=False,layout='constrained')
        for i,(start,end,t,h,rows) in enumerate(segments):
            ax=axes[i,0];ax.plot(t,h,label='Measured heading change');ax.axhline(start['delta_deg'],color='black',ls='--',label='Target')
            ax.set_title(f"Gear {start['gear']}, turn {start['delta_deg']:+.0f} deg; final error {end['final_error_deg']:.2f} deg")
            ax.set_ylabel('Angle (deg)');ax.legend();ax.grid(alpha=.3)
            ax=axes[i,1];ax.step(t,[r['rudder_command']/2 for r in rows],where='post',label='Command')
            ax.plot(t,[r['rudder_radians']/(np.pi/6) for r in rows],label='Physical rudder');ax.set_ylim(-1.15,1.15)
            ax.set_ylabel('Rudder fraction');ax.legend();ax.grid(alpha=.3)
            ax=axes[i,2];x=np.array([r['x_km'] for r in rows]);north=np.array([r['north_km'] for r in rows])
            x-=x[0];north-=north[0];ax.plot(x,north,label='Observed ship track')
            ax.scatter([x[0],x[-1]],[north[0],north[-1]],c=['#12966f','#cf4141'],zorder=3)
            ax.set_aspect('equal',adjustable='datalim');ax.set_xlabel('East from start (km)');ax.set_ylabel('North from start (km)');ax.grid(alpha=.3)
            ax.set_title(f"Speed {rows[0]['speed_knots']:.1f} to {rows[-1]['speed_knots']:.1f} kn")
        for ax in axes[-1,:2]:ax.set_xlabel('Time from heading request (s)')
        fig.savefig(args.output.with_suffix('.png'),dpi=150)
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
