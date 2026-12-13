/* Behavior of same-combination speed choice; no fixed-duration lock or IO. */
const assert=require('node:assert/strict'),fs=require('node:fs');
const {selectStableSpeed}=require('../wows_autopilot/sustained_tactics.js');
const cases=[];
function row(gear,score=4,changes={}){return {combo:{target:'A',side:1,mode:'track',angle:38,gear},score,
  collision:0,geometryCost:0,risk:50,peak:.5,firstDanger:null,firstIntervention:null,
  maxBroadsideRun:0,closeTorpedoExposureSeconds:0,firstUseful:10,opportunity:4,...changes};}
function compare(old,chosen,options={}){return selectStableSpeed(old,chosen,{strategyMode:'sustain_duel',...options});}
function check(name,test){test();cases.push({name,passed:true});}
check('small forward/reverse gain retains current telegraph without timed lock',()=>{
  const old=row(1),candidate=row(-1,4.2),result=compare(old,candidate);
  assert.equal(result.chosen,old);assert.equal(result.audit.retained,true);assert.equal(result.audit.holdSeconds,null);
  assert(Math.abs(result.audit.changeThreshold-.48)<1e-12);
});
check('one-step small ranking fluctuation does not request another pulse',()=>{
  const old=row(3);assert.equal(compare(old,row(2,4.15)).chosen,old);
});
check('material score improvement acts immediately',()=>{
  const next=row(-1,4.6);assert.equal(compare(row(1),next).chosen,next);
});
check('risk reduction may act for a tiny score gain',()=>{
  const next=row(-1,4.01,{risk:30,peak:.25});assert.equal(compare(row(1),next).chosen,next);
});
check('earlier main-fire opportunity may act immediately',()=>{
  const next=row(-1,4.01,{firstUseful:8.5});assert.equal(compare(row(1),next).chosen,next);
});
check('new productive firing access may act immediately',()=>{
  const next=row(-1,4.01,{firstUseful:1});assert.equal(compare(row(1,4,{firstUseful:null}),next).chosen,next);
});
check('significant expected output may act immediately',()=>{
  const next=row(-1,4.01,{opportunity:5.1});assert.equal(compare(row(1),next).chosen,next);
});
check('postponing a known danger or intervention bypasses speed hysteresis',()=>{
  for(const key of ['firstDanger','firstIntervention']){
    const next=row(-1,4.01,{[key]:null});assert.equal(compare(row(1,4,{[key]:4}),next).chosen,next);
  }
});
check('geometry, sustained broadside and close torpedo improvement bypass',()=>{
  for(const changes of [{geometryCost:.1},{maxBroadsideRun:4},{closeTorpedoExposureSeconds:2}]){
    const next=row(-1,4.01);assert.equal(compare(row(1,4,changes),next).chosen,next);
  }
});
check('emergency contact bypasses regardless of time since previous change',()=>{
  const next=row(-1,4.01);assert.equal(compare(row(1),next,{urgent:true}).chosen,next);
});
check('non-duel objectives retain their original decision',()=>{
  for(const strategyMode of ['control_distance','prevent_intervention','survival_first','emergency_evade','transit','pursue_small_craft']){
    const next=row(-1,4.01);assert.equal(compare(row(1),next,{strategyMode}).chosen,next);
  }
});
check('target side and posture changes cannot be overridden by speed stability',()=>{
  for(const change of [{target:'B'},{side:-1},{angle:140},{mode:'heading',heading:120}]){
    const next=row(-1,4.01);Object.assign(next.combo,change);assert.equal(compare(row(1),next).chosen,next);
  }
});
check('old collision path cannot be retained for stability',()=>{
  const next=row(-1,4.01);assert.equal(compare(row(1,4,{collision:1}),next).chosen,next);
});
check('a held small fluctuation can be immediately interrupted by new risk',()=>{
  const old=row(1),small=row(-1,4.2);assert.equal(compare(old,small).chosen,old);
  const danger=row(-1,4.05,{geometryCost:0});assert.equal(compare(row(1,4,{geometryCost:.2}),danger).chosen,danger);
});
check('inputs are immutable and disabled comparison matches prior selector',()=>{
  const old=row(1),next=row(-1,4.2),before=JSON.stringify([old,next]);compare(old,next);
  assert.equal(JSON.stringify([old,next]),before);assert.equal(compare(old,next,{enabled:false}).chosen,next);
});
const report={passed:true,checks:cases.length,cases,clientInputs:0,
  limitations:['Score thresholds are policy assumptions, not calibrated damage costs.','Behavior checks do not establish real navigation outcomes.']};
fs.mkdirSync('output/gear-stability',{recursive:true});fs.writeFileSync('output/gear-stability/checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:true,checks:cases.length}));
