'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');
const {beamWeight,trackConfidence}=require('../wows_autopilot/sustained_tactics.js');
const {FiringLineReview}=require('../wows_autopilot/firing_position.js');
test('motion samples do not retain an obstruction and clear on a gap',()=>{
 const r=new FiringLineReview();
 const ship=(v,h=0)=>({id:'a',parameterId:7,x:0,n:1,h,active:true,visible:true,
   motionEstimate:{speedIsMeasured:true,eastKmPerSecond:v,northKmPerSecond:0}});
 const speed=(t,v,h=0)=>r.motionInputs(t,[ship(v,h)]).get('a').motionEstimate.eastKmPerSecond;
 assert.equal(speed(1,.01),.01);
 assert.ok(speed(1.5,.03)<.02);
 assert.equal(speed(2,.04,38),.04);
 assert.equal(speed(4,.03,38),.03);
 r.motionInputs(4.1,[]);
 assert.equal(speed(4.2,.05,38),.05);
});
test('distant lateral exposure fades, stale hypotheses cannot have full pressure',()=>{
 assert.equal(beamWeight(9),1);assert.equal(beamWeight(12),.5);assert.equal(beamWeight(16.78),0);
 assert.equal(trackConfidence({visible:true,lastSeenAge:80}),1);
 assert.equal(trackConfidence({visible:false,lastSeenAge:4}),1);
 assert.ok(trackConfidence({visible:false,lastSeenAge:82.5})<.1);
});
