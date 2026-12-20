'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {bindTorpedoCourse,interruptsManeuver,courseSegmentBlocked,unresolvedNearby}=require('../wows_autopilot/torpedo_course');
const {opportunity}=require('../wows_autopilot/salvo_cycle');
const {BattleDirector}=require('../wows_autopilot/battle_director');
const {K}=require('../wows_autopilot/sustained_tactics');
const own={x:0,n:0,h:0,speed:32};
const step=(s,g,r,dt)=>({...s,x:s.x+Math.sin(s.h*Math.PI/180)*s.speed*K*dt,n:s.n+Math.cos(s.h*Math.PI/180)*s.speed*K*dt});
const planner={torpedoHull:{axis:.224,beam:.03052},motion:{step},
  advance:(s,c,enemies,plan,dt)=>step({...s,h:plan.heading??s.h},4,0,dt)};
function scene(torpedoes,extra={}){
  return {now:700,applied:{gear:4,rudder:0},own,enemies:[],torpedoes,...extra};
}
const bind=(ts,p)=>bindTorpedoCourse(scene(ts,p),planner);
const torp=(x,n,h=90,speed=60)=>({x,n,h,speed,uncertaintyKm:.05});

test('crossing the geometric route is only a threat at the same game time',()=>{
  const contact=torp(-60*K*18,32*K*18);
  const late=torp(-60*K*18,32*K*3);
  const t=bind([contact]),clear=bind([late]);
  assert.ok(interruptsManeuver(t));
  assert.equal(t.torpedoCourse.conflicts,1);
  assert.ok(t.torpedoCourse.firstConflictSeconds>10&&t.torpedoCourse.firstConflictSeconds<=18);
  assert.equal(interruptsManeuver(clear),false);
  assert.equal(interruptsManeuver(bind([torp(.7,0)])),false); // receding
  assert.equal(interruptsManeuver(bind([torp(0,6,180,100)])),true); // closing from far away
  assert.equal(interruptsManeuver(bind([late,contact])),true);
});

test('a new order is checked against all tracks, even those clear of the existing course',()=>{
  const shot=torp(1.5,3.2,180,70);
  const q=bind([shot]);
  assert.equal(interruptsManeuver(q),false);
  assert.equal(q.torpedoes[0],shot);
  const east=bind([shot],{commitment:{mode:'heading',heading:90,gear:4}});
  assert.ok(interruptsManeuver(east));
  assert.ok(courseSegmentBlocked(q.torpedoGuard,{x:1.42,n:0,h:90},{x:1.47,n:0,h:90},16.5,.5));
  assert.equal(courseSegmentBlocked(q.torpedoGuard,{x:0,n:1.42,h:0},{x:0,n:1.47,h:0},16.5,.5),false);
});

test('measurement uncertainty, ship length and active evasion are respected',()=>{
  const beamPass=torp(.28,0,0,62);
  assert.equal(interruptsManeuver(bind([beamPass])),false);
  assert.ok(interruptsManeuver(bind([{...beamPass,uncertaintyKm:.19}])));
  const narrow=scene([torp(0,-.38,180)],{own:{...own,speed:0}});
  assert.ok(interruptsManeuver(bindTorpedoCourse(narrow,planner)));
  assert.equal(interruptsManeuver(bindTorpedoCourse(narrow,{...planner,torpedoHull:{axis:.12,beam:.025}})),false);
  assert.ok(interruptsManeuver(bind([],{evasionCommitted:true})));
  assert.equal(interruptsManeuver(bind([])),false);
});

test('unmeasured first sighting is bounded by its possible future positions',()=>{
  const unknown=x=>bind([],{unresolvedTorpedoCount:1,unresolvedTorpedoPositions:[{x,n:0}]});
  assert.equal(unresolvedNearby(unknown(26)),false);
  assert.equal(interruptsManeuver(unknown(26)),false);
  assert.ok(unresolvedNearby(unknown(1.1)));
  assert.ok(interruptsManeuver(bind([],{unresolvedTorpedoCount:1})));
  assert.ok(interruptsManeuver(bind([{}])));
  assert.ok(interruptsManeuver(bind([torp(25,0)],{evasionCommitted:true})));
});

test('Faroe: a remote track does not remove the stern return window for either role',()=>{
  const target={id:'A',x:0,n:-14,h:0,speed:7,visible:true,active:true,kind:'Battleship',profile:{range:20}};
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const run=ts=>opportunity(bind(ts,{enemies:[target],combatProfile:{role},lineSearch:{chosen:'A'},
      engagementLine:{},secondaryRangeKm:12.5,secondaryRangeKnown:true}),
      {motion:{propulsion:{max_forward:39},turning_radius_km:.87,rudder_rate_per_second:1/4.33}},
      planner.motion,{bow:32,stern:135});
    assert.equal(run([]).returnDue,true);
    assert.deepEqual(run([torp(16.3,0,270)]),run([]));
    assert.equal(run([torp(0,2,180)]).returnDue,undefined);
  }
});

test('a second wave is evaluated on the same observation that retires the first',()=>{
  const {TorpedoEvasion}=require('../wows_autopilot/torpedo_evasion');
  const fixture=require('./fixtures/battle3_torpedo_fan.json');
  const model=require('../wows_autopilot/shared_motion').createDynamics(fixture.bundle);
  const {initial,current,clock,strategicWish:wish,tracks}=fixture.starts[322];
  const ctx={initial,age:0,current,tracks};
  const passed=tracks.map(t=>({...t,x:initial.x+t.vx*12,n:initial.north+t.vn*12}));
  for(const offset of [0,30]){
    const ev=new TorpedoEvasion();
    assert.equal(ev.update(model,ctx,wish,clock).report.state,'planned');
    const next=tracks.map((t,i)=>({...t,id:[7000,i],x:t.x+offset}));
    const result=ev.update(model,{...ctx,tracks:[...passed,...next]},wish,clock+.5);
    if(offset){
      assert.equal(result.report.state,'finished');
      assert.equal(result.order,null);
    }else{
      assert.equal(result.report.state,'planned');
      assert.ok(result.order&&result.report.wave.some(id=>id[0]===7000));
    }
  }
});

test('near waves still own the helm and clear on the first fresh post-passage observation',()=>{
  const clear=bind([torp(25.6,0)]),wave=bind([torp(25.6,0),torp(0,1.12,180)]);
  const decision=()=>({strategy:{mode:'sustain_duel',phase:'combat',engagementLine:{}},combo:{gear:4,target:'A'}});
  const extra={commitment:{mode:'track',target:'A',side:1,gear:4,angle:35},enemies:[{id:'A',x:6,n:6,visible:true,active:true,kind:'Battleship'}]};
  const director=Object.create(BattleDirector.prototype);
  let plans=0;
  director.navigationRollout=(obs,combo)=>({combo,collision:0,newTerrainCollision:0,minClear:1,torpedoRisk:0,
    nearTorpedo:0,maxDualRun:0,rangedExposure:0,bbExposure:++plans===1?2:0});
  director.reviewEvasionExit({...wave,...extra},decision(),{});
  assert.equal(plans,0);
  const recovered=decision();
  director.reviewEvasionExit({...clear,...extra,now:701},recovered,{});
  assert.equal(recovered.reason,'resume_approach_after_evasion');
  assert.equal(recovered.combo.side,1);
});
