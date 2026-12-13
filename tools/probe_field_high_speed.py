"""One controller-in-the-loop game navigation counterfactual; synthetic actuators only."""
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import argparse,json,math,sys
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
STAGE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
sys.path.insert(0,str(STAGE))
from tools.run_shore_measurement import ShoreMeasurement
from tools.rehearse_formal_shore import SimulatedInput
from wows_autopilot.control_rollout import Controls,MotionState
from wows_autopilot.navigation_receipts import after_key
from wows_autopilot.control_feedback import ControlFeedback,navigation_interval
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.terrain_field import capsule_clearance
from wows_autopilot.map_visualization import MapVisualizationAssets
from alpha_hull_oracle import SourceHullOracle

class Input(SimulatedInput):
    def __init__(self,gear,delay):
        super().__init__();self.current=Controls(gear,0);self.delay=delay;self.pending=None
    def key_pulse(self,key,duration=.06,before_press=None):
        if before_press:before_press()
        if self.pending:raise RuntimeError('unacknowledged prior pulse')
        self.pending=(self.now+self.delay,key);self.keys.append((self.now,key))
    def clock_tick(self,t):
        self.now=t
        if self.pending and t>=self.pending[0]:
            self.current=after_key(self.current,self.pending[1]);self.pending=None

SITES={
    'ice':'wp6-s4-shards-20261207T074205Z',
    's1':'wp6-shore-20261207T050132Z',
    's2':'wp6-s2-shards-20261207T064810Z',
    's3':'wp6-s3-shards-20261207T070622Z',
    's4':'wp6-s4-shards-20261207T074205Z',
    'channel-shards':'wp6-s4-shards-20261207T074205Z',
    'channel-tierra':'wp6-shore-20261207T050132Z',
}

# Sites whose map geometry is borrowed from an asymmetric archive; the shore-training shell only
# supplies a valid synthetic actuator scope for the offline gate (WP14 generalizes the 'ice' case).
BORROW={'ice':'asymmetric-battle-20261206T123500505983Z'}

def channel_fixture(field,map_name,angle,origin,upstream=False):
    survey=json.loads((ROOT/'output/wp-reports/C1-real-narrow-channels.json').read_bytes())
    site=next(item for item in survey if item['map']==map_name)
    center=np.asarray(site['center'])
    axis=np.asarray(site['principal_axis_en'])
    banks=np.asarray(site['banks'])
    normal=banks[1]-banks[0]
    normal/=np.linalg.norm(normal)
    if np.cross(np.r_[normal,0],np.r_[axis,0])[2]<0:axis=-axis
    # Start at the open end of the surveyed ridge. Aim toward one bank,
    # then ask the director to traverse the bottleneck to the opposite end.
    half_length=site['ridge_extent_km']/2
    start=center-axis*half_length+origin[:2]
    goal=center+axis*half_length
    if min(field.at(*start),field.at(*goal))<.65:
        raise ValueError('straight ridge endpoints lack route clearance')
    if upstream:
        entry=start-np.asarray(origin[:2])
        # Search outward from the physical channel entrance. Prefer alignment with
        # the channel, then the shortest run-in with an unobstructed approach.
        for offset in (0,15,-15,30,-30,45,-45,60,-60):
            turn=math.radians(offset)
            along=np.array([axis[0]*math.cos(turn)-axis[1]*math.sin(turn),
                            axis[0]*math.sin(turn)+axis[1]*math.cos(turn)])
            candidate=entry-along*5.1+np.asarray(origin[:2])
            samples=np.linspace(candidate,entry,105)
            if np.any(np.abs(samples)>=[field.width/2,field.height/2]):continue
            if min(field.at(*point) for point in samples)<.68:continue
            return candidate,math.atan2(along[0],along[1]),goal
        raise ValueError('no clear 5 km upstream channel entrance')
    tangent=np.array([-normal[1],normal[0]])
    direction=normal*math.cos(math.radians(angle))+tangent*math.sin(math.radians(angle))
    return start,math.atan2(direction[0],direction[1]),goal

def unsteered_contact_time(model,state,control,oracle):
    """Continue the initial order to the first source-pixel contact, at 0.25 s resolution."""
    for tick in range(721):
        if oracle.gap(state.x,state.north,state.heading_deg)<=0:
            return tick*.25
        state=model.advance(state,control,.25)
    return None

def rejected_order_contact_time(model,state,controls,pending,target,last_sent,now,delay,oracle):
    """Run the vetoed order with the sampled command timing and existing in-flight pulse."""
    feedback=ControlFeedback(replan_missed_input=True)
    for tick in range(721):
        t=now+tick*.25
        if pending and t>=pending[0]:
            controls=after_key(controls,pending[1]);pending=None
        if oracle.gap(state.x,state.north,state.heading_deg)<=0:return tick*.25
        if tick%2==0 and pending is None:
            feedback.acknowledge(controls,tick,t)
            key=feedback.preview_key(controls,target,tick,t)
            if key and t-last_sent>=navigation_interval(key):
                feedback.submitted(key,controls,target,tick,t)
                pending=(t+delay,key);last_sent=t
        state=model.advance(state,controls,.25)
    return None

def run(gear,angle,origin,delay,site='s4',upstream=False):
    cap=ROOT/'evidence/telemetry/trials'/SITES[site]
    with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    plan=json.loads((cap/'plan.json').read_bytes())
    plan.update(offline_field_candidate=True,active_seconds=600,formal_navigation_inputs=600)
    utc0=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
    utc=lambda t:utc0+timedelta(seconds=t)
    builder=WorldBuilder(static_maps=load_default_static_maps())
    shore_source=cap.name
    if site in BORROW:
        # Map geometry comes from the asymmetric archive. The isolated training
        # shell supplies only a valid synthetic actuator scope for the offline gate.
        shore_source=BORROW[site]
        with (ROOT/'evidence/telemetry/trials'/shore_source/'director-frames.jsonl').open(encoding='utf8') as fp:
            original=json.loads(next(fp))
        components=original['components']['global']
        dst=f['components']['global'];dst['mapInfo']=components['mapInfo']
        source_info=components['battleInfo'][0]['data']
        for key in ('mapName','mapId'):dst['battleInfo'][0]['data'][key]=source_info[key]
        plan['room']['mapName']=source_info['mapName']
        from wows_autopilot.island_training_binding import bind_island_navigation
    spawn=builder.build(f,utc(0))
    if site in BORROW:
        _,receipt=bind_island_navigation(STAGE,spawn,f)
        plan['map_identity']=receipt['frozen_map_identity']
    g0=f['game_clock'];first=f['sequence'];own=f['own_ship']['uiId']
    model,_=load_shared_motion(STAGE);io=Input(gear,delay)
    actual=json.loads((cap/'shore_contact-summary.json').read_bytes())
    q=actual['contact']['observed']['route_capsule']['bow'];tip=np.array([q['x'],q['n']])
    if site=='ice':
        archive=next(r for r in json.loads((ROOT/'output/wp-reports/C1-land-distance.json').read_bytes())
                     if r['capture']==shore_source)
        bow=next(r for r in archive['second_contact'] if r['sequence']==521)['tips']['bow']
        tip=np.array([bow['x'],bow['n']])
    trace=[];pilot=None;reason='horizon';last=None;contact_time=None;first_change=None;intervention=None;first_field_zero=None;first_predicted=None
    with TemporaryDirectory() as tmp:
        try:
            subject=ShoreMeasurement(plan,Path(tmp),spawn,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:io.now)
            pilot=subject.pilot;provider=pilot.provider
            binding=provider.field_binding
            check=binding.observe(STAGE,spawn,f,subject.map_report,subject.map,provider.field_manifest)
            if check!='field':raise ValueError(binding.reason)
            visual=MapVisualizationAssets(STAGE).resolve(spawn.map_name,frame=f)
            with Image.open(visual["asset"]["minimap"]["path"]) as image:
                mask=np.asarray(image.getchannel("A"))>0
            oracle=SourceHullOracle(binding,mask,visual["drawRect"])
            fld=binding.field
            # Normalize the inward gradient of the actual registered shoreline.
            # Positive offset is measured east of the normal, before applying spawn jitter.
            if site.startswith('channel-'):
                start,a,goal=channel_fixture(fld,spawn.map_name,angle,origin,upstream)
            else:
                x,n=tip;eps=max(fld.dx,fld.dn)
                grad=np.array([fld.at(x+eps,n)-fld.at(x-eps,n),fld.at(x,n+eps)-fld.at(x,n-eps)])
                if np.linalg.norm(grad)==0:raise ValueError('local shore normal unavailable')
                normal=math.atan2(-grad[0],-grad[1]);a=normal+math.radians(angle)
                u=np.array([math.sin(a),math.cos(a)]);start=tip-u*(5.1 if upstream else 2.8)+np.array(origin[:2])
                # Open water on the opposite side is the strategic destination; never inject a maneuver.
                goal=None
                for dist in np.arange(.7,8.01,.1):
                    candidate=tip+u*dist
                    if fld.at(*candidate)>.85:goal=candidate;break
            if goal is None:raise ValueError('no opposite water for this approach')
            provider.worker.offline_goal=dict(x=float(goal[0]),n=float(goal[1]))
            speed=model.parameters.equilibrium_knots[gear+1];h=(math.degrees(a)+origin[2])%360
            power=model.parameters.propulsion.power_forward*(gear/4)**2
            s=MotionState(*start,h,speed,0,0,power,gear,engine_cruising=True)
            if oracle.gap(*start,h)<=0:raise ValueError('approach starts in contact')
            contact_time=unsteered_contact_time(model,s,io.current,oracle)
            previous_pose=None
            interval_gap=math.inf
            for tick in range(1441 if upstream else 721):
                t=tick*.25;io.clock_tick(t)
                pose=(s.x,s.north,s.heading_deg)
                exact=oracle.gap(*pose)
                if previous_pose is not None:
                    interval_gap=min(interval_gap,oracle.swept_lower_bound(previous_pose,pose,previous_exact,exact))
                else:
                    interval_gap=exact
                previous_pose,previous_exact=pose,exact
                if tick%2==0:
                    f.update(sequence=first+1+tick//2,game_clock=g0+1+t,utc=str(utc(t+1).replace(tzinfo=None)))
                    f['probe_sampling']['capture_elapsed_wall_seconds']=t+1
                    pos=dict(x=s.x/.03,z=s.north/.03,y=0.);f['own_ship']['position']=pos
                    for ship in f['visible_ships']:
                        if ship['uiId']==own:ship['position']=pos
                    mp=f['components']['visible_entities'][str(own)]['mapPosition']
                    mp.update(position=dict(x=.5+s.x/fld.width,y=.5-s.north/fld.height),yaw=math.radians(s.heading_deg))
                    for row in f['components']['global']['cruise']:
                        d=row['data']
                        if d['type']==0:d.update(state=io.current.telegraph,value=s.speed_knots)
                        if d['type']==1:d.update(state=io.current.rudder,value=s.rudder_fraction*math.pi/6)
                    world=builder.build(f,utc(t+1));pilot.observe(world);pilot.gate.observe(world,f,world.game_clock,t)
                    decision=pilot.loop.prepare(f,t,utc(t+1),planning_only=True,motion_sample=pilot.sample)
                    pending_before=io.pending;last_sent=io.keys[-1][0] if io.keys else -math.inf
                    pilot.gate.accept(decision);action=pilot.loop.execute(decision,pilot.io,t,current_world=world,current_frame=f,
                        allow_navigation=True,allow_auxiliary=False,allow_secondary_lock=False)
                    proposal=decision['foundation']['proposal'];execp=proposal['execution']
                    cert=execp.get('platformSafety') or {};nav=decision['navigation']
                    if first_change is None and cert.get('state') in ('alternative_checked','buffer_degraded','collision_predicted'):
                        first_change=t
                        seconds=rejected_order_contact_time(model,s,io.current,pending_before,Controls(**cert['requested']),
                                                           last_sent,t,delay,oracle)
                        intervention=dict(t=t,eligible=cert.get('eligible'),evaluated=cert.get('evaluated'),
                                          contact_with_rejected_order_s=seconds,followup_limit_s=180)
                    proof=nav.get('latest_execution_validation') or {};pose=[s.x,s.north,s.heading_deg]
                    gap=float(min(capsule_clearance(fld,[last,pose] if last else [pose])))
                    trace.append(dict(t=t,sequence=f['sequence'],x=s.x,n=s.north,heading=s.heading_deg,speed=s.speed_knots,
                        estimated_knots=pilot.sample.state.speed_knots,applied_gear=io.current.telegraph,
                        applied_rudder=io.current.rudder,gap=gap,source_sweep_lower_km=interval_gap,
                        strategy_goal=proposal['strategy'].get('goal'),
                        navigation_guard=proposal['strategy'].get('navigationGuard'),
                        channel_entry=proposal['strategy'].get('channelEntry'),
                        waypoint=(proposal['strategy'].get('navigation') or {}).get('waypoint'),
                        strategic_destination=proposal['strategy'].get('destination'),
                        selection_reason=cert.get('selectionReason'),reverse_episode=cert.get('reverseEpisode'),stall_escape=cert.get('stallEscape'),stall_probe=cert.get('stallProbe'),
                        state=cert.get('state'),eligible=cert.get('eligible'),worst_branch_km=cert.get('worstClearanceKm'),
                        latched_km=cert.get('latchedClearanceKm'),safety_comparison=execp.get('safetyComparison'),robust=cert.get('robust'),degraded_timing=cert.get('degradedTiming'),
                        degraded_audit=proof.get('degraded_certificate'),geometry_disagreement=proof.get('geometry_disagreement'),
                        pending=cert.get('pending'),requested=cert.get('requested'),desired=nav['control'],allowed=proof.get('allowed'),
                        hazards=[h['kind'] for h in proof.get('hazards',[])],key=(action or {}).get('key'),
                        source=proposal['strategy'].get('terrainModel'),goal_distance=float(np.linalg.norm(goal-[s.x,s.north]))))
                    last=pose
                    if interval_gap<=0:reason='source_clearance_unconfirmed';break
                    interval_gap=math.inf
                    # Physical contact is judged on the authenticated source pixels (interval_gap above).
                    # The conservative interpolated field crossing zero is recorded, not terminal.
                    if gap<=0 and first_field_zero is None:first_field_zero=t
                    # collision_predicted is an alarm; the best-effort choice keeps executing.
                    if cert.get('state')=='collision_predicted' and first_predicted is None:first_predicted=t
                    if trace[-1]['goal_distance']<.3:reason='goal_reached';break
                s=model.advance(s,io.current,.25)
        except Exception as e:
            import traceback
            reason=repr(e)
            failure=dict(stack=traceback.format_exc(),binding_reason=getattr(getattr(pilot.provider,'field_binding',None),'reason',None) if pilot else None)
        finally:
            if pilot:pilot.close()
    return dict(site=site,capture=cap.name,shore_source=shore_source,stage=STAGE.name,upstream=upstream,initial_gear=gear,angle_deg=angle,origin=origin,ack_delay_s=delay,
                unsteered_contact_s=contact_time,first_platform_intervention_s=first_change,intervention=intervention,
                first_interpolated_field_zero_s=first_field_zero,first_collision_predicted_s=first_predicted,
                minimum_source_sweep_km=min((r['source_sweep_lower_km'] for r in trace),default=None),
                reason=reason,failure=locals().get('failure'),trace=trace,keys=io.keys)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--gear',type=int,required=True);p.add_argument('--angle',type=float,required=True)
    p.add_argument('--delay',type=float,default=2.);p.add_argument('--origin',nargs=3,type=float,default=[0.,0.,0.])
    p.add_argument('--site',choices=SITES,default='s4')
    p.add_argument('--upstream',action='store_true')
    p.add_argument('--transit-cost',action='store_true',help='test the separate travel-time and grid candidate')
    p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    r=run(a.gear,a.angle,a.origin,a.delay,a.site,a.upstream);a.output.write_text(json.dumps(r,separators=(',',':')))
    print(r['reason'],len(r['trace']),min((v['gap'] for v in r['trace']),default=None))
