"""Training-only route binding, spawn connection and direct-helm supervision."""
from dataclasses import replace,asdict
import hashlib,json
from math import hypot
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt
from .heading_trial import HeadingTrial
from .control_rollout import Controls
from .map_visualization import MapVisualizationAssets
from .static_map_dimensions import StaticMapDimensions
from .static_navigation_map import _land_grid
from .path_following import MetricRoute,RouteHelmController
from .hull_clearance import RasterHullClearance
from .collision_state import collision_danger_snapshot


class RouteTrial(HeadingTrial):
    def __init__(self,parameters,kinematics,root,catalog,route_name,*,gear=2,distance_km=10.,smooth_reference=False,narrow_proxy=False,transit_gear=None,stopping_error_bound=None,trajectory_error_bound=None):
        super().__init__(parameters,kinematics)
        if gear not in (1,2,3,4) or not 2<=distance_km<=25:raise ValueError('bounded route length and forward gear required')
        self.root=Path(root);self.catalog=json.loads(Path(catalog).read_text(encoding='utf8'))
        self.draft=next(r for r in self.catalog['routes'] if r['id']==route_name)
        if self.draft.get('available') is False:raise ValueError('route disconnected at its declared clearance')
        self.gear=gear;self.distance_limit=distance_km;self.planner=None;self.done=False;self.last_progress=0.;self.last_progress_time=None
        self.binding=None;self.start_time=None;self.max_cross=0.;self.min_clear=float('inf')
        self.stopped_since=None
        self.smooth_reference=smooth_reference
        self.proxy_parameters={'safety_km':.05,'sweep_allowance_km':.015,'resolution_factor':4} if narrow_proxy else {'safety_km':.1}
        if transit_gear is not None and transit_gear not in (1,2,3,4):raise ValueError('forward transit gear required')
        self.transit_gear=transit_gear;self.speed_phase=None
        self.map_name='IDS_SPACES/'+self.catalog['map'].upper()
        self.stopping_error_bound=stopping_error_bound
        self.trajectory_error_bound=trajectory_error_bound

    def bind(self,world,own,frame,state):
        if world.map_name!=self.map_name:raise ValueError('route map differs from current training')
        self.visualizer=MapVisualizationAssets(self.root)
        assets=self.visualizer.resolve(world.map_name,frame=frame)
        proof=StaticMapDimensions(self.root).resolve(world.map_name,frame=frame)
        image=assets['asset']['minimap'];rect=assets['drawRect']
        if proof.get('scope')!='current_frame' or not rect['available'] or not image:
            raise ValueError('same-frame metric map/image binding required')
        if image['sha256']!=self.catalog['source_image_sha256']:raise ValueError('route terrain source changed')
        if not(rect['x']<=0 and rect['y']<=0 and rect['x']+rect['width']>=1 and rect['y']+rect['height']>=1):
            raise ValueError('map image must cover current playable rectangle')
        width,height=world.map_width_km,world.map_height_km
        if abs(width-proof['width_km'])+abs(height-proof['height_km'])>1e-6:raise ValueError('world/map scale disagreement')
        alpha=np.array(Image.open(image['path']).convert('RGBA'))[:,:,3]>0
        land=_land_grid(alpha,rect,760);self.hull=RasterHullClearance(land,width,height,length_km=.5641,beam_km=.0672,**self.proxy_parameters)
        if self.hull(state)<0:raise ValueError('spawn hull envelope overlaps conservative land proxy')
        points=[]
        for p in self.draft['points_centered_km']:
            u=p['x']/self.catalog['width_km_nominal']+.5;v=.5-p['n']/self.catalog['height_km_nominal']
            points.append(((rect['x']+rect['width']*u-.5)*width,(.5-rect['y']-rect['height']*v)*height))
        # Connect the actual spawn to the reviewed route, retaining conservative
        # land rasterization and a separate oriented-hull rollout check.
        from tools.build_navigation_route_catalog import astar
        grid=380;coarse=land.reshape(grid,2,grid,2).any(axis=(1,3));dx=width/grid;dy=height/grid
        distance=distance_transform_edt(np.pad(~coarse,1),sampling=(dy,dx))[1:-1,1:-1]
        free=(~coarse)&(distance>.35+hypot(dx,dy)/2);available=np.argwhere(free)
        def nearest(point):
            wanted=np.array([(.5-point[1]/height)*grid-.5,(point[0]/width+.5)*grid-.5])
            k=np.argmin(np.sum(((available-wanted)*[dy,dx])**2,axis=1));cell=tuple(map(int,available[k]))
            location=((cell[1]+.5)*dx-width/2,height/2-(cell[0]+.5)*dy)
            if hypot(location[0]-point[0],location[1]-point[1])>.4:raise ValueError('route/spawn too far from navigable connection grid')
            return cell
        lead=(state.x,state.north);prefix=[lead]
        if self.smooth_reference:
            from math import sin,cos,radians
            direction=np.array([sin(radians(state.heading_deg)),cos(radians(state.heading_deg))])
            for length in (1.5,1.1,.8):
                trial=np.array([state.x,state.north])+direction*length
                if all(self.hull(replace(state,x=float(p[0]),north=float(p[1])))>=0
                       for p in np.linspace([state.x,state.north],trial,40)):
                    lead=tuple(trial);prefix.append(lead);break
            else:raise ValueError('initial heading has no clear lead-in for smooth route')
        cells=astar(free,distance,nearest(lead),nearest(points[0]),dx,dy)
        connector=prefix+[((c+.5)*dx-width/2,height/2-(r+.5)*dy) for r,c in cells]+points
        cleaned=[connector[0]]
        for p in connector[1:]:
            if hypot(p[0]-cleaned[-1][0],p[1]-cleaned[-1][1])>1e-5:cleaned.append(p)
        curve=None
        if self.smooth_reference:
            from .smooth_route import smooth_checked
            curve=smooth_checked(cleaned,self.hull,radius=1.15,ramp_length=.45,start_heading_deg=state.heading_deg)
            if not curve['available']:raise ValueError('spawn-connected route cannot meet curvature and hull-clearance constraints: '+str(curve['attempts']))
            cleaned=curve.pop('points')
        whole=MetricRoute(cleaned);cut=min(self.distance_limit,whole.total)
        cropped=np.vstack((whole.points[whole.s<cut],whole.point(cut)));self.route=MetricRoute(cropped,smooth_reference=self.smooth_reference)
        self.planner=RouteHelmController(self.route,self.controller,gear=self.gear,clearance=self.hull,horizon=28.,stopping_error_bound=self.stopping_error_bound,trajectory_error_bound=self.trajectory_error_bound)
        entry_progress,_,_=self.route.project(*points[0]);self.transit_until=max(0.,entry_progress-1.5)
        self.binding={'context':[world.source_session,world.battle_serial], 'map':world.map_name,'width_km':width,'height_km':height,
                      'draw_rect':{k:rect[k] for k in ('x','y','width','height')},'terrain_sha256':image['sha256'],
                      'source_frame':world.sequence,'route_centered_km':self.route.points.tolist(),
                      'visualization':assets,
                      'curve_validation':curve,
                      'hull_proxy_parameters':self.proxy_parameters,'transit_gear':self.transit_gear,'transit_until_km':self.transit_until,
                      'trajectory_uncertainty_enforced':self.trajectory_error_bound is not None,
                      'route_length_km':self.route.total,'capsule_length_km':.5641,'capsule_beam_km':.0672,
                      'engine_collision_mesh_verified':False,'metric_proof':proof}
        self.events.append({'kind':'route_bound','binding':self.binding})

    def update(self,world,own,frame=None):
        observed,current=self.observe(world,own);state=replace(observed,x=observed.x-world.map_width_km/2,north=observed.north-world.map_height_km/2)
        if self.done:return 'stop',Controls(0,0),{'route_complete':True}
        if state.obstructed:
            raise RuntimeError('observed motion obstructed during route trial')
        if self.planner is None:
            self.bind(world,own,frame,state);self.start_time=world.game_clock;self.last_progress_time=world.game_clock
            return 'route_prepared',Controls(0,0),{'binding':self.binding}
        if [world.source_session,world.battle_serial]!=self.binding['context'] or world.map_name!=self.binding['map']:
            raise ValueError('route context changed')
        rect=self.visualizer._draw_rect('spaces/'+self.catalog['map'].lower(),frame)
        if (world.map_width_km!=self.binding['width_km'] or world.map_height_km!=self.binding['height_km'] or
                any(abs(rect[k]-v)>1e-10 for k,v in self.binding['draw_rect'].items())):
            raise ValueError('route map metric/crop changed')
        actual_clearance=self.hull(state);self.min_clear=min(self.min_clear,actual_clearance)
        if actual_clearance<0:raise RuntimeError('actual hull entered terrain uncertainty envelope')
        transit=self.transit_gear is not None and self.planner.progress<self.transit_until
        self.planner.gear=self.transit_gear if transit else self.gear
        phase='transit_to_route' if transit else 'exercise_route'
        if phase!=self.speed_phase:
            self.speed_phase=phase;self.events.append({'kind':'route_speed_phase','phase':phase,'gear':self.planner.gear,
                                                      'game_clock':world.game_clock,'progress_km':self.planner.progress})
        stop_evidence=(current==Controls(0,0) and abs(world.speed_knots)<.05 and abs(state.speed_knots)<.25 and
                       abs(state.rudder_fraction)<.025 and abs(state.yaw_rate_deg_s)<.12)
        if stop_evidence:
            if self.stopped_since is None:self.stopped_since=world.game_clock
        else:self.stopped_since=None
        confirmed=self.stopped_since is not None and world.game_clock-self.stopped_since>=2
        planning_state=replace(state,speed_knots=state.clearance_speed(world.speed_knots))
        decision=self.planner.decide(planning_state,current,now=world.game_clock,stationary_observed=confirmed);self.max_cross=max(self.max_cross,decision['cross_track_km'])
        if decision.get('no_feasible_trajectory'):
            self.failure_context={'source_sequence':world.sequence,'game_clock':world.game_clock,'state':asdict(state),'current':asdict(current),
                                  'decision':{k:v for k,v in decision.items() if k not in ('desired','predicted_path')},
                                  'brake_trigger':self.planner.brake_trigger,'remaining_braking_plan':self.planner.braking_plan}
            raise RuntimeError('no feasible route continuation or terminal approach')
        if decision['progress_km']>self.last_progress+.02:self.last_progress=decision['progress_km'];self.last_progress_time=world.game_clock
        if world.game_clock-self.last_progress_time>60:raise RuntimeError('route failed to make progress for 60 seconds')
        if decision['complete']:
            self.done=True;result={'duration_s':world.game_clock-self.start_time,'route_km':self.route.total,
                                  'endpoint_error_m':decision['endpoint_error_km']*1000,'max_cross_track_m':self.max_cross*1000,
                                  'minimum_proxy_clearance_m':self.min_clear*1000,
                                  'normal_precision_pass':decision.get('normal_precision_pass',False),
                                  'recovery_used':self.planner.recovery_used,'brake_trigger':self.planner.brake_trigger,
                                  'endpoint_allowance_km':self.planner.endpoint_tolerance}
            self.results.append(result);self.events.append({'kind':'route_completed',**result})
        review={k:v for k,v in decision.items() if k not in ('desired','predicted_path')}
        review['actual_clearance_km']=actual_clearance
        review['native_speed_knots']=state.speed_knots;review['stop_evidence_confirmed']=confirmed
        review['speed_phase']=self.speed_phase
        review['collision_danger']=collision_danger_snapshot(frame)
        review['predicted_path']=[{'t':t,'x':s.x,'north':s.north,'heading':s.heading_deg} for t,s in decision.get('predicted_path',[])]
        return ('stop' if self.done else 'route_following'),decision['desired'],review
