// Counterfactual first rudder command on archived absolute-heading orders, using the same observed ship state.
'use strict';
const path=require('node:path'),fs=require('node:fs'),readline=require('node:readline');
const {execFileSync}=require('node:child_process');
const {secondaryRangeTime}=require('./director_training_worker.cjs');
const root=path.resolve(__dirname,'..'),[capture,out]=process.argv.slice(2);
const trial=path.join(root,'evidence/telemetry/trials',capture);
async function main(){
  const states=new Map(),orders=[],timeline=[];
  for await(const line of readline.createInterface({input:fs.createReadStream(path.join(trial,'director-training.jsonl')),crlfDelay:Infinity})){
    const e=JSON.parse(line);
    const v=e.navigation?.latest_execution_validation;
    if(e.kind==='tactical_decision'&&v?.observed_motion&&v.observed_controls)states.set(v.observed_game_clock,v);
    if(e.kind==='director_strategy')timeline.push(e.proposal);
    if(e.kind==='director_strategy'&&e.proposal?.tactical?.mode==='heading'&&e.proposal.tactical.releaseRudder==null)orders.push(e.proposal);
  }
  const snapshot=path.join(trial,'source-snapshot');
  const {SustainedPlanner}=require(path.join(snapshot,'wows_autopilot/sustained_tactics.js'));
  const base=JSON.parse(fs.readFileSync(path.join(snapshot,'output/board-planner-input.json'),'utf8')).model;
  const identity=JSON.parse(fs.readFileSync(path.join(trial,'director-training-summary.json'),'utf8')).motion_model_identity;
  const bundle=JSON.parse(execFileSync('python',['-B','-c',"from wows_autopilot.motion_runtime import load_shared_motion;import json,sys;print(json.dumps(load_shared_motion('.',candidate_path=sys.argv[1])[1]))",identity.candidate_path],{cwd:snapshot,encoding:'utf8'}));
  if(bundle.identity.candidate_sha256!==identity.candidate_sha256)throw Error('archived model identity mismatch');
  const planner=new SustainedPlanner({...base,sharedMotion:bundle,motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,yaw_tau:bundle.kinematics.yaw_tau_s}},{navigationIntervalSeconds:.5});
  planner.independentHelm=true;
  const arena=JSON.parse(fs.readFileSync(path.join(trial,'director-public-map.json'),'utf8'));
  const positions=[];
  for await(const line of readline.createInterface({input:fs.createReadStream(path.join(trial,'director-frames.jsonl')),crlfDelay:Infinity})){
    const f=JSON.parse(line),mp=f.components.visible_entities[String(f.own_ship.uiId)]?.mapPosition;
    if(f.own_ship.alive&&mp?.position){
      const contacts={};
      for(const enemy of f.visible_ships){
        if(!enemy.alive||enemy.teamId===f.own_ship.teamId)continue;
        const pos=f.components.visible_entities[String(enemy.uiId)]?.mapPosition?.position;
        if(pos)contacts[enemy.uiId]={x:pos.x*arena.widthKm,n:(1-pos.y)*arena.heightKm};
      }
      const cruise=f.components.global.cruise||[];
      positions.push({seq:f.sequence,t:f.game_clock,x:mp.position.x*arena.widthKm,n:(1-mp.position.y)*arena.heightKm,h:mp.yaw*180/Math.PI,contacts,
        gear:cruise.find(v=>v.data.type===0)?.data.state,rudder:cruise.find(v=>v.data.type===1)?.data.state});
    }
  }
  const groups=new Map(),rangeWindows=[],attribution=[];
  const summary={capture,heading_orders:orders.length,exact_clock_states:0,legacy_matches:0,confirmed_matches:0,unexplained:0,changed:[]};
  for(const p of orders){
    const v=states.get(p.issuedAt);
    if(!v)continue;
    summary.exact_clock_states++;
    const m=v.observed_motion,a=v.observed_controls;
    const own={x:m.x,n:m.north,h:m.heading_deg,speed:m.speed_knots,yaw:m.yaw_rate_deg_s,rudder:m.rudder_fraction,power:m.engine_power,down:m.engine_downshift,enginePreviousGear:m.engine_previous_gear,turnDrag:m.turn_drag_fraction,courseSlip:m.course_slip_deg,cruising:m.engine_cruising};
    const before=planner.command(own,[],p.tactical,p.issuedAt).rudder;
    const after=planner.command(own,[],p.tactical,p.issuedAt,{gear:a.telegraph,rudder:a.rudder,navigationWait:0}).rudder;
    const requested=p.execution.intentFeedback?.requested?.rudder;
    if(requested===before)summary.legacy_matches++;
    if(requested===after)summary.confirmed_matches++;
    if(requested!==before&&requested!==after)summary.unexplained++;
    if(before!==after)summary.changed.push({sequence:p.sourceSequence,t:p.issuedAt,before,after,requested,
      executed:p.execution.intentFeedback?.executed?.rudder,confirmed_rudder:a.rudder,physical_rudder:m.rudder_fraction});
    const first=p.execution.intentFeedback?.executed;
    if(!first||first.rudder!==after||first.telegraph!==p.tactical.gear||m.obstructed)continue;
    for(const horizon of [5,15]){
      const window=positions.filter(z=>z.t>=p.issuedAt&&z.t<=p.issuedAt+horizon+.26);
      const actual=window.at(-1);
      if(!actual||Math.abs(actual.t-p.issuedAt-horizon)>.26||window[0].t-p.issuedAt>.26||
         window.some((z,i)=>i&&z.t-window[i-1].t>1))continue;
      const absoluteError=d=>Math.abs((d%360+540)%360-180);
      const updates=timeline.filter(q=>q.issuedAt>p.issuedAt&&q.issuedAt<=actual.t);
      let lease=p.expiresAt,continuous=true,changed=false;
      for(const q of updates){
        if(q.issuedAt>lease)continuous=false;
        if(q.tactical.mode!=='heading'||q.tactical.gear!==p.tactical.gear||
           absoluteError(q.tactical.heading-p.tactical.heading)>.2||q.tactical.releaseRudder!=null)changed=true;
        lease=q.expiresAt;
      }
      const group=changed?'updated':continuous&&actual.t<=lease?'retained':'lease_gap';
      let closed={...own},held={...own};
      const ca={gear:a.telegraph,rudder:a.rudder,navigationWait:0},ha={...ca};
      const duration=actual.t-p.issuedAt;
      const points=[{x:own.x,n:own.n,seconds:0}];
      for(let t=0;t<duration-1e-9;t+=.5){
        const dt=Math.min(.5,duration-t);
        closed=planner.advance(closed,ca,[],p.tactical,dt,planner.motion,p.issuedAt+t);
        points.push({x:closed.x,n:closed.n,seconds:t+dt});
        ha.gear+=Math.sign(first.telegraph-ha.gear);ha.rudder+=Math.sign(first.rudder-ha.rudder);
        held=planner.motion.step(held,ha.gear,ha.rudder,dt);
      }
      const errors=s=>[1000*Math.hypot(s.x-actual.x,s.n-actual.n),absoluteError(s.h-actual.h)];
      const key=horizon+'s/'+group;
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push([...errors(held),...errors(closed)]);
      if(window[0].t===p.issuedAt&&window.every(f=>Number.isInteger(f.gear)&&Number.isInteger(f.rudder))){
        let driven={...own},speedOnly={x:own.x,n:own.n},courseOnly={x:own.x,n:own.n};
        let qualified=true;
        for(let j=1;j<window.length;j++){
          const left=window[j-1],right=window[j],dt=right.t-left.t;
          let next=driven;
          for(let remaining=dt;remaining>1e-8;remaining-=.1)
            next=planner.motion.step(next,left.gear,left.rudder,Math.min(.1,remaining));
          const dx=next.x-driven.x,dn=next.n-driven.n,ax=right.x-left.x,an=right.n-left.n;
          const predictedLength=Math.hypot(dx,dn),actualLength=Math.hypot(ax,an);
          if(Math.min(predictedLength,actualLength)<1e-7){qualified=false;break;}
          speedOnly.x+=dx*actualLength/predictedLength;speedOnly.n+=dn*actualLength/predictedLength;
          courseOnly.x+=ax*predictedLength/actualLength;courseOnly.n+=an*predictedLength/actualLength;
          driven=next;
        }
        if(qualified){
          const pos=s=>1000*Math.hypot(s.x-actual.x,s.n-actual.n);
          attribution.push({seq:p.sourceSequence,horizon,group,initial_speed_kn:own.speed,
            planned_m:pos(closed),recorded_controls_m:pos(driven),observed_step_length_m:pos(speedOnly),observed_course_m:pos(courseOnly)});
        }
      }
      const id=p.tactical.target;
      const motion=p.diagnostics.enemyMotionQuality?.find(e=>e.id===id);
      const start=window[0],enemy=start.contacts[id];
      if(horizon!==15||!enemy||start.seq!==p.sourceSequence||start.t!==p.issuedAt||
         !p.execution.intentFeedback?.feasible||p.diagnostics.director?.unresolvedTorpedoes||
         window.some(f=>!f.contacts[id]))continue;
      const packet={sequence:p.sourceSequence,ownWeaponRanges:p.diagnostics.ownWeaponRanges,
        visibleEnemies:[{id,...enemy,motionEstimate:motion}]};
      const predicted=secondaryRangeTime(points,packet,id);
      if(!predicted)continue;
      // Express both observed paths as relative displacements from a stationary origin.
      packet.visibleEnemies=[{id,x:0,n:0,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0}}];
      const relative=window.map(f=>({seconds:f.t-start.t,x:f.x-f.contacts[id].x,n:f.n-f.contacts[id].n}));
      const measured=secondaryRangeTime(relative,packet,id);
      rangeWindows.push({seq:start.seq,clock:start.t,target:id,group,initialRange:Math.hypot(start.x-enemy.x,start.n-enemy.n),
        finalRange:Math.hypot(relative.at(-1).x,relative.at(-1).n),radius:predicted.rangeKm,
        duration,predicted:predicted.insideSeconds,observed:measured.insideSeconds});
    }
  }
  summary.heading_forecasts={};
  summary.attribution=attribution;
  summary.secondary_range_windows=rangeWindows;
  for(const [key,rows] of groups){
    const pct=(col,f)=>rows.map(r=>r[col]).sort((a,b)=>a-b)[Math.ceil(rows.length*f)-1];
    summary.heading_forecasts[key]={n:rows.length,columns:['held_position_m','held_heading_deg','planned_position_m','planned_heading_deg'],
      median:[0,1,2,3].map(c=>pct(c,.5)),p95:[0,1,2,3].map(c=>pct(c,.95))};
  }
  fs.writeFileSync(out,JSON.stringify(summary,null,2));
  console.log(summary.heading_orders,summary.exact_clock_states,summary.legacy_matches,summary.confirmed_matches,summary.unexplained,summary.changed.length);
}
main().catch(e=>{console.error(e);process.exitCode=1});
