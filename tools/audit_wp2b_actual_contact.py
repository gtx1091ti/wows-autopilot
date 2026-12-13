"""Independent row-by-row terrain selection and latch window audit."""
from pathlib import Path
from collections import Counter
import csv,json,math,sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
f=Path(sys.argv[1])
read=lambda p:json.loads((f/p).read_bytes())
lines=lambda p:[json.loads(s) for s in (f/p).read_text(encoding='utf8').splitlines() if s]
s=read('summary.json');decision=lines('route.jsonl');points=lines('hull-clearance-all-frames.jsonl')
checks=[];af=[];fast=[];seen=set()
for r in decision:
    g=r.get('terrain_guard') or {}
    if not(r.get('terrain_recovery') and r.get('estimated_speed_knots',0)>17):continue
    fast.append(r['sequence'])
    if g.get('candidateCount') is not None:
        af.append({'sequence':r['sequence'],'desired':r['desired'],'tied':g.get('tied')})
    if (g.get('eligibleForwardTurns') or 0)>0:
        top=g.get('rankedForward') or []
        c=top[0] if top else {}
        delta=abs((c.get('heading',0)-r['pose']['h']+180)%360-180)
        good=bool(top and r['desired']['telegraph']>0 and r['desired']['telegraph']==c.get('gear') and delta>0 and c.get('turn',0)>0 and abs(delta-c['turn'])<1e-6)
        checks.append(dict(sequence=r['sequence'],desired=r['desired'],heading=r['pose']['h'],selected_heading=c.get('heading'),angle_deg=delta,
                           estimated_kn=r['estimated_speed_knots'],hud_kn=r['hud_speed_knots'],ranked=top,passes=good,
                           actual_pulse=r['input'],guard_allowed=r.get('guard_allowed')))
contact=s.get('contact_latch');outcome=s.get('contact_outcome')
paired=read('paired-paths.json')
def distribution(v):
    return dict(min=min(v),max=max(v)) if v else None
def minimum(label,point):
    m=min(points,key=lambda v:v[label][point]['clearance_km']);return dict(seq=m['sequence'],km=m[label][point]['clearance_km'],circle=m[label][point]['circle'])
output=dict(coverage=len(points),first=points[0]['sequence'],last=points[-1]['sequence'],collision_ui_counts=dict(Counter(o['label'] for p in points for o in p['collision_ui'].get('observations',[]))),
    high_speed_recovery_frames=fast,criterion_a=af,criterion_b=checks,confirmed_b=[v['sequence'] for v in checks if v['passes']],
    contact=contact,outcome=outcome,clearance_minima={k:{which:minimum(k,which) for which in ('bow','stern')} for k in ('route_capsule','review_approx')},
    matched_baseline_frames=len(paired),unchanged_paths=sum(v['same_path_within_roundoff'] for v in paired),different_paths=[v['sequence'] for v in paired if not v['same_path_within_roundoff']],max_path_delta_m=max((v['max_separation_m'] for v in paired),default=None))
if contact:
    t0=contact['current']['game_clock']
    rows=[dict(sequence=p['sequence'],dt=p['game_clock']-t0,hud_kn=p['speed_knots'],gear=p['telegraph'],rudder=p['rudder']) for p in points if -2<=p['game_clock']-t0<=10]
    with (f/'latch-speed-window.csv').open('w',encoding='utf8',newline='') as out:
        writer=csv.DictWriter(out,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    fig,ax=plt.subplots(figsize=(8,3.5),layout='constrained');ax.plot([r['dt'] for r in rows],[r['hud_kn'] for r in rows],'o-');ax.axvline(0,ls=':',color='black');ax.set(xlabel='Seconds relative to latch',ylabel='HUD speed (kn)',xlim=(-2,10));fig.savefig(f/'latch-speed-window.png',dpi=150);plt.close(fig)
    output.update(window_samples=len(rows),window_actual_times_s=distribution([r['dt'] for r in rows]),peak_to_trough_kn=distribution([r['hud_kn'] for r in rows]))
(f/'frame-audit.json').write_text(json.dumps(output,indent=2),encoding='utf8')
print({k:output[k] for k in ('coverage','collision_ui_counts','confirmed_b','unchanged_paths','max_path_delta_m','clearance_minima')})
