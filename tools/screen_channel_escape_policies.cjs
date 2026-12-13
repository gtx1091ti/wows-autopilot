'use strict';
const fs=require('fs'),{createDynamics}=require('../wows_autopilot/shared_motion.js'),{hullGap}=require('./source_pixel_capsule.cjs');
const r=JSON.parse(fs.readFileSync(0,'utf8')),mask=Buffer.from(r.alpha,'base64'),model=createDynamics(r.bundle);
let attempts=0;
function program(helm,after,change,gear,changeGearFirst){
 const pulses=[];
 let s=r.start,c=r.control,pending=null,worst=.06;
 const states=[s,s,s],gaps=states.map(s=>hullGap(s,r.grid,mask));
 for(let tick=0;tick<240;tick++){
  if(pending&&pending.tick===tick){c=pending.control;pending=null;}
  if(tick%2===0&&!pending){
   const desired={telegraph:gear,rudder:tick*.25>=change?after:helm};
   const axes=changeGearFirst?['telegraph','rudder']:['rudder','telegraph'];
   for(const axis of axes){
    if(desired[axis]===c[axis])continue;
    const delta=Math.sign(desired[axis]-c[axis]);
    pending={tick:tick+8,control:{...c,[axis]:c[axis]+delta}};
    pulses.push([tick*.25,axis==='rudder'?(delta>0?'e':'q'):(delta>0?'w':'s')]);break;
   }
  }
  for(let j=0;j<3;j++){
   const s=states[j],platform=j&&Math.abs(c.rudder)===2?(c.telegraph===2?[2,15.75,1]:c.telegraph===3?(j===1?[3,25.77,.968]:[3,21.30,.945]):null):null;
   const n=model.advance(s,c,.25,platform);
   const g=hullGap(n,r.grid,mask);
   const yaw=Math.abs(((n.heading_deg-s.heading_deg+540)%360)-180)*Math.PI/180;
   worst=Math.min(worst,Math.min(g,gaps[j])-.5*(Math.hypot(n.x-s.x,n.north-s.north)+(.28205-.0336)*yaw));
   if(worst<=0)return null;
   gaps[j]=g;states[j]=n;
  }
 }
 return {pulses,worst_swept_km:worst,program:{helm,after,change,gear,changeGearFirst}};
}
let witness=null;
outer:for(const gear of [4,3,2,1,0])for(const helm of [2,-2,1,-1,0])for(const order of [false,true])
 for(const after of [helm,0,-helm])for(let t=0;t<=60;t+=.5){
  if(helm===after&&t>0)break;
  attempts++;witness=program(helm,after,t,gear,order);
  if(witness)break outer;
 }
console.log(JSON.stringify({attempts,witness,classification:witness?'recoverable':'inconclusive_policy_subset'}));
