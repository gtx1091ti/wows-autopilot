const test=require('node:test'),assert=require('node:assert/strict');
const {dwellForecast}=require('../wows_autopilot/sustained_tactics.js');
const {supersedeSecondaryForecast}=require('../wows_autopilot/battle_director.js');
function candidate(gear,seconds){
  return {combo:{mode:'track',target:'B',angle:40,side:-1,gear},targetSecondarySeconds:seconds,
    opportunity:1,collision:0,risk:5,maxDualBeamRun:0,torpedoHits:0};
}
test('holding the telegraph returns the forecast actually flown at that gear',()=>{
  const previous=candidate(4,9),newer=candidate(3,10);
  assert.equal(dwellForecast([previous,newer],newer,4),previous);
  assert.equal(dwellForecast([newer],newer,4),undefined);
  assert.equal(dwellForecast([{...previous,maxDualBeamRun:4},newer],newer,4),undefined);
});
test('material safe time on the principal survives the dwell preference',()=>{
  const previous=candidate(4,6),newer=candidate(3,14);
  assert.equal(dwellForecast([previous,newer],newer,4),undefined);
  assert.equal(dwellForecast([previous],{...newer,targetSecondarySeconds:6,secondaryRawSeconds:99},4),previous);
});
test('downstream replacements keep the original forecast attributable to its original controls',()=>{
  const combo=candidate(4,6).combo;
  const strategy={secondaryOpportunity:{targetAllocatedSeconds:6}};
  supersedeSecondaryForecast(strategy,combo,'navigation_replaced_tactical_program');
  combo.gear=1;
  supersedeSecondaryForecast(strategy,combo,'platform_safety');
  assert.equal(strategy.secondaryOpportunity,null);
  assert.equal(strategy.supersededSecondaryOpportunity.combo.gear,4);
  assert.equal(strategy.supersededSecondaryOpportunity.estimate.targetAllocatedSeconds,6);
  assert.equal(strategy.supersededSecondaryOpportunity.reason,'navigation_replaced_tactical_program');
});
