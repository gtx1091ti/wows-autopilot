"""Summarize raw feedback event shapes; do not promote unverified semantics."""
import argparse,json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

NAMES=('onBattleEnd','onBattleStatsReceived','onReceiveShellInfo','onReceiveDamagesOnShip')


def feedback_rows(folder):
    for name in ('probe-journal-full.jsonl','probe-terminal-feedback.jsonl'):
        path=folder/name
        if path.exists():
            with path.open(encoding='utf8') as stream:
                for line in stream:yield json.loads(line)
    path=folder/'read-only-watch-summary.json'
    if path.exists():
        receipt=json.loads(path.read_bytes()).get('pause_receipt',{})
        if receipt.get('battle_feedback'):
            yield dict(capture_id=receipt['capture_limits']['id'],session=receipt['session'],
                       battle_serial=receipt['battle_journal']['binding']['battle_serial'],
                       battle_feedback=receipt['battle_feedback'],record_kind='end_pause_receipt')


def summarize(folder):
    folder=Path(folder);seen={};shapes={name:[] for name in NAMES};counts=dict.fromkeys(NAMES,0);states=[];dropped=truncated=0;identities=set()
    from collections import Counter
    from wows_autopilot.collision_state import collision_danger_snapshot
    coverage=Counter();item_shapes={};event_only=0
    for row in feedback_rows(folder):
        if row.get('schema')==2 and row.get('components') is not None:
            coverage[collision_danger_snapshot(row)['state']]+=1
        capture=(row.get('probe_sampling',{}).get('capture_limits') or {}).get('id',row.get('capture_id'))
        identities.add((capture,row.get('session'),row.get('battle_serial')))
        feed=row.get('battle_feedback') or {};dropped=max(dropped,feed.get('dropped',0));truncated=max(truncated,feed.get('truncated',0))
        if row.get('record_kind')=='terminal_feedback':states.append({'terminal_frame':row['terminal_frame'],'battle_state':row.get('battle_state')})
        item_shapes.update(feed.get('damage_item_shapes',{}))
        for event in feed.get('events',[]):
            key=(capture,event['sequence']);encoded=json.dumps(event,sort_keys=True)
            if key in seen:
                if seen[key]!=encoded:raise ValueError('event identity reused with different payload')
                continue
            if row.get('record_kind')=='end_pause_receipt':event_only+=1
            seen[key]=encoded;kind=event['event']
            if kind not in counts:raise ValueError('unexpected event kind')
            counts[kind]+=1;args=(event.get('payload') or {}).get('args',[])
            shape={'arg_count':len(args) if isinstance(args,list) else None,'arg_types':[type(x).__name__ for x in args] if isinstance(args,list) else [],'truncated':event.get('payload_truncated')}
            if shape not in shapes[kind] and len(shapes[kind])<4:shapes[kind].append(shape)
    if len(identities)>1:raise ValueError('feedback archive mixes battle identities')
    return {'capture_directory':str(folder),'identities':[list(x) for x in identities],'events':counts,'argument_shapes':shapes,
            'collision_component_frames':dict(coverage),'sampled_damage_item_names':item_shapes,'new_events_in_pause_receipt':event_only,
            'reported_dropped_events':dropped,'reported_truncated_events':truncated,'terminal_states':states,
            'winner_semantics_verified':False,'battle_outcome':'unknown','gameplay_inputs':0,
            'limitation':'Raw shape and event counts only. UI comparison and current-build field interpretation are still required.'}


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('folder',type=Path);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    report=summarize(args.folder);args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
