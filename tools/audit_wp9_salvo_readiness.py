"""WP9 baseline from archived formal battles (read-only, no inputs).

Per salvo (`shot_input` with a completed input sequence): loaded and aimed-ready guns before
the input, and the wait after nominal reload completion (previous salvo + reload) until this
salvo -- an upper bound on "reload ready but cannot salvo" time, because it also contains
time without a valid target. Release checks give a second, tighter estimate: time during
which all operational guns were loaded but fewer were aimed-ready (gaps over 1 s not counted).
"""
import json,glob,sys,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
RELOAD_S=27.;MAX_GAP_S=1.;SAME_ENGAGEMENT_S=60.

def battle(path):
    shots=[];checks=[]
    for line in open(path,encoding='utf8'):
        if '"shot_input"' not in line and '"release_check"' not in line:continue
        d=json.loads(line)
        if d.get('kind')=='shot_input' and d.get('input_sequence_complete'):
            shots.append({'t':d['input_game_clock'],'target':d.get('target_id'),'loaded':len(d.get('loaded_guns_before') or []),
                          'aimed':len(d.get('aimed_ready_guns_before') or []),'minimum':d.get('minimum_ready_guns')})
        elif d.get('kind')=='release_check':
            b=d.get('battery_readiness') or {};fp=b.get('fire_policy') or {}
            op=len(fp.get('operational_gun_ids') or []) or 4
            checks.append({'t':d['at'],'loaded':len(b.get('loaded_gun_ids') or []),'aimed':len(b.get('aimed_ready_gun_ids') or []),'operational':op})
    waits=[]
    for a,b in zip(shots,shots[1:]):
        gap=b['t']-a['t']
        if gap<=RELOAD_S+SAME_ENGAGEMENT_S and a['target']==b['target']:waits.append(max(0.,gap-RELOAD_S))
    blocked=0.;observed=0.
    for a,b in zip(checks,checks[1:]):
        dt=b['t']-a['t']
        if not 0<dt<=MAX_GAP_S:continue
        observed+=dt
        if a['loaded']>=a['operational'] and a['aimed']<a['operational']:blocked+=dt
    return shots,waits,blocked,observed

def main(out):
    rows=[];allshots=[];allwaits=[];B=O=0.
    for f in sorted(glob.glob(str(ROOT/'evidence/telemetry/trials/asymmetric-battle-*/director-training.jsonl'))):
        shots,waits,blocked,observed=battle(f)
        if not shots and not observed:continue
        rows.append({'battle':Path(f).parent.name,'salvos':len(shots),'four_aimed':sum(s['aimed']>=4 for s in shots),
                     'aimed_hist':{n:sum(s['aimed']==n for s in shots) for n in range(5)},
                     'consecutive_same_target':len(waits),'mean_wait_after_reload_s':sum(waits)/len(waits) if waits else None,
                     'loaded_not_aimed_s':blocked,'release_check_observed_s':observed})
        allshots+=shots;allwaits+=waits;B+=blocked;O+=observed
    total={'battles':len(rows),'salvos':len(allshots),'four_aimed':sum(s['aimed']>=4 for s in allshots),
           'four_loaded':sum(s['loaded']>=4 for s in allshots),
           'aimed_hist':{n:sum(s['aimed']==n for s in allshots) for n in range(5)},
           'consecutive_same_target':len(allwaits),
           'wait_after_reload_s':{'mean':sum(allwaits)/len(allwaits) if allwaits else None,
                                  'median':sorted(allwaits)[len(allwaits)//2] if allwaits else None,'max':max(allwaits,default=None)},
           'loaded_not_aimed_s':B,'release_check_observed_s':O,'loaded_not_aimed_fraction':B/O if O else None,
           'reload_s_assumed':RELOAD_S,'semantics':__doc__.strip()}
    json.dump({'total':total,'battles':rows},open(out,'w',encoding='utf8'),indent=1,ensure_ascii=False)
    print(json.dumps(total|{'semantics':'...'},ensure_ascii=False,indent=1))

if __name__=='__main__':main(sys.argv[1])
