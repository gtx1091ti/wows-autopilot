"""WP10 offline acceptance: pursuit time vs straight-line lower bound (open water)."""
import sys,json,random,time
from multiprocessing import Pool
from math import sin,cos,radians
from dataclasses import replace
import os;ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)));STAGE=ROOT
sys.path.insert(0,STAGE)
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot import pursuit as pu
M=None;CR={}
def init():
    global M
    c=json.load(open(ROOT+'/output/controlled-motion-candidate-v8.json',encoding='utf8'))
    p=motion_parameters(json.load(open(ROOT+'/output/live-motion-profile.json',encoding='utf8')),c)
    M=HeadingCaptureController(p,kinematics=c['parameters'])
def cruise(g,h):
    if g not in CR:
        s=MotionState(0.,0.,0.,0.,0.,0.,0.)
        for _ in range(400):s=M.advance(s,Controls(g,0),.5)
        CR[g]=replace(s,x=0.,north=0.)
    return replace(CR[g],heading_deg=h)
def scenario(i):
    r=random.Random(7000+i);K=.0026854
    brg=r.uniform(0,360);d=r.uniform(22,32);course=r.uniform(0,360);v=r.uniform(12,30)*K
    return dict(i=i,gear=r.choice((2,3,4)),own_heading=r.uniform(0,360),bearing=brg,distance=d,target_course=course,target_knots=v/K,range_km=19.8,
                target=dict(x=d*sin(radians(brg)),north=d*cos(radians(brg)),vx=v*sin(radians(course)),vn=v*cos(radians(course))))
def run(i):
    sc=scenario(i);s=cruise(sc['gear'],sc['own_heading']);cur=Controls(sc['gear'],0)
    planner=pu.PursuitPlanner(M,gears=(3,4),rudders=(1,2))
    lb=pu.straight_line_lower_bound(s,sc['target'],sc['range_km'],planner.speed_kms(4))
    out=dict(sc,lower_bound_s=lb)
    for name,pol in (('pure_full',pu.pure_pursuit_policy(planner,sc['target'],sc['range_km'])),
                     ('lead_full',pu.lead_policy(planner,sc['target'],sc['range_km'])),
                     ('joint',pu.joint_policy(planner,sc['target'],sc['range_km']))):
        t0=time.time();res=pu.run_pursuit(M,s,cur,sc['target'],sc['range_km'],pol);res['cpu_s']=time.time()-t0;out[name]=res
    return out
if __name__=='__main__':
    n=int(sys.argv[2]);w=int(sys.argv[3])
    with Pool(w,initializer=init) as p:res=p.map(run,range(n),chunksize=2)
    json.dump(res,open(sys.argv[1],'w'),indent=1);print('done',len(res))
