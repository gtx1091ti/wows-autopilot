"""Estimate straight, established STOP deceleration from native positions."""
import argparse,json
from pathlib import Path
import numpy as np
from scipy.optimize import lsq_linear


def samples(path):
    rows=[r for r in (json.loads(l) for l in path.read_text(encoding='utf8').splitlines()) if r['kind']=='sample']
    t=np.array([r['game_clock'] for r in rows]);xy=np.array([[r['native_position']['x'],r['native_position']['z']] for r in rows])*.03
    heading=np.radians([r['heading_degrees'] for r in rows]);v=np.zeros(len(rows))
    for i in range(2,len(rows)-2):
        dv=(xy[i+2]-xy[i-2])/(t[i+2]-t[i-2]);v[i]=np.linalg.norm(dv)/.0026854*(1 if dv@[np.sin(heading[i]),np.cos(heading[i])]>0 else -1)
    last_change=t[0];points=[]
    for i in range(4,len(rows)-4):
        if rows[i]['telegraph']!=rows[i-1]['telegraph']:last_change=t[i]
        if rows[i]['telegraph']!=0 or t[i]-last_change<8 or not 2<v[i]<35:continue
        if any(r['telegraph']!=0 or abs(r['rudder_radians'])>.015 for r in rows[i-4:i+5]):continue
        deceleration=-(v[i+2]-v[i-2])/(t[i+2]-t[i-2])
        if not 0<deceleration<3:continue
        points.append([float(v[i]),float(deceleration),float(t[i]-t[0])])
    return points


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--train',type=Path,nargs='+',required=True)
    ap.add_argument('--check',type=Path,nargs='+',default=[]);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    train=[(p,samples(p)) for p in args.train];check=[(p,samples(p)) for p in args.check]
    a=np.array([r for _,data in train for r in data]);design=np.column_stack((np.ones(len(a)),a[:,0]**2))
    fit=lsq_linear(design,a[:,1],bounds=([0.,0.],[2.,.02]));intercept,drag=map(float,fit.x)
    def result(p,data):
        a=np.array(data)
        if not len(a):return {'source':str(p),'samples':0}
        e=intercept+drag*a[:,0]**2-a[:,1]
        return {'source':str(p),'samples':len(a),'speed_range_knots':[float(a[:,0].min()),float(a[:,0].max())],
                'deceleration_rmse_knots_s':float(np.sqrt(np.mean(e**2))),'points':data}
    report={'model':'deceleration = constant + quadratic_coefficient * speed_squared',
            'parameters':{'constant_knots_s':intercept,'quadratic_coefficient':drag},
            'training':[result(p,data) for p,data in train],'checks':[result(p,data) for p,data in check],
            'limitations':['Straight rudder, positive velocity, STOP held at least 8 seconds only.',
                          'Central position differences use future samples offline.',
                          'This diagnostic does not identify the initial engine reversal transient or a reverse-gear braking law.'],
            'runtime_deployed':False,'native_inputs':0}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps({**report,'training':[{k:v for k,v in r.items() if k!='points'} for r in report['training']],
        'checks':[{k:v for k,v in r.items() if k!='points'} for r in report['checks']]},indent=2))


if __name__=='__main__':main()
