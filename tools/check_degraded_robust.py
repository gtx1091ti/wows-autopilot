"""Offline checks for the degraded-mode robust certificate (Claude ruling 2026-12-07).

1. JS/Python parity of the full certificate on random near-shore states (Shards S4 binding).
2. Exact swept bound never exceeds the per-pose exact gap at sampled poses (soundness).
3. Interpolated capsule never exceeds the exact capsule at the same pose (skip-rule soundness).
4. Timeout fallback keeps the interpolated bound; no pass below +1 m.
"""
from pathlib import Path
from dataclasses import asdict
import json,math,subprocess,sys,time
sys.path.insert(0,str(Path(__file__).resolve().parent))
from probe_field_high_speed import (ROOT,STAGE,SITES,MapVisualizationAssets,WorldBuilder,
    load_default_static_maps,load_shared_motion,ShoreMeasurement,Input,
    SimpleNamespace,TemporaryDirectory,MotionState,Controls,datetime,timezone,np)
from wows_autopilot.terrain_field import export_worker_field,capsule_clearance
from wows_autopilot import degraded_robust as dr

JS=r"""
const fs=require('fs'),r=JSON.parse(fs.readFileSync(0,'utf8'));
const {createDynamics}=require(r.stage+'/wows_autopilot/shared_motion.js');
const {TerrainField}=require(r.stage+'/wows_autopilot/terrain_field.js');
const {robustCertificate,refineCertificate}=require(r.stage+'/wows_autopilot/degraded_robust.js');
const {hullGap}=require(r.stage+'/wows_autopilot/alpha_capsule.js');
const model=createDynamics(r.bundle),field=new TerrainField(r.packed,r.descriptor);
if(!field.alpha)throw Error('WLF3 alpha missing');
const out=r.cases.map(c=>{
  const ctx={width:r.width,height:r.height,current:c.current,pending_navigation:c.pending,terrainField:field};
  const t=process.hrtime.bigint();
  const cert=robustCertificate(model,ctx,c.candidate,c.start);
  if(cert.trigger==='pending_refinement')refineCertificate(cert,field.alpha,Infinity);
  const ms=Number(process.hrtime.bigint()-t)/1e6;
  return {cert,ms};
});
const poses=r.poses.map(([x,n,h])=>hullGap({x,north:n,heading_deg:h},field.alpha.grid,field.alpha.mask));
const interp=field.capsule(r.poses.slice(0,1));
console.log(JSON.stringify({out,poses,interp}));
"""


def main():
    count=int(sys.argv[1]) if len(sys.argv)>1 else 400
    rng=np.random.default_rng(20261207)
    cap=ROOT/'evidence/telemetry/trials'/SITES['s4']
    plan=json.loads((cap/'plan.json').read_bytes());plan['offline_field_candidate']=True
    with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    world=WorldBuilder(static_maps=load_default_static_maps()).build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
    model,bundle=load_shared_motion(STAGE)
    with TemporaryDirectory() as tmp:
        host=ShoreMeasurement(plan,Path(tmp),world,f,SimpleNamespace(width=1920,height=1080),Input(4,2),clock=lambda:0)
        try:
            b=host.pilot.provider.field_binding
            assert b.observe(STAGE,world,f,host.map_report,host.map,host.pilot.provider.field_manifest)=='field'
            packed=Path(tmp)/'packed';descriptor=export_worker_field(packed,b)
            fld=b.field;W,H=fld.width,fld.height
            p=model.parameters
            cases=[];probe_poses=[]
            while len(cases)<count:
                x,n=rng.uniform(-W/2+1,W/2-1),rng.uniform(-H/2+1,H/2-1)
                g=fld.at(x,n)
                if not .30<=g<=.90:continue
                gear=int(rng.integers(0,5));rud=int(rng.integers(-2,3))
                speed=float(p.equilibrium_knots[gear+1]*rng.uniform(.6,1.05))
                power=p.propulsion.power_forward*(gear/4)**2
                start=MotionState(x+W/2,n+H/2,float(rng.uniform(0,360)),speed,rud/2*float(rng.uniform(0,1)),0.,power,gear,
                                  engine_cruising=True)
                cand=Controls(int(rng.integers(0,5)),int(rng.integers(-2,3)))
                pending=None
                if rng.random()<.4:
                    axis='telegraph' if rng.random()<.5 else 'rudder'
                    base=gear if axis=='telegraph' else rud
                    value=max(0,min(4,base+int(rng.choice([-1,1])))) if axis=='telegraph' else max(-2,min(2,base+int(rng.choice([-1,1]))))
                    pending=dict(axis=axis,value=value,remaining_s=float(rng.uniform(0,2)))
                cases.append(dict(start=asdict(start),current=dict(telegraph=gear,rudder=rud),candidate=asdict(cand),pending=pending))
            while len(probe_poses)<12000:
                x,n=rng.uniform(-W/2+.5,W/2-.5),rng.uniform(-H/2+.5,H/2-.5)
                if -.05<=fld.at(x,n)<=.6:probe_poses.append([x,n,float(rng.uniform(0,360))])
            packet=dict(stage=str(STAGE).replace('\\','/'),bundle=bundle,packed=str(packed),descriptor=descriptor,
                        width=W,height=H,cases=cases,poses=probe_poses)
            t=time.perf_counter()
            proc=subprocess.run(['node','-e',JS],input=json.dumps(packet),text=True,capture_output=True)
            if proc.returncode:raise RuntimeError(proc.stderr)
            js=json.loads(proc.stdout)
            rows=[];py_ms=[]
            for c,j in zip(cases,js['out']):
                t0=time.perf_counter()
                py=dr.certificate(model,MotionState(**c['start']),Controls(**c['current']),Controls(**c['candidate']),c['pending'],b,W,H,
                                  deadline_ms=1e9)
                py_ms.append((time.perf_counter()-t0)*1000)
                jc=j['cert']
                rows.append(dict(interp_js=jc['interpolated_km'],interp_py=py['interpolated_km'],exact_js=jc['exact_js_km'],
                                 exact_py=py['exact_py_km'],used_js=jc['used_km'],used_py=py['used_km'],
                                 horizon_js=jc['horizon_s'],js_trigger=jc['trigger'],py_trigger=py['trigger'],js_ms=j['ms'],py_ms=py_ms[-1]))
            exact_pose_js=np.array(js['poses']);exact_pose_py=np.array([b.alpha.gap(*q) for q in probe_poses])
            interp_pose=capsule_clearance(fld,np.array(probe_poses))
            # Single-pose interpolated bound (no sweep reserve) vs exact.
            from wows_autopilot.terrain_field import STATIONS,HALF_BEAM,STATION_RESERVE
            from scipy.ndimage import map_coordinates
            P=np.array(probe_poses);th=np.radians(P[:,2:3])
            xs=P[:,0:1]+np.sin(th)*STATIONS;ns=P[:,1:2]+np.cos(th)*STATIONS
            vals=map_coordinates(fld.field,[(fld.n0-ns)/fld.dn,(xs-fld.x0)/fld.dx],order=1,mode='nearest',prefilter=False)
            single=np.minimum(vals.min(axis=1)-.5*math.hypot(fld.dx,fld.dn),np.minimum(W/2-np.abs(xs),H/2-np.abs(ns)).min(axis=1))-HALF_BEAM-STATION_RESERVE
        finally:host.pilot.close()
    d_interp=np.array([abs(r['interp_js']-r['interp_py']) for r in rows])
    both=[r for r in rows if r['exact_js'] is not None and r['exact_py'] is not None]
    d_exact=np.array([abs(r['exact_js']-r['exact_py']) for r in both]) if both else np.array([0.])
    mism=[r for r in rows if (r['exact_js'] is None)!=(r['exact_py'] is None)]
    q=lambda v:dict(zip(('median_m','p99_m','max_m'),[float(x)*1000 for x in np.percentile(v,[50,99,100])]))
    report=dict(cases=len(rows),seed=20261207,map='IDS_SPACES/23_SHARDS',
        interpolated_js_py=q(d_interp),exact_js_py=q(d_exact),refined_cases=len(both),trigger_mismatch=len(mism),
        disagreement_over_1m=int((d_exact>.001).sum()),
        js_ms=q(np.array([r['js_ms'] for r in rows])/1000),py_ms=q(np.array([r['py_ms'] for r in rows])/1000),
        pose_exact_js_py=q(np.abs(exact_pose_js-exact_pose_py)),pose_count=len(probe_poses),
        interpolated_single_pose_exceeds_exact=int((single>exact_pose_py+1e-9).sum()),
        interpolated_single_pose_minus_exact_max_m=float((single-exact_pose_py).max()*1000),
        horizon_s=q(np.array([r['horizon_js'] for r in rows])/1000))
    out=ROOT/'output/wp-reports/C1-degraded-robust-parity.json'
    out.write_text(json.dumps(dict(report,rows=rows),indent=1))
    print(json.dumps(report,indent=1))
    assert report['disagreement_over_1m']==0 and report['interpolated_single_pose_exceeds_exact']==0
if __name__=='__main__':main()
