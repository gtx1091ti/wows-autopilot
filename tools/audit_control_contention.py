"""Audit recorded contention signals. No client IO, simulated actions, or sandbox rewrites."""
from collections import Counter,defaultdict
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
AXES=('telegraph','rudder')
KEYS={'w':(0,1),'s':(0,-1),'e':(1,1),'q':(1,-1)}
def audit(folder):
    frames={}
    with (folder/'director-frames.jsonl').open(encoding='utf8') as fp:
        for line in fp:
            f=json.loads(line);cr={c['data']['type']:c['data'] for c in f['components']['global'].get('cruise',[])}
            if 0 in cr and 1 in cr:
                frames[f['sequence']]=(f['game_clock'],(cr[0]['state'],cr[1]['state']),(cr[0].get('jammed'),cr[1].get('jammed')))
    counts=Counter();blockers=Counter();receipts=defaultdict(list);reviews=defaultdict(list);deferred=[];lock_waits=[];release_checks=[]
    with (folder/'director-training.jsonl').open(encoding='utf8') as fp:
        for line in fp:
            e=json.loads(line);kind=e.get('kind');counts[kind]+=1
            if kind=='scoped_input':
                r=e.get('receipt') or {}
                if r.get('kind')=='navigation_key' and r.get('input_inserted') is True and r.get('key') in KEYS:
                    receipts[r['observed_sequence']].append((r['key'],r['now_game']))
            elif kind=='tactical_decision':
                n=e.get('navigation') or {};v=n.get('latest_execution_validation') or {};seq=v.get('source_sequence')
                if seq in frames:reviews[seq].append((v,e.get('input')))
                if e.get('discrete_input_deferred_already_consumed_frame'):
                    deferred.append(e['source_frame'])
                if (e.get('input') or {}).get('kind')=='consumable':counts['tactical_consumable_resets']+=1
            elif kind=='fresh_frame_secondary_review':
                if (e.get('action') or {}).get('kind')=='consumable':counts['secondary_review_consumable_resets']+=1
            elif kind=='secondary_click_blocked':
                blockers.update(e.get('blockers') or [])
                lock_waits.append(dict(t=e.get('game_clock'),seconds=e.get('waited_seconds'),blockers=e.get('blockers')))
            elif kind=='navigation_invalidated_main_release' and e.get('had_final_solution'):counts['helm_invalidated_with_final_solution']+=1
            elif kind=='release_check':
                cond=e.get('conditions') or {}
                release_checks.append([k for k,v in cond.items() if v is False])
    both=set();both_with_pulse=set();pending=None;cross=[];confirmed=[]
    for seq,(t,c,jammed) in sorted(frames.items()):
        if pending:
            index,value,at,issued,key=pending
            if seq>issued and t>=at and c[index]==value:
                confirmed.append(t-at);pending=None
            elif t-at>=3 or jammed[index]:pending=None
        for v,action in reviews[seq]:
            order=v.get('desired_controls') or {}
            if not all(a in order for a in AXES):continue
            needs=[c[i]!=order[a] and not jammed[i] for i,a in enumerate(AXES)]
            if all(needs):
                both.add(seq)
                if v['allowed'] and (action or {}).get('kind')=='navigation':
                    both_with_pulse.add(seq)
            if pending and t>=pending[2] and seq>pending[3] and needs[1-pending[0]] and v['allowed'] and not action:
                cross.append(dict(frame=seq,pending_key=pending[4],sent_on=pending[3],age_s=round(t-pending[2],3),observed=c,desired=order))
                break
        for key,at in receipts[seq]:
            i,delta=KEYS[key];pending=(i,c[i]+delta,at,seq,key)
    return dict(capture=folder.name,reviewed_frames=sum(bool(rows) for rows in reviews.values()),both_axes_requested_frames=len(both),both_due_one_navigation_action_frames=len(both_with_pulse),
                pending_axis_with_other_due_and_permitted_no_input=cross,helm_receipts=sum(map(len,receipts.values())),
                distinct_decision_frames_already_consumed=len(set(deferred)),secondary_blocker_transitions=dict(blockers),
                consumable_actions_on_reset_path=counts['tactical_consumable_resets']+counts['secondary_review_consumable_resets'],
                longest_secondary_blocker_record=max((r for r in lock_waits if r['blockers']),key=lambda x:x['seconds'] or 0,default=None),
                helm_invalidations=counts['navigation_invalidated_main_release'],helm_invalidations_with_final_solution=counts['helm_invalidated_with_final_solution'],
                release_checks=len(release_checks),release_checks_failed_post_helm=sum('post_helm_projection' in c for c in release_checks),
                release_checks_failed_settled=sum('settled_inputs' in c for c in release_checks),tactical_timeouts=counts['tactical_worker_timeout'],
                discarded_expired=counts['tactical_result_expired'],recoveries=counts['runtime_error_recovered'])
if __name__=='__main__':
    root=ROOT/'evidence/telemetry/trials'
    results=[audit(next(root.glob('asymmetric-battle-'+p+'*'))) for p in ('20261209T124259','20261209T130102','20261209T132929','20261209T145648')]
    (ROOT/'output/wp-reports/control-contention-audit-20261210.json').write_text(json.dumps(results,indent=2),encoding='utf8')
    for r in results:
        print(r['capture'],r['reviewed_frames'],r['both_axes_requested_frames'],len(r['pending_axis_with_other_due_and_permitted_no_input']),
              r['distinct_decision_frames_already_consumed'],r['helm_invalidations_with_final_solution'],r['helm_invalidations'],r['secondary_blocker_transitions'])
