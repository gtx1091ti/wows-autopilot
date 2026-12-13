"""Bounded static-target aiming experiment, separate from moving-target fire control.

Uses observed world landing point, not UI distance/flight-time pairing. A static
target needs no lead. This experiment does not authorize production firing.

Not suitable for locked-target height control: the manual ST_Test evidence shows
that pitch can change hit height while range barely changes. Kept as an isolated
2D servo experiment; do not attach it to game IO or use its range gain as a
vertical aiming model without replacing that assumption.
"""
from math import atan2,hypot,pi
from statistics import median


def wrap(angle):return (angle+pi)%(2*pi)-pi


class LandingPointServo:
    def __init__(self,max_steps=45,tolerance_m=18):
        self.max_steps=max_steps;self.tolerance_m=tolerance_m
        self.key=None;self.previous=None;self.steps=0;self.stable=0
        self.yaw_per_count=.0015;self.range_per_count=-.05
        self.last_sequence=None;self.last_time=None;self.history=[]

    def update(self,*,context,sequence,clock,target_id,target_km,gun_km,hit_km,camera_yaw,binocular):
        key=(context,target_id,binocular)
        if key!=self.key:
            self.__init__(self.max_steps,self.tolerance_m);self.key=key
        if self.last_sequence is not None and sequence<=self.last_sequence:
            return {'state':'duplicate_or_old','action':None}
        if self.last_time is not None and not 0<clock-self.last_time<=2:
            self.previous=None;self.stable=0;self.history=[]
        self.last_sequence=sequence;self.last_time=clock
        wanted_range=hypot(target_km[0]-gun_km[0],target_km[1]-gun_km[1])
        hit_range=hypot(hit_km[0]-gun_km[0],hit_km[1]-gun_km[1])
        wanted_yaw=atan2(target_km[0]-gun_km[0],target_km[1]-gun_km[1])
        hit_yaw=atan2(hit_km[0]-gun_km[0],hit_km[1]-gun_km[1])
        residual=hypot(target_km[0]-hit_km[0],target_km[1]-hit_km[1])*1000
        result={'action':None,'residual_m':residual,'range_error_m':(wanted_range-hit_range)*1000,
                'yaw_error_radians':wrap(wanted_yaw-hit_yaw),'steps':self.steps}
        if self.previous:
            old=self.previous
            if clock-old['clock']<1:return dict(result,state='settling')
            dx,dy=old['delta']
            if dx:
                slope=wrap(camera_yaw-old['yaw'])/dx
                if .00001<slope<.02:self.yaw_per_count=slope
            if dy:
                slope=(hit_range-old['range'])/dy
                if -.5<slope<-.00005:self.range_per_count=slope
            self.previous=None
        self.stable=self.stable+1 if residual<=self.tolerance_m else 0
        if self.stable>=3:return dict(result,state='converged')
        if residual<=self.tolerance_m:return dict(result,state='confirming')
        if self.steps>=self.max_steps:return dict(result,state='step_budget_exhausted')
        # One axis at a time avoids conflating yaw correction with range response.
        lateral=abs(wrap(wanted_yaw-hit_yaw))*wanted_range*1000
        if lateral>self.tolerance_m*.6:
            amount=wrap(wanted_yaw-hit_yaw)/self.yaw_per_count
            dx=max(-20,min(20,round(amount*.8)))
            if not dx:dx=1 if amount>0 else -1
            delta=(dx,0)
        else:
            amount=(wanted_range-hit_range)/self.range_per_count
            dy=max(-20,min(20,round(amount*.7)))
            if not dy:dy=1 if amount>0 else -1
            delta=(0,dy)
        # Stop a discrete oscillation instead of sending endless mouse inputs.
        self.history.append(round(residual,1));self.history=self.history[-12:]
        if len(self.history)==12 and min(self.history[-6:])>=min(self.history[:6])-.5:
            return dict(result,state='not_converging')
        self.steps+=1
        self.previous={'clock':clock,'delta':delta,'yaw':camera_yaw,'range':hit_range}
        return dict(result,state='adjust',action={'kind':'aim','delta':delta})


class StationaryEvidence:
    """Require sustained position observations; never infer stopped from one frame."""
    def __init__(self):self.context=None;self.rows=[]

    def update(self,context,clock,position,max_span_m=8,min_seconds=5):
        if context!=self.context or (self.rows and (clock<=self.rows[-1][0] or clock-self.rows[-1][0]>2)):
            self.context=context;self.rows=[]
        self.rows.append((clock,position));self.rows=[r for r in self.rows if clock-r[0]<=8]
        if len(self.rows)<5 or clock-self.rows[0][0]<min_seconds:return None
        center=(median(r[1][0] for r in self.rows),median(r[1][1] for r in self.rows))
        if max(hypot(p[0]-center[0],p[1]-center[1])*1000 for _,p in self.rows)>max_span_m:return None
        return center
