"""First geometric armor contact in raw model coordinates (stdlib only).

This is not a penetration/damage simulator. Zero and unknown thickness surfaces
remain contacts; tied faces retain ambiguity. No hidden internal plate is counted
as exposed through a preceding plate, and thicknesses are never added together.
"""
from math import sqrt,isfinite


def dot(a,b):return sum(x*y for x,y in zip(a,b))
def sub(a,b):return tuple(x-y for x,y in zip(a,b))
def cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])


def unit(vector):
    if len(vector)!=3 or not all(isfinite(v) for v in vector):raise ValueError('finite 3D vector required')
    length=sqrt(dot(vector,vector))
    if length<=1e-12:raise ValueError('nonzero direction required')
    return tuple(v/length for v in vector)


def box_entry(origin,direction,lower,upper):
    near,far=0,float('inf')
    for o,d,lo,hi in zip(origin,direction,lower,upper):
        if abs(d)<1e-14:
            if o<lo-1e-9 or o>hi+1e-9:return None
            continue
        a,b=(lo-o)/d,(hi-o)/d
        near=max(near,min(a,b));far=min(far,max(a,b))
        if near>far+1e-9:return None
    return near


class ArmorMesh:
    def __init__(self,triangles):
        self.triangles=tuple(triangles)
        if not self.triangles:raise ValueError('nonempty armor geometry required')
        self.prepared=[]
        for triangle in self.triangles:
            vertices=triangle['vertices']
            if len(vertices)!=3 or any(len(p)!=3 or not all(isfinite(v) for v in p) for p in vertices):raise ValueError('invalid triangle')
            a,b,c=vertices;e1=sub(b,a);e2=sub(c,a)
            lower=tuple(min(p[i] for p in vertices) for i in range(3))
            upper=tuple(max(p[i] for p in vertices) for i in range(3))
            self.prepared.append((a,e1,e2,lower,upper))
        self.root=self._build(list(range(len(self.triangles))))

    def _build(self,indices):
        lower=tuple(min(self.prepared[j][3][i] for j in indices) for i in range(3))
        upper=tuple(max(self.prepared[j][4][i] for j in indices) for i in range(3))
        if len(indices)<=12:return lower,upper,indices,None
        axis=max(range(3),key=lambda i:upper[i]-lower[i])
        indices.sort(key=lambda j:self.prepared[j][3][axis]+self.prepared[j][4][axis])
        middle=len(indices)//2
        return lower,upper,None,(self._build(indices[:middle]),self._build(indices[middle:]))

    def first_hits(self,origin,direction):
        if len(origin)!=3 or not all(isfinite(v) for v in origin):raise ValueError('finite ray origin required')
        direction=unit(direction);best=float('inf');hits=[];stack=[self.root];tolerance=1e-8
        while stack:
            node=stack.pop();entry=box_entry(origin,direction,node[0],node[1])
            if entry is None or entry>best+tolerance:continue
            if node[2] is None:
                children=[(box_entry(origin,direction,n[0],n[1]),n) for n in node[3]]
                children=[pair for pair in children if pair[0] is not None and pair[0]<=best+tolerance]
                stack.extend(n for _,n in sorted(children,key=lambda pair:pair[0],reverse=True))
                continue
            for index in node[2]:
                a,e1,e2,_,_=self.prepared[index]
                h=cross(direction,e2);det=dot(e1,h)
                if abs(det)<1e-12:continue
                s=sub(origin,a);u=dot(s,h)/det
                if u < -1e-9 or u > 1+1e-9:continue
                q=cross(s,e1);v=dot(direction,q)/det
                if v < -1e-9 or u+v>1+1e-9:continue
                distance=dot(e2,q)/det
                if distance<=tolerance or distance>best+tolerance:continue
                if distance<best-tolerance:hits=[]
                best=min(best,distance)
                hits.append({'triangle_index':index,'distance_model_units':distance,
                             'position':tuple(o+distance*d for o,d in zip(origin,direction)),
                             'barycentric':(1-u-v,u,v)})
        return sorted((h for h in hits if h['distance_model_units']<=best+tolerance),key=lambda h:h['triangle_index'])
