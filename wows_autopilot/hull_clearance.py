"""Conservative capsule sampling against a source-bound raster land proxy."""
from math import ceil,cos,hypot,radians,sin
import numpy as np
from scipy.ndimage import distance_transform_edt


class RasterHullClearance:
    def __init__(self,land,width_km,height_km,*,length_km,beam_km,safety_km=.1,sweep_allowance_km=.035,resolution_factor=1):
        self.land=np.asarray(land,dtype=bool);self.width=width_km;self.height=height_km
        if self.land.ndim!=2 or min(width_km,height_km,length_km,beam_km)<=0 or min(safety_km,sweep_allowance_km)<0:
            raise ValueError('metric raster and hull envelope required')
        if type(resolution_factor) is not int or not 1<=resolution_factor<=4:raise ValueError('bounded raster subdivision required')
        if resolution_factor>1:self.land=np.repeat(np.repeat(self.land,resolution_factor,axis=0),resolution_factor,axis=1)
        rows,cols=self.land.shape;dx=width_km/cols;dy=height_km/rows
        self.distance=distance_transform_edt(np.pad(~self.land,1),sampling=(dy,dx))[1:-1,1:-1]
        spacing=min(dx,dy);count=max(2,ceil(length_km/spacing)+1)
        self.stations=np.linspace(-length_km/2,length_km/2,count)
        # Land cell rectangle + query cell quantization + between-station span
        # are bounded separately, in addition to beam and motion allowance.
        self.margin=beam_km/2+safety_km+sweep_allowance_km+hypot(dx,dy)+length_km/(count-1)/2
        self.minimum_sweep=sweep_allowance_km;self.extent=length_km/2+beam_km/2
        self.half_length=length_km/2;self.station_half_spacing=length_km/(count-1)/2

    def __call__(self,state):
        return self._clearance(state)

    def with_uncertainty(self,state,bounds):
        values=(bounds.longitudinal_km,bounds.lateral_km,bounds.heading_deg,bounds.speed_knots)
        if any(v is None or not np.isfinite(v) or v<0 for v in values):raise ValueError('finite spatial/heading/speed uncertainty required')
        return self._clearance(state,*values)

    def _clearance(self,state,longitudinal=0.,lateral=0.,heading_error=0.,speed_error=0.):
        scale=1+longitudinal/self.half_length
        angular=self.half_length*abs(sin(radians(min(90.,heading_error))))
        dynamic_sweep=.25*((abs(getattr(state,'speed_knots',0))+speed_error)*.0026854+(self.extent+longitudinal+lateral)*abs(getattr(state,'yaw_rate_deg_s',0))*3.141592653589793/180)+.005
        margin=self.margin+lateral+angular+self.station_half_spacing*(scale-1)+max(0.,dynamic_sweep-self.minimum_sweep)
        theta=radians(state.heading_deg)
        x=state.x+sin(theta)*self.stations*scale;n=state.north+cos(theta)*self.stations*scale
        boundary=min(float(np.min(x+self.width/2)),float(np.min(self.width/2-x)),
                     float(np.min(n+self.height/2)),float(np.min(self.height/2-n)))
        if boundary<margin:return boundary-margin
        rows,cols=self.land.shape
        ix=np.clip(((x/self.width+.5)*cols).astype(int),0,cols-1)
        iy=np.clip(((.5-n/self.height)*rows).astype(int),0,rows-1)
        return min(boundary,float(np.min(self.distance[iy,ix])))-margin
