"""Replay the recorded 123500 requests without constructing an input backend."""
import json
import math
from collections import Counter
from dataclasses import replace

from audit_wp3_battle_speed import ROOT,MotionObserver,WorldBuilder,component_rows,load_default_static_maps,load_shared_motion,datetime,timezone
from wows_autopilot.control_rollout import Controls
from wows_autopilot.island_contact import ContactLatch
from shore_guard_versions import baseline as validate_navigation, candidate as evaluate
from wows_autopilot.torpedo_tracking import TorpedoTracker


def simulated_release(w,frame,motion,ctrl,desired,arena,model,*,hold_confirmation=True,use_selector=False):
    """Re-check every hypothetical requested pulse; do not synthesize game contact forces."""
    width,height=arena['widthKm'],arena['heightKm']
    obstacles=[(ob['x']+width/2,ob['n']+height/2,ob['radiusKm']) for ob in arena['obstacles']]
    def point(s):
        return dict(x=s.x,north=s.north,heading_degrees=s.heading_deg)
    inherited=[c for c in obstacles if min(tip_gaps(point(motion),c))<.5]
    if not inherited or any(t.get('ownerTeamId')!=frame['own_ship']['teamId'] for t in frame.get('visible_torpedoes',[])):
        return dict(status='no_counterfactual',reason='requires inherited shore and no hostile torpedoes at seed')
    pulses=[];denials=Counter()
    if use_selector:
        from wows_autopilot.shore_escape import ShoreEscape
        from wows_autopilot.navigation_validation import validate_navigation as deployed
        selector=ShoreEscape()
    for tick in range(240):
        t=tick*.5
        ships=[]
        for s in w.ships:
            if s.own:
                ships.append(replace(s,map_xy=(motion.x/width,1-motion.north/height),heading_degrees=motion.heading_deg))
            elif s.map_xy and s.map_velocity_xy:
                ships.append(replace(s,map_xy=tuple(p+t*v for p,v in zip(s.map_xy,s.map_velocity_xy))))
            else:ships.append(s)
        obs=replace(w,sequence=w.sequence+tick,game_clock=w.game_clock+t,age_seconds=0.,ships=tuple(ships),
                    telegraph=ctrl.telegraph,rudder_command=ctrl.rudder,rudder_radians=math.radians(30)*motion.rudder_fraction,
                    speed_knots=motion.speed_knots)
        hypothetical=dict(frame,sequence=obs.sequence,game_clock=obs.game_clock)
        still_obstructed=(tick==0 or ctrl.telegraph!=0 and abs(motion.speed_knots)<1)
        measured=replace(motion,obstructed=still_obstructed,n_points=5,speed_source='five_point')
        if use_selector:
            if not still_obstructed and min(min(tip_gaps(point(motion),c)) for c in inherited)>=0:
                return dict(status='return_to_navigation_outside_proxy',seconds=t,pulses=pulses,denials=denials,
                            speed_kn=motion.speed_knots,inherited_tip_gap_km=min(min(tip_gaps(point(motion),c)) for c in inherited))
            def check(c):
                return deployed(obs,hypothetical,measured,c,model.parameters,arena,[],obs.game_clock,dynamics=model,confirmed_contact=True)
            desired,_=selector.choose(obs.game_clock,ctrl,check)
        if tick%2==0 and ctrl!=desired:
            proof=(check(desired) if use_selector else evaluate(obs,hypothetical,measured,desired,model.parameters,arena,[],
                           obs.game_clock,dynamics=model,confirmed_contact=hold_confirmation))
            if proof['allowed']:
                ctrl=Controls(**proof['post_pulse_controls'])
                pulses.append(dict(t=t,key=proof['proposed_key'],gear=ctrl.telegraph,rudder=ctrl.rudder))
            else:
                denials.update({h['kind'] for h in proof['hazards']})
        motion=model.advance(motion,ctrl,.5)
        if min(min(tip_gaps(point(motion),circle)) for circle in inherited)>=.5:
            return dict(status='released_in_model',seconds=t+.5,pulses=pulses,denials=denials)
    return dict(status='still_inside_after_120s',pulses=pulses,denials=denials)


def tip_gaps(point,circle):
    a=math.radians(point['heading_degrees'])
    dx=.28205*math.sin(a);dn=.28205*math.cos(a)
    return [math.hypot(point['x']+sign*dx-circle[0],point['north']+sign*dn-circle[1])-circle[2] for sign in (1,-1)]


def compare():
    folder=ROOT/'evidence/telemetry/trials/asymmetric-battle-20261206T123500505983Z'
    arena=json.loads((folder/'director-public-map.json').read_bytes())
    width,height=arena['widthKm'],arena['heightKm']
    requests={}
    for line in (folder/'director-training.jsonl').open(encoding='utf8'):
        row=json.loads(line)
        if row['kind']=='tactical_decision' and 525<=row['source_frame']<=797:
            requests[row['source_frame']]=Controls(**row['navigation']['control'])
    model,_=load_shared_motion(ROOT)
    observer=MotionObserver(model.parameters,width,height,allow_moving_start=True,dynamics=model)
    builder=None;tracker=TorpedoTracker();latch=ContactLatch();rows=[]
    for line in (folder/'director-frames.jsonl').open(encoding='utf8'):
        f=json.loads(line);seq=f['sequence']
        if seq>797:break
        if builder is None:
            builder=WorldBuilder(map_dimensions=dict(build='13699633',map=arena['mapName'],width_km=width,
                height_km=height,scenario=component_rows(f,'battleInfo')[0]['scenario'],
                source='caller_supplied_arena_dimensions'),static_maps=load_default_static_maps())
        w=builder.build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
        motion,ctrl=observer.update(w);tracks=tracker.update(w,f,width,height)
        if seq not in requests:continue
        desired=requests[seq]
        action=latch.inspect(w,f,w.game_clock,w.game_clock+100,motion=motion)
        args=(desired,model.parameters,arena,tracks,w.game_clock)
        guard=validate_navigation(w,f,motion,*args,dynamics=model)
        release=evaluate(w,f,motion,*args,dynamics=model)
        if not motion.obstructed and guard!=release:
            raise ValueError('free-motion validation changed')
        escape=None
        if motion.obstructed and release['allowed'] and not any(r['escape'] for r in rows):
            # Continuing the actually requested reverse and rudder, assuming
            # prompt ACK and that the hull is physically free to back away.
            current=ctrl;state=motion;inherited=[]
            for ob in arena['obstacles']:
                circle=(ob['x']+width/2,ob['n']+height/2,ob['radiusKm'])
                if min(tip_gaps(dict(x=state.x,north=state.north,heading_degrees=state.heading_deg),circle))<.5:
                    inherited.append(circle)
            for tick in range(480):
                if tick%4==0:
                    if current.telegraph!=desired.telegraph:
                        current=Controls(current.telegraph+(1 if desired.telegraph>current.telegraph else -1),current.rudder)
                    elif current.rudder!=desired.rudder:
                        current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1))
                state=model.advance(state,current,.25)
                point=dict(x=state.x,north=state.north,heading_degrees=state.heading_deg)
                if inherited and min(min(tip_gaps(point,c)) for c in inherited)>=.5:
                    escape=dict(seconds=(tick+1)*.25,clearance_km=.5,scope='original obstacles only; hypothetical free reverse');break
        # Counterfactual release path only. Compare both existing actuator branches.
        prediction=validate_navigation(w,f,replace(motion,obstructed=False),*args,dynamics=model)
        branches=[]
        for branch in prediction['trajectories']:
            points=[p for p in branch['points'] if p['seconds']<=5]
            gaps=[]
            for ob in arena['obstacles']:
                circle=(ob['x']+width/2,ob['n']+height/2,ob['radiusKm'])
                initial=tip_gaps(points[0],circle)
                if min(initial)>=.5:continue
                deltas=[min(tip_gaps(p,circle)[i]-initial[i] for p in points) for i in (0,1)]
                gaps.append(deltas)
            branches.append(dict(mode=branch['mode'],minimum_tip_delta_km=min((min(d) for d in gaps),default=None)))
        checked_release=simulated_release(w,f,motion,ctrl,desired,arena,model) if escape else None
        reverse_first=simulated_release(w,f,motion,ctrl,Controls(-1,ctrl.rudder),arena,model) if escape else None
        no_contact_latch=simulated_release(w,f,motion,ctrl,Controls(-1,ctrl.rudder),arena,model,hold_confirmation=False) if escape else None
        selected_release=simulated_release(w,f,motion,ctrl,desired,arena,model,use_selector=True) if escape else None
        rows.append(dict(seq=seq,obstructed=motion.obstructed,latch=action,requested=desired.telegraph,
                         current_allowed=guard['allowed'],current_hazards=sorted({v['kind'] for v in guard['hazards']}),
                         counterfactual_hazards=sorted({v['kind'] for v in prediction['hazards']}),branches=branches,
                         candidate_allowed=release['allowed'],candidate_hazards=release['hazards'],escape=escape,
                         simulated_with_per_pulse_check=checked_release,reverse_before_turn=reverse_first,
                         reverse_before_turn_without_contact_latch=no_contact_latch,deployed_release=selected_release))
    (ROOT/'output/wp-reports/WP6-current-shore-chain.json').write_text(json.dumps(rows,indent=2))
    print(Counter((r['obstructed'],r['latch'],r['current_allowed'],tuple(r['current_hazards'])) for r in rows))
    print(next(r for r in rows if r['obstructed']))


if __name__=='__main__':
    compare()
