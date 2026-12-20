'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {torpedoBarrier,createLineOfFire}=require('../wows_autopilot/line_of_fire');
const {pressure}=require('../wows_autopilot/sustained_tactics');
const {threatAssessment}=require('../wows_autopilot/engagement_damage');
const {bindTorpedoCourse}=require('../wows_autopilot/torpedo_course');
const own={x:3,n:0,h:270,speed:25},e={id:'opponent',x:-3,n:0,h:90,speed:32,active:true,visible:true,
  kind:'Cruiser',hpAbsolute:50000,profile:{torpedoCapable:true,range:15,brawl:3,closeRange:7,main:1.2}};
const island=r=>({alpha:true,width:42,height:42,gradientBound:1,at:(x,n)=>Math.hypot(x,n)-r});
test('only a solid barrier wide enough for the launch and target footprints screens a potential salvo',()=>{
  assert.equal(torpedoBarrier(island(.8),own,e),true);
  for(const field of [null,{...island(.8),alpha:null},island(.35),island(.1),island(4),{...island(.8),gradientBound:0}])
    assert.equal(torpedoBarrier(field,own,e),false);
  const line=createLineOfFire(island(.8));
  assert.equal(line.torpedoBarrier(e,own),true);
  assert.equal(line.torpedoBarrier(e,{...own,n:3}),false);
  assert.equal(line.torpedoBarrier({...e,n:3},own),false);
});
test('screened threat is recomputed as each ship clears the island and main pressure is retained',()=>{
  const line=createLineOfFire(island(1));
  const evaluate=(ship,contact)=>{
    const agg={zone:3,bb:[],minTorp:Infinity,torpRisk:0,close:false};
    const r=pressure(ship,[contact],agg,null,false,line.torpedoBarrier);
    return {p:r.total,dist:agg.minTorp};
  };
  const screened=evaluate(own,e);
  assert.ok(screened.p>0&&screened.p<pressure(own,[e]).total);
  assert.equal(screened.dist,Infinity);
  const next={...own,n:2.8},open=evaluate(next,e);
  assert.ok(Number.isFinite(open.dist));assert.equal(open.p,pressure(next,[e]).total);
  const bb={...e,kind:'Battleship'},unknown={...e,visible:false};
  assert.equal(evaluate(own,bb).p,pressure(own,[bb]).total);
  assert.equal(evaluate(own,unknown).p,pressure(own,[unknown]).total);
});
test('a rapidly opening launch lane is not screened for the whole manoeuvre',()=>{
  const line=createLineOfFire(island(1));
  const idle={...own,speed:0},still={...e,speed:0};
  assert.ok(line.screenedApproach(idle,still));
  const crossing={...e,h:0,speed:45};
  assert.equal(line.torpedoBarrier(idle,crossing),true);
  assert.equal(line.screenedApproach(idle,crossing),false);
  assert.equal(line.screenedApproach({...idle,h:0,speed:45},still),false);
  assert.equal(line.screenedApproach(idle,{...e,motionEstimate:{speedIsMeasured:false}}),false);
  assert.equal(line.screenedApproach(idle,{...e,visible:false}),false);
});
test('a screened cruiser keeps its torpedo capability; recorded incoming tracks still count',()=>{
  const initial=threatAssessment(own,e),shadow=threatAssessment(own,e,{directTorpedoScreened:true});
  assert.ok(initial.closeTorpedoThreat);
  assert.ok(shadow.torpedoCapable&&shadow.potentialTorpedoInteraction&&shadow.directTorpedoScreened);
  assert.equal(shadow.effectiveApproachThreat,false);assert.equal(shadow.closeTorpedoThreat,false);
  assert.equal(shadow.threatLevel,'normal');assert.equal(shadow.priority,0);
  const q=bindTorpedoCourse({own,now:0,enemies:[e],applied:{gear:2,rudder:0},lineOfFire:createLineOfFire(island(1)),
    torpedoes:[{x:2,n:0,h:90,speed:60}]},{torpedoHull:{axis:.224,beam:.03},motion:{step:s=>s}});
  assert.equal(q.torpedoCourse.blocking,true);
});
