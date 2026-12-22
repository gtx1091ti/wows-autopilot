'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {canPlanDuelExit,forwardPass,forwardExchange}=require('../wows_autopilot/sustained_tactics');
const {futileReversal,returnOptions,physical,physicalHold}=require('../wows_autopilot/engagement_course');
const fleet=require('../wows_autopilot/fleet_weapons');

// 41_CONQUEST, 180. The preferred side could only keep its next
// shot by turning aft. Both manoeuvres had already passed geometry.
function opening(id=3539908432) {
  const own={x:1.0,n:5.1,h:159};
  const enemy={id:'A',x:-.82,n:-6.7,active:true,visible:true};
  const obs={own,engagementLine:{},combatProfile:fleet.combatProfile(id),
    secondaryRangeKnown:true,secondaryRangeKm:12.5,sustainedSecondaryRangeKm:12.5};
  const kept={combo:{mode:'track',target:'A',angle:135,side:1,gear:2},
    risk:20.635,score:4.167,firstUseful:25,terminalTargetDistance:9.43,
    targetSecondarySeconds:35,minimumTorpedoDistance:9.4,firstDanger:null,
    firstIntervention:null,geometryCost:0,flightExposure:0,closeTorpedoExposureSeconds:0,
    broadsideExposureSeconds:0,earlyBeamSeconds:0,torpedoHits:0,maxDualBeamRun:0,
    collision:0,pinned:false,deadEnd:false,marginConflict:false};
  const ahead={...kept,combo:{...kept.combo,angle:32,side:-1},risk:7.24,score:5.89,
    terminalTargetDistance:7.61,targetSecondarySeconds:24,minimumTorpedoDistance:7.61};
  return {own,enemy,obs,kept,ahead};
}
test('an equally timely forward shot can prevent a retreat caused by sector retention',()=>{
  for(const id of [3539908432,3760109296,4074714928,4284429648]) {
    const {obs,enemy,kept,ahead}=opening(id);
    assert.ok(forwardExchange(obs,enemy,kept,ahead,.3));
    const heading={...kept,combo:{...kept.combo,mode:'heading',heading:54}};
    assert.ok(forwardExchange(obs,enemy,heading,ahead,.3));
    assert.ok(!forwardExchange(obs,enemy,{...kept,combo:{...kept.combo,angle:40}},ahead,.3));
    assert.ok(!forwardExchange({...obs,own:{...obs.own,h:10}},enemy,kept,ahead,.3));
    assert.ok(!forwardExchange({...obs,combatProfile:{solver:'other'}},enemy,kept,ahead,.3));
  }
});
test('do not sacrifice a reload window, an escape or a protective posture for approach distance',()=>{
  const {obs,enemy,kept,ahead}=opening();
  for(const patch of [{firstUseful:26},{firstUseful:null},{firstDanger:2},{firstIntervention:5},
      {risk:22},{torpedoHits:1},{marginConflict:true},{collision:.01},{deadEnd:true},
      {pinned:true},{earlyBeamSeconds:.5},{maxDualBeamRun:1},{shoreStall:true},
      {minimumTorpedoDistance:6.9},{targetSecondarySeconds:0},{flightExposure:1},
      {broadsideExposureSeconds:1},{geometryCost:.1},{terminalTargetDistance:13},
      {combo:{...ahead.combo,target:'B'}},{combo:{...ahead.combo,side:1}},{score:4.4}]){
    assert.equal(forwardExchange(obs,enemy,kept,{...ahead,...patch},.3),false,JSON.stringify(patch));
  }
  assert.ok(!forwardExchange({...obs,secondaryRangeKnown:false},enemy,kept,ahead,.3));
});

// In the original duel the long bow track touches land. One rudder
// response followed by a checked exit still leaves the next salvo at 24.5s.
test('plan a reversible approach only in a clear, closing duel inside the secondary battery',()=>{
  const {enemy,obs}=opening();
  const target={id:'A',kind:'Cruiser',rangeKm:12,ownRelativeBearingDeg:30,
    ownApproachKmPerSecond:.06,enemyApproachKmPerSecond:.08};
  const check=(patch={},ships=[enemy],config={},window={},urgent=false,rate=.23)=>
    canPlanDuelExit({...obs,...config},{mode:'sustain_duel',focus:'A'},ships,
      [{...target,...patch}],rate,window,urgent);
  assert.ok(check());
  for(const patch of [{kind:'Battleship'},{kind:'Destroyer'},{rangeKm:7},{rangeKm:13},
      {enemyApproachKmPerSecond:0},{ownApproachKmPerSecond:-.01},{ownRelativeBearingDeg:95}]){
    assert.ok(!check(patch));
  }
  assert.ok(!check({},[enemy,{id:'B'}]));
  assert.ok(!check({},[{...enemy,visible:false}]));
  for(const config of [{torpedoCourse:{blocking:true}},{grounded:true},{crossfireCourse:{}},
      {engagementLine:{homeDefense:{returning:true}}},{combatProfile:{solver:'other'}}]){
    assert.ok(!check({},[enemy],config));
  }
  assert.ok(!check({},[enemy],{},{control:{}}));
  assert.ok(!check({},[enemy],{},{reserved:{}}));
  assert.ok(!check({},[enemy],{},{},true));
  assert.ok(!check({},[enemy],{},{},false,0));
});
test('retain the timely checked pass over a marginally higher scored withdrawal',()=>{
  const {kept,ahead}=opening();
  const other={...kept,risk:18.94,terminalThreatRisk:21.17,score:5.20,
    effectiveOutput:1.11,targetSecondarySeconds:26.5};
  const pass={...ahead,risk:23.92,terminalThreatRisk:4.96,score:5.02,
    firstUseful:24.5,effectiveOutput:1.51,targetSecondarySeconds:35.5,
    turnReserve:{after:4.33,reason:'duel_with_exit'}};
  assert.equal(forwardPass(other,[other,pass],12.5),pass);
  for(const change of [{turnReserve:null},{firstUseful:26},{firstUseful:null},
      {effectiveOutput:1.05},{targetSecondarySeconds:20},{terminalThreatRisk:18},
      {firstIntervention:3},{firstDanger:1},{broadsideExposureSeconds:1},{score:4.8},
      {terminalTargetDistance:13},{combo:{...pass.combo,target:'B'}}]){
    assert.equal(forwardPass(other,[{...pass,...change}],12.5),null,JSON.stringify(change));
  }
  assert.equal(forwardPass(pass,[pass],12.5),null);
});

// Actual shape of the failed 539 search. Three different end headings
// produced a single starboard turn in the 16 s recheck.
function candidate(heading,direction,changes={}){
  return {combo:{heading,gear:4},direction,gain:.3,dist:14,lateSide:0,lateSpan:0,
          closing:true,away:0,finalRangeGain:1,...changes};
}
const crowded=[188,206,170].map(h=>candidate(h,1));
const turn={direction:1,established:true};
test('one opposite-quarter check can be requested without replacing the best three',()=>{
  const alt=candidate(225,-1,{gain:-.4,finalRangeGain:.65});
  const pool=[...crowded,candidate(139,1),candidate(55,0),alt,candidate(235,-1)];
  const trials=returnOptions(pool,turn,12.5);
  assert.deepEqual(trials,[...crowded,alt]);
  assert.deepEqual(returnOptions(pool,null,12.5),crowded);
  assert.deepEqual(returnOptions([alt,...crowded],turn,12.5),[alt,...crowded.slice(0,2)]);
  assert.deepEqual(returnOptions(crowded,turn,12.5),crowded);
  assert.deepEqual(returnOptions([],turn,12.5),[]);
  assert.equal(pool.length,7);
});
test('an unproductive fresh reversal cannot count as a return just for losing less range',()=>{
  const ref={sec:.2};
  const drift=candidate(57,1,{gain:-1.2,finalRangeGain:.3,sec:.16});
  const stale=(v,advance=130)=>futileReversal(v,ref,12.5,advance);
  assert.ok(stale(drift));
  assert.ok(!stale({...drift,sec:.3}));
  assert.ok(!stale({...drift,dist:12.5}));
  assert.ok(!stale({...drift,finalRangeGain:1.4}));
  assert.ok(!stale({...drift,continuation:true}));
  assert.ok(!stale(drift,89));
});
test('the extra check must not authorize a new escape with no path back to the battery',()=>{
  const stale=candidate(250,-1,{gain:-1.7,finalRangeGain:.15});
  const idle=candidate(260,-1,{gain:-.15,closing:false});
  const away=candidate(275,-1,{gain:-.2,away:.5});
  const recovered=candidate(242,-1,{gain:-.2,closing:false,dist:11,lateSide:.5,lateSpan:3});
  assert.deepEqual(returnOptions([...crowded,stale,idle,away],turn,12.5),crowded);
  assert.deepEqual(returnOptions([...crowded,stale,recovered],turn,12.5),[...crowded,recovered]);
});
test('safety still rejects a second loaded line, blocking torpedoes, incoming shells, and ground',()=>{
  const baseline={maxDualRun:0,bbExposure:0,peakCloseAngle:0,flightExposure:0,exposedSeconds:0};
  const safe={...baseline,exposedSeconds:1.4,closestArmedPass:17.8,armedOverlap:0,terminalSpeed:28.9};
  const blocked={...safe,exposedSeconds:4.1,closestArmedPass:16.9,armedOverlap:1};
  const allow=p=>physical(p,baseline,'return_to_battery_range',true);
  assert.ok(!allow(blocked));
  assert.equal(physicalHold(blocked,baseline,'return_to_battery_range',true),'exposure_time');
  assert.equal(physicalHold({...safe,maxDualRun:1},baseline,'return_to_battery_range',true),'crossfire');
  assert.equal(physicalHold(safe,baseline,'return_to_battery_range',true),null);
  assert.ok(allow(safe));
  for(const patch of [{maxDualRun:.5},{peakCloseAngle:48},{flightExposure:.1},
       {collision:1},{newTerrainCollision:1},{marginConflict:true},{freedom:'dead_end'},
       {shipCollision:1},{torpedoRisk:1}]){
    assert.ok(!allow({...safe,...patch}));
  }
});
