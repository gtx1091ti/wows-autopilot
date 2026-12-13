"""WP9 offline acceptance on synthetic scenarios: planner vs hold / reactive baselines."""
import sys,json,os,random,time
from multiprocessing import Pool
from math import sin,cos,radians
import os;ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)));STAGE=ROOT
sys.path.insert(0,STAGE)
from dataclasses import replace
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot import salvo_angle as sa
M=T=K=None;CRUISE={}
def init():
    global M,T,K
    c=json.load(open(ROOT+'/output/controlled-motion-candidate-v8.json',encoding='utf8'))
    p=motion_parameters(json.load(open(ROOT+'/output/live-motion-profile.json',encoding='utf8')),c)
    M=HeadingCaptureController(p,kinematics=c['parameters']);K=M.kinematics.get('km_per_second_per_knot',p.km_per_second_per_knot)
    b=json.load(open(ROOT+'/assets/parameters/13699633/PGSB210_Schlieffen.json'))
    ref=json.load(open(ROOT+'/output/shiptool-schlieffen-reference.json',encoding='utf8'))['ships'][0]
    T=sa.schlieffen_turrets(b['raw_ship'],ref['A_Hull']['ANGLES'])
def cruise(g):
    if g not in CRUISE:
        s=MotionState(0.,0.,0.,0.,0.,0.,0.)
        for _ in range(400):s=M.advance(s,Controls(g,0),.5)
        CRUISE[g]=replace(s,x=0.,north=0.)
    return CRUISE[g]
def scenario(i):
    r=random.Random(1000+i)
    g=r.choice((2,3,4));brg=r.uniform(-180,180);d=r.uniform(10,16)
    moving=r.random()<.5;course=r.uniform(0,360);v=20*K if moving else 0.
    band=r.choice(('full','angled'))
    return dict(i=i,gear=g,bearing=brg,distance=d,moving=moving,target_course=course,
                deadline=round(r.uniform(3,27)*2)/2,aim=brg if r.random()<.5 else r.uniform(-180,180),band=band,
                target=dict(x=d*sin(radians(brg)),north=d*cos(radians(brg)),vx=v*sin(radians(course)),vn=v*cos(radians(course))))
def bandof(kind):
    return sa.AngleBand(37.,144.,0) if kind=='full' else sa.AngleBand(36.,56.,0)
def summarize(x):
    if x is None:return None
    return {k:x[k] for k in ('in_band','all_ready','ready_mounts','ready_but_blocked_s','relative_at_deadline')}
def run(i):
    sc=scenario(i);s=cruise(sc['gear']);cur=Controls(sc['gear'],0);band=bandof(sc['band'])
    kw=dict(aim_relative=sc['aim'])
    t0=time.time();plan=sa.plan_salvo_turn(M,s,cur,sc['target'],T,band,sc['deadline'],**kw);dt=time.time()-t0
    long=sa.planned_trace_metric(M,s,cur,sc['target'],T,band,sc['deadline'],plan,**kw)
    out=dict(sc,plan={k:plan[k] for k in ('kind','rudder','open_at_s','release_at_s','feasible','in_band','all_ready','ready_mounts','turret_traverse_direction','turn_agrees_with_turrets','evaluated')},
             plan_seconds=dt,planner=summarize(long)|{'all_ready':plan['all_ready'],'in_band':plan['in_band']},
             hold=summarize(sa.baseline_hold(M,s,cur,sc['target'],T,band,sc['deadline'],**kw)),
             react_after=summarize(sa.baseline_reactive(M,s,cur,sc['target'],T,band,sc['deadline'],**kw)),
             react_now=summarize(sa.baseline_reactive(M,s,cur,sc['target'],T,band,sc['deadline'],react_at=0.,**kw)))
    return out
if __name__=='__main__':
    n=int(sys.argv[2]);workers=int(sys.argv[3])
    with Pool(workers,initializer=init) as p:res=p.map(run,range(n),chunksize=4)
    json.dump(res,open(sys.argv[1],'w'),indent=1);print('done',len(res))
