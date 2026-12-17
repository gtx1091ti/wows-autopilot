"""Full capsule-to-land clearance on the authenticated native pixel boundaries.

Independent of alpha_capsule.js: this side measures to the exposed boundary segments
(ShoreEdges), the JS side to the alpha>0 squares. A capsule whose centre pixel is land
returns -half beam; any axis crossing a boundary segment has distance zero.
"""
from math import floor
import numpy as np
from numba import njit

RADIUS=.0336
AXIS=.28205-RADIUS
CELL=.2


@njit(cache=True)
def _segment_distance2(px,pn,qx,qn,rx,rn):
    vx=rx-qx;vn=rn-qn;l=vx*vx+vn*vn
    u=0. if l==0. else ((px-qx)*vx+(pn-qn)*vn)/l
    if u<0.:u=0.
    elif u>1.:u=1.
    dx=px-qx-u*vx;dn=pn-qn-u*vn
    return dx*dx+dn*dn


@njit(cache=True)
def _cross(ax,an,bx,bn,cx,cn):
    return (bx-ax)*(cn-an)-(bn-an)*(cx-ax)


@njit(cache=True)
def _gap(x,n,heading,edges,starts,items,gx0,gn0,ncx,ncn,mask,mx0,mn0,mdx,mdn,width,height,axis,radius):
    theta=np.radians(heading);hx=np.sin(theta)*axis;hn=np.cos(theta)*axis
    ax=x-hx;an=n-hn;bx=x+hx;bn=n+hn
    border=min(width/2-abs(x)-abs(hx),height/2-abs(n)-abs(hn))-radius
    if border<=-radius:return border
    i=int(floor((x-mx0)/mdx));j=int(floor((mn0-n)/mdn))
    if 0<=i<mask.shape[1] and 0<=j<mask.shape[0] and mask[j,i]:return min(border,-radius)
    cap=.06
    while True:
        reach=radius+cap
        c0=int(floor((min(ax,bx)-reach-gx0)/CELL));c1=int(floor((max(ax,bx)+reach-gx0)/CELL))
        r0=int(floor((min(an,bn)-reach-gn0)/CELL));r1=int(floor((max(an,bn)+reach-gn0)/CELL))
        best=np.inf
        for ci in range(max(c0,0),min(c1,ncx-1)+1):
            for ri in range(max(r0,0),min(r1,ncn-1)+1):
                cell=ci*ncn+ri
                for k in range(starts[cell],starts[cell+1]):
                    e=items[k];cx=edges[e,0,0];cn=edges[e,0,1];dx=edges[e,1,0];dn=edges[e,1,1]
                    if (_cross(ax,an,bx,bn,cx,cn)*_cross(ax,an,bx,bn,dx,dn)<0. and
                            _cross(cx,cn,dx,dn,ax,an)*_cross(cx,cn,dx,dn,bx,bn)<0.):
                        return min(border,-radius)
                    d=min(_segment_distance2(ax,an,cx,cn,dx,dn),_segment_distance2(bx,bn,cx,cn,dx,dn),
                          _segment_distance2(cx,cn,ax,an,bx,bn),_segment_distance2(dx,dn,ax,an,bx,bn))
                    if d<best:best=d
        gap=np.sqrt(best)-radius
        if gap<cap:return min(border,gap)
        if cap>max(width,height):return border
        cap*=2.


def warm_readonly_kernel():
    """Compile the production signature only. No artificial terrain or identity."""
    from numba import types
    f, i = types.float64, types.int64
    # ShoreEdges, CSR offsets, edge ids and the *immutable* verified mask.
    # A writable mask would compile a different kernel at first contact.
    _gap.compile((f, f, f, types.Array(f, 3, 'C'), types.Array(i, 1, 'C'),
                  types.Array(i, 1, 'C'), f, f, i, i,
                  types.Array(types.boolean, 2, 'C', readonly=True),
                  f, f, f, f, f, f, f, f))


class AlphaCapsule:
    def __init__(self,field,edges,mask,rect,*,half_length_km=.28205,half_beam_km=RADIUS):
        if not np.isfinite(half_length_km) or not 0<half_beam_km<half_length_km:
            raise ValueError('finite capsule half dimensions in km required')
        self.axis=half_length_km-half_beam_km
        self.radius=half_beam_km
        self.field=field
        self.edges=edges
        self.mask=np.ascontiguousarray(mask,dtype=np.bool_)
        self.dx=field.width*rect['width']/mask.shape[1]
        self.dn=field.height*rect['height']/mask.shape[0]
        self.mx0=(rect['x']-.5)*field.width;self.mn0=(.5-rect['y'])*field.height
        seg=np.ascontiguousarray(edges.edges,dtype=np.float64)
        self.gx0=-field.width/2-CELL;self.gn0=-field.height/2-CELL
        self.ncx=int(np.ceil((field.width+2*CELL)/CELL))+1;self.ncn=int(np.ceil((field.height+2*CELL)/CELL))+1
        buckets=[[] for _ in range(self.ncx*self.ncn)]
        for e,s in enumerate(seg):
            for ci in range(int(floor((s[:,0].min()-self.gx0)/CELL)),int(floor((s[:,0].max()-self.gx0)/CELL))+1):
                for ri in range(int(floor((s[:,1].min()-self.gn0)/CELL)),int(floor((s[:,1].max()-self.gn0)/CELL))+1):
                    if 0<=ci<self.ncx and 0<=ri<self.ncn:buckets[ci*self.ncn+ri].append(e)
        self.starts=np.zeros(len(buckets)+1,dtype=np.int64)
        self.starts[1:]=np.cumsum([len(b) for b in buckets])
        self.items=np.array([e for b in buckets for e in b],dtype=np.int64)
        self.seg=seg
        self.gap(0.,0.,0.)  # load/compile the kernel at binding time, not in a decision frame

    def gap(self,x,n,heading):
        return float(_gap(float(x),float(n),float(heading),self.seg,self.starts,self.items,self.gx0,self.gn0,
                          self.ncx,self.ncn,self.mask,self.mx0,self.mn0,self.dx,self.dn,
                          float(self.field.width),float(self.field.height),self.axis,self.radius))
