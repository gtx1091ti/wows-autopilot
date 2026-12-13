"""WP1b-R per-damage-record coverage and evidence for type attribution."""
import json,sys
from pathlib import Path
from collections import Counter
from summarize_feedback_capture import feedback_rows
from review_wp1b_measurements import analyze
def review(folder):
    summary=analyze(folder);seen=set();types={k:Counter() for k in ('damageType','type')};lengths=Counter()
    item_kinds=Counter();nonempty=0;max_hp=None;min_hp=None;ctrl=set();roster=None;first_enemy=None
    summaries=[]
    for r in feedback_rows(folder):
        if 'own_ship' in r:
            own=r['own_ship'];hp=own['health']['health'];min_hp=hp if min_hp is None else min(hp,min_hp);max_hp=hp if max_hp is None else max(hp,max_hp)
            if roster is None:roster=r.get('roster_parameters',[])
            if first_enemy is None:
                visible=[s for s in r['visible_ships'] if s['teamId']!=own['teamId'] and isinstance(s.get('position'),dict) and isinstance(own.get('position'),dict)]
                if visible:
                    unit=r['world_units']['native_unit_meters']/1000
                    dist=lambda s:sum((s['position'][k]-own['position'][k])**2 for k in ('x','z'))**.5*unit
                    first_enemy={'frame':r['sequence'],'elapsed_s':r['probe_sampling']['capture_elapsed_wall_seconds'],'range_km':[dist(s) for s in visible]}
            ctrl.update((s['data']['type'],s['data']['state'],s['data']['value']) for s in r['components']['global']['cruise'] if s['data']['type'] in (0,1))
        for e in (r.get('battle_feedback') or {}).get('events',[]):
            if e['sequence'] in seen:continue
            seen.add(e['sequence']);args=e['payload'].get('args',[])
            if e['event']=='onBattleStatsReceived' and args and isinstance(args[0],dict):
                me=args[0].get('me',{})
                summaries.append({k:v for k,v in me.items() if 'damage' in k and ('torp' in k or 'art' in k) and type(v) in (float,int)})
            if e['event']!='onReceiveDamagesOnShip' or len(args)<2 or not isinstance(args[1],dict):continue
            a=args[1];items=a.get('items',[]);nonempty+=bool(items);lengths[a.get('length')]+=1
            for item in items:
                fields=item.get('fields',{}) if isinstance(item,dict) else {}
                item_kinds[item.get('item_type','unknown') if isinstance(item,dict) else type(item).__name__]+=1
                for k,c in types.items():c[str(fields[k]) if k in fields else '(absent)']+=1
    summary.update(nonempty_damage_callbacks=nonempty,array_length_histogram=lengths,damage_item_types=item_kinds,
        damage_type_counts=types,hp_range=[min_hp,max_hp],observed_controls=sorted(ctrl),roster=roster,first_enemy=first_enemy,
        available_numeric_stat_damage_fields=summaries)
    (folder/'wp1b-r-measurements.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    print({k:summary[k] for k in ('events','nonempty_damage_callbacks','serialized_array_items','damage_field_counts','damage_type_counts','sampled_damage_item_names','items_with_approved_source_field','shell_position_counts','shell_arg2_ids','stats_events','reported_truncated_events','reported_dropped_events','first_enemy','available_numeric_stat_damage_fields')})
if __name__=='__main__':review(Path(sys.argv[1]))
