// User's close-but-withdrawing counterexample, using the current tactical kernel.
const fs=require('node:fs'),crypto=require('node:crypto');
const {SustainedPlanner,seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
function enemy(id,range,h,speed,kind='Destroyer',bearing=40){
  const r=bearing*Math.PI/180;
  return {id,x:Math.sin(r)*range,n:Math.cos(r)*range,h,speed,yaw:0,kind,visible:true,active:true,hp:100,
    profile:{main:kind==='Battleship'?1:kind==='Cruiser'?.6:.35,brawl:kind==='Destroyer'?4:.5,
      closeRange:kind==='Battleship'?9:7,range:26,torpedoCapable:kind==='Destroyer',maxSpeed:45,
      maxTurn:3,maxAcceleration:2,opportunity:1,binding:{kind,baseHealth:kind==='Destroyer'?20000:97200}}};
}
const cases=[];
for(const [label,kind,speed,range,heading,other] of [
  ['dd_retreat_catchable','Destroyer',30,8.8,0,false],
  ['dd_retreat_faster','Destroyer',42,8.8,0,false],
  ['dd_retreat_faster_outside_nine','Destroyer',42,9.2,0,false],
  ['bb_retreat','Battleship',30,8.8,0,false],
  ['cruiser_retreat','Cruiser',35,8.8,0,false],
  ['dd_approach','Destroyer',42,8.8,220,false],
  ['dd_retreat_with_crossfire','Destroyer',30,8.8,0,true]]){
  const planner=new SustainedPlanner(model),own=planner.motion.initial({x:0,n:0,h:0,speed:34});
  const enemies=[enemy('target',range,heading,speed,kind)];
  if(other)enemies.push(enemy('other_bb',8,130,20,'Battleship',310));
  const observation={now:0,own,enemies,bank:seedBank(model,40),applied:{gear:4,rudder:0},
    commitment:{target:'target',side:1,angle:40,mode:'track',gear:4},healthFraction:1,duelStrength:1,bounds:24,mainRangeKm:16};
  const d=planner.decide(observation),assessment=d.strategy.threatAssessments.find(a=>a.id==='target');
  cases.push({label,input:{kind,speed,range,heading,other},combo:d.combo,strategy:d.strategy.mode,reason:d.strategy.reason,
    relation:assessment.engagementRelation,closing:assessment.closingKmPerSecond,
    effectiveApproachThreat:assessment.effectiveApproachThreat,relationshipBreak:assessment.relationshipBreakReason,
    initialRange:d.forecast.initialTargetDistance,forecastRange:d.forecast.terminalTargetDistance,
    firstDanger:d.forecast.firstDanger,top:d.top});
}
const report={synthetic:true,nativeInputs:0,assumptions:'single target salvo-ready right side40deg, own34kn fullHP; declared class profiles, no islands except explicit crossfire case',
  source_sha256:crypto.createHash('sha256').update(fs.readFileSync('wows_autopilot/sustained_tactics.js')).digest('hex'),cases};
fs.writeFileSync('output/withdrawing-target-current-check.json',JSON.stringify(report,null,2));
console.log(JSON.stringify(cases.map(({top,...c})=>c),null,2));
