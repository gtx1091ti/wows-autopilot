"""The fast screen must preserve both per-object baselines and first contacts."""
import math
import random
import unittest
from types import SimpleNamespace as Point

from wows_autopilot.navigation_validation import (
    HULL_AXIS_KM, HULL_HALF_BEAM_KM, SHIP_GAP_KM,
    contact_step_gap, torpedo_step_gap,
)
from wows_autopilot.swept_clearance import PathBounds


class SweptClearanceTests(unittest.TestCase):
    def compare(self,path,ships,torps,age):
        bounds=PathBounds(path,age,HULL_AXIS_KM,HULL_HALF_BEAM_KM)
        for objects,limit,select in ((ships,SHIP_GAP_KM,bounds.ships),(torps,0.,bounds.torpedoes)):
            values={}
            for i,(t1,b) in enumerate(path):
                t0,a=path[max(i-1,0)]
                for j,c in enumerate(objects):
                    if objects is ships:
                        d=contact_step_gap(c,age,t0,a,t1,b,True)
                    else:
                        d=torpedo_step_gap(a,b,c,age+t0,age+t1)-c['uncertainty']-.01*(age+t1)
                    values[i,j]=d
            baseline={tuple(x) for x in select(objects,None,True)}
            branch={tuple(x) for x in select(objects,limit,False)}
            self.assertTrue({k for k,v in values.items() if v<limit} <= branch)
            self.assertEqual(min(values.values()), min(values[k] for k in branch))
            self.assertEqual(min(v for (i,j),v in values.items() if i),
                             min(values[k] for k in branch if k[0]))
            for j in range(len(objects)):
                self.assertEqual(min(values[i,j] for i in range(1,len(path))),
                                 min(values[k] for k in baseline if k[0] and k[1]==j))

    def test_heading_wrap_unknown_heading_intersections_and_exact_tangencies(self):
        path=[(t,Point(x=30.,north=20.,heading_deg=h)) for t,h in
              [(0.,359.995),(.25,0.),(.5,0.),(.75,.005)]]
        ships=[dict(x=30.+offset,n=20.,vx=0.,vn=0.,known=known,h=h)
               for h in (None,0.,90.,180.,359.999) for known in (True,False)
               for offset in (0.,1e-13,1.,SHIP_GAP_KM+2*HULL_HALF_BEAM_KM+.0025)]
        torps=[dict(x=30.+dx,n=20.+dn,vx=v,vn=0.,uncertainty=.01)
               for dx in (0.,HULL_HALF_BEAM_KM+.0125,-.03,1.)
               for dn in (0.,HULL_AXIS_KM,-HULL_AXIS_KM) for v in (0.,.28,-.28)]
        self.compare(path,ships,torps,0.)

    def test_deterministic_differential_at_sea_and_near_map_edges(self):
        rnd=random.Random(337350)
        u=rnd.uniform
        for i in range(36):
            x,n,h=u(-1,50),u(-1,50),u(-360,360)
            ships=[];torps=[]
            for j in range(12):
                r=(.2,1.,6.,40.)[j%4]
                ships.append(dict(x=x+u(-r,r),n=n+u(-r,r),vx=u(-.13,.13),vn=u(-.13,.13),
                                  h=None if j%5==0 else u(0,360),known=j%3!=0))
                torps.append(dict(x=x+u(-r,r),n=n+u(-r,r),vx=u(-.32,.32),vn=u(-.32,.32),
                                   uncertainty=u(.01,.08)))
            path=[]
            for j in range(65):
                path.append((j*.25,Point(x=x,north=n,heading_deg=h%360)))
                h+=u(-2,2)
                x+=.024*math.sin(math.radians(h))
                n+=.024*math.cos(math.radians(h))
            self.compare(path,ships,torps,u(0,.75))

    def test_many_distant_contacts_do_not_all_need_narrow_checks(self):
        path=[(i*.25,Point(x=12.,north=19.+i*.02,heading_deg=0.)) for i in range(65)]
        ships=[dict(x=13.+i,n=20.,vx=0.,vn=0.,h=35.,known=True) for i in range(13)]
        torps=[dict(x=12.+i,n=20.,vx=.02,vn=.1,uncertainty=.05) for i in range(24)]
        index=PathBounds(path,.48,HULL_AXIS_KM,HULL_HALF_BEAM_KM)
        self.assertLess(len(index.ships(ships,SHIP_GAP_KM,False)),len(path)*2)
        self.assertLess(len(index.torpedoes(torps,0.,False)),len(path)*2)
