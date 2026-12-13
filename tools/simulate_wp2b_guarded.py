"""Apply the real Python execution guard to each proposed offline helm pulse."""
import json,math,sys,subprocess,shutil,os
from tempfile import TemporaryDirectory
from dataclasses import replace
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.control_rollout import MotionState,Controls
from wows_autopilot.navigation_validation import validate_navigation
from wows_autopilot.world_state import Battlefield,ShipState

def run(route,count,reference=None,estimated=False):
    model,_=load_shared_motion(ROOT)
    arena=json.loads((ROOT/'evidence/telemetry/trials/asymmetric-battle-20261206T110517292028Z/director-public-map.json').read_bytes())
    if os.environ.get('WP2B_TRIAL_DESIGN'):
        arena=json.loads(Path(os.environ['WP2B_TRIAL_DESIGN']).read_bytes())['public_map']
    width,height=arena['widthKm'],arena['heightKm']
    with subprocess.Popen(['node','tools/simulate_wp2b_route.cjs',str(route),str(count),'--guarded']+(['--estimated'] if estimated else [])+(['--holdout'] if '--holdout' in sys.argv else []),cwd=ROOT,
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,encoding='utf8',
                          env={**os.environ, **({'WP2B_REFERENCE_DIRECTOR':str(reference)} if reference else {})}) as child:
        for line in child.stdout:
            d=json.loads(line)
            if not (d.get('validate') or d.get('observe')):
                print(d);continue
            s=d['own'];cmd=d.get('wish');applied=d['applied'];t=d['t']
            state=MotionState(s['x']+width/2,s['n']+height/2,s['h'],s['speed'],s['rudder'],s['yaw'],s['power'],s['enginePreviousGear'],s['down'],s['courseSlip'],s['turnDrag'],s['cruising'])
            ship=ShipState(1,1,True,'Battleship',True,76100,76100,(0.,0.),(state.x/width,1-state.north/height),s['h'],None,None,False,None)
            w=Battlefield('synthetic-wp2b',1,int(2*t)+1,t,0.,arena['mapName'],'synthetic-training',1,s['speed'],applied['gear'],applied['rudder'],math.radians(30)*s['rudder'],.03,(ship,),(),(),width,height)
            if estimated:
                if d.get('observe'):
                    if t==0:observer=MotionObserver(model.parameters,width,height,dynamics=model)
                    w=replace(w,ships=(replace(ship,metric_xz_km=(state.x,state.north)),))
                    estimate,_=observer.update(w)
                    answer=dict(speed=estimate.speed_knots,yaw=estimate.yaw_rate_deg_s,power=estimate.engine_power,
                        enginePreviousGear=estimate.engine_previous_gear,down=estimate.engine_downshift,
                        courseSlip=estimate.course_slip_deg,turnDrag=estimate.turn_drag_fraction,cruising=estimate.engine_cruising)
                    child.stdin.write(json.dumps(answer)+'\n');child.stdin.flush();continue
                state=estimate
            frame=dict(schema=2,battle_started=True,session=w.source_session,battle_serial=1,sequence=w.sequence,game_clock=t,visible_torpedoes=[])
            v=validate_navigation(w,frame,state,Controls(cmd['gear'],cmd['rudder']),model.parameters,arena,[],t,dynamics=model)
            if any(h['kind']=='navigation_observation_unavailable' for h in v['hazards']):
                child.kill();raise ValueError(v['hazards'])
            child.stdin.write(json.dumps(dict(allowed=v['allowed']))+'\n');child.stdin.flush()
        if child.wait():raise RuntimeError('route simulation failed')
if __name__=='__main__':
    route,count=map(int,sys.argv[1:3])
    if '--before' in sys.argv:
        with TemporaryDirectory() as td:
            root=Path(td)
            for f in (ROOT/'wows_autopilot').glob('*.js'):shutil.copyfile(f,root/f.name)
            ref=root/'battle_director.js';shutil.copyfile(ROOT/'output/wp-plans/WP2b/battle_director.before.js',ref)
            run(route,count,ref,estimated="--estimated" in sys.argv)
    else:run(route,count,estimated="--estimated" in sys.argv)
