"""Trace nonoverlapping high-error heading windows to subsequent issued and observed controls."""
import argparse
import json
from collections import Counter
from pathlib import Path
from analyze_secondary_convergence import read


def audit(folder,report):
    orders=[];inputs=[];validations=[]
    for e in read(folder/'director-training.jsonl'):
        if e.get('kind')=='director_strategy':orders.append(e['proposal'])
        if e.get('kind')=='scoped_input':
            receipt=e['receipt']
            if receipt.get('key') in ('q','e','w','s'):inputs.append((receipt['now_game'],receipt['key']))
        if e.get('kind')=='tactical_decision':
            v=(e.get('navigation') or {}).get('latest_execution_validation') or {}
            if v.get('validation_game_clock') is not None:
                validations.append((v['validation_game_clock'],v.get('allowed'),v.get('status')))
    by_seq={p['sourceSequence']:p for p in orders}
    frames=[]
    for f in read(folder/'director-frames.jsonl'):
        axes={a['data']['type']:a['data']['state'] for a in f['components']['global'].get('cruise',[])}
        if 0 in axes and 1 in axes:frames.append((f['game_clock'],axes[0],axes[1]))
    candidates=sorted((r for r in report['attribution'] if r['horizon']==15 and r['planned_m']>=100),
                      key=lambda r:-r['planned_m'])
    kept=[]
    for row in candidates:
        initial=by_seq[row['seq']];t=initial['issuedAt']
        if any(abs(t-k['clock'])<15.26 for k in kept):continue
        def state(p):
            strategy=p['strategy'];guard=strategy.get('navigationGuard') or {}
            return dict(seq=p['sourceSequence'],seconds=p['issuedAt']-t,target=p['tactical'].get('target'),
                        mode=strategy['mode'],guard=guard.get('reason'),helm=p['execution']['steeringProposal'],
                        observed_torpedoes=p['diagnostics']['director']['observedTorpedoes'])
        start=state(initial)
        updates=[state(p) for p in orders if t<p['issuedAt']<=t+15]
        first=next((a for a in updates if a['helm']!=start['helm']),None)
        rudder_change=next((a for a in updates if a['helm']['rudder']*start['helm']['rudder']<0),None)
        observed=next((dict(seconds=stamp-t,gear=g,rudder=r) for stamp,g,r in frames
                       if rudder_change and rudder_change['seconds']<=stamp-t<=15 and r*start['helm']['rudder']<0),None)
        kept.append(dict(clock=t,initial=start,first_helm_change=first,first_opposite_order=rudder_change,
                         helm_key_receipts=[dict(after_s=stamp-t,key=key) for stamp,key in inputs if t<=stamp<=t+15],
                         execution_checks=[dict(after_s=stamp-t,allowed=allowed,status=status) for stamp,allowed,status in validations if t<=stamp<=t+15],
                         observed_opposite_after_order=observed,planned_position_error_m=row['planned_m'],
                         recorded_controls_error_m=row['recorded_controls_m'],
                         guard_reasons=dict(Counter(u['guard'] or 'none' for u in [start,*updates]))))
    return dict(capture=folder.name,total_overlapping=len(candidates),episodes=kept,
                scope='Heading windows with endpoint error >=100 m, selected largest first with 15.26 s separation. Later hazard observations identify context, not whether a course change was necessary.')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('folder',type=Path);ap.add_argument('report',type=Path);ap.add_argument('output',type=Path)
    a=ap.parse_args();result=audit(a.folder,json.loads(a.report.read_bytes()))
    a.output.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(result['total_overlapping'],len(result['episodes']))
    for r in result['episodes']:print(r['initial']['seq'],round(r['planned_position_error_m']),round(r['recorded_controls_error_m']),r['guard_reasons'])
