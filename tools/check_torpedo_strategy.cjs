/* Behavioral regression checks for the offline integration, with synthetic contacts.
   These are policy/causality checks, not empirical damage or battle validation. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {SustainedPlanner,seedBank,enemyForecast,inCommittedSector}=require('../wows_autopilot/sustained_tactics.js');
const {absoluteHealth,damageEstimate}=require('../wows_autopilot/engagement_damage.js');
const {DecisionFoundation}=require('../wows_autopilot/decision_foundation.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const catalog=JSON.parse(fs.readFileSync('output/tactical-ship-catalog.json','utf8'));
const results=[],cases={};
function check(name,fn){try{fn();results.push({name,passed:true});}catch(error){results.push({name,passed:false,error:error.message});}}
function contact(id,angle,range,kind='Destroyer',heading=null){
  const r=angle*Math.PI/180;
  return {id,kind,x:Math.sin(r)*range,n:Math.cos(r)*range,h:heading??(angle+180)%360,speed:36,yaw:0,active:true,visible:true,hp:100,hpAbsolute:18000,
    profile:{main:.35,brawl:4,closeRange:7,range:18,opportunity:1,maxSpeed:45,maxTurn:3,maxAcceleration:2,torpedoCapable:true,
      binding:{kind,baseHealth:18000}}};
}
function observation(enemies,bankAngle=40){
  const p=new SustainedPlanner(model,{horizon:20,adaptiveHorizon:false,motionFactors:[1]}),own=p.motion.initial({x:0,n:0,h:0,speed:26});
  const base=contact('bb',40,11,'Battleship',180);base.speed=18;base.hpAbsolute=97000;
  base.profile={...base.profile,main:1,brawl:.5,closeRange:5,torpedoCapable:false};
  return {p,obs:{now:0,own,bank:seedBank(model,bankAngle),applied:{gear:own.gear,rudder:0},enemies:[base,...enemies],
    commitment:{target:'bb',side:1,mode:'track',angle:40,gear:3},healthFraction:.9,bounds:24,mainRangeKm:16,mainAmmo:'AP'}};
}
function decide(enemies,bankAngle=40,change=null){const {p,obs}=observation(enemies,bankAngle);if(change)change(obs);return {p,obs,d:p.decide(obs)};}
check('incoming_6_8km_destroyer_gets_primary_response',()=>{
  const {d}=decide([contact('dd',40,6.8)]);cases.incoming=d.strategy;
  assert.equal(d.strategy.urgentContact,'dd');assert.equal(d.strategy.mode,'contain_torpedo_approach');assert.equal(d.combo.target,'dd');
  assert.equal(d.strategy.mainResponseFeasible,true);assert.equal(d.strategy.killBeforeThreatGuaranteed,false);
});
check('same_range_withdrawing_destroyer_has_lower_priority',()=>{
  const {d}=decide([contact('dd',40,6.8,'Destroyer',40)]);cases.withdrawing=d.strategy;
  const a=d.strategy.threatAssessments.find(a=>a.id==='dd');assert.equal(a.threatLevel,'elevated');
  assert.equal(a.orientation,'withdrawing_and_separating');assert.equal(d.strategy.urgentContact,undefined);
});
check('synthetic_torpedo_cruiser_is_urgent_without_claiming_DM_has_torps',()=>{
  const {d}=decide([contact('synthetic-torpedo-ca',40,6.8,'Cruiser')]);
  assert.equal(d.strategy.urgentContact,'synthetic-torpedo-ca');assert.equal(d.combo.target,'synthetic-torpedo-ca');
  assert.equal(catalog.ships['4273911792'].batteries.torpedoes.length,0);
});
check('lower_health_shortens_processing_estimate',()=>{
  const hi=decide([contact('dd',40,6.8)]),lo=decide([{...contact('dd',40,6.8),hpAbsolute:3000,hp:16.6666667}]);
  const high=hi.d.strategy.threatAssessments.find(a=>a.id==='dd'),low=lo.d.strategy.threatAssessments.find(a=>a.id==='dd');
  assert(low.processingTime.nominal<high.processingTime.nominal);
});
check('wrong_side_reloading_main_is_not_assumed_timely',()=>{
  const {d}=decide([contact('dd',320,6.8)],40,obs=>obs.bank.forEach(b=>b.readyAt=60));cases.unready=d.strategy;
  assert(d.strategy.mode==='evade_torpedo_approach'||
    d.strategy.mode==='preserve_engagement_while_reorganizing'&&d.strategy.requestedResponseMode==='evade_torpedo_approach');
  assert.equal(d.strategy.mainResponseFeasible,false);
  assert(d.strategy.mainResponseEta>d.strategy.responseWindowSeconds);assert.equal(d.strategy.forcedTarget,null);
  assert(d.forecast.firstUseful===null||d.forecast.firstUseful>d.strategy.responseWindowSeconds,
    'Changing target cannot bypass the shared main-battery reload wait.');
  assert.equal(d.execute,false);assert.equal(d.forecast.weaponReleaseAuthorized,false);
});
check('point_blank_unready_main_is_withheld',()=>{
  const {d}=decide([contact('dd',320,1.8)],40,obs=>obs.bank.forEach(b=>b.readyAt=60));
  assert.equal(d.strategy.mode,'emergency_evade');assert.equal(d.strategy.withholdMainForEmergency,true);assert.equal(d.strategy.mainResponseFeasible,false);
});
check('two_same_side_contacts_do_not_double_secondary_credit',()=>{
  const a=contact('dd-a',90,6),b={...structuredClone(a),id:'dd-b'},p=new SustainedPlanner(model,{horizon:5,adaptiveHorizon:false,motionFactors:[1]});
  const own=p.motion.initial({x:0,n:0,h:0,speed:0}),combo={target:'dd-a',side:1,mode:'heading',heading:0,gear:0};
  const base={now:0,own,bank:seedBank(model,90),applied:{gear:0,rudder:0},enemies:[a],commitment:combo,bounds:24,healthFraction:1};
  for(const e of [a,b])e.speed=0;
  const one=p.simulate(base,combo,enemyForecast([a],5,.5,'hold'));
  const both=p.simulate({...base,enemies:[a,b]},combo,enemyForecast([a,b],5,.5,'hold'));
  assert.equal(one.secondary,both.secondary);
  const {d}=decide([a,b]);assert(d.strategy.threatAssessments.every(a=>a.allocationScope==='alternative_exclusive_focus_not_simultaneous_damage'));
});
check('candidate_salvos_respect_declared_side',()=>{
  const e=contact('dd',90,6);e.speed=0;const {p,obs}=observation([e],90);
  obs.own=p.motion.initial({x:0,n:0,h:0,speed:0});obs.applied={gear:0,rudder:0};obs.enemies=[e];p.horizon=5;
  const forecast=enemyForecast([e],5,.5,'hold'),base={target:'dd',mode:'heading',heading:0,gear:0};
  const correct=p.simulate(obs,{...base,side:1},forecast),wrong=p.simulate(obs,{...base,side:-1},forecast);
  assert(correct.shots>0);assert.equal(wrong.shots,0);assert.equal(wrong.opportunity,0);assert(wrong.offSectorSeconds>0);
});
check('execution_target_side_is_checked_or_emergency_exception_declared',()=>{
  const p=new SustainedPlanner(model),own=p.motion.initial({x:0,n:0,h:0,speed:26});
  const policy={source:'synthetic behavior check',version:1,effectiveRangeKm:20,advantageRangeKm:7,closePressure:4,
    speedUpperKnots:45,turnRateUpperDegS:3,accelerationUpperKnotsS:2,torpedoThreatBoundDeclared:true};
  const e=contact('dd',320,6.8),packet={schema:1,build:'13699633',ownParameterId:4074714928,units:'km_degrees_knots_game_seconds',battleId:'torpedo-check',sequence:1,gameClock:100,
    map:{frame:'centered_east_north_km',calibrationId:'synthetic-check',widthKm:48,heightKm:48},own,healthFraction:.9,mainRangeKm:16,
    bank:seedBank(model,-40,100),bankObservedAt:100,applied:{gear:own.gear,rudder:0},visibleEnemies:[{id:e.id,parameterId:4282267344,x:e.x,n:e.n,h:e.h,speed:e.speed,yaw:0,healthFraction:1,observedAt:100,policy}],confirmedRemovedIds:[],
    commitment:{battleId:'torpedo-check',target:'dd',side:1,mode:'track',angle:40,gear:3},mountBindingVerified:false,navigationClearanceKnown:false,modelScopeValidated:false};
  const r=new DecisionFoundation(model,catalog).prepare(packet,100);cases.execution=r;
  if(r.execution.fireTarget){const relative=-40;assert(inCommittedSector(relative,r.tactical.side)||r.diagnostics.emergencySectorException===true);}
  assert.equal(r.execute,false);assert.equal(r.weaponReleaseAuthorized,false);
});
check('unknown_health_is_not_zero_or_a_fake_kill',()=>{
  const e=contact('dd',40,6.8);delete e.hpAbsolute;delete e.hp;delete e.profile.binding.baseHealth;
  const {p,obs}=observation([e]),r=damageEstimate(obs.own,e,p.fireAccess(obs,e));
  assert.equal(r.targetHealth,null);assert.equal(r.processingTime.nominal,null);assert.equal(r.killGuaranteed,false);
});
check('explicit_zero_absolute_health_never_falls_back_to_stale_percent',()=>{
  assert.equal(absoluteHealth({hpAbsolute:0,hp:80,profile:{binding:{baseHealth:20000}}}),null);
});
const report={passed:results.filter(x=>x.passed).length,failed:results.filter(x=>!x.passed).length,clientInputs:0,
  evidenceKind:'synthetic_policy_behavior_checks_not_game_measurements',results,cases};
fs.writeFileSync('output/torpedo-strategy-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:report.passed,failed:report.failed,failures:results.filter(x=>!x.passed),clientInputs:0}));
if(report.failed)process.exitCode=1;
