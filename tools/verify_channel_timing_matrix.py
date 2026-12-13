from pathlib import Path
import json,math,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from probe_field_high_speed import (ROOT,STAGE,SITES,MapVisualizationAssets,WorldBuilder,
    load_default_static_maps,load_shared_motion,ShoreMeasurement,Input,SourceHullOracle,
    SimpleNamespace,TemporaryDirectory,MotionState,Controls,after_key,datetime,timezone,Image,np)
from dataclasses import replace

def refine(oracle,a,b,ga,gb,depth=0):
    bound=oracle.swept_lower_bound(a,b,ga,gb)
    if bound>.03 or (bound>0 and min(ga,gb)-bound<=.0001) or min(ga,gb)<=0 or depth>=12:return bound
    mid=((a[0]+b[0])/2,(a[1]+b[1])/2,a[2]+((b[2]-a[2]+180)%360-180)/2)
    gm=oracle.gap(*mid)
    return min(refine(oracle,a,mid,ga,gm,depth+1),refine(oracle,mid,b,gm,gb,depth+1))

def main():
    reports=ROOT/'output/wp-reports'
    request=json.loads((reports/'C1-channel-shards-g4-confirmation-matrix.json').read_bytes())
    cap=ROOT/'evidence/telemetry/trials'/SITES['s4']
    plan=json.loads((cap/'plan.json').read_bytes());plan['offline_field_candidate']=True
    with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    world=WorldBuilder(static_maps=load_default_static_maps()).build(f,datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc))
    model,_=load_shared_motion(STAGE);results=[]
    with TemporaryDirectory() as tmp:
        host=ShoreMeasurement(plan,Path(tmp),world,f,SimpleNamespace(width=1920,height=1080),Input(4,2),clock=lambda:0)
        try:
            b=host.pilot.provider.field_binding
            assert b.observe(STAGE,world,f,host.map_report,host.map,host.pilot.provider.field_manifest)=='field'
            vis=MapVisualizationAssets(STAGE).resolve(world.map_name,frame=f)
            with Image.open(vis['asset']['minimap']['path']) as im:mask=np.asarray(im.getchannel('A'))>0
            oracle=SourceHullOracle(b,mask,vis['drawRect'])
            for case in request['cases']:
                if case['gear'] not in (2,3) or case['rudder']!=2:continue
                for branch in case['branches']:
                    s=MotionState(**request['initial']);c=Controls(4,0);pending=None
                    commands=dict(branch['pulses']);minimum=math.inf
                    for tick in range(240):
                        t=tick*.25
                        if pending and pending[0]==t:c=after_key(c,pending[1]);pending=None
                        if t in commands:
                            if pending:raise ValueError('duplicate in-flight pulse')
                            pending=(t+branch['delay'],commands[t])
                        platform=model.alternative_platform(c,branch['ref']) if branch['ref'] is not None else None
                        nxt=model.advance(s,c,.25/branch['factor'],platform)
                        nxt=replace(nxt,x=s.x+(nxt.x-s.x)*branch['factor'],north=s.north+(nxt.north-s.north)*branch['factor'])
                        a=(s.x,s.north,s.heading_deg);bpose=(nxt.x,nxt.north,nxt.heading_deg)
                        lower=refine(oracle,a,bpose,oracle.gap(*a),oracle.gap(*bpose))
                        minimum=min(minimum,lower);s=nxt
                    results.append(dict(gear=case['gear'],delay=branch['delay'],factor=branch['factor'],ref=branch['ref'],
                                      lower_km=minimum,js_lower_km=branch['min'],field_lower_km=branch['fieldMin']))
        finally:host.pilot.close()
    (reports/'C1-channel-robust-independent.json').write_text(json.dumps(results,indent=2))
    print([(g,min(r['lower_km'] for r in results if r['gear']==g)) for g in (2,3)])
if __name__=='__main__':main()
