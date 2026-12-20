'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {model:base}=require('../output/board-planner-input.json');
const fleet=require('../wows_autopilot/fleet_weapons');
const {steeringAngle,stanceRequest,recoverFiringStance,recoverSecondaryStance,salvoPostures,seedBank,guardedForecast,canBear}=require('../wows_autopilot/sustained_tactics');
const {controlFrontier,opportunity}=require('../wows_autopilot/salvo_cycle');
const {bindTorpedoCourse}=require('../wows_autopilot/torpedo_course');
const own={x:10.37982,n:-18.69927,h:196.8773,speed:19.29985};
const target={x:7.40436,n:-4.02785,h:72.61945,speed:11.1152,id:'A',visible:true,active:true,
  kind:'Battleship',profile:{range:19}};
function ship(id){
  const model=fleet.ownModel(base,null,id);
  const bank=seedBank(model,152,100);
  const obs={now:100,own,bank,enemies:[target],applied:{gear:2,rudder:0},combatProfile:model.combatProfile,
    lineSearch:{chosen:'A'},mainRangeKm:20,secondaryRangeKm:12.5,secondaryRangeKnown:true,engagementLine:{}};
  return {model,obs,postures:salvoPostures(model)};
}
test('tracking allowance is mirrored about the beam and keeps a reserve inside both gun stops',()=>{
  for(const a of [19,27,30,32,33,38,40,44,45,60,90])
    assert.ok(Math.abs(steeringAngle(a)+steeringAngle(180-a)-180)<1e-10);
  assert.equal(steeringAngle(135),134);
  assert.equal(steeringAngle(140),140);
  assert.equal(steeringAngle(148),147);
  assert.equal(steeringAngle(38),39);
  assert.equal(steeringAngle(32),33);
  const m=ship(3539908432).model;
  for(const side of [-1,1])for(const drift of [-2,0,2]){
    const firing=side*(steeringAngle(135)+drift+1.5);
    assert.ok(m.mounts.every(g=>canBear(g,firing)));
  }
});
test('Faroe 740: recover the masked forward battery from the bound, working arcs',()=>{
  for(const id of [3539908432,3760109296,3676223216,4284429648,4074714928,3319740208]){
    const {obs,model,postures}=ship(id);
    const request=stanceRequest(obs,model,postures);
    assert.equal(request.target,'A');
    assert.equal(request.angle,postures.stern);
    assert.ok(model.mounts.every(m=>canBear(m,request.angle)));
    if(id===3539908432){
      assert.equal(request.angle,135);
      assert.equal(request.bearingNow,4);
      assert.equal(request.barrels,12);
      obs.bank[0].available=obs.bank[1].available=false;
      assert.equal(stanceRequest(obs,model,postures),null);
    }
  }
});
test('a contact lost, blocked, inside a close fork, or under an active evasion cannot reopen the bank',()=>{
  const {obs,model,postures}=ship(3539908432);
  for(const p of [{enemies:[]},{enemies:[{...target,visible:false}]},{crossfireCourse:{ids:['A','B']}},
    {lineReview:new Map([['A',{blocked:true}]])},{own:{...obs.own,obstructed:true}},{lineSearch:{chosen:'A',urgent:true}},
    {torpedoCourse:{blocking:true}},{torpedoViewTarget:'A'},{secondaryRangeKnown:false},
    {lineOfFire:{mainClear:()=>false}},{openingDeparture:{active:true}},{bank:obs.bank.map(b=>({...b,readyAt:NaN}))}])
    assert.equal(stanceRequest({...obs,...p},model,postures),null);
});
const option=(props={})=>({combo:{target:'A',side:1,mode:'track',angle:135,gear:2},cycleBarrels:12,firstUseful:8,
  collision:0,torpedoHits:0,marginConflict:false,firstLandContact:null,armedBeamSeconds:0,earlyBeamSeconds:0,
  maxDualBeamRun:0,flightExposure:0,armedPass:0,escapeRoom:4,terminalThreatRisk:1,earlyMinTorpedoKm:8,
  closeTorpedoExposureSeconds:0,targetSecondarySeconds:0,effectiveOutput:1.25,score:-1,minimumBeamDistance:14,...props});
const prior=option({combo:{target:'A',gear:2,mode:'heading',side:1,heading:196},cycleBarrels:4,firstUseful:10,effectiveOutput:.45});
test('restoration never demands a shot, changes target, or authorizes a crossing for extra barrels',()=>{
  const {obs,model,postures}=ship(3539908432);
  obs.stanceRequest=stanceRequest(obs,model,postures);
  const open=option();
  const result=recoverFiringStance(obs,prior,[prior,open],{});
  assert.equal(result.chosen,open);
  assert.equal(result.audit.weaponReleaseAuthorized,false);
  for(const bad of [{collision:.5},{torpedoHits:1},{marginConflict:true},{pinned:true},{deadEnd:true},{firstLandContact:10},
    {armedBeamSeconds:.5},{flightExposure:2},{maxDualBeamRun:1},{armedPass:1},{closeTorpedoExposureSeconds:1},
    {firstUseful:15},{escapeRoom:-1},{terminalThreatRisk:10},{effectiveOutput:.2},{cycleBarrels:4},
    {combo:{...open.combo,side:-1}},{combo:{...open.combo,target:'B'}}]){
    assert.equal(recoverFiringStance(obs,prior,[prior,option(bad)],{}),null,JSON.stringify(bad));
  }
  for(const w of [{reserved:{}},{converging:true},{control:{phase:'power_and_cover'}},{control:{phase:'reload_closed'}}])
    assert.equal(recoverFiringStance(obs,prior,[open],w),null);
  const home=option({...prior,baseProgressKm:.2});
  assert.equal(recoverFiringStance(obs,home,[option({baseProgressKm:-.5})],{}),null);
  assert.ok(recoverFiringStance(obs,home,[option({baseProgressKm:.6})],{}));
});
test('a mount exposed now has to remain exposed at the actual firing boundary',()=>{
  const {obs,model,postures}=ship(3539908432);
  const angle=135*Math.PI/180;
  obs.enemies=[{...target,x:own.x+14*Math.sin(angle+own.h*Math.PI/180),
    n:own.n+14*Math.cos(angle+own.h*Math.PI/180)}];
  obs.commitment={target:'A',mode:'track',angle:135,gear:2,side:1};
  obs.bank[2].readyAt=111;
  const req=obs.stanceRequest=stanceRequest(obs,model,postures);
  assert.ok(req.continuing);assert.equal(req.readyIn,11);
  const keep=option({releaseBarrels:12}),shut=option({releaseBarrels:4});
  assert.equal(recoverFiringStance(obs,shut,[shut,keep],{}).chosen,keep);
  assert.equal(recoverFiringStance(obs,keep,[shut,keep],{}),null);
  // A safe heading correction does not reset the same bank's
  // preparation. Prefer reaching the firing position at reload to
  // retaining the current throttle solely because it was already set.
  obs.commitment={target:'A',mode:'heading',side:1,heading:210,gear:2};
  assert.ok(stanceRequest(obs,model,postures).continuing);
  const late=option({releaseBarrels:4}),timely=option({releaseBarrels:12,combo:{...keep.combo,gear:3}});
  assert.equal(recoverFiringStance(obs,prior,[late,timely],{}).chosen,timely);
  obs.bank.forEach(b=>b.readyAt=obs.now+15);
  assert.equal(stanceRequest(obs,model,postures),null);
  obs.bank[0].readyAt=obs.now;obs.commitment.target='B';
  assert.equal(stanceRequest(obs,model,postures),null);
});
test('secondary recovery is a same-side, same-speed improvement among already safe courses',()=>{
  const {obs}=ship(3539908432);
  const base=option({targetSecondarySeconds:10,secondaryRawSeconds:12,opportunity:.7,fullSeconds:12,angleDebt:2,risk:10});
  const improve={...base,targetSecondarySeconds:17,secondaryRawSeconds:19};
  assert.equal(recoverSecondaryStance(obs,base,[improve],{}).chosen,improve);
  for(const patch of [{opportunity:0},{targetSecondarySeconds:10.1},{angleDebt:2.1},{terminalThreatRisk:2},
      {fullSeconds:11.5},{flightExposure:.1},{armedBeamSeconds:1},{collision:.25},{risk:10.1},
      {combo:{...base.combo,target:'B'}},{combo:{...base.combo,side:-1}},{combo:{...base.combo,gear:4}}])
    assert.equal(recoverSecondaryStance(obs,base,[{...improve,...patch}],{}),null,JSON.stringify(patch));
  for(const extra of [{evasionCommitted:true},{lineSearch:{urgent:true}},{crossfireCourse:{}},
    {torpedoViewTarget:'A'},{engagementLine:{homeDefense:{returning:true}}}])
    assert.equal(recoverSecondaryStance({...obs,...extra},base,[improve],{}),null);
});
test('a reload forecast uses the smallest gun opportunity and worst incoming beam across hypotheses',()=>{
  for(const pair of [[option(),option({cycleBarrels:4,armedBeamSeconds:3})],
    [option({cycleBarrels:4,armedBeamSeconds:3}),option()]]){
    const worst=guardedForecast(pair);assert.equal(worst.cycleBarrels,4);assert.equal(worst.armedBeamSeconds,3);
  }
  const join=option({combo:{target:'A',side:1,gear:4,mode:'track',angle:32},rejoinGainKm:.5});
  const w=()=>({target:'A',side:1,returnDue:true,converging:false});
  assert.deepEqual(controlFrontier([prior,join],{},w()),[join]);
  const unsafe=[prior,{...join,armedBeamSeconds:.5}];
  assert.equal(controlFrontier(unsafe,{},w()),unsafe);
});
test('a slow closure stays outside the ring after the turn, while a fast pursuer re-enters it',()=>{
  const {model,postures,obs}=ship(3539908432);
  const m={...model,motion:{...model.motion,turning_radius_km:.87,rudder_rate_per_second:.23,propulsion:{max_forward:39}}};
  const physics={step:s=>({...s,speed:s.speed+.5})};
  const run=speed=>opportunity({...obs,own:{x:0,n:0,h:0,speed:18},enemies:[{...target,x:0,n:-14,h:0,speed}]},m,physics,postures);
  assert.ok(run(19).closure>0&&run(19).returnDue);
  assert.equal(run(41).returnDue,false);
});
test('Shards 433 and 500: only a possible intersection suspends posture changes',()=>{
  const far={x:-8.96455,n:-8.38364,h:-24.609,speed:50.001};
  const planner={torpedoHull:{axis:.22398,beam:.03052},motion:{step(s,g,r,dt){return {...s,x:s.x+s.speed*.0026854*dt}}}};
  const obs={...ship(3539908432).obs,own:{x:9.30413,n:9.61434,h:88.91666,speed:23.57156},torpedoes:[far]};
  const a=bindTorpedoCourse(obs,planner);
  assert.equal(a.torpedoCourse.blocking,false);
  const q=bindTorpedoCourse({...obs,own:{x:11.30187,n:9.40195,h:92.4015,speed:20.86018},
    unresolvedTorpedoCount:1,unresolvedTorpedoPositions:[{x:12.2514,n:8.80446}]},planner);
  assert.equal(q.torpedoCourse.blocking,true);
  assert.equal(q.torpedoCourse.uncertain,true);
  assert.equal(q.torpedoGuard,null); // no invented impact charged to every alternative
  assert.equal(q.torpedoes.length,1);
});
