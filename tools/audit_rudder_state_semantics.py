"""Same-encounter comparison of replicated rudder, UI deflection and commands."""
import json,struct,hashlib
from pathlib import Path
import numpy as np
from audit_replay_motion import ROOT,read_archive,packets


def main():
    source=ROOT/'evidence/telemetry/trials/moving-aim-20261204T035530323569Z/propulsion-turn.jsonl'
    replay=Path('D:/Games/World_of_Warships/replays/20261204_130208_PGSB210-Schlieffen_00_CO_ocean.wowsreplay')
    payload=source.read_bytes();rows=[json.loads(line) for line in payload.splitlines()]
    blocks,_,stream,digest=read_archive(replay)
    if blocks[0]['clientVersionFromExe']!='15,11,0,13699633':raise ValueError('wrong replay build')
    schema=json.loads((ROOT/'sandbox/references/motion-research/schema-audit/field-index.json').read_text())
    rudder_id,= [int(k) for k,v in schema.items() if v==['ruddersAngle','FLOAT32']]
    tracks={};changes={}
    for kind,clock,data in packets(stream):
        if kind==44 and len(data)==32:
            entity,parent,x,y,z,yaw,pitch,roll=struct.unpack('<II6f',data)
            if parent==0:tracks.setdefault(entity,{})[clock]=(x,z)
        if kind==7 and len(data)==16:
            entity,field,length,value=struct.unpack('<IIIf',data)
            if field==rudder_id and length==4:changes.setdefault(entity,[]).append((clock,value))
    identity,=tracks
    if identity not in changes:raise ValueError('own vehicle rudder changes missing')
    raw=np.array(sorted((t,*p) for t,p in tracks[identity].items()))
    stamps=np.array([r['game_clock'] for r in rows]);positions=np.array([(r['position']['x'],r['position']['z']) for r in rows])
    split=len(rows)//2
    def at(t):return np.column_stack((np.interp(t,raw[:,0],raw[:,1]),np.interp(t,raw[:,0],raw[:,2])))
    def loss(offset):
        t=stamps[:split]+offset
        if t.min()<raw[0,0] or t.max()>raw[-1,0]:return float('inf')
        return float(np.mean(np.sum((positions[:split]-at(t))**2,axis=1)))
    coarse=min(range(-600,601),key=loss)
    offset=min((coarse+k/1000 for k in range(-1000,1001)),key=loss)
    if not np.isfinite(loss(offset)):raise ValueError('no valid clock alignment')
    residual=np.linalg.norm(positions-at(stamps+offset),axis=1)*30
    if np.percentile(residual[split:],95)>5:raise ValueError('same-encounter alignment failed independent half')
    updates=np.array(changes[identity]);indices=updates[:,0].searchsorted(stamps+offset,side='right')-1
    valid=indices>=0;network=updates[indices.clip(0),1]
    actual=np.array([r['rudder'] for r in rows]);command=np.array([r['rudder_command'] for r in rows])*np.pi/12
    transition=valid & (abs(actual-command)>.03)
    def stats(values,mask):
        values=abs(values[mask])*180/np.pi
        return {'samples':len(values),'median_error_degrees':float(np.median(values)),
                'p95_error_degrees':float(np.percentile(values,95)),'maximum_error_degrees':float(np.max(values))} if len(values) else {'samples':0}
    # Calibrate slew on the first half only, then evaluate return-to-center in
    # the second half. Raw target-angle changes are split at their timestamps.
    rates=[]
    for i in range(1,split):
        delta=actual[i]-actual[i-1]
        if command[i]==command[i-1] and abs(actual[i]-command[i])>.03 and abs(delta)>.002:
            rates.append(abs(delta)/(stamps[i]-stamps[i-1]))
    if not rates:raise ValueError('no first-half rudder ramp available')
    slew=float(np.median(rates));reconstructed=[float(actual[0])]
    target_angle=float(command[0]);angle=float(actual[0]);previous=stamps[0]+offset
    for end in stamps[1:]+offset:
        events=[(float(t),float(v)) for t,v in updates if previous<t<=end]
        cursor=previous
        for t,v in events+[(float(end),None)]:
            angle+=max(-slew*(t-cursor),min(slew*(t-cursor),target_angle-angle));cursor=t
            if v is not None:target_angle=v
        reconstructed.append(angle);previous=end
    reconstructed=np.array(reconstructed);held_out=transition & (np.arange(len(rows))>=split)
    examples=[]
    for t,value in updates:
        i=int(np.argmin(abs(stamps+offset-(t+.5))))
        if abs(stamps[i]+offset-(t+.5))>.6:continue
        examples.append({'replay_change_clock':float(t),'replicated_angle_degrees':float(value*180/np.pi),
            'replicated_angle_at_ui_sample_degrees':float(network[i]*180/np.pi),
            'ui_sample_clock':float(stamps[i]),'seconds_after_change':float(stamps[i]+offset-t),
            'ui_command':rows[i]['rudder_command'],'ui_deflection_degrees':float(actual[i]*180/np.pi)})
    report={'replay':replay.name,'replay_sha256':digest,'telemetry_sha256':hashlib.sha256(payload).hexdigest(),
        'clock_offset_s':offset,'clock_alignment_fit':'first half positions only',
        'second_half_alignment_p95_game_m':float(np.percentile(residual[split:],95)),
        'replicated_rudder_updates':len(updates),'transition_comparison':{
            'against_commanded_angle':stats(network-command,transition),'against_displayed_deflection':stats(network-actual,transition)},
        'slew_reconstruction':{'fit_scope':'first half only','radians_per_second':slew,
            'second_half_transition_raw_as_actual':stats(network-actual,held_out),
            'second_half_transition_reconstructed':stats(reconstructed-actual,held_out)},
        'examples':examples,'scope':'One controlled own-Schlieffen encounter, current build. Same Vehicle property schema; enemy semantics still require corroboration.',
        'input_sent':False,'probe_resumed':False,'raw_field_is_continuous_applied_rudder_verified':False}
    a=report['transition_comparison']['against_commanded_angle'];b=report['transition_comparison']['against_displayed_deflection']
    report['conclusion']='replicated_angle_tracks_command_target_in_this_encounter' if a['samples'] and a['median_error_degrees']<.01 and b['median_error_degrees']>1 else 'semantics_unresolved'
    (ROOT/'output/rudder-command-semantics-review.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
