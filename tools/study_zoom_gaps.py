"""Offline ablation. Delete real observations at the zoom boundary without adding synthetic points."""
import argparse,json,math,sys
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.study_two_second_residuals import collect,stats
from tools.replay_two_second_motion import prediction
from wows_autopilot.structured_target_motion import short_motion_fit
from wows_autopilot import structured_target_motion as motion


def study(archive):
    results={}
    for row,points,full,offset,actual,_,_ in collect(archive):
        h=row['h']
        for age in (0.,.25,.5,.75,1.):
            remaining=[r for r in points if not age<row['t']-r['game_clock']<age+.63]
            gaps=[b['game_clock']-a['game_clock'] for a,b in zip(remaining,remaining[1:])]
            if not gaps or max(gaps)<=.5:continue
            values=results.setdefault(age,dict(attempted=0,full=[],gap=[],difference=[]))
            values['attempted']+=1
            # Only the diagnostic admits a gap up to a second. Same two-second
            # window, actual remaining measurements, no synthetic observations.
            with patch.object(motion,'SHORT_MAX_GAP_S',1.):
                estimate=short_motion_fit(remaining,full['speed_cap_km_s'])
            if estimate is None:continue
            a=prediction(full,h,offset,True);b=prediction(estimate,h,offset,True)
            values['full'].append(math.dist(a,actual)*1000)
            values['gap'].append(math.dist(b,actual)*1000)
            values['difference'].append(math.dist(a,b)*1000)
    return {age:dict(n=len(group['full']),eligible=group['attempted'],
                     **{k:stats(group[k]) for k in ('full','gap','difference')}) for age,group in results.items()}

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    results=study(json.loads((ROOT/'output/wp-reports/two-second-result.json').read_bytes()))
    print(results)
    args.output.write_text(json.dumps(results,indent=2),encoding='utf8')

