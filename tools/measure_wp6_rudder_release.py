"""Measure full-gear turn exits from timestamped game orders and physical headings."""
import json
from pathlib import Path

import numpy as np

ROOT=Path(__file__).resolve().parents[1]


def measure(path):
    records=[json.loads(l) for l in path.read_text(encoding='utf8').splitlines()]
    rows=[r for r in records if r['kind']=='sample']
    orders=[r for r in records if r['kind']=='input']
    indices={r['sequence']:i for i,r in enumerate(rows)}
    t=np.array([r['game_clock'] for r in rows]);h=np.rad2deg(np.unwrap(np.deg2rad([r['heading_degrees'] for r in rows])))
    yaw=np.full(len(t),np.nan)
    for i in range(1,len(t)):
        if t[i]-t[0]>=1:
            yaw[i]=(h[i]-np.interp(t[i]-1,t[:i+1],h[:i+1]))
    found=[]
    for oi,event in enumerate(orders):
        i=indices.get(event['sequence'])
        if i is None or i==len(t)-1 or event['key'] not in ('q','e'):continue
        row=rows[i];source=row['rudder_command'];target=event['desired']['rudder']
        if (row['telegraph']!=4 or event['desired']['telegraph']!=4 or abs(source)!=2 or
                abs(row['rudder_radians']/(np.pi/6)-source/2)>.025 or target not in (0,-source)):
            continue
        start=event['command_game_clock'];first_ack=rows[i+1]
        if first_ack['rudder_command']!=source//2:continue
        # Report until the next unrelated command, or at most 30 s.
        end=min(t[-1],start+30)
        for later in orders[oi+1:]:
            if later['desired']!=event['desired']:
                end=min(end,later['command_game_clock']);break
        ids=np.flatnonzero((t>=start)&(t<=end))
        if not len(ids):continue
        sign=source/2
        reference=np.interp(start,t,h)
        zero=None;stable_start=None;settled=None
        for j in ids:
            if t[j]-t[j-1]>1.5:break
            if zero is None and sign*yaw[j]<=0 and sign*yaw[j-1]>0:
                u=yaw[j-1]/(yaw[j-1]-yaw[j]);zero=t[j-1]+u*(t[j]-t[j-1])
            if abs(yaw[j])<.12:
                if stable_start is None:stable_start=t[j]
                if settled is None and t[j]-stable_start>=2:settled=stable_start
            else:stable_start=None
        through=ids if zero is None else ids[t[ids]<=zero]
        peak=max([0]+[float(sign*(h[z]-reference)) for z in through])
        after=ids[t[ids]>=zero] if zero is not None else []
        found.append(dict(sequence=event['sequence'],source_rudder=source,target_rudder=target,
            measured_speed_kn=row['speed_knots'],initial_yaw_deg_s=float(yaw[i]),window_s=end-start,
            first_ack_s=first_ack['game_clock']-start,
            first_zero_s=None if zero is None else zero-start,
            overshoot_deg=peak,stable_stop_onset_s=None if settled is None else settled-start,
            peak_opposite_yaw_deg_s=max((float(-sign*yaw[z]) for z in after),default=None)))
    return found


if __name__=='__main__':
    captures=ROOT/'evidence/telemetry/trials'
    files=[captures/'wp3-ocean-a-20261207T035333Z/turn_calibration.jsonl',
           captures/'wp3-ocean-b-20261207T035333Z/heading_envelope_v1.jsonl',
           captures/'director-training-20261206T194401Z/heading-envelope-v8.jsonl']
    result={p.parent.name:measure(p) for p in files}
    (ROOT/'output/wp-reports/WP6-existing-turn-exits.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
