"""Compare full native-pixel hull distances to all occupied squares, without spatial filtering."""
from pathlib import Path
from types import SimpleNamespace
import json,subprocess,sys
import numpy as np
from numba import njit
ROOT=Path(__file__).resolve().parents[1];STAGE=ROOT/'output/wp-plans'/(sys.argv[1] if len(sys.argv)>1 else 'C1-field-degraded-certified')
sys.path.insert(0,str(STAGE))
from wows_autopilot.terrain_field import ShoreEdges
from wows_autopilot.alpha_capsule import AlphaCapsule

@njit
def brute(poses,occupied):
    result=np.empty(len(poses))
    for i,(x,n,angle) in enumerate(poses):
        theta=np.radians(angle);hx=np.sin(theta)*.24845;hn=np.cos(theta)*.24845
        ax,an=x-hx,n-hn;bx,bn=x+hx,n+hn
        best=min(2.-abs(x)-abs(hx),2.-abs(n)-abs(hn))
        for y,col in occupied:
            left=-2.+col*.1;top=2.-y*.1;bottom=top-.1;right=left+.1
            if left<=ax<=right and bottom<=an<=top or left<=bx<=right and bottom<=bn<=top:best=min(best,0.);continue
            corners=((left,bottom),(right,bottom),(right,top),(left,top))
            for j in range(4):
                cx,cn=corners[j];dx,dn=corners[(j+1)%4]
                c1=(bx-ax)*(cn-an)-(bn-an)*(cx-ax);c2=(bx-ax)*(dn-an)-(bn-an)*(dx-ax)
                c3=(dx-cx)*(an-cn)-(dn-cn)*(ax-cx);c4=(dx-cx)*(bn-cn)-(dn-cn)*(bx-cx)
                if c1*c2<0 and c3*c4<0:best=min(best,0.);break
                for px,pn,qx,qn,rx,rn in ((ax,an,cx,cn,dx,dn),(bx,bn,cx,cn,dx,dn),(cx,cn,ax,an,bx,bn)):
                    vx,vn=rx-qx,rn-qn
                    u=max(0.,min(1.,((px-qx)*vx+(pn-qn)*vn)/(vx*vx+vn*vn)))
                    best=min(best,np.hypot(px-(qx+u*vx),pn-(qn+u*vn)))
        result[i]=best-.0336
    return result

def main():
    rng=np.random.default_rng(10007)
    mask=np.zeros((40,40),dtype=bool)
    mask[5:22,9:12]=True;mask[7:20,13:16]=True
    mask[22,12]=True;mask[23,13]=True;mask[29,27]=True
    poses=rng.uniform([-2.1,-2.1,-360],[2.1,2.1,720],(12000,3))
    for i,(x,y) in enumerate([(-.8,-.2),(.7,-.9),(-.7,-.3),(2.,0.),(-.75,.35)]):
        poses[1000*i:1000*i+1000,:2]=rng.normal((x,y),.025,(1000,2))
    occupied=np.argwhere(mask);reference=brute(poses,occupied)
    rect=dict(x=0.,y=0.,width=1.,height=1.);field=SimpleNamespace(width=4.,height=4.,x0=-2.,n0=2.)
    geometry=AlphaCapsule(field,ShoreEdges(mask,rect,4.,4.),mask,rect)
    py=np.array([geometry.gap(*p) for p in poses])
    script="""const fs=require('fs'),r=JSON.parse(fs.readFileSync(0,'utf8')),f=require(process.argv[1]).hullGap;
    console.log(JSON.stringify(r.poses.map(([x,n,h])=>f({x,north:n,heading_deg:h},r.grid,r.mask))));"""
    packet=dict(poses=poses.tolist(),mask=mask.ravel().astype(int).tolist(),grid=dict(dx=.1,dn=.1,width=40,height=40,x0=-2.,n0=2.,mapWidth=4.,mapHeight=4.))
    proc=subprocess.run(['node','-e',script,str(STAGE/'wows_autopilot/alpha_capsule.js')],input=json.dumps(packet),text=True,capture_output=True,check=True)
    js=np.array(json.loads(proc.stdout))
    def stats(v):return dict(zip(('median','p99','max'),np.percentile(np.abs(v)*1000,[50,99,100])))
    report=dict(seed=10007,count=len(poses),occupied_squares=len(occupied),js_brute_m=stats(js-reference),py_brute_m=stats(py-reference),js_py_m=stats(js-py))
    print(report)
    (ROOT/'output/wp-reports'/('C1-alpha-native-distance-parity'+('-'+sys.argv[1] if len(sys.argv)>1 else '')+'.json')).write_text(json.dumps(report,indent=2))
    assert max(report[k]['max'] for k in ('js_brute_m','py_brute_m','js_py_m'))<=.01
if __name__=='__main__':main()
