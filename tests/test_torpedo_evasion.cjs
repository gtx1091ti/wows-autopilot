'use strict';
// User ruling 2026-12-13 (live battle 3): committed torpedo evasion on the shared calibrated model.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const E=require('../wows_autopilot/torpedo_evasion.js');
const {checkPath,steeringSafety}=require('../wows_autopilot/platform_safety.js');
const fixture=JSON.parse(fs.readFileSync(path.join(__dirname,'fixtures/battle3_torpedo_fan.json')));
const model=createDynamics(fixture.bundle);
test('Sleeping Giant 490: only a vanished, bound straight track wholly screened by solid terrain can retire',()=>{
  const {TerrainField}=require('../wows_autopilot/terrain_field');
  const fields=require('../output/wp-reports/WP14-packed-fields.json');
  const field=new TerrainField(path.resolve(__dirname,'../output/map-distance-fields/packed'),
    fields['IDS_SPACES/47_SLEEPING_GIANT'],{axis:.224,beam:.031});
  const t={id:[42221,6],x:21+4.364,n:21-2.63,vx:.129,vn:.037,clock:100,uncertainty:.12,linear:true};
  const q={terrainField:field,width:42,height:42,torpedo_snapshot_complete:true};
  assert.equal(E.stoppedInLand(q,t,100.5),null);
  const stop=E.stoppedInLand(q,t,102);
  assert.ok(stop&&stop.depthKm>stop.errorKm*field.gradientBound);
  for(const v of [{clock:102},{clock:25},{linear:false},{uncertainty:.6},{x:23.5},{vn:NaN}])
    assert.equal(E.stoppedInLand(q,{...t,...v},102),null);
  for(const c of [{width:48},{torpedo_snapshot_complete:false},{terrainField:null},
    {terrainField:{...field,at:()=>-1,alpha:{...field.alpha,mask:new Uint8Array(field.alpha.mask.length)}}}])
    assert.equal(E.stoppedInLand({...q,...c},t,102),null);
  const sim={advance:p=>p},state={x:28,north:20,heading_deg:170,speed_knots:18};
  const held={telegraph:3,rudder:-1},other={...t,id:[42,4],x:25,n:15};
  function trial(seen,wave=[t],extra={}){
    const ev=new E.TorpedoEvasion();
    ev.fixed='';
    ev.active={startedAt:99,phases:[{at:0,...held}],horizon:29,wave:new Set(wave.map(a=>JSON.stringify(a.id))),
      lastTracks:new Map(wave.map(a=>[JSON.stringify(a.id),a])),checks:0,planned:{}};
    return ev.update(sim,{...q,age:0,initial:state,current:held,tracks:seen,...extra},held,102);
  }
  assert.equal(trial([t]).report.state,'committed');
  assert.equal(trial([], [t],{torpedo_snapshot_complete:false}).report.state,'committed');
  assert.equal(trial([], [t,other]).report.state,'committed');
  const closed=trial([]);
  assert.equal(closed.report.reason,'wave_screened_by_land');
  assert.equal(closed.order,null);
  assert.equal(closed.report.planned.shoreStops.length,1);
  const fresh={...t,id:[551,1],x:28,n:18,vx:0,vn:.25};
  assert.equal(trial([fresh]).report.state,'planned');
});

function context(seq){
  const s=fixture.starts[seq];
  return {ctx:{initial:s.initial,age:0,current:s.current,tracks:s.tracks},clock:s.clock,
    wish:{telegraph:s.strategicWish.telegraph,rudder:s.strategicWish.rudder},tracks:s.tracks};
}
function hits(points,tracks){
  return tracks.map(t=>({id:t.id.join('/'),raw:E.trackGap(points,{...t,uncertainty:0},0).raw}));
}
// Closed loop: the hull follows the latest order one notch per 0.5 s (telegraph first); orders refresh every 1 s.
function closedLoop(seq,policy,seconds=20){
  const {ctx,clock,wish,tracks}=context(seq),ev=new E.TorpedoEvasion();
  let s={...ctx.initial},applied={...ctx.current},order=applied,t=0,nextInput=.5,nextDecide=0;const points=[s],reports=[];
  while(t<seconds-1e-9){
    if(t>=nextDecide-1e-9){
      const now=tracks.map(k=>({...k,x:k.x+k.vx*t,n:k.n+k.vn*t}));
      if(policy==='hold')order=ctx.current;
      else{const r=ev.update(model,{initial:s,age:0,current:applied,tracks:now},wish,clock+t);reports.push(r?.report);order=r?.order||wish;}
      nextDecide=t+1;
    }
    if(t>=nextInput-1e-9){
      if(applied.telegraph!==order.telegraph)applied={...applied,telegraph:applied.telegraph+Math.sign(order.telegraph-applied.telegraph)};
      else if(applied.rudder!==order.rudder)applied={...applied,rudder:applied.rudder+Math.sign(order.rudder-applied.rudder)};
      nextInput=t+.5;
    }
    s=model.advance(s,applied,.25);t+=.25;points.push(s);
  }
  return {gaps:hits(points,tracks),reports};
}

test('Latouche 557: simultaneous gear and rudder pulses stay independent through queued phases',()=>{
  const current={telegraph:2,rudder:-2},phases=[{at:0,telegraph:4,rudder:2},{at:2,telegraph:2,rudder:0}];
  const observe=opts=>{
    const orders=[];
    E.project({advance(s,c){orders.push([c.telegraph,c.rudder]);return s;}},{},current,phases,3.5,null,
        {current,independent_helm:true,...opts});
    return orders.filter((_,i)=>i%2===0);
  };
  assert.deepEqual(observe({}),[[2,-2],[3,-1],[4,0],[4,1],[4,2],[3,1],[2,0]]);
  assert.deepEqual(observe({independent_helm:false}).slice(0,4),[[2,-2],[3,-2],[4,-2],[4,-1]]);
  const pending_axes=[{axis:'telegraph',value:1,remaining_s:1}];
  assert.deepEqual(observe({pending_axes}).slice(0,4),[[2,-2],[2,-1],[1,0],[2,1]]);
  assert.ok(observe({pending_axes,jammed_axes:['telegraph']}).every(([g])=>g===2));
});

test('a disabled channel is held through all evasion phases; the independent one still plans',()=>{
  const {ctx,clock,wish}=context(322),ev=new E.TorpedoEvasion();
  assert.ok(ev.update(model,ctx,wish,clock)?.order);
  for(const axis of ['telegraph','rudder']){
    const limited={...ctx,jammed_axes:[axis]};
    const p=E.planEvasion(model,limited,wish);
    assert.ok(p.evaluated>1);
    assert.ok(p.best.phases.every(phase=>phase[axis]===ctx.current[axis]));
    const result=ev.update(model,limited,ctx.current,clock+.25);
    assert.ok(result?.order);
    assert.equal(result.order[axis],ctx.current[axis]);
    assert.ok(result.report.phases.every(phase=>phase[axis]===ctx.current[axis]));
    assert.equal(result.report.state,'planned');
  }
  assert.equal(ev.update(model,{...ctx,jammed_axes:['telegraph','rudder']},wish,clock+.5),null);
  assert.equal(ev.active,null);
  assert.equal(ev.update(model,ctx,wish,clock+1).report.state,'planned');
});

test('battle 3: the latched full-ahead right-full order meets exactly the two torpedoes that hit',()=>{
  const {gaps}=closedLoop(322,'hold');
  const struck=gaps.filter(g=>g.raw<0).map(g=>g.id).sort();
  assert.deepEqual(struck,[...fixture.observedHits].sort());
});

test('battle 3: from every reviewed start the committed program clears the whole fan',()=>{
  for(const seq of [322,327,330]){
    const {gaps,reports}=closedLoop(seq,'evasion');
    const worst=Math.min(...gaps.map(g=>g.raw));
    assert.ok(worst>.04,`seq ${seq}: worst raw gap ${(worst*1000).toFixed(0)} m`);
    assert.equal(reports[0].state,'planned');
    assert.ok(reports.some(r=>r?.state==='finished'&&r.reason==='wave_passed'),`seq ${seq}: wave not completed`);
  }
});

test('the strategic order cannot change the helm while the program is committed',()=>{
  const {ctx,clock}=context(327),ev=new E.TorpedoEvasion();
  const first=ev.update(model,ctx,{telegraph:4,rudder:2},clock);
  assert.ok(first.order);
  const phases=first.report.phases;
  for(const [dt,wish] of [[1,{telegraph:1,rudder:2}],[2,{telegraph:4,rudder:-2}],[3,{telegraph:0,rudder:0}]]){
    const later={...ctx,initial:ctx.initial,tracks:ctx.tracks.map(k=>({...k,x:k.x+k.vx*dt,n:k.n+k.vn*dt}))};
    // Same pose on purpose: only the strategy changes; the committed order must follow the program clock.
    const r=ev.update(model,later,wish,clock+dt);
    const expected=phases.filter(p=>p.at<=dt+1e-9).at(-1);
    assert.equal(r.report.state,'committed');
    assert.deepEqual(r.order,{telegraph:expected.telegraph,rudder:expected.rudder});
  }
});

test('the strategic order is kept when it already clears every torpedo',()=>{
  const {ctx,clock}=context(322);
  const far=ctx.tracks.map(k=>({...k,x:k.x+30,n:k.n+30}));
  assert.equal(new E.TorpedoEvasion().update(model,{...ctx,tracks:far},{telegraph:4,rudder:0},clock),null);
});

test('a torpedo outside the wave that the program would meet forces a replan',()=>{
  const {ctx,clock}=context(327),ev=new E.TorpedoEvasion();
  const first=ev.update(model,ctx,{telegraph:4,rudder:2},clock);
  const s0=E.project(model,ctx.initial,ctx.current,first.report.phases,8).at(-1);
  // A new torpedo placed on the committed path, arriving 4 s later.
  const extra={id:[1,1],x:s0.x-.6,n:s0.north,vx:.15,vn:0,uncertainty:.06};
  const r=ev.update(model,{...ctx,tracks:[...ctx.tracks,{...extra,x:extra.x-.15*4}]},{telegraph:4,rudder:2},clock+1);
  assert.equal(r.report.state,'replanned');
  assert.equal(r.report.reason,'new_threatening_torpedo');
  assert.ok(r.report.wave.some(id=>id[0]===1&&id[1]===1));
});

test('without a clean program the least-bad one is chosen, never the latched order by default',()=>{
  const {ctx}=context(330);
  // Torpedoes 150 m off the bow in every direction: no program is clean.
  const s=ctx.initial,tracks=[0,60,120,180,240,300].map((b,i)=>{
    const a=b*Math.PI/180;return {id:[50,i],x:s.x+Math.sin(a)*.45,n:s.north+Math.cos(a)*.45,vx:-Math.sin(a)*.15,vn:-Math.cos(a)*.15,uncertainty:.06};});
  const plan=E.planEvasion(model,{...ctx,tracks},{telegraph:4,rudder:0});
  const hold=E.pathGaps(E.project(model,s,ctx.current,[{at:0,...ctx.current}],plan.horizon),tracks,0);
  assert.ok(plan.best.robust>=hold.robust-1e-9);
  assert.ok(plan.evaluated>100);
});

test('platform guard compares the worst torpedo gap with holding, not torpedo by torpedo',()=>{
  const base=context(330).ctx,s=base.initial;
  // A stationary decoy 0.6 km beyond where the comb to port ends: the comb closes on it, but stays clear of it.
  const end=E.project(model,s,base.current,[{at:0,telegraph:4,rudder:-2}],16).at(-1),h=end.heading_deg*Math.PI/180;
  const decoy={id:[60,1],x:end.x+Math.sin(h)*.6,n:end.north+Math.cos(h)*.6,vx:0,vn:0,uncertainty:.06};
  const ctx={...base,tracks:[...base.tracks,decoy]};
  const points=E.project(model,ctx.initial,ctx.current,[{at:0,...ctx.current}],16);
  const quiet={...ctx,obstacles:[],contacts:[],width:1e3,height:1e3,existingHazards:[]};
  const hold=checkPath(points,quiet,null);
  const comb=checkPath(E.project(model,ctx.initial,ctx.current,[{at:0,telegraph:4,rudder:-2}],16),quiet,null,hold);
  assert.ok(hold.hazards.includes('observed_torpedo_path'));
  assert.ok(comb.torpedo>hold.torpedo);
  assert.ok(!comb.hazards.includes('observed_torpedo_path'),JSON.stringify(comb.hazards));
  // One torpedo gets closer under the comb, yet the change is allowed: the worst gap improves.
  const closer=[...comb.torpedoBy].some(([id,d])=>d<hold.torpedoBy.get(id));
  assert.ok(closer);
  assert.ok(steeringSafety(model,{...quiet,current:ctx.current},{telegraph:4,rudder:-2}).branches.length>0);
});

test('capsule geometry: a torpedo crossing the hull axis touches, one passing a beam away does not',()=>{
  const s={x:0,north:0,heading_deg:0};
  const across={x:-.2,n:.1,vx:.4,vn:0};
  assert.ok(E.stepGap(s,s,across,0,1)<0);
  const beside={x:E.HALF_BEAM+.05,n:-1,vx:0,vn:2};
  assert.ok(Math.abs(E.stepGap(s,s,beside,0,1)-.05)<1e-9);
  const ahead={x:0,n:E.AXIS+E.HALF_BEAM+.1,vx:0,vn:0};
  assert.ok(Math.abs(E.stepGap(s,s,ahead,0,1)-.1)<1e-9);
});

test('worker: the committed program replaces the strategic steering proposal until the wave is past',()=>{
  const {DirectorFoundation}=require('../tools/director_training_worker.cjs');
  const worker=Object.create(DirectorFoundation.prototype);worker.model={sharedMotion:fixture.bundle};
  const {ctx,clock}=context(327);
  const safety={...ctx,obstacles:[],contacts:[],width:1000,height:1000,existingHazards:[],jammed_axes:[],source_sequence:5};
  const proposal={execution:{steeringProposal:{gear:4,rudder:2}}};
  const r=worker.torpedoEvasionStep({battleId:'b3',sequence:5},proposal,safety,clock);
  assert.equal(r.report.state,'planned');
  assert.notDeepEqual(r.order,{telegraph:4,rudder:2});
  // If every path fails, the normal platform guard must retain authority.
  const blocked={...safety,width:ctx.initial.x+.45};   // already inside the 0.5 km boundary margin on every path
  const fresh=Object.create(DirectorFoundation.prototype);fresh.model={sharedMotion:fixture.bundle};
  const b=fresh.torpedoEvasionStep({battleId:'b3',sequence:5},proposal,blocked,clock);
  assert.equal(b.report.planned.terrainRejected,b.report.planned.evaluated);
  assert.equal(b.order,null);
  assert.equal(b.report.reason,'no_navigable_program');
  // A failed engine or rudder leaves the other channel available.
  const jammed=Object.create(DirectorFoundation.prototype);jammed.model={sharedMotion:fixture.bundle};
  for(const axis of ['rudder','telegraph']){
    const limited=jammed.torpedoEvasionStep({battleId:'b3',sequence:5},proposal,{...safety,jammed_axes:[axis]},clock);
    assert.equal(limited.order[axis],safety.current[axis]);
    assert.ok(limited.report.phases.every(p=>p[axis]===safety.current[axis]));
    if(axis==='telegraph')assert.notEqual(limited.order.rudder,safety.current.rudder);
  }
  assert.equal(jammed.torpedoEvasionStep({battleId:'b3',sequence:5},proposal,{...safety,jammed_axes:['rudder','telegraph']},clock),null);
});

test('Greece: an accepted route is rechecked when a coast enters the horizon',()=>{
  const {ctx,clock,wish}=context(327),ev=new E.TorpedoEvasion();
  const initial=ev.update(model,ctx,wish,clock,{terrainCheck:()=>true});
  assert(initial.order);
  let count=0;
  const next=ev.update(model,ctx,wish,clock+.5,{terrainCheck:()=>++count!==1});
  assert(count>=2);
  assert.equal(next.report.state,'replanned');
  assert.equal(next.report.reason,'committed_path_no_longer_navigable');
  const blocked=ev.update(model,ctx,wish,clock+1,{terrainCheck:()=>false});
  assert.equal(blocked.order,null);
  assert.equal(blocked.report.reason,'no_navigable_program');
  assert.equal(ev.active,null);
});


const seaHope=require('./fixtures/sea_hope_crossing.json');
test('Sea Hope 573: a positive clearance at 24s can be a contact at 27s',()=>{
  const {ctx,wish}=seaHope;
  const start=E.advanceAge(model,ctx);
  assert.equal(E.waveHorizon(start,ctx.tracks,ctx.age),24);
  const braking=[{at:0,telegraph:0,rudder:-2}];
  const clipped=E.pathGaps(E.project(model,start,ctx.current,braking,24),ctx.tracks,ctx.age);
  const complete=E.pathGaps(E.project(model,start,ctx.current,braking,36),ctx.tracks,ctx.age);
  assert(clipped.raw>.37 && complete.raw<0);
  const ev=new E.TorpedoEvasion(),r=ev.update(model,ctx,wish,100.);
  assert.equal(r.report.planned.scanSeconds,24);
  assert(r.report.horizonSeconds>27&&r.report.horizonSeconds<=E.MAX_PASSAGE_S);
  assert.equal(r.report.planned.passageSeconds,r.report.horizonSeconds);
  const full=E.project(model,start,ctx.current,r.report.phases,36);
  const gaps=E.pathGaps(full,ctx.tracks,ctx.age);
  assert(gaps.raw>.2);
  assert(Math.abs(gaps.raw-r.report.planned.rawGapKm)<1e-6);
  assert(gaps.robust>complete.robust);
});
test('extension is bounded, uses the moving hull and does not enlarge the activation zone',()=>{
  const {ctx,wish}=seaHope;
  const far=ctx.tracks.map(t=>({...t,x:t.x-12*t.vx,n:t.n-12*t.vn}));
  assert.equal(new E.TorpedoEvasion().update(model,{...ctx,tracks:far},wish,100),null);
  const points=E.project(model,ctx.initial,ctx.current,[{at:0,...ctx.current}],24,
    {tracks:far,age:0,limit:E.MAX_PASSAGE_S});
  assert.equal((points.length-1)*E.DT,E.MAX_PASSAGE_S);
  const aft=[{x:ctx.initial.x+2,n:ctx.initial.north,vx:.16,vn:0}];
  const passed=E.project(model,ctx.initial,ctx.current,[{at:0,...ctx.current}],6,
    {tracks:aft,age:0,limit:E.MAX_PASSAGE_S});
  assert.equal((passed.length-1)*E.DT,6);
});
test('the execution path of a long wave is checked against terrain beyond the initial lookahead',()=>{
  const {ctx,wish}=seaHope;
  const attempted=[];
  const result=new E.TorpedoEvasion().update(model,ctx,wish,100.,{
    terrainCheck:pts=>{attempted.push((pts.length-1)*E.DT);return false;}
  });
  assert(attempted.length>0 && attempted.some(t=>t>24));
  assert.equal(result.order,null);
  assert.equal(result.report.reason,'no_navigable_program');
});
test('a committed passage that slips past its old deadline is reviewed before release',()=>{
  const {ctx,wish}=seaHope;
  const ev=new E.TorpedoEvasion();
  const init=ev.update(model,ctx,wish,100);
  assert(init.order);
  // Simulate delayed movement by keeping the ship back along the torpedo's
  // course. The previous short deadline cannot clear a still incoming fan.
  ev.active.horizon=1;
  const later=ev.update(model,ctx,wish,101.25);
  assert(later.order);
  assert(later.report.horizonSeconds>1.25);
  assert(later.report.horizonSeconds<=E.MAX_PASSAGE_S);
  const clear=ctx.tracks.map(t=>({...t,x:t.x+60*t.vx,n:t.n+60*t.vn}));
  assert.equal(ev.update(model,{...ctx,tracks:clear},wish,102).report.reason,'wave_passed');
});
