// WP14: old proportional heading law vs bang-bang release law on the same planner plant (offline, read-only).
'use strict';
const fs=require('fs'),path=require('path');
const ROOT=path.resolve(__dirname,'..');
const {SustainedPlanner,signed,wrap}=require(path.join(ROOT,'wows_autopilot/sustained_tactics.js'));
const base=JSON.parse(fs.readFileSync(path.join(ROOT,'output/board-planner-input.json'),'utf8')).model;
// Live configuration: the worker (director_training_worker.cjs) builds the planner on the shared v8 bundle.
const bundlePath=process.argv[2];
const bundle=bundlePath?JSON.parse(fs.readFileSync(bundlePath,'utf8')):null;
const model=bundle?{...base,motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,yaw_tau:bundle.kinematics.yaw_tau_s},sharedMotion:bundle}:base;
function oldCommand(own,enemies,combo){
  const error=signed(combo.heading-own.h),maxYaw=Math.max(.2,this.motion.yawRateLimit(own.speed));
  const wanted=Math.max(-maxYaw,Math.min(maxYaw,error/3.5));
  let rudder=Math.max(-2,Math.min(2,Math.round(2*(wanted+.65*(wanted-own.yaw))/maxYaw)));
  return {gear:combo.gear,rudder};
}
function run(law,interval,gear,change,initRudder){
  const p=new SustainedPlanner(model,{navigationIntervalSeconds:interval});
  if(law==='old')p.command=oldCommand.bind(p);
  let own=p.motion.initial({x:0,n:0,h:0,speed:0});
  let applied={gear,rudder:0,navigationWait:0};
  // settle at speed; optional initial turn state
  for(let t=0;t<60;t+=.5){own=p.motion.step(own,gear,initRudder,.5);}
  applied.rudder=initRudder;
  const h0=own.h,target=wrap(h0+change),combo={mode:'heading',heading:target,gear,target:null};
  let t=0,arrived=null,lastOutside=0,overshoot=0,counter=0,lastR=applied.rudder,switches=0,engaged=false,released=false,recorrect=0;const dir=Math.sign(change);
  while(t<200){
    own=p.advance(own,applied,[],combo,.5,p.motion,0);t+=.5;
    const err=signed(target-own.h);
    if(applied.rudder*dir>0)engaged=true;
    if(applied.rudder!==lastR){
      switches++;
      // Counter rudder: an order against the turn after the rudder had already been put toward it.
      if(engaged&&applied.rudder*dir<0)counter++;
      // Re-correction: any new rudder away from centre after the hull was released and settled.
      if(released&&applied.rudder!==0)recorrect++;
      lastR=applied.rudder;
    }
    if(engaged&&applied.rudder===0&&Math.abs(own.yaw)<.05)released=true;
    if(arrived===null&&Math.abs(err)<=2)arrived=t;
    if(Math.abs(err)>2)lastOutside=t;
    if(arrived!==null){overshoot=Math.max(overshoot,-dir*err);if(t-arrived>30)break;}
  }
  return {arrived,settled:lastOutside+.5,overshoot:+overshoot.toFixed(2),finalError:+signed(target-own.h).toFixed(2),counter,recorrect,switches};
}
const rows=[];
for(const interval of [.5,1])for(const gear of [2,3,4])for(const change of [15,30,60,90,150])for(const initRudder of [0,-2]){
  const a=run('old',interval,gear,change,initRudder),b=run('new',interval,gear,change,initRudder);
  rows.push({interval,gear,change,initRudder,old:a,new:b});
}
const agg=law=>{const v=rows.map(r=>r[law]);const ok=v.filter(x=>x.arrived!==null);
  return {arrived:ok.length+'/'+v.length,meanSettled:+(v.reduce((s,x)=>s+x.settled,0)/v.length).toFixed(1),meanArrive:+(ok.reduce((s,x)=>s+x.arrived,0)/ok.length).toFixed(1),
    maxOvershoot:Math.max(...ok.map(x=>x.overshoot)),meanOvershoot:+(ok.reduce((s,x)=>s+x.overshoot,0)/ok.length).toFixed(2),
    counterRudderCases:v.filter(x=>x.counter>0).length,recorrectCases:v.filter(x=>x.recorrect>0).length,
    maxFinalError:Math.max(...v.map(x=>Math.abs(x.finalError))),meanFinalError:+(v.reduce((s,x)=>s+Math.abs(x.finalError),0)/v.length).toFixed(2),meanSwitches:+(v.reduce((s,x)=>s+x.switches,0)/v.length).toFixed(1)};};
const out={old:agg('old'),new:agg('new'),rows};
fs.writeFileSync(path.join(ROOT,'output/wp-reports/WP14-steering-law-compare.json'),JSON.stringify(out,null,1));
console.log(JSON.stringify({old:out.old,new:out.new}));
for(const r of rows.filter(r=>r.interval===1&&r.initRudder===0))console.log(r.gear,r.change,'old',JSON.stringify(r.old),'new',JSON.stringify(r.new));
