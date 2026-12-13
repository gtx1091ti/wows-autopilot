// Closed-loop controller comparison on one archived, uninterrupted target/angle order.
// The enemy follows its recorded path. Both controllers start with the same observed ship state.
'use strict';
const fs=require('node:fs'),path=require('node:path'),readline=require('node:readline');
const {execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..');
const [capture,startText,out]=process.argv.slice(2);
const trial=path.join(root,'evidence/telemetry/trials',capture);
const json=p=>JSON.parse(fs.readFileSync(p,'utf8'));
async function* rows(name){
  const stream=fs.createReadStream(path.join(trial,name),{encoding:'utf8'});
  for await(const line of readline.createInterface({input:stream,crlfDelay:Infinity}))yield JSON.parse(line);
}
async function main(){
  const start=Number(startText),arena=json(path.join(trial,'director-public-map.json'));
  const orders=new Map(),observations=[];
  for await(const e of rows('director-training.jsonl')){
    if(e.kind==='director_strategy')orders.set(e.observed_sequence,e.proposal);
    const v=e.navigation?.latest_execution_validation;
    if(e.kind==='tactical_decision'&&v?.observed_motion&&Math.abs(v.observed_game_clock-start)<=1)
      observations.push(v);
  }
  const baseline=require(path.join(trial,'source-snapshot/wows_autopilot/sustained_tactics.js'));
  const candidate=require('../wows_autopilot/sustained_tactics.js');
  const base=json(path.join(root,'output/board-planner-input.json')).model;
  const bundle=JSON.parse(execFileSync('python',['-c',"from wows_autopilot.motion_runtime import load_shared_motion;import json;print(json.dumps(load_shared_motion('.')[1]))"],{cwd:root,encoding:'utf8'}));
  const model={...base,sharedMotion:bundle,motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,yaw_tau:bundle.kinematics.yaw_tau_s}};
  let order,combo,previousPoint;
  const points=[];
  for await(const f of rows('director-frames.jsonl')){
    order=orders.get(f.sequence)??order;
    const t=f.game_clock,c=order?.tactical;
    if(t<start-1||!c)continue;
    if(combo&&(t>order.expiresAt||c.target!==combo.target||c.angle!==combo.angle||c.gear!==combo.gear||c.side!==combo.side||c.mode!==combo.mode||c.reloadHull))break;
    const p=f.components.visible_entities[c.target]?.mapPosition?.position;
    if(!p){if(combo)break;continue;}
    const point={t,id:c.target,x:p.x*arena.widthKm,n:(1-p.y)*arena.heightKm,active:true,visible:true};
    if(previousPoint?.id===point.id&&point.t>previousPoint.t){
      const dx=point.x-previousPoint.x,dn=point.n-previousPoint.n;
      point.h=Math.atan2(dx,dn)*180/Math.PI;
      point.speed=Math.hypot(dx,dn)/((point.t-previousPoint.t)*candidate.K);
    }
    previousPoint=point;
    if(t<start-1e-5)continue;
    if(!combo&&(c.mode!=='track'||c.reloadHull||!Number.isFinite(c.angle)))throw Error('plain track order required');
    if(points.length&&t-points.at(-1).t>1)break;
    combo??=c;points.push(point);
  }
  if(points.length<2)throw Error('insufficient contiguous samples');
  const initial=points.findIndex(point=>observations.some(v=>Math.abs(v.observed_game_clock-point.t)<.02));
  if(initial>0)points.splice(0,initial);
  const v=observations.find(v=>Math.abs(v.observed_game_clock-points[0].t)<.02);
  if(!v)throw Error('missing synchronous initial motion');
  function simulate(kernel){
    const planner=new kernel.SustainedPlanner(model,{navigationIntervalSeconds:.5});
    planner.independentHelm=true;
    const m=v.observed_motion,a=v.observed_controls;
    let own={x:m.x,n:m.north,h:m.heading_deg,speed:m.speed_knots,rudder:m.rudder_fraction,yaw:m.yaw_rate_deg_s,power:m.engine_power,down:m.engine_downshift,enginePreviousGear:m.engine_previous_gear,courseSlip:m.course_slip_deg,turnDrag:m.turn_drag_fraction,cruising:m.engine_cruising};
    const applied={gear:a.telegraph,rudder:a.rudder,navigationWait:0};
    let inBand=0,maxAxis=0,rudderSteps=0;
    for(let i=0;i<points.length-1;i++){
      const e=points[i],dt=points[i+1].t-e.t,rel=kernel.signed(kernel.bearing(own,e)-own.h);
      const axis=combo.angle<=90?Math.abs(rel):180-Math.abs(rel);
      if(Math.sign(rel)===combo.side&&axis>=30&&axis<=40)inBand+=dt;
      maxAxis=Math.max(axis,maxAxis);
      const before=applied.rudder;
      own=planner.advance(own,applied,[e],combo,dt,planner.motion,e.t);
      rudderSteps+=Math.abs(applied.rudder-before);
    }
    return {in_band_s:inBand,max_axis_deg:maxAxis,rudder_steps:rudderSteps};
  }
  const result={capture,start:points[0].t,seconds:points.at(-1).t-points[0].t,combo,baseline:simulate(baseline),candidate:simulate(candidate)};
  fs.writeFileSync(out,JSON.stringify(result,null,2));console.log(result);
}
main().catch(error=>{console.error(error);process.exitCode=1;});
