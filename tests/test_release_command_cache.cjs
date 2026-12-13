const test=require('node:test'),assert=require('node:assert/strict');
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
const {model}=require('../output/board-planner-input.json');
test('dispatch is independent of approximate release swings left by route search',()=>{
  const p=new SustainedPlanner(model),o=p.motion.initial({x:0,n:0,h:330,speed:21}),a={gear:4,rudder:0};
  const c={mode:'heading',heading:330,gear:4};
  // All simulated releases land 15 degrees short, even though the real ship is settled.
  p.swingCache={get:()=>({turned:-15,seconds:1,forward:.02,right:0})};
  assert.equal(p.command(o,[],c,0,a,true).rudder,2);
  assert.equal(p.command(o,[],c,0,a).rudder,0);
  assert.equal(p.command(o,[],c,0,a,true).rudder,2);
});
