"""Same-encounter checks of speed encoding, thrust direction and engine levels."""
import json,struct,hashlib
from pathlib import Path
from collections import defaultdict
import numpy as np
from audit_replay_motion import ROOT,read_archive,packets


def main():
    alignment=json.loads((ROOT/'output/rudder-command-semantics-review.json').read_text())
    source=ROOT/'evidence/telemetry/trials/moving-aim-20261204T035530323569Z/propulsion-turn.jsonl'
    payload=source.read_bytes();rows=[json.loads(line) for line in payload.splitlines()]
    _,_,stream,digest=read_archive(Path('D:/Games/World_of_Warships/replays')/alignment['replay'])
    if digest!=alignment['replay_sha256'] or hashlib.sha256(payload).hexdigest()!=alignment['telemetry_sha256']:
        raise ValueError('clock alignment source changed')
    schema=json.loads((ROOT/'sandbox/references/motion-research/schema-audit/field-index.json').read_text())
    wanted={'enginePower':'B','engineDir':'b','serverSpeedRaw':'H','speedSignDir':'b'}
    identities=set();updates=defaultdict(list)
    for kind,t,data in packets(stream):
        if kind==44 and len(data)==32:
            entity,parent=struct.unpack_from('<II',data)
            if parent==0:identities.add(entity)
        if kind==7 and len(data)>=12:
            entity,field,size=struct.unpack_from('<III',data);name=schema.get(str(field),[''])[0]
            if name in wanted and size==struct.calcsize(wanted[name]) and len(data)==12+size:
                updates[entity,name].append((t,struct.unpack_from('<'+wanted[name],data,12)[0]))
    identity,=identities
    arrays={name:np.array(updates[identity,name]) for name in wanted}
    paired=[]
    for i,row in enumerate(rows):
        t=row['game_clock']+alignment['clock_offset_s'];values={}
        for name,a in arrays.items():
            at=int(a[:,0].searchsorted(t,side='right'))-1 if len(a) else -1
            values[name]=float(a[at,1]) if at>=0 else None
        if any(values[name] is None for name in ('enginePower','engineDir','serverSpeedRaw')):continue
        earlier=[r['speed'] for r in rows[:i+1] if row['game_clock']-r['game_clock']<=3]
        steady=(len(earlier)>=6 and max(earlier)-min(earlier)<.15 and row['speed']>5)
        paired.append(dict(sequence=row['sequence'],phase=row['phase'],ui_speed=row['speed'],telegraph=row['telegraph'],
            steady=steady,**values))
    fit=[r for r in paired if r['steady'] and r['phase'] in ('straight_full','full_right')]
    test=[r for r in paired if r['steady'] and r['phase']=='center_full']
    if not fit or not test:raise ValueError('separate steady calibration and validation phases required')
    empirical=float(np.median([r['ui_speed']/r['serverSpeedRaw'] for r in fit]))
    proposed=1/5.22
    def errors(factor):
        values=[abs(r['ui_speed']-r['serverSpeedRaw']*factor) for r in test]
        return {'samples':len(values),'median_error_knots':float(np.median(values)),'maximum_error_knots':float(max(values))}
    turning=[r for r in paired if r['phase']=='full_right']
    backward_thrust=[r for r in paired if r['engineDir']<0 and r['ui_speed']>5]
    held_full=[r for r in paired if r['phase']=='straight_full' and r['telegraph']==4]
    report={'replay_sha256':digest,'telemetry_sha256':alignment['telemetry_sha256'],'clock_alignment_source':'output/rudder-command-semantics-review.json',
        'speed_scale':{'calibration_samples':len(fit),'empirical_knots_per_raw':empirical,'candidate_knots_per_raw':proposed,
            'candidate_formula':'raw / 5.22','candidate_is_official_specification':False,
            'empirical_holdout':errors(empirical),'candidate_holdout':errors(proposed),
            'scope':'Positive speed magnitude, steady phases, one current-build Schlieffen; reverse sign and other builds unverified.'},
        'full_throttle_startup':{'observed_engine_levels':sorted(set(r['enginePower'] for r in held_full)),
            'conclusion':'enginePower changes while the telegraph remains full; not a direct telegraph code.'},
        'full_power_turn':{'thrust_directions':sorted(set(r['engineDir'] for r in turning)),
            'engine_levels':sorted(set(r['enginePower'] for r in turning)),
            'ui_speed_start':turning[0]['ui_speed'],'ui_speed_end':turning[-1]['ui_speed'],
            'conclusion':'Speed loss occurs with forward thrust and unchanged encoded engine level; speed loss alone does not imply braking.'},
        'reverse_thrust_while_moving_forward':{'samples':len(backward_thrust),'example':backward_thrust[0] if backward_thrust else None,
            'conclusion':'engineDir must not be used as the sign of ship velocity.'},
        'unresolved':['enginePower numerical transform and physical meaning','speedSignDir initial-state decoding and reverse motion','server-to-UI timing differences during transients','supported live field access'],
        'input_sent':False,'probe_resumed':False}
    (ROOT/'output/speed-engine-semantics-review.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
