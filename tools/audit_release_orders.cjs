'use strict';
// Compare independent one-step controller decisions against recorded starts.
// This does not splice alternative orders into the recorded path.
const fs=require('fs'),zlib=require('zlib');
const {DirectorFoundation}=require('./director_training_worker.cjs');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {SustainedPlanner,signed}=require('../wows_autopilot/sustained_tactics.js');
function run(file,folder,angles,stop){
  const packets=zlib.gunzipSync(fs.readFileSync(file)).toString().trim().split(/\r?\n/).map(JSON.parse);
  const raw=require('../output/board-planner-input.json').model,b=packets[0].sharedMotion;
  const model={...raw,motion:{...b.parameters,turning_radius_km:b.kinematics.turning_radius_km,yaw_tau:b.kinematics.yaw_tau_s},sharedMotion:b};
  const reference=new Map(),history=new Map(JSON.parse(fs.readFileSync(angles)).map(x=>[x.seq,x]));
  for(const l of fs.readFileSync(folder+'/director-training.jsonl','utf8').split(/\r?\n/)){
    if(!l.startsWith('{"kind": "director_strategy"'))continue;
    const q=JSON.parse(l).proposal;
    reference.set(q.sourceSequence,q);
    if(q.sourceSequence>stop)break;
  }
  const adapter=new DirectorFoundation(model,loadSurfaceShipCatalog());adapter.testTerrainField=true;
  const planner=new SustainedPlanner(model),result=[];
  let last;
  for(const p of packets){
    const seq=p.sequence;
    if(seq>stop)break;
    const q=reference.get(seq);
    if(!q)continue;
    const entry=structuredClone(p);
    const pending=q.execution.platformSafety?.pending;
    if(pending?.axis){
      entry.steeringSafetyContext.pending_navigation=pending;
      entry.steeringSafetyContext.pending_axes=[pending];
    }
    const calls=[];
    if(adapter.director){
      const pl=adapter.director.planner;
      const base=SustainedPlanner.prototype.command;
      pl.command=function(s,en,cmd,now,applied){
        const res=base.apply(this,arguments);
        if(Math.hypot(s.x-p.own.x,s.n-p.own.n)<.00001&&cmd.mode==='heading'){
          const saved=this.swingCache;
          this.swingCache=new Map();
          try{calls.push({cached:res.rudder,exact:base.apply(this,arguments).rudder,desired:cmd.heading});}
          finally{this.swingCache=saved;}
        }
        return res;
      };
    }
    const actual=adapter.prepare(entry,entry.gameClock);
    const o=p.own,c=p.applied,a=history.get(seq),combo=q.tactical;
    if(combo.mode!=='heading')continue;
    const trial=(state,applied=c)=>{
      planner.swingCache.clear();
      const centre=planner.releaseSwing(state,combo.gear,applied.rudder,0,0);
      const residual=signed(combo.heading-state.h-centre.turned);
      return {rudder:planner.command(state,[],combo,p.gameClock,applied).rudder,residual};
    };
    const repeated=last!=null&&Math.abs(signed(last.h-o.h))<1e-6;
    const h=o.h+.5*signed(a.h-o.h),yaw=.5*(a.yaw+o.yaw);
    const row={seq,calls,desired:combo.heading,h:o.h,yaw:o.yaw,level:c.rudder,rudder:o.rudder,pending:pending?.value,
      actual:q.execution.steeringProposal.rudder,replay:actual.execution.steeringProposal.rudder,
      repeated,exact:trial(o),heading:trial({...o,h:a.h}),turn:trial({...o,yaw:a.yaw}),mix:trial({...o,h,yaw}),
      shift:trial({...o,h,yaw:a.yaw}),next:trial(o,pending?.axis==='rudder'?{...c,rudder:pending.value}:c)};
    result.push(row);
    if(seq>=33&&seq<=42)console.log(seq,row.actual,row.replay,...['exact','heading','turn','mix','shift','next'].map(k=>row[k].rudder+':'+row[k].residual.toFixed(2)));
    last=o;
  }
  return result;
}
const [file,folder,angles,out,stop]=process.argv.slice(2);
const rows=run(file,folder,angles,+stop);
console.log(rows.length,rows.filter(r=>r.actual!==r.replay).map(r=>r.seq));
fs.writeFileSync(out,JSON.stringify(rows,null,2));
