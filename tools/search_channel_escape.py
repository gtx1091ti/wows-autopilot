"""Offline reachability search on the 0.5 s observation clock, with a 2 s pending pulse."""
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
import argparse
import json
import math
import sys

class EscapeSearch:
    def __init__(self,model,shore,horizon=60,delay=2):
        self.model=model
        self.shore=shore
        self.ticks=round(horizon*4)
        self.delay=round(delay*4)
        if delay<1 or delay*2!=int(delay*2):raise ValueError('integer observation intervals, at least 1 s')
        self.visited=self.contact_prunes=self.ambiguous_leaves=0
        self.latest_contact=0
        self.segment=lru_cache(maxsize=65536)(self._segment)

    def _segment(self,state,control,ticks,reference):
        minimum=math.inf
        pose=(state.x,state.north,state.heading_deg)
        gap=self.shore.gap(*pose)
        for step in range(ticks):
            branch=self.model.alternative_platform(control,reference) if reference is not None else None
            state=self.model.advance(state,control,.25,branch)
            nxt=(state.x,state.north,state.heading_deg)
            new_gap=self.shore.gap(*nxt)
            minimum=min(minimum,self.shore.swept_lower_bound(pose,nxt,gap,new_gap))
            if new_gap<=0:return state,minimum,step+1
            pose,gap=nxt,new_gap
        return state,minimum,None

    def search(self,start,current,pending=None):
        from wows_autopilot.navigation_receipts import after_key
        # At command opportunities there is no outstanding pulse. Sending one
        # freezes the controls until its ACK. Waiting leaves the next 0.5 s open.
        # Positions with measured contact before the first possible ACK have no descendants.
        def visit(states,control,t,minimum,path):
            self.visited+=1
            if t==self.ticks:
                if minimum>0:return dict(commands=path,minimum_km=minimum)
                self.ambiguous_leaves+=1
                return None
            limit=min(self.delay,self.ticks-t)
            coast=[self.segment(s,control,limit,ref) for ref,s in states]
            hits=[r[2] for r in coast if r[2] is not None]
            if hits:
                self.contact_prunes+=1
                self.latest_contact=max(self.latest_contact,t+min(hits))
                return None
            if t+limit==self.ticks:
                return visit([(ref,row[0]) for (ref,_),row in zip(states,coast)],control,t+limit,
                             min(minimum,*(row[1] for row in coast)),path)
            for key in ('q','e','s','w',None):
                if key is None:
                    half=[self.segment(s,control,2,ref) for ref,s in states]
                    candidate=visit([(ref,row[0]) for (ref,_),row in zip(states,half)],control,t+2,
                                    min(minimum,*(row[1] for row in half)),path)
                else:
                    after=after_key(control,key)
                    if after==control:continue
                    if after.telegraph<0 and control.telegraph==0 and any(abs(row[0].speed_knots)>.5 for row in coast):continue
                    candidate=visit([(ref,row[0]) for (ref,_),row in zip(states,coast)],after,t+limit,
                                    min(minimum,*(row[1] for row in coast)),path+[(t/4,key)])
                if candidate:return candidate
            return None
        states=[(r,start) for r in (None,0,50)]
        initial=self.shore.gap(start.x,start.north,start.heading_deg)
        if initial<=0:raise ValueError('origin overlaps source land')
        t=0
        if pending:
            key,seconds=pending;t=round(seconds*4)
            if t<2 or t>self.delay or t%2:raise ValueError('pending ACK outside observation grid')
            steps=[self.segment(s,current,t,ref) for ref,s in states]
            if any(v[2] is not None for v in steps):return None
            initial=min(initial,*(v[1] for v in steps))
            states=[(ref,row[0]) for (ref,_),row in zip(states,steps)]
            current=after_key(current,key)
        return visit(states,current,t,initial,[])

    def verify(self,start,current,pulses):
        from wows_autopilot.navigation_receipts import after_key
        times={round(t*4):k for t,k in pulses}
        if len(times)!=len(pulses) or any(t*2!=int(t*2) or not 0<=t<self.ticks/4 for t,k in pulses):
            raise ValueError('invalid pulse times')
        pending=None
        states=[start]*3;worst=[math.inf]*3;history=[]
        for t in range(self.ticks):
            if pending and pending[0]==t:
                current=after_key(current,pending[1]);pending=None
            if t in times:
                if pending:raise ValueError('unacknowledged previous pulse')
                pending=(t+self.delay,times[t])
            for j,ref in enumerate((None,0,50)):
                states[j],gap,hit=self.segment(states[j],current,1,ref)
                worst[j]=min(worst[j],gap)
                if hit is not None:return dict(safe=False,contact_s=(t+1)/4,branch=j,minima_km=worst)
            history.append([t/4+.25,states[0].x,states[0].north,states[0].heading_deg,
                            states[0].speed_knots,current.telegraph,current.rudder])
        return dict(safe=min(worst)>0,minima_km=worst,nominal_trace=history)


def main():
    from probe_field_high_speed import (ROOT,STAGE,SITES,MapVisualizationAssets,WorldBuilder,
        load_default_static_maps,load_shared_motion,ShoreMeasurement,Input,SourceHullOracle,
        SimpleNamespace,TemporaryDirectory,MotionState,Controls,after_key,datetime,timezone,Image,np)
    parser=argparse.ArgumentParser()
    parser.add_argument('record',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--verify',type=Path)
    args=parser.parse_args()
    record=json.loads(args.record.read_bytes())
    cap=ROOT/'evidence/telemetry/trials'/SITES[record['site']]
    with (cap/'probe-journal-full.jsonl').open(encoding='utf8') as fp:f=json.loads(next(fp))
    plan=json.loads((cap/'plan.json').read_bytes());plan['offline_field_candidate']=True
    utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
    spawn=WorldBuilder(static_maps=load_default_static_maps()).build(f,utc)
    gear=record['initial_gear'];io=Input(gear,2)
    with TemporaryDirectory() as tmp:
        host=ShoreMeasurement(plan,Path(tmp),spawn,f,SimpleNamespace(width=1920,height=1080),io,clock=lambda:0)
        try:
            provider=host.pilot.provider;b=provider.field_binding
            if b.observe(STAGE,spawn,f,host.map_report,host.map,provider.field_manifest)!='field':raise ValueError(b.reason)
            visual=MapVisualizationAssets(STAGE).resolve(spawn.map_name,frame=f)
            with Image.open(visual['asset']['minimap']['path']) as im:mask=np.asarray(im.getchannel('A'))>0
            oracle=SourceHullOracle(b,mask,visual['drawRect'])
            model,_=load_shared_motion(STAGE);row=record['trace'][0]
            start=MotionState(row['x'],row['n'],row['heading'],row['speed'],0,0,
                              model.parameters.propulsion.power_forward*(gear/4)**2,gear,engine_cruising=True)
            search=EscapeSearch(model,oracle)
            if args.verify:
                given=json.loads(args.verify.read_bytes())['witness']
                checked=search.verify(start,Controls(gear,0),given['pulses'])
                holds=[]
                for g in range(5):
                    for rudder in range(-2,3):
                        c=Controls(gear,0);pulses=[]
                        while c!=Controls(g,rudder):
                            k=('s' if c.telegraph>g else 'w') if c.telegraph!=g else ('e' if c.rudder<rudder else 'q')
                            pulses.append((len(pulses)*2,k));c=after_key(c,k)
                        check=search.verify(start,Controls(gear,0),pulses)
                        check.pop('nominal_trace',None)
                        holds.append(dict(gear=g,rudder=rudder,**check))
                args.output.write_text(json.dumps(dict(proposal=given,independent=checked,constant_orders=holds),indent=2))
                print(checked['safe'],checked['minima_km'],sum(h['safe'] for h in holds))
                return
            witness=search.search(start,Controls(gear,0))
            result=dict(source=str(args.record),initial=asdict(start),initial_pending=None,delay_s=2,
                        horizon_s=60,witness=witness,nodes=search.visited,contact_prunes=search.contact_prunes,
                        latest_pruned_contact_s=search.latest_contact/4,uncertain_leaves=search.ambiguous_leaves,
                        classification='recoverable' if witness else 'unresolved' if search.ambiguous_leaves else 'no_escape')
            args.output.write_text(json.dumps(result,indent=2))
            print(json.dumps(result))
        finally:host.pilot.close()

if __name__=='__main__':main()
