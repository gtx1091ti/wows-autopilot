"""WP9/C3 fire-control coordination counts from archived training journals (offline, no input).

Per battle, per current target and per minute (output/wp-plans/WP9/C3-metrics.md):
  1. revoked final solution: navigation input invalidated a main release that had a final solution;
  2. prepared geometry reset: the invalidation did not retain the geometric lead
     (unknown when no earlier preparation state is journaled for that target);
  3. main order gaps: journaled main_order_gap events (event count; the journal has no
     gap end, so durations are not derived).
Denominators: navigation key receipts actually inserted, split into telegraph (w/s) and rudder (q/e).
Event times are the game clock of the latest preceding tactical decision frame.
"""
import json,sys
from collections import Counter,defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
TRIALS=ROOT/'evidence/telemetry/trials'

def clocks(folder):
    out={}
    path=folder/'director-frames.jsonl'
    if not path.exists():return out
    with path.open(encoding='utf8') as fp:
        for line in fp:
            try:row=json.loads(line)
            except ValueError:continue
            if 'sequence' in row and 'game_clock' in row:out[row['sequence']]=row['game_clock']
    return out

def audit(folder):
    clock=clocks(folder);now=None;first=last=None
    keys=Counter();inv=Counter();gaps=0;per_target=defaultdict(Counter);prepared=set();target=None
    with (folder/'director-training.jsonl').open(encoding='utf8') as fp:
        for line in fp:
            try:e=json.loads(line)
            except ValueError:continue
            k=e.get('kind')
            if k=='tactical_decision':
                t=clock.get(e.get('source_frame'))
                if t is not None:
                    now=t;first=t if first is None else first;last=t
            elif k=='main_preparation_observation':
                target=e.get('target_id',target)
                if e.get('state') and target is not None:prepared.add(target)
            elif k=='scoped_input':
                r=e.get('receipt') or {}
                if r.get('kind')=='navigation_key' and r.get('input_inserted'):keys[r.get('key')]+=1
            elif k=='navigation_invalidated_main_release':
                ctx=e.get('target_context') or {}
                tid=ctx.get('target_id') if isinstance(ctx,dict) else None
                tid=tid if tid is not None else target
                if e.get('had_final_solution'):kind='revoked_final_solution'
                elif e.get('retained_geometric_lead'):kind='geometry_retained'
                elif tid is not None and tid in prepared:kind='prepared_geometry_reset'
                else:kind='geometry_reset_unknown_prior'
                inv[kind]+=1;per_target[str(tid)][kind]+=1
            elif k=='main_order_gap':
                gaps+=1;per_target[str(target)]['main_order_gap']+=1
    minutes=(last-first)/60 if first is not None and last is not None and last>first else None
    rate=lambda n:None if not minutes else round(n/minutes,3)
    tele=keys['w']+keys['s'];rud=keys['q']+keys['e']
    return dict(capture=folder.name,minutes=None if minutes is None else round(minutes,2),
                telegraph_inputs=tele,rudder_inputs=rud,invalidations=dict(inv),main_order_gaps=gaps,
                per_minute=dict(revoked_final_solution=rate(inv['revoked_final_solution']),
                                prepared_geometry_reset=rate(inv['prepared_geometry_reset']),
                                geometry_reset_unknown_prior=rate(inv['geometry_reset_unknown_prior']),
                                main_order_gaps=rate(gaps),navigation_inputs=rate(tele+rud)),
                per_navigation_input=None if not tele+rud else round(sum(inv.values())/(tele+rud),3),
                per_target={k:dict(v) for k,v in per_target.items()})

def main():
    rows=[audit(f.parent) for f in sorted(TRIALS.glob('*/director-training.jsonl'))]
    rows=[r for r in rows if r['telegraph_inputs']+r['rudder_inputs'] or r['invalidations'] or r['main_order_gaps']]
    total=Counter()
    for r in rows:
        total.update(r['invalidations']);total['main_order_gaps']+=r['main_order_gaps']
        total['telegraph_inputs']+=r['telegraph_inputs'];total['rudder_inputs']+=r['rudder_inputs']
    out=dict(source='evidence/telemetry/trials/*/director-training.jsonl',captures=len(rows),totals=dict(total),rows=rows)
    path=ROOT/'output/wp-reports/C3-fire-coordination-baseline.json'
    path.write_text(json.dumps(out,indent=1,ensure_ascii=False),encoding='utf8')
    print(json.dumps(dict(captures=len(rows),totals=dict(total)),ensure_ascii=False))
    for r in rows:
        print(r['capture'],r['minutes'],'nav',r['telegraph_inputs'],r['rudder_inputs'],r['invalidations'],'gaps',r['main_order_gaps'])

if __name__=='__main__':main()
