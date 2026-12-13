"""Oracle classification for closed-loop grid cases (exhaustive escape search, 2 s ACK, 60 s,
nominal/high/low platforms, exact source-pixel capsule).

initial: is the spawn state recoverable at all (class A if not)?
boundary: latest time along the unsteered initial order from which an escape still exists
          (binary search), compared with the guard's first intervention.
"""
from pathlib import Path
import argparse,base64,glob,json,math,subprocess,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from probe_field_high_speed import (ROOT,STAGE,SITES,WorldBuilder,load_default_static_maps,load_shared_motion,
    ShoreMeasurement,Input,SimpleNamespace,TemporaryDirectory,MotionState,Controls,datetime,timezone,np,channel_fixture)
from dataclasses import asdict

def setup(site,gear,angle,origin,upstream=False):
    cap=ROOT/'evidence/telemetry/trials'/SITES[site]
    with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    plan=json.loads((cap/'plan.json').read_bytes());plan.update(offline_field_candidate=True)
    spawn=WorldBuilder(static_maps=load_default_static_maps()).build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
    model,bundle=load_shared_motion(STAGE)
    tmp=TemporaryDirectory()
    host=ShoreMeasurement(plan,Path(tmp.name),spawn,f,SimpleNamespace(width=1920,height=1080),Input(gear,2),clock=lambda:0)
    b=host.pilot.provider.field_binding
    assert b.observe(STAGE,spawn,f,host.map_report,host.map,host.pilot.provider.field_manifest)=='field'
    fld=b.field
    if not site.startswith('channel-'):raise ValueError('shore sites: use probe geometry')
    start,a,goal=channel_fixture(fld,spawn.map_name,angle,origin,upstream)
    speed=model.parameters.equilibrium_knots[gear+1];h=(math.degrees(a)+origin[2])%360
    power=model.parameters.propulsion.power_forward*(gear/4)**2
    s=MotionState(*start,h,speed,0,0,power,gear,engine_cruising=True)
    mask=b.mask;r=b.rect;rows,cols=mask.shape
    grid=dict(x0=(r['x']-.5)*fld.width,n0=(.5-r['y'])*fld.height,dx=r['width']*fld.width/cols,dn=r['height']*fld.height/rows,
              width=cols,height=rows,mapWidth=fld.width,mapHeight=fld.height)
    alpha=base64.b64encode(np.ascontiguousarray(mask,dtype=np.uint8).tobytes()).decode()
    return model,bundle,s,grid,alpha,(tmp,host)

import os
TIMEOUT_S=int(os.environ.get('ORACLE_TIMEOUT_S','1800'))

def search(bundle,state,control,grid,alpha):
    data=dict(bundle=bundle,alpha=alpha,grid=grid,start=asdict(state),control=control)
    try:
        p=subprocess.run(['node',str(ROOT/'tools/search_exact_channel_escape.cjs')],input=json.dumps(data),text=True,capture_output=True,timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return dict(classification='unresolved_timeout')
    if p.returncode:
        if 'origin in contact' in p.stderr:return dict(classification='in_contact')
        raise RuntimeError(p.stderr[-500:])
    return json.loads(p.stdout)

def main():
    ap=argparse.ArgumentParser();ap.add_argument('grid');ap.add_argument('--all',action='store_true')
    ap.add_argument('--boundary',action='store_true');ap.add_argument('--output',required=True)
    a=ap.parse_args();out=Path(a.output)
    results=json.loads(out.read_text()) if out.exists() else []
    done={(r['site'],r['gear'],r['angle'],tuple(r['origin'])) for r in results}
    for f in sorted(glob.glob(a.grid+'/*.json')):
        r=json.load(open(f))
        if r.get('reason')=='runner_error' or not r['site'].startswith('channel-'):continue
        if not a.all and not r['source_contact'] and not r['collision_predicted']:continue
        if (r['site'],r['gear'],r['angle'],tuple(r['origin'])) in done:continue
        model,bundle,s,grid,alpha,keep=setup(r['site'],r['gear'],r['angle'],tuple(r['origin']))
        try:
            control=dict(telegraph=r['gear'],rudder=0)
            first=search(bundle,s,control,grid,alpha)
            row=dict(site=r['site'],gear=r['gear'],angle=r['angle'],origin=r['origin'],closed_loop_contact=r['source_contact'],
                     first_intervention_s=r['first_intervention_s'],unsteered_contact_s=r['unsteered_contact_s'],
                     initial=first['classification'],visited=first.get('visited'),witness=(first.get('witness') or {}).get('pulses'),
                     witness_worst_m=None if not first.get('witness') else first['witness']['worst_swept_km']*1000)
            if a.boundary and first['classification']=='recoverable':
                # Latest recoverable time along the unsteered order, 0.25 s resolution.
                states=[s]
                for _ in range(int((r['unsteered_contact_s'] or 60)/.25)):states.append(model.advance(states[-1],Controls(**control),.25))
                lo,hi=0,len(states)-1
                while hi-lo>1:
                    mid=(lo+hi)//2
                    if search(bundle,states[mid],control,grid,alpha)['classification']=='recoverable':lo=mid
                    else:hi=mid
                row['last_recoverable_s']=lo*.25
                # Required: intervene >= 2 s travel + 2 s ACK before the last recoverable point.
                if r['first_intervention_s'] is not None:row['margin_s']=lo*.25-r['first_intervention_s']-4.
            results.append(row);print(row,flush=True);out.write_text(json.dumps(results,indent=1))
        finally:keep[1].pilot.close();keep[0].cleanup()
    Path(a.output).write_text(json.dumps(results,indent=1))
if __name__=='__main__':main()
