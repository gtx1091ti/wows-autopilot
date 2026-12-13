'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {TerminalArrival}=require('../wows_autopilot/terminal_arrival.js');
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const fs=require('node:fs');
const model=createDynamics(JSON.parse(fs.readFileSync('output/wp-plans/WP2/motion-bundle.json')));
const grid=JSON.parse(fs.readFileSync('output/wp-reports/WP3-Shards-centered-stop-grid.json'));
// The v8 cruise-entry bracket (±0.1 kn) makes the old centred sample (8.79 kn,
// inside the switch band) a non-committing frame. Use the first grid program
// that commits under the current rules; the cancellation semantics are unchanged.
function sceneFor(sample){
  return {model,now:100,sequence:12,intent:{...sample.goal,arrival:'stop'},normal:{telegraph:4,rudder:1},
    threat:false,executionVeto:false,guard:{reason:'follow_clear_public_route'},
    context:{source_sequence:12,initial:{...sample.motion,x:sample.motion.x+21,north:sample.motion.north+21},
      current:sample.current,width:42,height:42,existingHazards:[],jammed_axes:[]},
    navigation:{routeReachable:true,projectedDestination:false,route:[sample.goal],destination:sample.goal,resolvedDestination:sample.goal}};
}
const sample=grid.map(row=>row.program).find(p=>p&&p.motion&&new TerminalArrival().decide(sceneFor(p)).reason==='terminal_braking');
assert.ok(sample,'no committing program in the stop grid');
function scene(){
  return {model,now:100,sequence:12,intent:{...sample.goal,arrival:'stop'},normal:{telegraph:4,rudder:1},
    threat:false,executionVeto:false,guard:{reason:'follow_clear_public_route'},
    context:{source_sequence:12,initial:{...sample.motion,x:sample.motion.x+21,north:sample.motion.north+21},
      current:sample.current,width:42,height:42,existingHazards:[],jammed_axes:[]},
    navigation:{routeReachable:true,projectedDestination:false,route:[sample.goal],destination:sample.goal,resolvedDestination:sample.goal}};
}
function engaged(){
  const state=new TerminalArrival(),s=scene();
  assert.equal(state.decide(s).reason,'terminal_braking');
  assert.ok(state.brake);return {s,state};
}
for(const [name,change,reason] of [
  ['new threat',s=>{s.threat=true},'threat'],
  ['changed strategic goal',s=>{s.intent={x:1,n:1,arrival:'stop'}},'target_changed'],
  ['fresh execution veto',s=>{s.executionVeto=true},'execution_veto'],
  ['new maneuver conflict',s=>{s.guard={reason:'restore_maneuvering_clearance'}},'maneuver_conflict'],
  ['intermediate waypoint reappears',s=>{s.navigation.route=[{x:0,n:0},sample.goal]},'maneuver_conflict'],
  ['turn actuator unavailable',s=>{s.context.jammed_axes=['rudder']},'observation_or_guard_unavailable'],
]){
  test(name+' cancels the committed program',()=>{
    const {s,state}=engaged();change(s);const got=state.decide(s);
    assert.equal(got.reason,reason);assert.equal(got.order,s.normal);assert.equal(state.brake,null);
  });
}
test('absent stopping intent preserves transit order',()=>{
  const s=scene();delete s.intent;assert.equal(new TerminalArrival().decide(s).order,s.normal);
});
test('a temporary waypoint preserves a feasible stop at the strategic destination',()=>{
  const s=scene();
  const waypoint={x:s.intent.x+2.5,n:s.intent.n};
  Object.assign(s.navigation,{resolvedDestination:waypoint,route:[waypoint]});
  const result=new TerminalArrival().decide(s);
  assert.equal(result.reason,'terminal_braking');
  assert.deepEqual(result.certificate.goal,s.navigation.destination);
  assert.ok(result.certificate.worstPredictedErrorKm<=.075);
});
test('already stopped at an explicit destination holds neutral',()=>{
  const s=scene(),a=new TerminalArrival();
  Object.assign(s.context.initial,{x:s.intent.x+21,north:s.intent.n+21,speed_knots:0});
  s.context.current={rudder:0,telegraph:0};
  const result=a.decide(s);assert.deepEqual(result.order,{telegraph:0,rudder:0});
  assert.notDeepEqual(result.certificate.approachFrom,s.navigation.destination);
});
test('stopped inside the radius with a noisy astern estimate holds instead of re-approaching',()=>{
  const s=scene(),a=new TerminalArrival();
  Object.assign(s.context.initial,{x:s.intent.x+21+.039,north:s.intent.n+21,speed_knots:-.0586,heading_deg:91});
  s.context.current={rudder:0,telegraph:0};
  const result=a.decide(s);
  assert.equal(result.reason,'terminal_braking');assert.deepEqual(result.order,{telegraph:0,rudder:0});
  assert.equal(result.certificate.initialCommit,false);
});
test('a pending pulse blocks the in-place hold',()=>{
  const s=scene(),a=new TerminalArrival();
  Object.assign(s.context.initial,{x:s.intent.x+21+.039,north:s.intent.n+21,speed_knots:0});
  s.context.current={rudder:0,telegraph:0};s.context.pending_navigation={axis:'telegraph',value:1,age_s:.5,remaining_s:1.5};
  assert.notEqual(a.decide(s).reason,'terminal_braking');
});
