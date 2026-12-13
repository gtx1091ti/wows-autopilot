// Replay the display forecast at pre-crossing anchors; later positions are used only for scoring.
const fs=require('node:fs'),path=require('node:path'),readline=require('node:readline');
const {execFileSync}=require('node:child_process');
const {headingForecast,secondaryRangeTime}=require('./director_training_worker.cjs');
const root=path.resolve(__dirname,'..');
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
async function* rows(p){for await(const line of readline.createInterface({input:fs.createReadStream(p),crlfDelay:Infinity}))yield JSON.parse(line);}
async function check(capture,event){
  const d=path.join(root,'evidence/telemetry/trials',capture),snapshot=path.join(d,'source-snapshot');
  const states=new Map(),orders=[];
  for await(const e of rows(path.join(d,'director-training.jsonl'))){
    if(e.kind==='director_strategy')orders.push(e.proposal);
    const v=e.navigation?.latest_execution_validation;
    if(v?.observed_motion)states.set(v.observed_game_clock,v);
  }
  const arena=read(path.join(d,'director-public-map.json'));
  const history=[];
  for await(const f of rows(path.join(d,'director-frames.jsonl'))){
    if(f.game_clock<event.clock-20||f.game_clock>event.clock+16)continue;
    function pos(id){
      const mp=f.components.visible_entities[id]?.mapPosition;
      return mp?.position?{x:arena.widthKm*mp.position.x,n:arena.heightKm*(1-mp.position.y),h:mp.yaw*180/Math.PI}:null;
    }
    history.push({t:f.game_clock,seq:f.sequence,own:pos(f.own_ship.uiId),enemy:pos(event.target)});
  }
  const identity=read(path.join(d,'director-training-summary.json')).motion_model_identity;
  const bundle=JSON.parse(execFileSync('python',['-B','-c',"from wows_autopilot.motion_runtime import load_shared_motion;import json,sys;print(json.dumps(load_shared_motion('.',candidate_path=sys.argv[1])[1]))",identity.candidate_path],{cwd:snapshot,encoding:'utf8'}));
  if(bundle.identity.candidate_sha256!==identity.candidate_sha256)throw Error('model identity mismatch');
  const kernel=require(path.join(snapshot,'wows_autopilot/sustained_tactics.js'));
  const base=read(path.join(snapshot,'output/board-planner-input.json')).model;
  const planner=new kernel.SustainedPlanner({...base,sharedMotion:bundle,motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,yaw_tau:bundle.kinematics.yaw_tau_s}},{navigationIntervalSeconds:.5});
  planner.independentHelm=true;
  const results=[];
  for(const p of orders){
    if(p.tactical.mode!=='track'||p.tactical.target!==event.target||p.issuedAt<event.clock-14||p.issuedAt>=event.clock)continue;
    const v=states.get(p.issuedAt),f=history.find(a=>a.t===p.issuedAt);
    if(!v||!f?.enemy||!p.execution.intentFeedback?.feasible||p.diagnostics.director?.unresolvedTorpedoes)continue;
    const past=history.filter(a=>a.t>=f.t-3&&a.t<=f.t);
    const future=history.filter(a=>a.t>=f.t&&a.t<=f.t+15.6);
    if(past.length<4||past.some(a=>!a.enemy)||future.some(a=>!a.own||!a.enemy)||future.at(-1).t<f.t+15||
       [...past,...future.slice(1)].some((a,i,all)=>i&&a.t-all[i-1].t>1))continue;
    const dx=(f.enemy.x-past[0].enemy.x)/(f.t-past[0].t),dn=(f.enemy.n-past[0].enemy.n)/(f.t-past[0].t);
    const speed=Math.hypot(dx,dn)/kernel.K*Math.sign(dx*Math.sin(f.enemy.h*Math.PI/180)+dn*Math.cos(f.enemy.h*Math.PI/180));
    const m=v.observed_motion,c=v.observed_controls;
    const own={x:m.x,n:m.north,h:m.heading_deg,speed:m.speed_knots,yaw:m.yaw_rate_deg_s,rudder:m.rudder_fraction,power:m.engine_power,down:m.engine_downshift,enginePreviousGear:m.engine_previous_gear,turnDrag:m.turn_drag_fraction,courseSlip:m.course_slip_deg,cruising:m.engine_cruising,obstructed:m.obstructed};
    const target={...f.enemy,id:event.target,speed,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:dx,northKmPerSecond:dn}};
    const packet={sequence:p.sourceSequence,own,applied:{gear:c.telegraph,rudder:c.rudder},visibleEnemies:[target],ownWeaponRanges:p.diagnostics.ownWeaponRanges};
    const forecast=headingForecast(planner,packet,p)?.secondaryRange;
    if(!forecast)continue;
    const rel=[];
    for(const a of future){
      const pt={seconds:a.t-f.t,x:a.own.x-a.enemy.x,n:a.own.n-a.enemy.n};
      if(pt.seconds>=15){
        const prev=rel.at(-1),fraction=(15-prev.seconds)/(pt.seconds-prev.seconds);
        rel.push({seconds:15,x:prev.x+fraction*(pt.x-prev.x),n:prev.n+fraction*(pt.n-prev.n)});break;
      }
      rel.push(pt);
    }
    packet.visibleEnemies=[{id:event.target,x:0,n:0,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0}}];
    const actual=secondaryRangeTime(rel,packet,event.target);
    results.push({source:p.sourceSequence,lead_s:event.clock-f.t,predicted_s:forecast.insideSeconds,observed_s:actual.insideSeconds});
  }
  return {capture,crossing:event.sequence,results};
}
(async()=>{
  const cases=[];
  for(const game of read(process.argv[2]))for(const e of game.outward_crossings)if(e.own_opened_km>0)cases.push(await check(game.capture,e));
  fs.writeFileSync(process.argv[3],JSON.stringify(cases,null,2));
  for(const c of cases)console.log(c.crossing,c.results.length,c.results[0]);
})().catch(e=>{console.error(e);process.exitCode=1});
