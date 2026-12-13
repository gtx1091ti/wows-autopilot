const test=require('node:test'),assert=require('node:assert/strict');
const {torpedoCrossings,K}=require('../wows_autopilot/sustained_tactics.js');
// Live battle 8: torpedoes visible 16 s before impact were never simulated by the combat planner.
const v=60*K;  // 60 kn torpedo, km per second
test('a torpedo crossing the hull within the step is counted once',()=>{
  const own={x:0,n:0,h:0},hit=new Set();
  const tp={x:-v*1,n:0,h:90,speed:60};  // reaches x=0 after 1 s, beam-on
  assert.equal(torpedoCrossings(own,own,[tp],.5,1,hit),1);
  assert.equal(torpedoCrossings(own,own,[tp],1.5,1,hit),0);
});
test('a torpedo passing ahead of the bow misses',()=>{
  const own={x:0,n:0,h:0};
  const tp={x:-v*1,n:.4,h:90,speed:60};
  assert.equal(torpedoCrossings(own,own,[tp],.5,1,new Set()),0);
});
test('combing the track (bow-on) shrinks the target to the beam',()=>{
  const tp={x:-v*1,n:0,h:90,speed:60};
  assert.equal(torpedoCrossings({x:0,n:0,h:90},{x:0,n:0,h:90},[tp],.5,1,new Set()),1);  // stern-on still hits
  assert.equal(torpedoCrossings({x:0,n:.05,h:90},{x:0,n:.05,h:90},[tp],.5,1,new Set()),0);  // 50 m offset parallel
});

test('hull dimensions select the actual bow envelope, including a crossing between observations',()=>{
  const {torpedoHull}=require('../wows_autopilot/sustained_tactics.js');
  const hull=(length,beam)=>torpedoHull({sharedMotion:{hullDimensionsM:{length,beam}}});
  const own={x:0,n:0,h:0};
  const track=[{x:-.041,n:.223,h:90,speed:60}];
  const crosses=shape=>torpedoCrossings(own,own,track,0,.5,new Set(),shape);
  assert.equal(crosses(hull(282.05,33.6)),1);
  assert.equal(crosses(hull(129.8,11.2)),0);
  track[0].n=.29;
  assert.equal(crosses(hull(282.05,33.6)),0);
  assert.equal(crosses(hull(294.9,36.3)),1);
});
