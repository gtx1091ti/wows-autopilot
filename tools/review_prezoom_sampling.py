"""Replay the original requests only, without manufacturing higher-frequency observations."""
import argparse,json,sys,collections,math
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.projection_geometry import reconstruct_target
from wows_autopilot.structured_target_motion import StructuredTargetMotion,final_history_ready,SPEED_SCALE


def review(folder):
    spans={};shots=[];caps={};flights={};phases=[]
    for line in (folder/'director-training.jsonl').open('rb'):
        if not line.endswith(b'\n') or not any(x in line[:72] for x in (b'"aim"',b'"shot_input"',b'"camera_phase"')):continue
        e=json.loads(line)
        if e['kind']=='aim':
            m=e['motion'];tid=m['target_id'];caps[tid]=m['speed_cap_km_s']/SPEED_SCALE
            flights[tid,round(e['measurement']['observed_game_clock'],5)]=e['lead']['flight_time_s']
        if e['kind']=='shot_input' and e['input_inserted']:shots.append(e)
        if e['kind']=='camera_phase' and e['phase']=='aim':phases.append((e['target_id'],e['game_clock']))
    tracks={};views={};ids=set();quality=collections.Counter();ready=collections.defaultdict(list)
    subject=None;last_shot=0
    for line in (folder/'director-projections.jsonl').open('rb'):
        if not line.endswith(b'\n'):continue
        packet=json.loads(line)
        if packet.get('capture_id')!=folder.name:raise ValueError('foreign projection')
        p=packet.get('projection') or {};ref=p.get('target_reference') or {}
        if ref.get('state')!='observed':continue
        cam=ref['camera'];wide=cam.get('isBinocular') is False
        try:meas=reconstruct_target(p,allow_wide=True)
        except ValueError as ex:
            if wide and not cam.get('isAnimating'):quality['rejected: '+str(ex)]+=1
            continue
        if wide:quality['accepted_wide_packets']+=1
        tid=ref['target_ui_id'];rid=p['request_id']
        if rid in ids or tid not in caps:continue
        ids.add(rid)
        t=meas['observed_game_clock']
        if subject!=tid or (last_shot<len(shots) and shots[last_shot]['input_game_clock']<=t):
            tracks.clear();views.clear();subject=tid
            while last_shot<len(shots) and shots[last_shot]['input_game_clock']<=t:last_shot+=1
        if tid not in tracks:
            tracks[tid]=StructuredTargetMotion(caps[tid],sample_period=.12,high_rate=True,rolling_only=True)
            views[tid]=collections.deque()
        track=tracks[tid]
        if track.latest and t-track.latest['game_clock']>1:views[tid].clear()
        track.update(meas,ref['map_position']['yaw'],context=(packet['session'],packet['battle_serial']),
            sequence=packet['projection_tick'],native_unit_km=.03)
        if wide:
            views[tid].append(t);quality['unique_wide_requests']+=1
            continue
        flight=flights.get((tid,round(t,5)))
        if flight is None:continue
        while views[tid] and t-views[tid][0]>2.:views[tid].popleft()
        try:state=track.estimate(t)
        except ValueError:continue
        if not state:continue
        q=state
        if final_history_ready(q,flight):
            ready[tid].append((t,q['model_kind'],len(views[tid]),q['history_span_s']))
    findings=[];previous=-math.inf
    for e in shots:
        tid=e['target_id'];t=e['input_game_clock']
        enter=next((clock for subject,clock in reversed(phases) if subject==tid and previous<clock<=t),None)
        if enter is not None:
            usable=next((x for x in ready[tid] if enter-.05<=x[0]<=t),None)
            findings.append(dict(number=e['number'],target=tid,aim_clock=enter,shot_clock=t,
                first_eligible=usable[0] if usable else None,
                after_aim_s=max(0,usable[0]-enter) if usable else None,
                method=usable[1] if usable else None,wide_requests=usable[2] if usable else None))
        previous=t
    return dict(capture=folder.name,quality=quality,shots=findings,
        scope='One observation per recorded request. Only matches archived aim ticks. Does not assert readiness, safe fire, hits or a different battle outcome.')


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folders',type=Path,nargs='+');ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    rows=[review(p) for p in args.folders]
    args.output.write_text(json.dumps(rows,indent=2))
    for r in rows:
        print(r['capture'],r['quality'],[(s['number'],round(s['after_aim_s'],2) if s['after_aim_s'] is not None else '-',s['wide_requests']) for s in r['shots']])

