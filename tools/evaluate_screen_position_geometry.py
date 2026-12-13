"""Offline pose reconstruction from owned projection nodes, then enemy UI rays.

No image recognition, game process access or input injection. Marker-height and
camera-intrinsic assumptions are tested, never promoted from names alone.
"""
import json,sys,hashlib
from pathlib import Path
from datetime import datetime,timezone
import numpy as np
from scipy.optimize import least_squares
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tools'))
from wows_autopilot.world_state import WorldBuilder,component_rows
from validate_replay_rudder import read_track


def axes(yaw,pitch,roll):
    right=np.array([np.cos(yaw),0.,-np.sin(yaw)])
    ahead=np.array([np.sin(yaw),0.,np.cos(yaw)])
    down=np.sin(pitch)*ahead-np.cos(pitch)*np.array([0.,1.,0.])
    forward=np.cos(pitch)*ahead+np.sin(pitch)*np.array([0.,1.,0.])
    return np.array([np.cos(roll)*right+np.sin(roll)*down,-np.sin(roll)*right+np.cos(roll)*down,forward])


def main():
    capture=ROOT/'evidence/telemetry/trials/moving-aim-20261204T064907925535Z/frames.jsonl'
    payload=capture.read_bytes();schema=json.loads((ROOT/'sandbox/references/motion-research/schema-audit/field-index.json').read_text())
    track,*_=read_track(Path('D:/Games/World_of_Warships/replays/20261204_155227_PGSB210-Schlieffen_00_CO_ocean.wowsreplay'),schema)
    audit=json.loads((ROOT/'output/visible-motion-sources-review.json').read_text())
    offset=next(r['offset_s'] for r in audit['encounters'] if r['capture']==capture.parent.name)
    builder=WorldBuilder();results=[]
    for line in payload.splitlines():
        f=json.loads(line);world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        camera=component_rows(f,'camera')[0];stage=component_rows(f,'stage')[0];projection=f.get('point_projection',{})
        points=projection.get('points',[]);age=world.game_clock-projection.get('projection_game_clock',-999.)
        if camera.get('isBinocular') is not True or camera.get('isAnimating') or len(points)<5 or not 0<=age<=.1:continue
        if any(p.get('screen',{}).get('behindCamera') is not False for p in points):continue
        enemy,=[s for s in world.ships if not s.own and s.alive];own=next(s for s in world.ships if s.own)
        raw=f['components']['visible_entities'][str(enemy.entity_id)];screen=raw.get('screenPosition',{})
        if screen.get('behindCamera') is not False or not enemy.metric_xz_km:continue
        xyz=np.array([[p['world_position_native'][a] for a in ('x','y','z')] for p in points])
        uv=np.array([[p['screen']['position'][a] for a in ('x','y')] for p in points])
        center=np.array([stage['width']/2,stage['height']/2]);focal=stage['width']/(2*np.tan(camera['frustumAngle']/2))
        own_position=np.array([f['own_ship']['position'][a] for a in ('x','y','z')]);base_yaw=camera['yaw']
        def project(params,points=xyz):
            rotation=axes(base_yaw+params[3],params[4],params[5]);relative=(points-params[:3])@rotation.T
            return center+focal*relative[:,:2]/relative[:,2,None]
        def residual(params):return (project(params)-uv).ravel()
        initial=[own_position[0],5.,own_position[2],0.,-.01,0.]
        lower=[own_position[0]-50,.01,own_position[2]-50,-.1,-.3,-.1]
        upper=[own_position[0]+50,100.,own_position[2]+50,.1,.3,.1]
        fit=least_squares(residual,initial,bounds=(lower,upper),max_nfev=300,x_scale='jac')
        reprojection=float(np.sqrt(np.mean(residual(fit.x)**2)))
        record={'frame':world.sequence,'projection_age_s':age,'fit_success':bool(fit.success),'fit_rmse_ui_pixels':reprojection,
            'camera_position_native':fit.x[:3].tolist()}
        if reprojection>.2:results.append(record);continue
        pixel=np.array([screen['position']['x'],screen['position']['y']]);rotation=axes(base_yaw+fit.x[3],fit.x[4],fit.x[5])
        ray=np.array([*(pixel-center)/focal,1.])@rotation
        height=screen.get('heightOffset',0.);camera_position=fit.x[:3]
        # Ray to marker, then subtract the proposed world-space marker height.
        delta=camera_position-np.array([0,height,0])-own_position
        distance=raw['distance']['distanceToShipBW'];aa=ray@ray;bb=2*(ray@delta);cc=delta@delta-distance**2
        discriminant=bb*bb-4*aa*cc
        if discriminant<0:results.append(dict(record,reconstruction='no_sphere_intersection'));continue
        lambdas=[v for v in ((-bb+np.sqrt(discriminant))/(2*aa),(-bb-np.sqrt(discriminant))/(2*aa)) if v>0]
        if len(lambdas)!=1:results.append(dict(record,reconstruction='ambiguous_ray'));continue
        reconstructed=camera_position+lambdas[0]*ray-np.array([0,height,0])
        t=world.game_clock+offset;truth=np.array([np.interp(t,track[:,0],track[:,1]),np.interp(t,track[:,0],track[:,2])])
        projected=reconstructed[[0,2]]*1000*world.native_unit_km;map_position=np.array(enemy.metric_xz_km)*1000
        record.update(reconstruction='candidate',map_error_game_m=float(np.linalg.norm(map_position-truth)),
            projected_error_game_m=float(np.linalg.norm(projected-truth)),
            reconstructed_base_height_native=float(reconstructed[1]),marker_height_native=height)
        results.append(record)
    good=[r for r in results if r.get('reconstruction')=='candidate']
    report={'source_sha256':hashlib.sha256(payload).hexdigest(),'frames_examined':len(results),'candidate_frames':len(good),'frames':results,
        'scope':'One recorded acquisition sequence; projection/marker timestamps differ by up to 0.1s. Intrinsics and marker semantics are hypotheses.',
        'game_inputs_sent':0,'live_position_reconstruction_verified':False}
    if good:
        report['metrics']={k:{'median':float(np.median([r[k] for r in good])),'p90':float(np.percentile([r[k] for r in good],90))}
            for k in ('fit_rmse_ui_pixels','map_error_game_m','projected_error_game_m','reconstructed_base_height_native')}
    (ROOT/'output/screen-position-geometry-review.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='frames'},indent=2))


if __name__=='__main__':main()
