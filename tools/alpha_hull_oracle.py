"""Independent test oracle: capsule versus exact pixel edges of the source game minimap."""
import math
import numpy as np

class SourceHullOracle:
    @staticmethod
    def swept_lower_bound(start,end,start_gap,end_gap):
        """Bound interpolated translation and yaw between physics samples, in km."""
        travel=math.hypot(end[0]-start[0],end[1]-start[1])
        yaw=math.radians(abs((end[2]-start[2]+180)%360-180))
        return min(start_gap,end_gap)-.5*(travel+(.28205-.0336)*yaw)

    def __init__(self,binding,mask,rect):
        self.field=binding.field;self.edges=binding.edges;self.mask=mask
        self.dx=self.field.width*rect['width']/mask.shape[1]
        self.dn=self.field.height*rect['height']/mask.shape[0]

    def gap(self,x,n,h,cap=.70):
        half_beam=.0336;axis=.28205-half_beam
        theta=math.radians(h);u=np.array([math.sin(theta),math.cos(theta)])
        a=np.array([x,n])-axis*u;b=np.array([x,n])+axis*u
        iy=math.floor((self.field.n0-n)/self.dn);ix=math.floor((x-self.field.x0)/self.dx)
        if not (0<=ix<self.mask.shape[1] and 0<=iy<self.mask.shape[0]) or self.mask[iy,ix]:
            return -half_beam
        ids=self.edges.tree.query_ball_point((x,n),axis+half_beam+self.edges.radius+cap)
        border=min(self.field.width/2-max(abs(a[0]),abs(b[0])),self.field.height/2-max(abs(a[1]),abs(b[1])))-half_beam
        if not ids:return min(cap,border)
        segments=self.edges.edges[ids];c=segments[:,0];d=segments[:,1]
        def cross(v,w):return v[...,0]*w[...,1]-v[...,1]*w[...,0]
        def nearest(p,begin,end):
            diff=end-begin
            t=np.clip(np.sum((p-begin)*diff,axis=-1)/np.sum(diff*diff,axis=-1),0,1)
            return np.linalg.norm(p-begin-t[...,None]*diff,axis=-1)
        distances=np.minimum.reduce([nearest(a,c,d),nearest(b,c,d),nearest(c,a,b),nearest(d,a,b)])
        h1=cross(b-a,c-a);h2=cross(b-a,d-a);h3=cross(d-c,a-c);h4=cross(d-c,b-c)
        # Strict crossing; touching and collinear cases already have zero endpoint distance.
        distances[(h1*h2<0)&(h3*h4<0)]=0
        return min(cap,border,float(distances.min())-half_beam)
