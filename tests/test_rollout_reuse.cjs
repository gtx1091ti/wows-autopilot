'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {scenarios,publicEnemies,model}=require('../tools/rehearse_sustained.cjs');
const {createLineOfFire}=require('../wows_autopilot/line_of_fire.js');
const {SustainedPlanner,seedBank,bearing}=require('../wows_autopilot/sustained_tactics.js');
const {loadSecondaryBundle,createSecondaryAllocation}=require('../tools/director_training_worker.cjs');

function planner(reuseRollouts) {
  const allocation=createSecondaryAllocation(loadSecondaryBundle().bundle);
  allocation.reset({secondaryRangeKm:12.5});
  return new SustainedPlanner(model,{reuseRollouts,secondaryAllocator:allocation.allocation});
}

test('an exact shared pose does not share a priority, an observation, or an applied helm',()=>{
  const a=planner(false), b=planner(true);
  const base=scenarios().find(x=>x.id==='stable');
  for(const [n,dx,ordered,gear] of [[0,0,1,4],[1,.00001,0,2],[2,.4,1,0]]){
    const enemies=publicEnemies(base.enemies), now=470+n;
    const own=a.motion.initial({...base.own,x:base.own.x+dx});
    const input={own,now,healthFraction:.8,duelStrength:1,applied:{gear,rudder:n-1},
      commitment:{...base.initial,gear,target:enemies[ordered].id},enemies,bounds:24,
      bank:seedBank(model,bearing(own,enemies[ordered])-own.h,now)};
    const before=structuredClone(input);
    const expected=a.decide(input),actual=b.decide(input);
    assert.deepEqual(input,before);
    assert.deepEqual(actual,expected);
  }
});
test('the fast terrain key retains the original four quantized coordinates without wraparound',()=>{
  const line=createLineOfFire({at:(x,n)=>x>1?-.1:5});
  const a=line.measure({x:0,n:0},{x:0,n:10});
  const b=line.measure({x:0,n:0},{x:0.001,n:10});
  const c=line.measure({x:0,n:0},{x:.05,n:10});
  assert.equal(a,b);
  assert.notEqual(a,c);
  const far=line.measure({x:204.8,n:0},{x:204.8,n:10});
  assert.ok(far.landKm>0);
  assert.notEqual(a,far);
  const reversed=line.measure({x:0,n:10},{x:0,n:0});
  assert.notEqual(reversed,a);
});
