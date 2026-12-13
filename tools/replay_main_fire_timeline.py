"""Reconstruct same-target, per-mount main battery timing from archived observations."""
from bisect import bisect_left
from collections import Counter
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.world_state import component_rows

def rows(path):
    with path.open(encoding='utf8') as stream:
        for line in stream:yield json.loads(line)

def timeline(folder):
    summary=json.loads((folder/'director-training-summary.json').read_bytes())
    schema=json.loads((ROOT/'assets/ui'/str(summary['battle_binding']['build'])/'weapon-ui-schema.json').read_bytes())
    shots=sorted((s for s in summary['shots'] if s.get('input_inserted')),key=lambda s:s['input_game_clock'])
    clocks=[s['input_game_clock'] for s in shots]
    output=[]
    for i,s in enumerate(shots):
        output.append(dict(target=s['target_id'],input_s=clocks[i],previous_input_s=clocks[i-1] if i else None,
            interval_s=clocks[i]-clocks[i-1] if i else None,first_target_lock_s=None,
            mounts={},strategy_changes=[],camera_changes=[],preparation_holds=Counter(),ready_group_first_observed_s=None,aimed_stable_scope_first_observed_s=None,
            first_preaim_s=None,first_final_plan_s=None,first_settled_arrival_s=None,
            first_all_release_conditions_s=None,final_plan_count=0,first_aimed_ready_by_gun=s.get('aimed_ready_guns_before'),
            completed_input=s.get('input_sequence_complete'),reload_mounts=s.get('reload_guns_observed'),
            press_checks=s.get('input_press_checks',[]),
            last_recorded_preflight_s=(s.get('input_freshness') or {}).get('checked_game_clock'),
            feedback_s=s.get('feedback_observed_game_clock'),preparation_counts=Counter(),release_checks=[]))
    for f in rows(folder/'director-frames.jsonl'):
        t=f['game_clock'];i=bisect_left(clocks,t)
        if i>=len(shots):continue
        u=decode_main_ui(f,schema)
        if u.get('state')!='decoded_ui_observation' or u.get('missing'):continue
        lock=u.get('main_lock_candidate_ids') or []
        if len(lock)!=1 or str(lock[0])!=str(shots[i]['target_id']):continue
        item=output[i]
        if item['first_target_lock_s'] is None:item['first_target_lock_s']=t
        ready=u.get('ready_ui_gun_ids') or [];aimed=u.get('ui_ready_and_aimed_gun_ids') or []
        cams=component_rows(f,'camera')
        stable=(len(cams)==1 and cams[0].get('isBinocular') is True and cams[0].get('isAnimating') is False)
        for gun in ready:
            mount=item['mounts'].setdefault(str(gun),dict(first_ready_s=t))
            if gun in aimed:mount.setdefault('first_aimed_s',t)
            if gun in aimed and stable:mount.setdefault('first_aimed_stable_scope_s',t)
        minimum=shots[i]['minimum_ready_guns']
        if len(ready)>=minimum and item['ready_group_first_observed_s'] is None:item['ready_group_first_observed_s']=t
        if len(aimed)>=minimum and stable and item['aimed_stable_scope_first_observed_s'] is None:item['aimed_stable_scope_first_observed_s']=t
    last_plan_target=None
    for e in rows(folder/'director-training.jsonl'):
        if e.get('kind')=='final_plan':last_plan_target=(e.get('lead') or {}).get('target_id')
        elif e.get('kind') in ('final_cancelled','shot_input','main_interrupted'):last_plan_target=None
        proposal=e.get('proposal') or {}
        t=proposal.get('issuedAt') if e.get('kind')=='director_strategy' else e.get('game_clock',e.get('at'))
        if not isinstance(t,(int,float)):continue
        i=bisect_left(clocks,t)
        if i>=len(shots):continue
        item=output[i]
        if e.get('kind')=='director_strategy':
            state=((proposal.get('tactical') or {}).get('target'),(proposal.get('execution') or {}).get('fireTarget'),
                   (proposal.get('strategy') or {}).get('mode'))
            if not item['strategy_changes'] or item['strategy_changes'][-1]['state']!=state:
                item['strategy_changes'].append(dict(at=t,state=state,frame=proposal.get('sourceSequence')))
        if e.get('kind')=='camera_phase':
            item['camera_changes'].append(dict(at=t,target=e.get('target_id'),phase=e.get('phase')))
        if e.get('kind')=='main_preparation_observation' and str(e.get('target_id'))==str(item['target']):
            item['preparation_holds'].update(e.get('waiting_reasons') or [])

            item['preparation_counts'][e.get('state','unknown')]+=1
        lead_target=(e.get('lead') or {}).get('target_id')
        if lead_target is not None and str(lead_target)==str(item['target']):
            if e['kind']=='aim' and item['first_preaim_s'] is None:item['first_preaim_s']=t
            if e['kind']=='final_plan':
                item['final_plan_count']+=1
                if item['first_final_plan_s'] is None:item['first_final_plan_s']=t
        if e.get('kind')=='release_check':
            target=e.get('target_id',last_plan_target)
            matched=str(target)==str(item['target'])
            conditions=e['conditions']
            if matched and all(conditions.get(k) is True for k in ('complete_trajectory','aim_error','hoop_ray')):
                if item['first_settled_arrival_s'] is None:item['first_settled_arrival_s']=t
            if matched and bool(conditions) and all(v is True for v in conditions.values()) and item['first_all_release_conditions_s'] is None:
                item['first_all_release_conditions_s']=t
            item['release_checks'].append(dict(at=t,target=target,identity_source='event' if e.get('target_id') is not None else 'preceding_final_plan' if target is not None else 'unknown',
                failed=[k for k,v in e['conditions'].items() if not v]))
    return dict(capture=summary['capture_id'],shots=output,
                scope='Clock seconds, observations in the interval since the previous input. UI readiness may predate the interval. A clear scoped ray alone does not authorize firing. Final placement arrival is the first observed trajectory/aim/hoop pass during a release check, not a reconstructed subframe instant.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('capture');parser.add_argument('output',type=Path)
    args=parser.parse_args();result=timeline(ROOT/'evidence/telemetry/trials'/args.capture)
    args.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    for s in result['shots']:
        if (s['interval_s'] or 0)>60:print(s['target'],round(s['interval_s'],2),s['first_target_lock_s'],s['ready_group_first_observed_s'],s['aimed_stable_scope_first_observed_s'],s['input_s'])
