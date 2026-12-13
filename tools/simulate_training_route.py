"""Offline direct-helm tracking on a real map raster; no native game inputs."""
import argparse
from dataclasses import replace
import hashlib
import json
from math import atan2,degrees,hypot
from pathlib import Path
from types import SimpleNamespace
import sys,time
from datetime import datetime,timezone
import numpy as np
from PIL import Image
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls
from wows_autopilot.heading_capture import HeadingCaptureController
from wows_autopilot.heading_trial import HeadingTrial
from wows_autopilot.path_following import MetricRoute,RouteHelmController
from wows_autopilot.hull_clearance import RasterHullClearance
from wows_autopilot.actuator_profile import motion_parameters
from wows_autopilot.control_envelope import StoppingErrorEnvelope,TrajectoryErrorEnvelope
from wows_autopilot.static_navigation_map import _land_grid


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--map',default='20_NE_two_brothers');ap.add_argument('--route',default='east_hook')
    ap.add_argument('--gear',type=int,default=2);ap.add_argument('--distance-km',type=float,default=10.)
    ap.add_argument('--candidate',type=Path,default=ROOT/'output/combined-motion-candidate-v4.json')
    ap.add_argument('--catalog',type=Path,default=ROOT/'output/navigation-route-catalog')
    ap.add_argument('--bound-route',type=Path,help='Frozen native started/route_bound records, including actual spawn heading')
    ap.add_argument('--horizon',type=float,default=28.)
    ap.add_argument('--plant-radius-factor',type=float,default=1.);ap.add_argument('--plant-drag-factor',type=float,default=1.)
    ap.add_argument('--narrow-proxy',action='store_true');ap.add_argument('--trajectory-envelope',type=Path);args=ap.parse_args()
    if not .8<=args.plant_radius_factor<=1.2 or not .8<=args.plant_drag_factor<=1.2:raise ValueError('bounded model perturbation required')
    bound=None;initial_heading=None
    if args.bound_route:
        frozen=json.loads(args.bound_route.read_text(encoding='utf8'));bound=frozen['binding'];start=frozen['started']
        if bound['context']!=start['context'][:2] or [bound['width_km'],bound['height_km']]!=start['map_dimensions']:
            raise ValueError('native route/spawn binding differs')
        source=Path(bound['visualization']['asset']['minimap']['path']);args.map=source.parent.name
        record={'width_km_nominal':bound['width_km'],'height_km_nominal':bound['height_km'],'source_image_sha256':bound['terrain_sha256']}
        draft={'heading_and_curvature_validated':bool(bound.get('curve_validation'))};points=np.array(bound['route_centered_km'])
        initial_heading=start['initial']['heading']
        if np.linalg.norm(points[0]-[start['initial']['x']-bound['width_km']/2,start['initial']['north']-bound['height_km']/2])>1e-5:
            raise ValueError('route does not start at the recorded spawn')
        reference_path=args.bound_route
    else:
        reference_path=args.catalog/(args.map+'.json');record=json.loads(reference_path.read_text())
        draft=next(r for r in record['routes'] if r['id']==args.route);points=np.array([[p['x'],p['n']] for p in draft['points_centered_km']])
        source=ROOT/'assets/maps/13699633'/args.map/'minimap.png'
    rawroute=MetricRoute(points);cut=min(args.distance_km,rawroute.total)
    points=np.vstack((points[rawroute.s<cut],rawroute.point(cut)));route=MetricRoute(points,smooth_reference=draft.get('heading_and_curvature_validated') is True)
    pixels=np.array(Image.open(source).convert('RGBA'));land=pixels[:,:,3]>0
    if bound:land=_land_grid(land,bound['draw_rect'],760)
    if hashlib.sha256(source.read_bytes()).hexdigest()!=record['source_image_sha256']:raise ValueError('draft/image source changed')
    width,height=record['width_km_nominal'],record['height_km_nominal']
    proxy={'safety_km':.05,'sweep_allowance_km':.015,'resolution_factor':4} if args.narrow_proxy else {'safety_km':.1}
    if bound:proxy=bound['hull_proxy_parameters']
    hull=RasterHullClearance(land,width,height,length_km=.5641,beam_km=.0672,**proxy)
    candidate=json.loads(args.candidate.read_text(encoding='utf8'))
    parameters=motion_parameters(json.loads((ROOT/'output/live-motion-profile.json').read_text(encoding='utf8')),candidate)
    model=HeadingCaptureController(parameters,kinematics=candidate['parameters'])
    plant_parameters=dict(candidate['parameters']);plant_parameters['turning_radius_km']*=args.plant_radius_factor;plant_parameters['turn_drag_loss']*=args.plant_drag_factor
    plant=HeadingCaptureController(parameters,kinematics=plant_parameters)
    planner=RouteHelmController(route,model,gear=args.gear,clearance=hull,horizon=args.horizon,
                                stopping_error_bound=StoppingErrorEnvelope(candidate) if candidate.get('control_validation') else None,
                                trajectory_error_bound=TrajectoryErrorEnvelope(json.loads(args.trajectory_envelope.read_text(encoding='utf8')),candidate) if args.trajectory_envelope else None)
    delta=points[1]-points[0];heading=degrees(atan2(delta[0],delta[1]))%360
    if initial_heading is not None:heading=initial_heading
    state=MotionState(float(points[0,0]),float(points[0,1]),heading,0.,0.,0.,0.);current=Controls(0,0)
    observer=HeadingTrial(parameters,candidate['parameters']);stopped_since=None
    history=[];complete=False;failure=None;latencies=[];started=time.perf_counter();last_progress=0.;last_progress_time=0.
    for tick in range(2401):
        elapsed=tick*.5;begin=time.perf_counter()
        world=SimpleNamespace(game_clock=elapsed,map_width_km=width,map_height_km=height,telegraph=current.telegraph,
            rudder_command=current.rudder,rudder_radians=state.rudder_fraction*parameters.max_rudder_angle_deg*np.pi/180,speed_knots=state.speed_knots)
        own=SimpleNamespace(native_xz=(state.x/.03,state.north/.03),map_xy=(state.x/width+.5,.5-state.north/height),heading_degrees=state.heading_deg)
        observed,_=observer.observe(world,own);observed=replace(observed,x=observed.x-width/2,north=observed.north-height/2)
        quiet=(current==Controls(0,0) and abs(state.speed_knots)<.05 and abs(observed.speed_knots)<.25 and abs(observed.rudder_fraction)<.025 and abs(observed.yaw_rate_deg_s)<.12)
        if quiet:
            if stopped_since is None:stopped_since=elapsed
        else:stopped_since=None
        decision=planner.decide(observed,current,now=elapsed,stationary_observed=stopped_since is not None and elapsed-stopped_since>=2)
        latencies.append(time.perf_counter()-begin)
        desired=decision['desired'];clear=hull(state)
        history.append({'t':elapsed,'x':state.x,'north':state.north,'heading':state.heading_deg,'speed':state.speed_knots,
                        'rudder':current.rudder,'desired_rudder':desired.rudder,'telegraph':current.telegraph,'desired_telegraph':desired.telegraph,
                        'observed_speed_knots':observed.speed_knots,'continued_braking_commitment':bool(decision.get('continued_braking_commitment')),'progress':decision['progress_km'],
                        'cross_track_km':decision['cross_track_km'],'clearance_km':clear})
        if decision.get('no_feasible_trajectory'):failure='no feasible predicted trajectory';break
        if clear<0:failure='hull proxy envelope overlapped land';break
        if decision['complete']:complete=True;break
        if planner.progress>last_progress+.02:last_progress=planner.progress;last_progress_time=elapsed
        if elapsed-last_progress_time>60:failure='no route progress for 60 simulated seconds';break
        # Match the command latency used by the rollout and native executor;
        # an instantaneous first downshift materially changes the stop point.
        state=plant.advance(state,current,.12)
        before_controls=current
        if current.telegraph!=desired.telegraph:current=Controls(current.telegraph+(1 if desired.telegraph>current.telegraph else -1),current.rudder)
        elif current.rudder!=desired.rudder:current=Controls(current.telegraph,current.rudder+(1 if desired.rudder>current.rudder else -1))
        if current!=before_controls:observer.note_control(elapsed+.12,current)
        for dt in (.1,.1,.1,.08):state=plant.advance(state,current,dt)
        if tick%100==0:print(json.dumps({'sim_seconds':elapsed,'progress_km':round(planner.progress,2),'cross_track_m':round(decision['cross_track_km']*1000)}),flush=True)
    if not complete and failure is None:failure='simulation time budget exceeded'
    output=ROOT/'output/route-simulation';output.mkdir(exist_ok=True);stem=args.map+'-'+args.route+'-gear'+str(args.gear)
    if args.catalog.name!='navigation-route-catalog':stem+='-'+args.catalog.name
    if args.plant_radius_factor!=1 or args.plant_drag_factor!=1:stem+='-perturbed'
    if args.narrow_proxy:stem+='-narrow-proxy'
    if args.trajectory_envelope:stem+='-tube'
    if bound:stem+='-native-spawn'
    stem+='-'+format(args.distance_km,'g')+'km-'+hashlib.sha256(args.candidate.read_bytes()).hexdigest()[:8]
    stem+='-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    report={'map':args.map,'route':args.route,'gear':args.gear,'completed':complete,'failure':failure,
            'normal_precision_pass':complete and not planner.recovery_used,'recovery_used':planner.recovery_used,
            'candidate_sha256':hashlib.sha256(args.candidate.read_bytes()).hexdigest(),
            'trajectory_envelope_sha256':hashlib.sha256(args.trajectory_envelope.read_bytes()).hexdigest() if args.trajectory_envelope else None,
            'brake_trigger':planner.brake_trigger,
            'reference_catalog':str(reference_path),'reference_catalog_sha256':hashlib.sha256(reference_path.read_bytes()).hexdigest(),
            'native_route_context':bound['context'] if bound else None,'initial_heading_deg':heading,
            'proxy_parameters':proxy,
            'duration_s':elapsed,'route_km':route.total,'progress_km':planner.progress,
            'cross_track_p95_m':float(np.percentile([h['cross_track_km'] for h in history],95)*1000),
            'cross_track_max_m':max(h['cross_track_km'] for h in history)*1000,'minimum_clearance_m':min(h['clearance_km'] for h in history)*1000,
            'endpoint_error_m':hypot(state.x-points[-1,0],state.north-points[-1,1])*1000,
            'planner_latency_p95_ms':float(np.percentile(latencies,95)*1000),'wall_seconds':time.perf_counter()-started,
            'same_model_plant_and_controller':args.plant_radius_factor==1 and args.plant_drag_factor==1,
            'plant_radius_factor':args.plant_radius_factor,'plant_drag_factor':args.plant_drag_factor,
            'input_delay_seconds':.12,'input_feedback_period_seconds':.5,
            'causal_native_observer_used':True,'latent_plant_state_available_to_planner':False,
            'continued_braking_commitment_samples':sum(r['continued_braking_commitment'] for r in history),
            'live_crop_verified':False,'engine_collision_mesh_verified':False,
            'hull_envelope_source':'GameParams A_Hull.size 282.05 x 33.6 m; existing aim geometry conversion 1/15 native unit per meter and .03 km per native unit; conservative capsule, not collision mesh.',
            'execute':False,'native_inputs':0,'history':history}
    (output/(stem+'.json')).write_text(json.dumps(report,separators=(',',':')),encoding='utf8')
    fig,ax=plt.subplots(figsize=(8,8));ax.imshow(land,extent=(-width/2,width/2,-height/2,height/2),origin='upper',cmap='Greys')
    ax.plot(points[:,0],points[:,1],'--',label='Route');ax.plot([h['x'] for h in history],[h['north'] for h in history],label='Model-controlled track')
    ax.set_aspect('equal');ax.legend();ax.set_title(f'{args.map} / {args.route}: offline model tracking');fig.savefig(output/(stem+'.png'),dpi=150)
    print(json.dumps({k:v for k,v in report.items() if k!='history'},indent=2))


if __name__=='__main__':main()
