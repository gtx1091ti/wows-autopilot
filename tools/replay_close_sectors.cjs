'use strict';
// Causal director decision, then a separate audit against later recorded visible
// positions. This is not an outcome simulation. The scorer never feeds the director.
const fs=require('node:fs'),zlib=require('node:zlib');
const {DirectorFoundation}=require('./director_training_worker.cjs');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {SustainedPlanner,distance,bearing,axis}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
function audit(rows,packet,packets,index,ids){
  let min=Infinity,peak=0,exposure=0,dual=0,near=0,count=0,j=index;
  for(const row of rows){
    if(row.t<=0||row.t>25)continue;
    const clock=packet.gameClock+row.t;
    while(j<packets.length-1&&Math.abs(packets[j+1].gameClock-clock)<Math.abs(packets[j].gameClock-clock))j++;
    if(Math.abs(packets[j].gameClock-clock)>.35)continue;
    let beams=0;
    const visible=packets[j].visibleEnemies.filter(e=>ids.has(e.id));
    if(!visible.length)continue;
    count++;
    for(const e of visible){
      const d=distance(row,e),angle=axis(bearing(row,e)-row.h);
      min=Math.min(d,min);
      if(d<=6){
        peak=Math.max(peak,angle);
        if(angle>45)exposure++;
        if(d<2.5)near++;
        if(angle>60)beams++;
      }
    }
    if(beams>=2)dual++;
  }
  return {count,min,peak,exposure,near,dual};
}
function run(input,frames){
  const packets=zlib.gunzipSync(fs.readFileSync(input)).toString('utf8').trim().split(/\r?\n/).map(JSON.parse);
  const bundle=packets[0].sharedMotion;
  const configured={...model,motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,
    yaw_tau:bundle.kinematics.yaw_tau_s},sharedMotion:bundle};
  const catalog=loadSurfaceShipCatalog();
  const adapter=new DirectorFoundation(configured,catalog);adapter.testTerrainField=true;
  const original=SustainedPlanner.prototype.simulate;
  let record=false,captured=[];
  const once=SustainedPlanner.prototype.simulateOnce;
  SustainedPlanner.prototype.simulateOnce=function(obs,combo,forecast,options={}){
    if(!record||!options.details)return once.call(this,obs,combo,forecast,options);
    const step=this.advance,had=Object.hasOwn(this,'advance'),encounters=new Map();
    let i=0;
    this.advance=function(...args){
      const own=step.apply(this,args);
      for(const e of forecast[++i]){
        if(!e.active)continue;
        const d=distance(own,e);
        if(d>=.65)continue;
        if(!encounters.has(e.id)){
          const source=obs.enemies.find(x=>x.id===e.id);
          encounters.set(e.id,{id:e.id,start:i*this.dt,duration:0,min:d,
            visible:e.visible!==false,age:source?.lastSeenAge,originRadiusKm:e.lastSeenRadiusKm,hypothesis:e.hypothesis,
            forecastStoppedAtLand:!!e.forecastStoppedAtLand,x:e.x,n:e.n,
            speed:e.forecastSpeed??e.speed});
        }
        const r=encounters.get(e.id);
        r.duration+=this.dt;r.min=Math.min(d,r.min);
      }
      return own;
    };
    try{
      const v=once.call(this,obs,combo,forecast,options);
      v.collisionAudit={encounters:[...encounters.values()],land:v.firstLandContact,
        deadEnd:v.deadEnd,pinned:v.pinned,torpedoHits:v.torpedoHits};
      return v;
    }finally{if(had)this.advance=step;else delete this.advance;}
  };
  SustainedPlanner.prototype.simulate=function(obs,combo,forecast,options={}){
    if(!record)return original.call(this,obs,combo,forecast,options);
    const v=original.call(this,obs,combo,forecast,{...options,details:true});
    if(options.horizonSeconds>=30&&options.horizonSeconds<=45)captured.push(v);
    return v;
  };
  const results=[];
  try{
    for(let index=0;index<packets.length;index++){
      const raw=packets[index],p=structuredClone(raw);
      if(p.sequence>Math.max(...frames))break;
      const c=p.commitment?.target;
      if(c&&!p.visibleEnemies.some(e=>e.id===c)&&!adapter.memory.has(c)&&!p.confirmedRemovedIds.includes(c))p.commitment=null;
      captured=[];record=frames.includes(p.sequence);
      const q=adapter.prepare(p,p.gameClock);
      if(!record)continue;
      if(q.strategy.terrainModel.source!=='field')throw Error('Replay lost its field');
      const ids=new Set(raw.visibleEnemies.filter(e=>catalog.ships[String(e.parameterId)].kind==='Battleship').map(e=>e.id));
      const chosen=q.tactical;
      const key=c=>[c.target,c.mode,c.side,c.angle??c.heading,c.gear].join('/');
      const candidates=new Map();
      for(const v of captured){
        const k=key(v.combo);
        const value={c:v.combo,score:v.score,geometry:v.geometryCost,collision:v.collision,collisionAudit:v.collisionAudit,uncertainContactSeconds:v.uncertainContactSeconds,risk:v.risk,
          early:v.earlyBeamSeconds,dual:v.maxDualBeamRun,secondary:v.targetSecondarySeconds,
          first:v.firstUseful,term:v.terminalThreatRisk,clear:v.minTerrainGap,shots:v.shots,
          audit:audit(v.rows,raw,packets,index,ids)};
        if(!candidates.has(k)||v.score<candidates.get(k).score)candidates.set(k,value);
      }
      const chosenVariant=candidates.get(key(chosen));
      const s=q.strategy;
      results.push({seq:p.sequence,clock:p.gameClock,own:raw.own,selected:chosen,
        near:Array.from(ids),focus:s.focus,reason:q.diagnostics.decisionReason,gearFloor:s.gearFloor,
        strategy:s.mode,guard:s.navigationGuard?.reason,mobile:s.mobileFireReview?.reason,
        postures:s.closePostureReview,order:q.execution.steeringProposal,
        nominal:chosenVariant,variants:[...candidates.values()]});
    }
  }finally{SustainedPlanner.prototype.simulate=original;SustainedPlanner.prototype.simulateOnce=once;}
  return results;
}
if(require.main===module){
  const [file,out,list]=process.argv.slice(2);
  const results=run(file,list.split(',').map(Number));
  fs.writeFileSync(out,JSON.stringify({gameInputs:0,scope:'Fixed observations and recorded prior orders; held course scored with later visible locations only. No simulated damage or survival.',results},null,2));
  for(const r of results)console.log(r.seq,r.selected.target,r.selected.mode,Math.round(r.selected.heading??r.selected.angle),r.selected.gear,r.nominal?.audit?.min?.toFixed(2),r.nominal?.audit?.exposure,r.variants.length,r.guard||r.mobile||'');
}
module.exports={run};

