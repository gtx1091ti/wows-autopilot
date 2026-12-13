"""WP9 / C3: build a salvo angle by the reload deadline (offline local planner).

The strategic layer states, through the intent, a target, the side to use, an angle band
(target bearing relative to the bow, on that side) and a deadline (the main battery reload
completion time). This planner searches rudder programs with the calibrated motion model:
hold the current rudder until an opening time, apply rudder, return the rudder to centre
at a release time. It simulates the hull and the four turrets together (turret traverse
rate from GameParams) and picks the program that, at the deadline, has the target inside
the band with every mount in arc and aligned, using the least rudder.

Nothing here sends inputs or authorises a salvo; it returns open/release times and the
predicted readiness. Target motion is a constant-velocity hypothesis supplied by the caller.
"""
from dataclasses import dataclass
from math import atan2,degrees,isfinite
from .control_rollout import Controls,rollout
from .tactical_rehearsal import TurretBank,Turret

DT=.5
SETTLE_S=1.            # all mounts must stay ready this long after the deadline
SEARCH_STEP_S=2.       # coarse open/release time grid
REFINE_STEP_S=.5       # refinement grid around the coarse choice
REFINE_RADIUS_S=2.
AFTER_DEADLINE_S=20.   # horizon used to measure how late an infeasible plan becomes ready
RUDDERS=(-2,-1,1,2)
FALLBACK_CANDIDATES=8


def signed(angle):return (angle+180)%360-180


def relative_bearing(state,target,t):
    tx=target['x']+target.get('vx',0.)*t;tn=target['north']+target.get('vn',0.)*t
    return signed(degrees(atan2(tx-state.x,tn-state.north))-state.heading_deg)


@dataclass(frozen=True)
class AngleBand:
    """Target bearing off the bow, in degrees, on `side` (+1 starboard, -1 port, 0 either)."""
    low: float
    high: float
    side: int=0

    def __post_init__(self):
        if not 0<=self.low<self.high<=180:raise ValueError('band must satisfy 0 <= low < high <= 180')
        if self.side not in (-1,0,1):raise ValueError('side must be -1, 0 or 1')

    def contains(self,relative):
        if self.side and relative*self.side<0 and abs(relative)>1e-9:return False
        return self.low<=abs(relative)<=self.high

    def center(self,relative):
        side=self.side or (1 if relative>=0 else -1)
        return side*(self.low+self.high)/2


def schlieffen_turrets(raw_ship,orientations):
    """Main battery mounts from local GameParams plus hull mount orientations."""
    return [Turret(name,orientations[name],tuple(m['horizSector']),tuple(map(tuple,m['deadZone'])),m['rotationSpeed'][0],m['numBarrels'])
            for name,m in raw_ship['A_Artillery'].items() if name.startswith('HP_') and isinstance(m,dict) and m.get('ammoList')]


def full_battery_band(turrets,side=0,step=.25):
    """Widest contiguous |bearing| interval where every mount can bear (on either side)."""
    ok=[all(t.can_bear(a) and t.can_bear(-a) for t in turrets) for a in [i*step for i in range(int(180/step)+1)]]
    best=(0,-1);start=None
    for i,v in enumerate(ok+[False]):
        if v and start is None:start=i
        if not v and start is not None:
            if i-1-start>best[1]-best[0]:best=(start,i-1)
            start=None
    if best[1]<0:return None
    return AngleBand(best[0]*step,best[1]*step,side)


def simulate(model,state,current,program,target,turrets,aim_relative,*,horizon,clearance_at=None,input_delay=.12):
    """Hull + turret trace. Returns rows (t, state, relative, ready_count, all_ready) and min clearance."""
    if sum(d for _,d in program)<horizon-1e-9:program=list(program)+[(program[-1][0],horizon-sum(d for _,d in program))]
    trace=rollout(state,program,model.parameters,dt=DT,initial_controls=current,feedback_period=DT,
                  step_function=model.advance,initial_input_delay=input_delay)
    bank=TurretBank(turrets,aim_relative);rows=[];previous=0.;clear=float('inf')
    rel0=relative_bearing(state,target,0.);status=bank.advance(rel0,0.)
    rows.append((0.,state,rel0,sum(r['in_arc'] and r['aligned'] for r in status),status))
    for t,s in trace:
        if t>horizon+1e-9:break
        rel=relative_bearing(s,target,t);status=bank.advance(rel,t-previous);previous=t
        rows.append((t,s,rel,sum(r['in_arc'] and r['aligned'] for r in status),status))
        if clearance_at is not None:
            c=clearance_at(t,s);clear=min(clear,c)
            if not isfinite(c) or c<0:break
    return rows,clear


def assess(rows,band,deadline,count,clear):
    at=[r for r in rows if r[0]>=deadline-1e-9]
    if not at or at[0][0]>deadline+DT:return None
    window=[r for r in at if r[0]<=deadline+SETTLE_S+1e-9]
    first_ready=next((r[0] for r in at if r[3]==count and band.contains(r[2])),None)
    d=at[0]
    return {'relative_at_deadline':d[2],'in_band':band.contains(d[2]),'ready_mounts':d[3],
            'all_ready':all(r[3]==count and band.contains(r[2]) for r in window),
            'yaw_rate_at_deadline':d[1].yaw_rate_deg_s,'speed_at_deadline':d[1].speed_knots,
            # Rows sit on the input-delay grid; the first row at or after the deadline is t=0 of the wait.
            'ready_but_blocked_s':None if first_ready is None else max(0.,first_ready-d[0]),
            'clear':clear>=0,'min_clearance_km':clear}


def programs(gear,current_rudder,deadline,step=SEARCH_STEP_S,around=None):
    """Hold, or (open at t_o with rudder r, centre at t_r) on a time grid up to the deadline.

    `around=(rudder,t_o,t_r,radius)` restricts the grid to a neighbourhood (refinement pass)."""
    hold=Controls(gear,current_rudder)
    if around is None:yield {'kind':'hold','rudder':current_rudder,'open_at_s':None,'release_at_s':None},[(hold,1.)]
    steps=int(deadline/step+1e-9)
    for r in (RUDDERS if around is None else (around[0],)):
        for i in range(steps):
            t_o=i*step
            if around is not None and abs(t_o-around[1])>around[3]+1e-9:continue
            for j in range(i+1,steps+1):
                t_r=j*step
                if around is not None and (abs(t_r-around[2])>around[3]+1e-9 or (t_o==around[1] and t_r==around[2])):continue
                program=([(hold,t_o)] if t_o>0 else [])+[(Controls(gear,r),t_r-t_o),(Controls(gear,0),1.)]
                yield {'kind':'turn','rudder':r,'open_at_s':t_o,'release_at_s':t_r},program


def plan_salvo_turn(model,state,current,target,turrets,band,deadline_s,*,aim_relative=None,clearance_at=None,input_delay=.12):
    """Choose open/release times for the deadline. `deadline_s` is relative to `state`.

    Returns the chosen plan with its predicted readiness, plus `feasible` (all mounts ready
    and in band at the deadline and for SETTLE_S after it, clearance kept)."""
    if not isfinite(deadline_s) or deadline_s<0:raise ValueError('non-negative deadline required')
    count=len(turrets);aim=relative_bearing(state,target,0.) if aim_relative is None else aim_relative
    horizon=deadline_s+SETTLE_S;evaluated=[]
    def run(generator):
        for meta,program in generator:
            rows,clear=simulate(model,state,current,program,target,turrets,aim,horizon=horizon,clearance_at=clearance_at,input_delay=input_delay)
            result=assess(rows,band,deadline_s,count,clear)
            if result is None:continue
            effort=0. if meta['kind']=='hold' else abs(meta['rudder'])*(meta['release_at_s']-meta['open_at_s'])
            evaluated.append(meta|result|{'rudder_effort':effort})
    def choose():
        feasible=[e for e in evaluated if e['all_ready'] and e['clear']]
        if feasible:
            # Least rudder, then the steadiest platform, then the latest opening (keep course longest).
            return min(feasible,key=lambda e:(e['rudder_effort'],abs(e['yaw_rate_at_deadline']),-(e['open_at_s'] or 1e9))),feasible
        safe=[e for e in evaluated if e['clear']] or evaluated
        ranked=sorted(safe,key=lambda e:(e['ready_mounts'],e['in_band'],-abs(signed(e['relative_at_deadline']-band.center(e['relative_at_deadline']))),-e['rudder_effort']),reverse=True)
        # No program is ready by the deadline: among the leading candidates take the one that
        # becomes ready soonest afterwards (minimum ready-but-blocked time).
        long=deadline_s+AFTER_DEADLINE_S
        def late(e):
            rows,clear=simulate(model,state,current,_program(current,e),target,turrets,aim,horizon=long,clearance_at=clearance_at)
            w=assess(rows,band,deadline_s,count,clear)['ready_but_blocked_s'] if clear>=0 else None
            e['ready_but_blocked_s']=w;return float('inf') if w is None else w
        # Turns may have to continue past a short deadline: open now, release on a 1 s grid up to
        # AFTER_DEADLINE_S beyond it.
        extended=[{'kind':'turn','rudder':r,'open_at_s':0.,'release_at_s':float(k),'rudder_effort':abs(r)*k,'extended':True,
                   'in_band':False,'all_ready':False,'ready_mounts':0,'relative_at_deadline':None,'yaw_rate_at_deadline':None,'clear':True}
                  for r in RUDDERS for k in range(int(deadline_s)+1,int(long)+1)]
        hold=[e for e in evaluated if e['kind']=='hold']
        # Holding course is always a candidate: when the turrets must traverse far (a side or
        # target switch), not turning the hull can be the quickest way to a full salvo.
        top=ranked[:FALLBACK_CANDIDATES]
        # ...and every turn opened now (the bang-bang family), whatever its deadline rank.
        now=[e for e in evaluated if e['kind']=='turn' and e['open_at_s']==0 and e not in top]
        pool=top+[e for e in hold if e not in top]+now+extended
        best=min(pool,key=lambda e:(late(e),e['rudder_effort']))
        if best.get('extended'):
            rows,clear=simulate(model,state,current,_program(current,best),target,turrets,aim,horizon=deadline_s+SETTLE_S,clearance_at=clearance_at)
            best|={k:v for k,v in assess(rows,band,deadline_s,count,clear).items() if k!='ready_but_blocked_s'}
        return best,feasible
    run(programs(current.telegraph,current.rudder,deadline_s))
    best,feasible=choose()
    if best['kind']=='turn':
        run(programs(current.telegraph,current.rudder,deadline_s,REFINE_STEP_S,(best['rudder'],best['open_at_s'],best['release_at_s'],REFINE_RADIUS_S)))
        best,feasible=choose()
    lag=_laggard_direction(turrets,aim,relative_bearing(state,target,0.))
    return best|{'feasible':bool(feasible),'evaluated':len(evaluated),'feasible_count':len(feasible),'deadline_s':deadline_s,
                 'turret_traverse_direction':lag,
                 'turn_agrees_with_turrets':None if best['kind']=='hold' or lag==0 else (best['rudder']>0)==(lag>0),
                 'weapon_release_authorized':False,'game_inputs_sent':0}


def _laggard_direction(turrets,aim,relative):
    """Sign of the traverse still needed by the slowest mount (+ clockwise in ship frame).

    A starboard turn (+rudder) raises the heading, so the target's relative bearing falls and
    each mount's goal moves anticlockwise: that shortens the traverse of a mount that still
    has to turn clockwise (+), i.e. the turn agrees with the turrets when signs match."""
    bank=TurretBank(turrets,aim);worst=(0.,0)
    for m in turrets:
        cur=bank.angles[m.name];goal=m.destination(relative,cur);need=goal-cur
        if abs(need)>abs(worst[0]):worst=(need,m.name)
    return 0 if abs(worst[0])<.5 else (1 if worst[0]>0 else -1)


# --- baselines and the WP9 metric -------------------------------------------------------

def baseline_hold(model,state,current,target,turrets,band,deadline_s,*,aim_relative=None,clearance_at=None):
    count=len(turrets);aim=relative_bearing(state,target,0.) if aim_relative is None else aim_relative
    rows,clear=simulate(model,state,current,[(Controls(current.telegraph,current.rudder),1.)],target,turrets,aim,
                        horizon=deadline_s+AFTER_DEADLINE_S,clearance_at=clearance_at)
    return assess(rows,band,deadline_s,count,clear)


def baseline_reactive(model,state,current,target,turrets,band,deadline_s,*,aim_relative=None,clearance_at=None,react_at=None):
    """Bang-bang: from `react_at` (default: the deadline, i.e. after reload) full rudder toward
    the band centre, centre the rudder once inside the band. Feedback every 0.5 s."""
    count=len(turrets);aim=relative_bearing(state,target,0.) if aim_relative is None else aim_relative
    react=deadline_s if react_at is None else react_at
    s=state;applied=current;t=0.;bank=TurretBank(turrets,aim);rows=[];clear=float('inf');next_input=.12
    rel=relative_bearing(s,target,0.);status=bank.advance(rel,0.);rows.append((0.,s,rel,sum(r['in_arc'] and r['aligned'] for r in status),status))
    horizon=deadline_s+AFTER_DEADLINE_S
    while t<horizon-1e-9:
        rel=relative_bearing(s,target,t)
        if t>=react-1e-9 and not band.contains(rel):
            # Increasing the relative bearing needs a port turn (-rudder).
            want=-2 if signed(band.center(rel)-rel)>0 else 2
        else:want=0 if t>=react-1e-9 else current.rudder
        if t>=next_input-1e-9:
            if applied.rudder!=want:applied=Controls(applied.telegraph,applied.rudder+(1 if want>applied.rudder else -1))
            next_input=t+DT
        tick=min(DT,next_input-t);s=model.advance(s,applied,tick);t+=tick
        rel=relative_bearing(s,target,t);status=bank.advance(rel,tick)
        rows.append((t,s,rel,sum(r['in_arc'] and r['aligned'] for r in status),status))
        if clearance_at is not None:clear=min(clear,clearance_at(t,s))
    return assess(rows,band,deadline_s,count,clear)


def _program(current,plan):
    g=current.telegraph;hold=Controls(g,current.rudder)
    if plan['kind']=='hold':return [(hold,1.)]
    return ([(hold,plan['open_at_s'])] if plan['open_at_s']>0 else [])+[(Controls(g,plan['rudder']),plan['release_at_s']-plan['open_at_s']),(Controls(g,0),1.)]


def planned_trace_metric(model,state,current,target,turrets,band,deadline_s,plan,*,aim_relative=None):
    """Ready-but-blocked time of the chosen plan over the long horizon (for infeasible plans)."""
    count=len(turrets);aim=relative_bearing(state,target,0.) if aim_relative is None else aim_relative
    rows,clear=simulate(model,state,current,_program(current,plan),target,turrets,aim,horizon=deadline_s+AFTER_DEADLINE_S)
    return assess(rows,band,deadline_s,count,clear)


# --- intent binding (WP7 intent v1 + WP9 salvo fields) --------------------------------

def from_intent(intent,now):
    """(AngleBand, deadline_s relative to `now`) from a salvo intent built by intent.js salvoIntent."""
    salvo=intent.get('salvo') if isinstance(intent,dict) else None
    if not salvo:raise ValueError('salvo intent required')
    band=AngleBand(float(salvo['band']['low']),float(salvo['band']['high']),int(intent.get('side') or 0))
    return band,max(0.,float(salvo['deadline'])-now)


def traverse_time(turrets,aim_relative,relative):
    """Seconds until every mount can be on `relative` (ship frame), turrets only, hull fixed."""
    bank=TurretBank(turrets,aim_relative)
    return max(abs(m.destination(relative,bank.angles[m.name])-bank.angles[m.name])/m.degrees_per_second for m in turrets)


def side_switch_cost(turrets,aim_relative,band=None):
    """Turret traverse time from the current aim to the mirrored bearing on the other side.

    This is the `sideSwitchCostS` the strategic layer weighs before ordering a side switch
    (hull rotation not included: it depends on the manoeuvre the planner later chooses)."""
    mirrored=-aim_relative if band is None else -(band.low+band.high)/2*(1 if aim_relative>=0 else -1)
    return traverse_time(turrets,aim_relative,mirrored)
