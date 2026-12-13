"""Measure collision warning timing without using a warning as proof of impact."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.collision_state import collision_danger_snapshot


def review(folder):
    plan=json.loads((folder/'plan.json').read_bytes())
    if plan['capture_id']!=folder.name:raise ValueError('capture identity mismatch')
    events=[json.loads(line) for line in (folder/'shore_contact.jsonl').open(encoding='utf8')]
    samples={r['sequence']:r for r in events if r['kind']=='sample'}
    counts=Counter();transitions=[];previous=None;speeds=[]
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as journal:
        for line in journal:
            f=json.loads(line)
            if f['probe_sampling']['capture_limits']['id']!=plan['capture_id']:raise ValueError('journal identity mismatch')
            snap=collision_danger_snapshot(f);counts[snap['state']]+=1
            signature=(snap['state'],tuple(sorted((str(r['entity_id']),r['raw_state'],r['own_entity_match'])
                        for r in snap.get('observations',[]))))
            if signature!=previous:
                transitions.append(dict(sequence=f['sequence'],clock=f['game_clock'],state=snap['state'],
                                        observations=snap.get('observations',[])))
                previous=signature
            r=samples.get(f['sequence'])
            if r:
                h=r.get('heading_control') or {}
                speeds.append(dict(sequence=r['sequence'],clock=r['game_clock'],phase=r['phase'],hud=r['speed_knots'],
                    fit=r['estimated_speed_knots'],source=r['speed_source'],gear=r['telegraph'],rudder=r['rudder_command'],
                    obstructed=r['obstructed'],bow=(h.get('route_capsule') or {}).get('bow'),
                    stern=(h.get('route_capsule') or {}).get('stern')))
    fours=[v for v in transitions if any(r['raw_state']==4 for r in v['observations'])]
    summary=json.loads((folder/'shore_contact-summary.json').read_bytes())
    starts=[summary['contact']] if summary.get('contact') else [v for v in events if v['kind']=='shore_recovery_started']
    markers=[(v['observed'].get('contact_outcome') or {}) for v in starts]
    visual=next((v for v in markers if v.get('reason')=='visual'),None)
    taken=next((v for v in speeds if v['obstructed']),None)
    first_drop=None
    recent=[]
    for v in speeds:
        if recent and v['gear']<recent[-1]['gear']:recent.clear()
        recent=[r for r in recent if 0<v['clock']-r['clock']<=1.]
        earlier=next((r for r in recent if abs(r['hud'])-abs(v['hud'])>=3.),None)
        if earlier and v['gear']>0:
            first_drop=dict(start_sequence=earlier['sequence'],sequence=v['sequence'],clock=v['clock'],
                            from_kn=earlier['hud'],to_kn=v['hud'])
            break
        recent.append(v)
    # Each timestamp is separately sourced. HUD/native slowdown is corroboration,
    # while absent independent visual evidence leaves contact semantics unresolved.
    anchors={v['clock'] for v in fours}
    anchors.update(v['game_clock'] for v in starts)
    if taken:anchors.add(taken['clock'])
    if first_drop:anchors.add(first_drop['clock'])
    tail=[v for v in speeds if any(-5<=v['clock']-a<=15 for a in anchors)]
    decisions=[r['formal'] for r in samples.values() if r.get('formal')]
    reverse_orders=[d for d in decisions if (d.get('action') or {}).get('key')=='s' and d['desired']['telegraph']<0]
    reverse_engagement=[d for d in reverse_orders if d.get('actual_controls',{}).get('telegraph')==0]
    # A cached strategic packet can appear on several successive source frames.
    relapses={d['source_sequence'] for d in decisions if d['navigation_guard'].get('escape_relapse')}
    alerts={d['source_sequence'] for d in decisions if d['navigation_guard'].get('relapse_stop') or
            (d.get('release') or {}).get('reason')=='escape_blocked'}
    result=dict(plan=plan['capture_id'],coverage=counts,transitions=transitions,first_state4=fours[:1],
        first_obstructed=taken,independent_hud_drop=first_drop,visual_contact=visual,recovery_start=starts,
        state4_minus_drop_s=fours[0]['clock']-first_drop['clock'] if fours and first_drop else None,
        first_reverse_gear=next((v for v in speeds if v['gear']==-1),None),
        first_measured_reverse=next((v for v in speeds if starts and v['clock']>=starts[0]['game_clock']
                                     and v['fit']<-.05 and v['source']=='five_point'),None),
        first_downshift_for_reverse=reverse_orders[:1],first_reverse_engagement_pulse=reverse_engagement[:1],
        handoff=summary.get('handoff'),departure=summary.get('departure'),relapse_count=len(relapses),
        escape_blocked_count=len(alerts),final=summary.get('terminal'),stop=summary.get('stop_recovery'),
        failure=summary.get('failure'),contact_window=tail)
    (folder/'shore-contact-review.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path)
    r=review(ap.parse_args().folder);print({k:r[k] for k in ('coverage','first_state4','handoff','final','failure')})
