"""Offline contact fixture calibrated against the three archived game shoreline encounters."""
from dataclasses import replace
import json
import math
from functools import lru_cache
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt,gaussian_filter,map_coordinates
from wows_autopilot.control_rollout import Controls
ROOT=Path(__file__).resolve().parents[1]

@lru_cache(maxsize=4)
def coast_grid(key,width,height,rectangle):
    img=ROOT/'assets/maps/13699633'/key/'minimap.png'
    mask=np.asarray(Image.open(img).convert('RGBA'))[:,:,3]>127
    signed=distance_transform_edt(~mask)-distance_transform_edt(mask)
    rx,ry,rw,rh=rectangle;dx=width*rw/mask.shape[1];dn=height*rh/mask.shape[0]
    gy,gx=np.gradient(gaussian_filter(signed,2),dn,dx)
    return gx,gy,dx,dn,(rx-.5)*width,(.5-ry)*height

class ContactResponse:
    def __init__(self,model,state,map_key,arena,rectangle,contact_point,variant='nominal'):
        gx,gy,dx,dn,x0,n0=coast_grid(map_key,arena['widthKm'],arena['heightKm'],
                                      tuple(rectangle[k] for k in ('x','y','width','height')))
        pix=np.array([[(n0-contact_point[1])/dn-.5],[(contact_point[0]-x0)/dx-.5]])
        normal=np.array([-map_coordinates(gx,pix,order=1)[0],map_coordinates(gy,pix,order=1)[0]])
        if np.linalg.norm(normal)<1e-9:raise ValueError('contact normal is unresolved')
        normal/=np.linalg.norm(normal)
        self.axes=np.array([normal,[-normal[1],normal[0]]])
        course=math.radians(state.heading_deg-state.course_slip_deg)
        self.scale=model.parameters.km_per_second_per_knot
        velocity=self.axes@np.array([math.sin(course),math.cos(course)])*state.speed_knots*self.scale
        angle=math.degrees(math.atan2(abs(velocity[1]),velocity[0]))
        if variant not in ('nominal','high'):raise ValueError('unknown sliding response')
        source='WP6-contact-response-refit12.json' if variant=='high' else 'WP6-contact-response-fit.json'
        fits=json.loads((ROOT/'output/wp-reports'/source).read_bytes())
        angles=[f['incidence_deg'] for f in fits]
        self.tau=np.array([np.interp(angle,angles,[f['tau_s'][j] for f in fits]) for j in (0,1)])
        retained=np.array([np.interp(angle,angles,[min(1.,f['retain'][j]+(.2 if variant=='high' and j==1 else 0.))
                                                for f in fits]) for j in (0,1)])
        if variant=='high':self.tau*=2
        self.v=velocity*retained
        self.t=0.;self.free=replace(state,speed_knots=0.,engine_power=0.)
        self.model=model

    def advance(self,control,dt):
        # Separate estimated residual slide from new propulsive motion; the
        # measured impact window already includes any sustained inward thrust.
        prior=self.free;hd=math.radians(prior.heading_deg)
        inward=self.axes[0]@np.array([math.sin(hd),math.cos(hd)])
        commanded=Controls(0,control.rudder) if control.telegraph*inward>0 else control
        nxt=self.model.advance(prior,commanded,dt)
        elapsed=self.t;self.t+=dt
        residual=self.axes.T@(self.v*self.tau*np.exp(-elapsed/self.tau)*(-np.expm1(-dt/self.tau)))
        self.free=replace(nxt,x=nxt.x+residual[0],north=nxt.north+residual[1])
        heading=math.radians(nxt.heading_deg-nxt.course_slip_deg)
        u=np.array([math.sin(heading),math.cos(heading)])
        velocity=self.axes.T@(self.v*np.exp(-self.t/self.tau))+u*nxt.speed_knots*self.scale
        speed=math.copysign(np.linalg.norm(velocity)/self.scale,velocity@u)
        return replace(self.free,speed_knots=float(speed))
