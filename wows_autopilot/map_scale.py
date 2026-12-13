"""Per-map metric scale from normalized displacements and observed distances."""
from math import hypot,isfinite,sqrt


class MapScaleEstimator:
    def __init__(self):
        self.key=None
        self.samples={}

    def reset(self,key):
        if key!=self.key:
            self.key=key;self.samples={}

    def add(self,key,sample_id,dx,dy,distance_km):
        self.reset(key)
        if not all(isinstance(v,(int,float)) and isfinite(v) for v in (dx,dy,distance_km)):
            raise ValueError('nonfinite scale observation')
        if distance_km<=0 or hypot(dx,dy)<.01:return
        self.samples[sample_id]=(dx,dy,distance_km)
        while len(self.samples)>128:
            del self.samples[next(iter(self.samples))]

    def solve(self,confirmed_square=False):
        rows=list(self.samples.values())
        result={'map_key':self.key,'samples':len(rows),'width_km':None,'height_km':None,
                'method':None,'max_relative_residual':None}
        if not rows:return result
        if confirmed_square:
            q=[x*x+y*y for x,y,d in rows]
            square=sum(v*d*d for v,(_,_,d) in zip(q,rows))/sum(v*v for v in q)
            width=height=sqrt(square);method='observed_square_aspect_and_distances'
        else:
            aa=sum(x**4 for x,y,d in rows);bb=sum(y**4 for x,y,d in rows)
            ab=sum(x*x*y*y for x,y,d in rows)
            ad=sum(x*x*d*d for x,y,d in rows);bd=sum(y*y*d*d for x,y,d in rows)
            determinant=aa*bb-ab*ab
            if not aa or not bb or determinant/(aa*bb)<1e-4:
                result['method']='insufficient_independent_directions';return result
            w2=(ad*bb-bd*ab)/determinant;h2=(bd*aa-ad*ab)/determinant
            if w2<=0 or h2<=0:
                result['method']='inconsistent_distances';return result
            width,height=sqrt(w2),sqrt(h2);method='independent_distance_constraints'
        residual=max(abs(hypot(x*width,y*height)-d)/d for x,y,d in rows)
        result.update(method=method,max_relative_residual=residual)
        if residual>.01 or not(1<=width<=200 and 1<=height<=200):
            result['method']='rejected_inconsistent_or_out_of_bounds';return result
        result.update(width_km=width,height_km=height)
        return result
