const test=require('node:test'),assert=require('node:assert/strict');
const {preferDegraded,projectWithReceipt}=require('../wows_autopilot/platform_safety.js');
const control=(telegraph,rudder)=>({telegraph,rudder});
const entry=(r,clearance)=>({selected:control(4,r),clearance});
test('degraded commands retain 10 m hysteresis and an unacknowledged helm sign',()=>{
  const a=entry(1,.04),cur=control(4,0);
  assert.equal(preferDegraded(a,entry(2,.049),cur),a);
  assert.equal(preferDegraded(a,entry(-2,.08),cur),a);
  assert.equal(preferDegraded(a,entry(2,.052),cur).selected.rudder,2);
  assert.equal(preferDegraded(entry(1,-.01),entry(-2,.02),cur).selected.rudder,-2);
});
test('pending pulse takes effect at its ACK and cannot be displaced by a new request',()=>{
  const model={advance:(s,c)=>({gear:c.telegraph,helm:c.rudder})};
  const ctx={current:control(4,0),pending_navigation:{axis:'rudder',value:1,remaining_s:.5}};
  const path=projectWithReceipt(model,{},ctx,control(3,2),null,true);
  assert.deepEqual(path[2],{gear:4,helm:0});
  assert.deepEqual(path[3],{gear:4,helm:1});
  assert.deepEqual(path[10],{gear:4,helm:1});
  assert.deepEqual(path[11],{gear:3,helm:1});
  assert.deepEqual(path.at(-1),{gear:3,helm:1});
  const passive=projectWithReceipt(model,{},ctx,control(3,2),null,true,true);
  assert.deepEqual(passive.at(-1),{gear:4,helm:1});
});
