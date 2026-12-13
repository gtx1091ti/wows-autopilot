'use strict';
const fs=require('fs'),{createDynamics}=require('../wows_autopilot/shared_motion.js');
const {hullGap,sweptPixelGap}=require('./source_pixel_capsule.cjs');
const r=JSON.parse(fs.readFileSync(0,'utf8')),model=createDynamics(r.bundle),mask=Buffer.from(r.alpha,'base64');
function evaluate(gear,rudder,delay,factor,ref){
 let s=r.start,c=r.control,pending=null,min=Infinity;const poses=[[s.x,s.north,s.heading_deg]];
 const pulses=[],g0=hullGap(s,r.grid,mask);
 let prevGap=g0,closestTime=0;
 for(let tick=0;tick<240;tick++){
  const t=tick*.25;
  if(pending&&t>=pending.at){c=pending.control;pending=null;}
  if(tick%2===0&&!pending){
   const axis=c.telegraph!==gear?'telegraph':c.rudder!==rudder?'rudder':null;
   if(axis){
    const delta=Math.sign((axis==='rudder'?rudder:gear)-c[axis]);
    pending={at:t+delay,control:{...c,[axis]:c[axis]+delta}};
    pulses.push([t,axis==='rudder'?(delta>0?'e':'q'):(delta>0?'w':'s')]);
   }
  }
  const platform=ref===null||Math.abs(c.rudder)!==2?null:c.telegraph===2?[2,15.75,1]:c.telegraph===3?(ref===0?[3,25.77,.968]:[3,21.30,.945]):null;
  const n=model.advance(s,c,.25/factor,platform);
  n.x=s.x+(n.x-s.x)*factor;n.north=s.north+(n.north-s.north)*factor;
  poses.push([n.x,n.north,n.heading_deg]);
  const gap=hullGap(n,r.grid,mask);
  const interval=sweptPixelGap(s,n,prevGap,gap,r.grid,mask);
  if(interval.lower<min){min=interval.lower;closestTime=t+.25;}
  if(interval.contact)return {delay,factor,ref,min,contact:t+.25,pulses,fieldMin:Math.min(...field.capsule(poses))};
  s=n;prevGap=gap;
 }
 return {delay,factor,ref,min,closestTime,pulses,fieldMin:Math.min(...field.capsule(poses))};
}
const context=JSON.parse(fs.readFileSync('output/wp-reports/C1-channel-shards-safety-contexts.json'))[0];
const {TerrainField}=require('../wows_autopilot/terrain_field.js');
const field=new TerrainField('output/wp-plans/C1-field-candidate/output/map-distance-fields/packed',context.comparison_field);
const cases=[];
for(const g of [0,1,2,3,4])for(const u of [-2,-1,0,1,2]){
 const branches=[];for(const d of [.5,2])for(const f of [1,1.04])for(const ref of [null,0,50])branches.push(evaluate(g,u,d,f,ref));
 cases.push({gear:g,rudder:u,minimum:Math.min(...branches.map(b=>b.min)),branches});
}
console.log(JSON.stringify({cases,robust:cases.filter(c=>c.minimum>0).map(c=>[c.gear,c.rudder,c.minimum])}));
