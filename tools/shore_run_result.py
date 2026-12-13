"""Create a factual summary for a frozen single-run Shards capture."""
import json
import math
from pathlib import Path
import sys
import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter,map_coordinates
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.review_shore_contact import review
from tools.review_shards_impact import review as align

def main(folder):
    def read(name):return json.loads((folder/name).read_bytes())
    summary=read('shore_contact-summary.json');plan=read('plan.json')
    review_data=review(folder)
    impact=align(folder)
    (folder/'aligned-impact.json').write_text(json.dumps(impact,indent=2))
    c=summary.get('contact');result=dict(capture_id=summary['capture_id'],terminal=summary['terminal'],
        failure=summary['failure'],map_identity=plan['map_identity'],actual_map_identity=read('actual-map.json')['receipt']['frozen_map_identity'],
        stopped=summary['stopped_verified'],frames=impact['frames'],warnings=impact['warning_counts'],
        paused=read('end-pause-receipt.json')['state']=='paused',journal_verified=read('journal-verification.json')['published_sample_coverage_verified'])
    if c:
        t=c['game_clock'];layers=impact['clearances']['confirmed'];tip=layers['tips']['bow']
        actual=read('actual-map.json');rect=actual['report']['drawRect'];w=actual['public_map']['widthKm']
        mask=np.asarray(Image.open(ROOT/'assets/maps/13699633/23_Shards/minimap.png').convert('RGBA'))[:,:,3]>127
        pix=np.array([[(.5-tip['n']/w-rect['y'])*mask.shape[0]/rect['height']-.5],
                      [(.5+tip['x']/w-rect['x'])*mask.shape[1]/rect['width']-.5]])
        angles=[]
        for sigma in (1,2,3):
            gy,gx=[map_coordinates(d,pix,order=1)[0] for d in np.gradient(gaussian_filter(mask.astype(float),sigma))]
            angles.append(abs((c['approach_heading']-math.degrees(math.atan2(gx,-gy))+180)%360-180) if abs(gy)+abs(gx)>1e-12 else None)
        result.update(confirmed_frame=layers['sequence'],confirmed_reason=c['evidence']['reason'] if c.get('evidence') else 'obstructed',
            tip_distances_m={k:{s:round(1000*v[s],2) for s in ('minimap_km','zero_height_km','proxy_km')} for k,v in layers['tips'].items()},
            minimum_field_km=min(v['minimap_km'] for v in layers['tips'].values()),angles_deg=angles,
            warning_onsets_s={k:v['t']-t if v else None for k,v in impact['warning_firsts'].items()},
            y_onset_s=impact['y_onset']['t']-t if impact['y_onset'] else None)
        for k in ('first_downshift_for_reverse','first_reverse_engagement_pulse','first_reverse_gear'):
            obs=review_data.get(k);obs=obs[0] if isinstance(obs,list) and obs else obs
            result[k+'_s']=obs['clock']-t if obs else None
        result['sustained_reverse_s']=summary['departure']['onset_clock']-t if summary.get('departure') else None
        result['handoff_s']=summary['handoff']['elapsed_since_contact_s'] if summary.get('handoff') else None
        result['handoff_tips']=summary['handoff']['observed']['route_capsule'] if summary.get('handoff') else None
    result.update(relapses=review_data['relapse_count'],blocked=review_data['escape_blocked_count'],
        approach_inputs=len(summary['approach_inputs']),formal_inputs=len(summary['formal_inputs']),
        stop_inputs=(summary['stop_recovery'] or {}).get('reserved_key_inputs'),
        observed_stop=(summary['stop_recovery'] or {}).get('stopped_evidence'))
    (folder/'shore-single-run-verdict.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:result.get(k) for k in ('terminal','failure','frames','angles_deg','minimum_field_km','handoff_s','stopped','paused')}))
if __name__=='__main__':main(Path(sys.argv[1]))
