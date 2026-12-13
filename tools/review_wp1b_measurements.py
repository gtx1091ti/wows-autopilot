"""Report actual WP1b damage fields and component coverage, with explicit denominators."""
from collections import Counter, defaultdict
from pathlib import Path
import json,sys
from summarize_feedback_capture import feedback_rows,summarize

def analyze(folder):
    summary=summarize(folder);seen=set();damage_events=items=with_source=0
    hist=Counter();patterns=Counter();raw_types=Counter();samples={}
    shells=Counter();ids=Counter();victims=Counter();late=[]
    for row in feedback_rows(folder):
        for e in (row.get('battle_feedback') or {}).get('events',[]):
            key=(e['session'],e['battle_serial'],e['sequence'])
            if key in seen:continue
            seen.add(key);args=e.get('payload',{}).get('args') or []
            if e['event']=='onBattleStatsReceived':late.append(dict(sequence=e['sequence'],since_terminal_seconds=e.get('since_terminal_wall_seconds')))
            if e['event']=='onReceiveShellInfo':
                coords=args[7] if len(args)>7 else None
                shells['finite_xyz' if isinstance(coords,dict) and all(isinstance(coords.get(k),(float,int)) for k in 'xyz') else 'unresolved']+=1
                if len(args)>2:ids[str(args[2])]+=1
            if e['event']!='onReceiveDamagesOnShip':continue
            damage_events+=1
            if len(args)<2:continue
            victims[str(args[0])]+=1
            a=args[1]
            if not isinstance(a,dict):raw_types[type(a).__name__]+=1;continue
            raw_types[a.get('type',a.get('unsupported_type','other'))]+=1
            for item in a.get('items',[]):
                items+=1;fields=item.get('fields',{}) if isinstance(item,dict) else {}
                hist.update(fields.keys());patterns[','.join(sorted(fields)) or '(empty)']+=1
                for k,v in fields.items():
                    if k not in samples:samples[k]=v
                with_source+=any(fields.get(k) is not None for k in ('attackerId','shooterId','sourceId','vehicleId','vehicleID'))
    summary.update(damage_callback_count=damage_events,serialized_array_items=items,items_with_approved_source_field=with_source,
        damage_field_counts=hist,damage_field_sets=patterns,example_first_field_values=samples,damage_payload_type_counts=raw_types,
        victim_ids=victims,shell_position_counts=shells,shell_arg2_ids=ids,stats_events=late)
    (folder/'wp1b-measurements.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary
if __name__=='__main__':
    a=analyze(Path(sys.argv[1]));print({k:a[k] for k in ('events','collision_component_frames','damage_field_counts','items_with_approved_source_field','shell_position_counts','stats_events')})
