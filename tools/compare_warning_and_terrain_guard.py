"""Compare first warning with the 16-second terrain forecast on each actual approach."""
from datetime import datetime,timezone
from pathlib import Path
import json,sys
import numpy as np
from scipy.ndimage import map_coordinates
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.land_distance import field_cache_path,read_cached_field
from wows_autopilot.map_visualization import MapVisualizationAssets
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.collision_state import collision_danger_snapshot,warning_level

def clearance(field,points,width,height):
    # Use the known hull capsule. Subtract half a station spacing and half the
    # field lattice diagonal for conservative spatial interpolation.
    stations=np.linspace(-(.28205-.0336),.28205-.0336,17)[None,:]
    a=np.radians([p['heading_degrees'] for p in points])[:,None]
    x=np.array([p['x']-width/2 for p in points])[:,None]+np.sin(a)*stations
    n=np.array([p['north']-height/2 for p in points])[:,None]+np.cos(a)*stations
    values=map_coordinates(field.field,[(field.n0-n)/field.dn,(x-field.x0)/field.dx],order=1,mode='nearest')
    temporal=.5*np.max(np.hypot(np.diff(x,axis=0),np.diff(n,axis=0))) if len(points)>1 else 0.
    return float(np.min(values)-.0336-(stations[0,1]-stations[0,0])/2-.5*np.hypot(field.dx,field.dn)-temporal)

def review(folder):
    summary=json.loads((folder/'shore_contact-summary.json').read_bytes());c=summary.get('contact')
    if not c:return None
    arena=json.loads((folder/'actual-map.json').read_bytes())['public_map'];w,h=arena['widthKm'],arena['heightKm']
    end=c['game_clock'];ref=MapVisualizationAssets(ROOT);field=None
    model,_=load_shared_motion(ROOT);observer=MotionObserver(model.parameters,w,h,allow_moving_start=True,dynamics=model)
    builder=WorldBuilder(static_maps=load_default_static_maps());first={};samples=0
    with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as fp:
        for f in map(json.loads,fp):
            t=f['game_clock']
            if t>end:break
            world=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
            motion,current=observer.update(world)
            if t<end-90:continue
            if field is None:field=read_cached_field(field_cache_path(ROOT,ref.resolve(arena['mapName'],frame=f),w,h))
            samples+=1
            level=warning_level(collision_danger_snapshot(f))
            if level in (2,3):first.setdefault('level'+str(level),t-end)
            p=validate_navigation(world,f,motion,current,model.parameters,arena,[],t,dynamics=model)
            if any(h['kind']=='public_obstacle' for h in p['hazards']):first.setdefault('current_proxy_guard',t-end)
            if p['trajectories'] and min(clearance(field,b['points'],w,h) for b in p['trajectories'])<.300:
                first.setdefault('candidate_field_guard',t-end)
    return dict(capture=folder.name,observations=samples,first_relative_s=first)
if __name__=='__main__':
    dirs=ROOT/'evidence/telemetry/trials';out=[review(d) for d in sorted(dirs.glob('wp6-*')) if (d/'shore_contact-summary.json').is_file()]
    (ROOT/'output/wp-reports/WP6-warning-vs-guard.json').write_text(json.dumps(out,indent=2));print(out)
