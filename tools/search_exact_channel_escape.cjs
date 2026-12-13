'use strict';
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const {hullGap}=require('./source_pixel_capsule.cjs');
function search(r){
  const model=createDynamics(r.bundle),mask=Buffer.from(r.alpha,'base64'),grid=r.grid;
  if(mask.length!==grid.width*grid.height)throw Error('invalid alpha dimensions');
  const grade=s=>hullGap(s,grid,mask),refs=[null,0,50];
  let visited=0,pruned=0,ambiguous=0,latest=0;
  function platform(c,ref){
    if(ref===null||Math.abs(c.rudder)!==2)return null;
    if(c.telegraph===2)return [2,15.75,1];
    if(c.telegraph===3)return ref===0?[3,25.77,.968]:[3,21.30,.945];
    return null;
  }
  function advance(branches,c,ticks,t){
    let half;let states=branches;
    for(let i=1;i<=ticks;i++){
      const next=[];
      for(let j=0;j<3;j++){
        const [s,gap,worst]=states[j],p=platform(c,refs[j]);
        // Identical branches share an integration only while their active
        // motion platforms match; a preceding divergence remains significant.
        const twin=states.findIndex((e,k)=>k<j&&e===states[j]&&String(platform(c,refs[k]))===String(p));
        if(twin>=0){next.push(next[twin]);continue;}
        const n=model.advance(s,c,.25,p),g=grade(n);
        if(g< -1e-9){pruned++;latest=Math.max(latest,t+i);return null;}
        const yaw=Math.abs(((n.heading_deg-s.heading_deg+540)%360)-180)*Math.PI/180;
        const lower=Math.min(g,gap)-.5*(Math.hypot(n.x-s.x,n.north-s.north)+(.28205-.0336)*yaw);
        next.push([n,g,Math.min(worst,lower)]);
      }
      states=next;if(i===2)half=states;
    }
    return {half,states};
  }
  const limit=240,ack=8;
  function visit(states,c,t,path){
    visited++;
    const len=Math.min(ack,limit-t),future=advance(states,c,len,t);
    if(!future)return null;
    if(t+len===limit){
      const gap=Math.min(...future.states.map(v=>v[2]));
      if(gap>1e-9)return {pulses:path,worst_swept_km:gap};
      ambiguous++;return null;
    }
    for(const [key,dg,dr] of [['e',0,1],['q',0,-1],['s',-1,0],['w',1,0]]){
      const next={telegraph:c.telegraph+dg,rudder:c.rudder+dr};
      if(next.telegraph< -1||next.telegraph>4||Math.abs(next.rudder)>2)continue;
      if(c.telegraph===0&&next.telegraph<0&&future.states.some(row=>Math.abs(row[0].speed_knots)>.5))continue;
      const witness=visit(future.states,next,t+ack,path.concat([[t*.25,key]]));
      if(witness)return witness;
    }
    return visit(future.half,c,t+2,path);
  }
  const initial=[r.start,grade(r.start),grade(r.start)];
  if(initial[1]<=0)throw Error('origin in contact');
  const witness=visit([initial,initial,initial],r.control,0,[]);
  return {visited,pruned,ambiguous,latest_contact_s:latest*.25,witness,classification:witness?'recoverable':ambiguous?'unresolved':'no_escape'};
}
if(require.main===module)console.log(JSON.stringify(search(JSON.parse(require('node:fs').readFileSync(0,'utf8')))));
module.exports={search};
