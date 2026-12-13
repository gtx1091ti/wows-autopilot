"""Fit independent inward and along-shore displacement on the three observed contact windows."""
from pathlib import Path
import json,math
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt,gaussian_filter,map_coordinates
from scipy.optimize import least_squares
ROOT=Path(__file__).resolve().parents[1]
CAPTURES=(('wp6-shore-20261207T050132Z','22_tierra_del_fuego',650),
          ('wp6-s2-shards-20261207T064810Z','23_Shards',825),
          ('wp6-s3-shards-20261207T070622Z','23_Shards',692))
def fit_case(cap,key,seq,tangent_tau_upper_s=6.):
    folder=ROOT/'evidence/telemetry/trials'/cap
    actual=json.loads((folder/'actual-map.json').read_bytes());rect=actual['report']['drawRect'];w=actual['public_map']['widthKm']
    src=ROOT/'assets/maps/13699633'/key/'minimap.png'
    mask=np.asarray(Image.open(src).convert('RGBA'))[:,:,3]>127
    signed=distance_transform_edt(~mask)-distance_transform_edt(mask)
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
        points=[]
        for f in map(json.loads,fp):
            if not seq-10<=f['sequence']<=seq+16:continue
            o=f['own_ship'];mp=f['components']['visible_entities'][str(o['uiId'])]['mapPosition'];pos=o['position']
            gear=next(row['data']['state'] for row in f['components']['global']['cruise'] if row['data']['type']==0)
            points.append((f['sequence'],f['game_clock'],np.array([pos['x'],pos['z']])*f['world_units']['native_unit_meters'],mp,gear))
    idx=next(i for i,v in enumerate(points) if v[0]==seq);_,t0,pos0,mp,_=points[idx]
    tx=(mp['position']['x']-.5)*w+.28205*math.sin(mp['yaw']);tn=(.5-mp['position']['y'])*w+.28205*math.cos(mp['yaw'])
    pix=np.array([[(.5-tn/w-rect['y'])*mask.shape[0]/rect['height']-.5],[(.5+tx/w-rect['x'])*mask.shape[1]/rect['width']-.5]])
    gy,gx=[map_coordinates(d,pix,order=1)[0] for d in np.gradient(gaussian_filter(signed,2))]
    inward=np.array([-gx,gy]);inward/=np.linalg.norm(inward);tangent=np.array([-inward[1],inward[0]])
    axes=np.stack([inward,tangent]);pre=[v for v in points[:idx] if t0-4<=v[1]<=t0-1]
    velocity=axes@np.polyfit([v[1]-t0 for v in pre],[v[2]-pos0 for v in pre],1)[0]
    after=[]
    for v in points[idx+1:]:
        if v[4]<0 or v[1]-t0>4 or (cap.startswith('wp6-s3') and v[0]>698):break
        after.append(v)
    t=np.array([v[1]-t0 for v in after]);obs=np.array([axes@(v[2]-pos0) for v in after])
    def predict(par):
        retain=np.array(par[:2]);tau=np.array(par[2:])
        return velocity*retain*tau*(-np.expm1(-t[:,None]/tau))
    optim=least_squares(lambda p:(predict(p)-obs).ravel(),[.15,.6,1.,2.],bounds=([0,0,.1,.1],[1,1,6.,tangent_tau_upper_s]))
    pred=predict(optim.x);res=pred-obs
    return dict(capture=cap,anchor=seq,normal=inward.tolist(),tangent=tangent.tolist(),
        incoming_m_s=velocity.tolist(),incidence_deg=math.degrees(math.atan2(abs(velocity[1]),velocity[0])),
        frames=[v[0] for v in after],time_s=t.tolist(),observed_normal_tangent_m=obs.tolist(),
        fit_normal_tangent_m=pred.tolist(),retain=optim.x[:2].tolist(),tau_s=optim.x[2:].tolist(),
        residual_rmse_m=float(np.sqrt(np.mean(np.sum(res**2,axis=1)))),max_residual_m=float(np.linalg.norm(res,axis=1).max()),
        rank=int(np.linalg.matrix_rank(optim.jac,tol=1e-6)))
if __name__=='__main__':
    rows=[fit_case(*c) for c in CAPTURES]
    (ROOT/'output/wp-reports/WP6-contact-response-fit.json').write_text(json.dumps(rows,indent=2))
    high=rows[:-1]+[fit_case(*CAPTURES[-1],tangent_tau_upper_s=12.)]
    (ROOT/'output/wp-reports/WP6-contact-response-refit12.json').write_text(json.dumps(high,indent=2))
    for v in rows:print(v['capture'],v['frames'],v['incidence_deg'],v['retain'],v['tau_s'],v['residual_rmse_m'],v['rank'])
