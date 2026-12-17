'use strict';
// Only data and planner calls. No live client or input owner.
const test=require('node:test'),assert=require('node:assert/strict');
const {turnPassageChoice,SustainedPlanner,seedBank,enemyForecast}=require('../wows_autopilot/sustained_tactics');
const {model}=require('../output/board-planner-input.json');
const right={combo:{target:'ca',mode:'heading',heading:153.1,gear:4,side:-1},
  risk:279.43,terminalThreatRisk:89.66,terminalThreatHeading:161.57,geometryCost:1.663,
  torpedoHits:0,earlyMinTorpedoKm:4.47,closeTorpedoExposureSeconds:3.96,firstUseful:7.5,
  targetSecondarySeconds:28.57,collision:0,maxDualBeamRun:0,score:-15.13,
  passage:{run:14,seconds:14,threat:'bb'}};
const left={...right,combo:{...right.combo,heading:334.8},risk:257.6,terminalThreatRisk:380.42,
  terminalThreatHeading:211.55,geometryCost:.907,earlyMinTorpedoKm:4.19,
  closeTorpedoExposureSeconds:.90,firstUseful:5,targetSecondarySeconds:20.87,
  score:-22.65,passage:{run:0,seconds:0,threat:null}};
const protect=(alt=left,turn=right)=>turnPassageChoice([turn,alt],turn);

test('Shoreside 482: distant safety cannot buy a turn through the near battleship beam',()=>{
  const x=protect();
  assert.equal(x.chosen,left);
  assert.equal(x.review.threat,'bb');
  assert.equal(x.review.avoided.target,x.review.alternative.target);
  assert.equal(x.review.alternative.gear,4);
  assert.equal(x.review.alternative.heading,334.8);
  assert.equal(right.combo.heading,153.1);
});
test('Shoreside 484: a moving hull can reduce unavoidable exposure rather than give up',()=>{
  const recovering={...left,passage:{seconds:5,run:5,threat:'bb'}};
  assert.equal(protect(recovering).chosen,recovering);
  assert.equal(protect({...left,passage:{seconds:13,run:13,threat:'bb'}}),null);
  assert.equal(protect({...left,passage:{seconds:17,run:3,threat:'bb'}}),null);
});
test('no artificial veto on unavailable, blocked or less useful alternatives',()=>{
  for(const diff of [
    {combo:{...left.combo,target:'elsewhere'}},{torpedoHits:1},{earlyMinTorpedoKm:2.2},
    {passage:{...left.passage,hits:1}},{collision:1},{pinned:true},{deadEnd:true},{shoreStall:true},{terminalThreatHeading:null},
    {risk:356},{closeTorpedoExposureSeconds:9},{firstUseful:22},{firstUseful:null},{maxDualBeamRun:4},
    {geometryCost:1.66}
  ])assert.equal(protect({...left,...diff}),null,JSON.stringify(diff));
  assert.equal(protect(left,{...right,passage:{run:1.5,seconds:1.5,threat:'bb'}}),null);
  assert.equal(turnPassageChoice([right],right),null);
  assert.equal(turnPassageChoice([]),null);
});
test('the chosen comparison is feasible and retained even with three ranked escape courses',()=>{
  const mid={...left,passage:{run:6,seconds:6,threat:'bb'},geometryCost:1.42,
    combo:{...left.combo,heading:31},score:-16};
  for(const ordered of [[left,mid,right],[mid,right,left],[right,left,mid]]){
    const result=turnPassageChoice(ordered,right);
    assert.equal(result.chosen,left);
    assert.equal(result.review.alternative.heading,left.combo.heading);
  }
});
test('the maneuver guard does not control target selection or disallow an escape from real torpedoes',()=>{
  const other={...left,combo:{...left.combo,target:'other',gear:2}};
  assert.equal(turnPassageChoice([right,other],right),null);
  assert.equal(turnPassageChoice([right,other,left],right).chosen,left);
  assert.equal(protect({...left,torpedoHits:1,firstUseful:1}),null);
  assert.equal(protect({...left,targetSecondarySeconds:0,firstUseful:null},{...right,firstUseful:null}),null);
});
test('selection preserves a timely gun window and existing side among similarly protected courses',()=>{
  const late={...left,score:10,firstUseful:28};
  const other={...left,score:15,combo:{...left.combo,side:1}};
  const slow={...left,score:25,combo:{...left.combo,gear:1}};
  const pool=[right,late,slow,other,left];
  assert.equal(turnPassageChoice(pool,right).chosen,left);
  assert.equal(turnPassageChoice(pool,left),null);
  assert.equal(turnPassageChoice([right,late],right),null);
});
function passage({distance=8,kind='Battleship',visible=true,clear=true,heading=0,side=1}={}){
  const planner=new SustainedPlanner(model,{horizon:20,adaptiveHorizon:false,motionFactors:[1]});
  const own=planner.motion.initial({x:0,n:0,speed:0,h:heading});
  const threat={id:'outside-target',kind,visible,active:true,x:side*distance,n:0,h:0,speed:0,yaw:0,hp:100,
    lastSpeed:0,lastSeenAge:0,profile:{main:1,brawl:.3,range:22,closeRange:8,binding:{kind}}};
  const enemies=[threat];
  const obs={own,applied:{gear:0,rudder:0},now:0,bank:seedBank(model,0),enemies,bounds:25,
    healthFraction:1,obstacles:[],lineOfFire:{mainClear:()=>clear,secondaryClear:()=>false,mainProbability:()=>+clear}};
  return planner.simulate(obs,{mode:'heading',heading,target:null,side,gear:0},
    enemyForecast(enemies,20,.5,'hold',own),{horizonSeconds:20}).passage;
}
test('both flanks use measured near battleship lines, not invisible, screened, far or cruiser fire',()=>{
  for(const side of [-1,1]){
    const t=passage({side});
    assert.equal(t.run,20);assert.equal(t.threat,'outside-target');
    for(const option of [{distance:14.5},{visible:false},{kind:'Cruiser'},{clear:false},{heading:90}]){
      assert.equal(passage({...option,side}).seconds,0,JSON.stringify(option));
    }
  }
});
