/* Counterexamples and branch invariants; no client/native input. */
const assert=require('node:assert/strict'),fs=require('node:fs'),crypto=require('node:crypto');
const {SustainedPlanner,seedBank,enemyForecast,secondaryRangeOpportunity,pressure}=require('../wows_autopilot/sustained_tactics.js');
const {allocateSecondary}=require('../wows_autopilot/secondary_battery.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const bundle=JSON.parse(fs.readFileSync('output/schlieffen-secondary-mounts.json','utf8'));
const checks=[];
function check(name,fn){fn();checks.push({name,passed:true});}
function enemy(kind='Battleship',range=8.8,speed=30,heading=0,b=40,id='target'){
  const rad=b*Math.PI/180;
  return {id,x:Math.sin(rad)*range,n:Math.cos(rad)*range,h:heading,speed,yaw:0,kind,visible:true,active:true,hp:100,
    profile:{main:kind==='Battleship'?1:kind==='Cruiser'?.6:.35,brawl:kind==='Destroyer'?4:.5,
      closeRange:kind==='Battleship'?9:7,range:26,torpedoCapable:kind==='Destroyer',maxSpeed:45,
      maxTurn:3,maxAcceleration:2,opportunity:1,binding:{kind,baseHealth:kind==='Destroyer'?20000:97200}}};
}
function observation(planner,enemies,changes={}){
  const own=planner.motion.initial({x:0,n:0,h:0,speed:34});
  return {now:0,own,enemies,bank:seedBank(model,40),applied:{gear:4,rudder:0},
    commitment:{target:'target',side:1,angle:40,mode:'track',gear:4},healthFraction:1,duelStrength:1,bounds:24,mainRangeKm:16,...changes};
}
check('single battleship bow posture prefers 30 to 40 degrees on either side',()=>{
  const target=enemy('Battleship',11,20,0,0);
  const risk=h=>pressure({x:0,n:0,h,speed:20},[target]).total;
  for(const sign of [-1,1]){
    for(const angle of [30,35,40]){
      assert(risk(sign*angle)<risk(0));
      assert(risk(sign*angle)<risk(sign*65));
    }
  }
});
function decide(kind,speed,range=8.8,heading=0,other=false,physical=false){
  const allocator=physical?(own,es,priority)=>allocateSecondary(bundle,own,es,{priorityTargetId:priority,rangeKm:12.5}):null;
  const planner=new SustainedPlanner(model,{secondaryAllocator:allocator}),enemies=[enemy(kind,range,speed,heading)];
  if(other)enemies.push(enemy('Battleship',8,20,130,310,'other_bb'));
  const obs=observation(planner,enemies);return {obs,decision:planner.decide(obs)};
}

check('inside range nearer coverage has smoothly greater opportunity, with no9km step',()=>{
  const own={x:0,n:0,h:0,speed:0};
  const weights=[8,8.99,9,9.01,12.4].map(r=>secondaryRangeOpportunity(own,enemy('Battleship',r,0,0)).weight);
  assert(weights.every((x,i)=>!i||x<weights[i-1]));assert(Math.abs(weights[1]-weights[3])<.01);
});
check('distance response scales with own secondary range rather than fixed kilometres',()=>{
  const own={x:0,n:0,h:0,speed:0};
  const a=secondaryRangeOpportunity(own,enemy('Battleship',7,0,0),{rangeKm:10});
  const b=secondaryRangeOpportunity(own,enemy('Battleship',14,0,0),{rangeKm:20});
  assert(Math.abs(a.weight-b.weight)<1e-10);
});
check('same edge range distinguishes withdrawing from approaching relative motion',()=>{
  const own={x:0,n:0,h:0,speed:0};
  const away=secondaryRangeOpportunity(own,enemy('Battleship',12.4,30,90,90));
  const toward=secondaryRangeOpportunity(own,enemy('Battleship',12.4,30,270,90));
  assert(away.timeToRangeExitSeconds<2);assert(away.sustainability<toward.sustainability);
  assert(away.weight<toward.weight);
});
check('slower response discounts an otherwise identical impending range exit',()=>{
  const own={x:0,n:0,h:0,speed:0},target=enemy('Battleship',12.4,30,90,90);
  assert(secondaryRangeOpportunity(own,target,{responseSeconds:30}).weight<secondaryRangeOpportunity(own,target,{responseSeconds:5}).weight);
});
check('hidden inactive and out-of-range targets gain no secondary opportunity',()=>{
  const own={x:0,n:0,h:0,speed:0};
  for(const changes of [{visible:false},{active:false},{x:100,n:0}])
    assert.equal(secondaryRangeOpportunity(own,{...enemy(),...changes}).weight,0);
});

const cases={bb_retreat:decide('Battleship',30),dd_retreat:decide('Destroyer',30),
  fast_dd_retreat:decide('Destroyer',42),fast_dd_outside_nine:decide('Destroyer',42,9.2),
  cruiser_retreat:decide('Cruiser',35),head_on_dd:decide('Destroyer',42,8.8,220),
  crossfire:decide('Destroyer',30,8.8,0,true),physical_bb_retreat:decide('Battleship',30,8.8,0,false,true)};
check('retreating BB is no longer deliberately left at the outer edge by quarter speed',()=>{
  const d=cases.bb_retreat.decision;
  assert(d.combo.gear>1);assert(d.forecast.terminalTargetDistance<11.5);
  assert(d.forecast.secondaryDistanceWeightedSeconds>d.forecast.secondaryRawSeconds);
  assert.equal(d.strategy.secondaryOpportunity.idealDistanceKm,null);
});
check('faster or slower withdrawing DD remains contextual pursuit, not automatic close-range evasion',()=>{
  assert.equal(cases.dd_retreat.decision.combo.gear,4);
  assert.equal(cases.fast_dd_retreat.decision.combo.gear,4);
  assert.equal(cases.fast_dd_outside_nine.decision.combo.gear,4);
});
check('danger and another-side battleship can still override attractive close secondary output',()=>{
  const head=cases.head_on_dd.decision,cross=cases.crossfire.decision;
  assert(head.combo.mode==='escape'||head.combo.angle>90);
  // The threat is constrained by the forecast geometry; a fast kiting posture
  // can keep the secondary engagement without having to stop in the crossfire.
  assert.equal(cross.combo.target,'target');
  assert.equal(cross.forecast.collision,0);
  assert(cross.forecast.secondaryRawSeconds>0);
  assert(cross.strategy.engagementBasis.selectedGeometryCost<=cross.strategy.engagementBasis.minimumGeometryCost+.120001);
});
check('physical allocator still evaluates main guns and all threat geometry',()=>{
  const p=new SustainedPlanner(model,{horizon:20,adaptiveHorizon:false,secondaryAllocator:()=>({allocations:[],totalAssignedFraction:0})});
  const q=new SustainedPlanner(model,{horizon:20,adaptiveHorizon:false});
  const e=enemy('Battleship',6,0,0,90),obs=observation(p,[e],{own:p.motion.initial({x:0,n:0,h:0,speed:0}),
    applied:{gear:0,rudder:0},bank:seedBank(model,90),obstacles:[{x:0,n:0,radiusKm:1}]});
  const combo={target:'target',side:1,mode:'heading',heading:0,gear:0},forecast=enemyForecast(obs.enemies,20,.5,'hold');
  const a=p.simulate(obs,combo,forecast,{details:true}),b=q.simulate(obs,combo,forecast,{details:true});
  for(const key of ['risk','outsideRisk','collision','broadsideExposureSeconds','geometryCost','shots','opportunity'])assert.equal(a[key],b[key],key);
  assert(a.risk>0);assert(a.collision>0);assert(a.geometryCost>0);assert(a.rows.every(r=>Number.isFinite(r.ready)));
});
check('physical assignment is not counted again as a coarse side bank',()=>{
  const p=new SustainedPlanner(model,{horizon:20,adaptiveHorizon:false,secondaryAllocator:()=>({allocations:[{targetId:'target',fraction:.2}],totalAssignedFraction:.2})});
  const obs=observation(p,[enemy('Battleship',6,0,0,90)],{own:p.motion.initial({x:0,n:0,h:0,speed:0}),
    bank:seedBank(model,90),applied:{gear:0,rudder:0}});
  const combo={target:'target',side:1,mode:'heading',heading:0,gear:0};
  const d=p.simulate(obs,combo,enemyForecast(obs.enemies,20,.5,'hold'),{details:true});
  assert(Math.abs(d.secondaryRawSeconds-4)<1e-8);assert(d.shots>0);assert(d.firstUseful>=.5);
  assert.equal(p.simulate(obs,combo,[obs.enemies],{details:true}).shots,0);
});
check('modeled response is explicit and derives from propulsion steering and input cadence',()=>{
  const p=new SustainedPlanner(model),d=cases.bb_retreat.decision;
  assert.equal(p.secondaryResponseSeconds,model.motion.propulsion.spool_forward+1/model.motion.rudder_rate_per_second+p.navigationIntervalSeconds);
  assert.equal(d.strategy.secondaryOpportunity.calibrated,false);
});
const summary=Object.fromEntries(Object.entries(cases).map(([name,{decision:d}])=>[name,{combo:d.combo,strategy:d.strategy.mode,
  initialRange:d.forecast.initialTargetDistance,terminalRange:d.forecast.terminalTargetDistance,
  geometry:d.strategy.engagementBasis,secondary:d.strategy.secondaryOpportunity,firstDanger:d.forecast.firstDanger}]));
const report={passed:true,checks:checks.length,cases:checks,scenarios:summary,clientInputs:0,
  source_sha256:crypto.createHash('sha256').update(fs.readFileSync('wows_autopilot/sustained_tactics.js')).digest('hex'),
  limitations:['Synthetic counterexamples, not measured effective DPS or live safety.','No preferred distance is encoded; geometry is screened before secondary opportunity.','Allocator branch bug fix changes old physical-allocator forecasts; old simulation hash evidence must not be relabelled current.']};
fs.mkdirSync('output/secondary-opportunity',{recursive:true});fs.writeFileSync('output/secondary-opportunity/checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:true,checks:checks.length,scenarios:Object.fromEntries(Object.entries(summary).map(([k,v])=>[k,{combo:v.combo,range:v.terminalRange,strategy:v.strategy}]))}));
