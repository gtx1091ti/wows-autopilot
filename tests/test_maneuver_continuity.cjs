'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const {BattleDirector}=require('../wows_autopilot/battle_director');
const {SustainedPlanner,escapeFrom,seedBank}=require('../wows_autopilot/sustained_tactics');
const {batteryWindow,retainsWindow,arrivalArc,coveredContinuation}=require('../wows_autopilot/engagement_course');
const {TerrainField}=require('../wows_autopilot/terrain_field');
const {FieldRouter}=require('../wows_autopilot/field_router');
const fields=require('../output/wp-reports/WP14-packed-fields.json');
const margins=require('../output/wp-reports/WP14-measured-margins.json');
const fleet=require('../wows_autopilot/fleet_weapons');
const {model:base}=require('../output/board-planner-input.json');
const maps=path.resolve(__dirname,'../output/map-distance-fields/packed');
const profiles=[3539908432,3676223216,3760109296,4074714928,3319740208,4284429648];
const modelFor=id=>fleet.ownModel(base,null,id);
const map={widthKm:48,heightKm:48,obstacles:[]};

test('a restricted firing quarter can keep its side without relaxing any clearance test',()=>{
  const {coastalQuarter}=require('../wows_autopilot/sustained_tactics');
  const target={x:8,n:1,active:true,id:'T'};
  const enemies=[target,{x:9,n:1,active:true,id:'D'},{x:10,n:1,active:true,id:'E'}];
  const w={target:'T',rivals:['D','E'],radius:.87,side:1};
  const obstacle={firstLandContact:11,combo:{gear:2},collision:.5};
  const blocked={combo:{gear:2},collision:0,maxDualBeamRun:8,flightExposure:0};
  const row={collision:0,maxDualBeamRun:0,targetSecondarySeconds:22,escapeRoom:4,flightExposure:0,
    earlyBeamSeconds:0,armedBeamSeconds:0,angleDebt:0,armedPass:0,overlapLoad:0,minimumTorpedoDistance:9,
    effectiveOutput:1,secondary:22};
  const score=combo=>combo.mode==='heading'?{...row,combo,collision:.5}:
    {...row,combo,collision:combo.side===-1?0:1};
  for(const id of profiles){
    const obs={combatProfile:fleet.combatProfile(id),own:{x:0,n:0,h:105,speed:22},enemies,
      sweptExit:true,secondaryRangeKnown:true,lineOfFire:{arc(){}}};
    const run=(rows,patch={},evaluate=score)=>coastalQuarter({...obs,...patch},w,rows,2,32,evaluate);
    const set=[obstacle,blocked],output=run(set);
    assert.equal(output.length,1);assert.equal(output[0].combo.gear,1);
    assert.equal(output[0].combo.target,'T');assert.equal(output[0].combo.side,-1);
    assert.deepEqual(run([blocked]),[]);
    assert.deepEqual(run([...set,{...blocked,maxDualBeamRun:0}]),[]);
    for(const patch of [{torpedoCourse:{blocking:true}},{grounded:true},{secondaryRangeKnown:false},
           {combatProfile:{solver:'knife'}},{engagementLine:{homeDefense:{returning:true}}}]){
      assert.deepEqual(run(set,patch),[]);
    }
    for(const patch of [{angleDebt:0,armedBeamSeconds:1},{torpedoHits:1},{marginConflict:true},
         {flightExposure:1},{targetSecondarySeconds:0},{pinned:true}]){
      assert.deepEqual(run(set,{},c=>({...score(c),...patch})),[]);
    }
  }
});

test('light fire may borrow free water, not the last helm response next to an island',()=>{
  const {retainsShoreRoom}=require('../wows_autopilot/engagement_maneuver');
  const ref={terminalClear:.55,terminalSpeed:12,minClear:.52};
  const fast={...ref,terminalSpeed:34};
  assert(!retainsShoreRoom(ref,fast,.87,4,.11));
  assert(retainsShoreRoom(ref,{...fast,terminalClear:1.2},.87,4,.11));
  assert(retainsShoreRoom({...ref,minClear:5,terminalClear:5},
    {...fast,minClear:4,terminalClear:4},.87,4,.11));
});

test('a loaded cross battery can be passed after the next shot without delaying it',()=>{
  const {shelteredPass}=require('../wows_autopilot/sustained_tactics');
  const broad={combo:{target:'A',side:1,mode:'heading',gear:2,heading:349},
    passage:{threat:'B',run:12.5},armedPass:12.5,armedBeamSeconds:13.5,earlyBeamSeconds:9,
    flightExposure:0,firstUseful:9.5,closeTorpedoExposureSeconds:3.81,
    geometryCost:1.17,overlapLoad:.093,targetSecondarySeconds:27.8};
  const alternative={...broad,combo:{...broad.combo,heading:151},
    earlyBeamSeconds:0,closeTorpedoExposureSeconds:0,earlyMinTorpedoKm:4.41};
  const battery={usable:true,distance:7.4,until:0,flightTime:4.2};
  const baseObs={own:{x:0,n:0,h:151,speed:23},engagementWindow:{radius:.87,helm:4.33,cruise:46},
    batterySchedule:{sources:new Map([['B',battery]])}};
  const hull={axis:.23,beam:.04};
  function review(extra={},changed={},prior=broad){
    const obs={combatProfile:fleet.combatProfile(profiles[0]),...baseObs,...extra};
    const score=(combo,turn,complete)=>{
      assert.equal(combo.target,'A');assert.equal(turn.follow.gear,4);
      assert.equal(turn.follow.heading,349);assert.ok(complete);
      return {...alternative,turnReserve:turn,armedBeamSeconds:2.5,
        armedPass:turn.after===10?2.5:6,passage:{run:2.5},terminalThreatRisk:95,
        escapeRoom:1.7,exitSpeed:34,minimumTorpedoDistance:3.54,geometryCost:.21,
        targetSecondarySeconds:23.6,overlapLoad:.08,...changed};
    };
    return shelteredPass(obs,prior,[alternative],score,{limit:182},hull,30);
  }
  for(const id of profiles){
    const r=review({combatProfile:fleet.combatProfile(id)});
    assert.equal(r.chosen.turnReserve.after,10);
    assert.deepEqual(r.review.exposure,[12.5,2.5]);
    assert.deepEqual(r.review.firstUseful,[9.5,9.5]);
    assert.equal(r.review.weaponReleaseAuthorized,false);
  }
  const fix={torpedoCourse:{blocking:false},torpedoes:[{x:5,n:0,h:90,speed:65}]};
  assert.ok(review(fix));
  for(const obs of [{...fix,torpedoes:[{...fix.torpedoes[0],h:270}]},
      {crossfireCourse:{}},{evasionCommitted:true},{torpedoViewTarget:'A'},
      {combatProfile:{solver:'knife'}},{batterySchedule:{sources:new Map([['B',{...battery,until:22}]])}},
      {batterySchedule:{sources:new Map([['B',{...battery,usable:false}]])}}])
    assert.equal(review(obs),null);
  for(const patch of [{firstUseful:12},{flightExposure:.01},{armedPass:13},{collision:1},
    {escapeRoom:-1},{marginConflict:true},{torpedoHits:1},{deadEnd:true},
    {overlapLoad:.35},{terminalThreatRisk:205},{targetSecondarySeconds:14}])
    assert.equal(review({},patch),null);
  assert.equal(review({},{},{...broad,armedPass:0}),null);
});

function initialFlank(id,extra={},clear=true){
  const m=modelFor(id),d=new BattleDirector(m,map);
  d.setFieldRouter({trackingKm:.061,manoeuvreKm:.3386,margin:.0946,
    field:{capsule:()=>[2]},segment:a=>a.n===17||clear,clearance:()=>2});
  const a={x:7,n:0};
  d.line={scale:48,lanes:[{x:-8,n:0},a],index:()=>1,forward:{x:0,n:-1},across:{x:1,n:0}};
  const own={x:7,n:17,h:180,speed:0,rudder:0,yaw:0,power:0};
  d.flankApproach(own,a,1,{own,applied:{gear:0,rudder:0},now:8,combatProfile:m.combatProfile,
    enemies:[],allies:[{x:8.5,n:17,h:180}],...extra});
  return d.openingFlank;
}
test('parallel start preserves the outward approach after separation for both secondary roles',()=>{
  for(const id of profiles){
    const original=initialFlank(id,{allies:[]});
    const leg=initialFlank(id);
    assert.equal(leg?.kind,'formation_entry',String(id));
    assert.ok(leg.forecastGap>leg.initialGap&&leg.forecastGap>=.061);
    assert.equal(leg.resume?.heading,original.heading);
    assert.equal(leg.resume.lane,original.lane);
    assert.equal(leg.resume.side,original.side);
    assert.ok(leg.resume.point.x>leg.point.x);
    assert.deepEqual(initialFlank(id,{},false),original);
    for(const patch of [{enemies:[{active:true}]},{allies:[{x:6,n:17,h:180}]},
      {torpedoCourse:{blocking:true}},{terminalDestination:{}},{combatProfile:{solver:'knife'}}]){
      assert.deepEqual(initialFlank(id,patch),original);
    }
  }
});
test('the powered leg beyond 16s is checked against the edge, a moving ally and tracks at arrival',()=>{
  const {coastalTraffic}=require('../wows_autopilot/engagement_course');
  const hull={axis:.22,beam:.032},poses=Array.from({length:89},(_,j)=>[0,j*.04,0]);
  const check=(obs={},p=poses)=>coastalTraffic(obs,p,map,.061,hull);
  assert.equal(check(),true);
  assert.equal(check({},[...poses,[0,23.95,0]]),false);
  const ally={x:3,n:2.4,h:270,vx:-.10,vn:0};
  assert.equal(check({allies:[ally]},poses.slice(0,33)),true);
  assert.equal(check({allies:[ally]}),false);
  assert.equal(check({allies:[{...ally,vx:.10}]}),true);
  const track={x:4.8,n:2.4,h:270,speed:60};
  assert.equal(check({torpedoes:[track]},poses.slice(0,33)),true);
  assert.equal(check({torpedoes:[track]}),false);
  assert.equal(check({torpedoes:[{...track,h:90}]}),true);
  assert.equal(check({torpedoes:[{...track,h:null}]}),false);
});

test('Tierra del Fuego 992: refine a questionable pass on the measured hull, never invent water',()=>{
  const hull={axis:.22398,beam:.03052};
  const f=new TerrainField(maps,fields['IDS_SPACES/22_TIERRA_DEL_FUEGO'],hull);
  // Adjacent half-second samples of the centred exit at 250 ms latency.
  const a=[6.200584,4.747271,263.33746],b=[6.148123,4.741143,263.33746];
  const pose=([x,n,h])=>({x,n,h});
  assert.ok(Math.min(...f.capsule([a,b]))<.2);
  assert.ok(f.pixelSweep(pose(a),pose(b))>.2);
  const [x,n]=f.edges[0],p={x,n,h:0};
  assert.ok(f.pixelSweep(p,p)<=0);
  assert.equal(f.pixelSweep({x:NaN},p),null);
  f.alpha=null;
  assert.equal(f.pixelSweep(pose(a),pose(b)),null);
});

test('exit replay starts from terminal controls including a pending notch and between-sample sweep',()=>{
  const o={x:0,n:0,h:0,speed:25},calls=[];
  const physics={step(s,gear,rudder,dt){
    calls.push([gear,rudder]);return {...s,n:s.n+.08*dt};
  }};
  const obs={terrainGap:()=>.8,manoeuvreKm:.34,trackingKm:.061};
  const ctrl={gear:0,rudder:-2,interval:.5,independent:true,wait:.5,axis:.22};
  const run=escapeFrom(o,obs,physics,null,ctrl);
  assert.ok(run.viable);
  assert.deepEqual(calls.slice(0,5),[[0,-2],[1,-1],[2,0],[3,1],[4,2]]);
  assert.equal(ctrl.rudder,-2);
  calls.length=0;
  escapeFrom(o,obs,physics,null,{...ctrl,gear:3,rudder:1,wait:0});
  assert.deepEqual(calls[0],[4,2]);
  assert.equal(escapeFrom(o,{...obs,escapeMemo:undefined,
    terrainGap:s=>s.n>.01&&s.n<.06?-.01:.7},physics,null,ctrl).viable,false);
});

test('a real obstruction blocks every full-speed exit while another powered turn can pass',()=>{
  const o={x:0,n:0,h:0,speed:19};
  const physics={step:(s,g,r,dt)=>({...s,x:s.x+(g===4?.6:0),n:s.n+.09*dt})};
  const obs={terrainGap:s=>s.x>=.5?-.02:.8,manoeuvreKm:.34,trackingKm:.061};
  const c={gear:2,rudder:0,interval:.5,independent:true,wait:0,axis:.25};
  const e=escapeFrom(o,obs,physics,null,c);
  assert.ok(e.viable&&!e.pinned&&e.order[0]>0&&e.order[0]<4);
  let refined=0;
  const blocked={terrainGap:s=>s.n>.001?.02:.8,trackingKm:.061,manoeuvreKm:.34,
    pixelSweep:()=>{refined++;return 1}};
  assert.equal(escapeFrom(o,blocked,physics,null,c).viable,false);
  assert.equal(refined,0);
});

test('a coast check cannot accept a failed late helm',()=>{
  const d=new BattleDirector(modelFor(profiles[0]),map);
  const obs={applied:{gear:2,rudder:1},own:{speed:25},torpedoes:[]};
  const ok={freedom:'free',minClear:.25,combo:{gear:2},maxDualRun:0,flightExposure:0};
  assert.equal(d.checkedCoastalLeg(obs,ok,{}),null);
  d.setFieldRouter({trackingKm:.061});
  let change={};
  d.navigationRollout=o=>{assert.equal(o.applied.navigationWait,.5);return {...ok,...change}};
  assert.ok(d.checkedCoastalLeg(obs,ok,{}));
  for(change of [{minClear:.06},{freedom:'pinned'},{freedom:'dead_end'},{maxDualRun:2},
    {torpedoRisk:1},{nearTorpedo:1},{shipCollision:1},{flightExposure:1},{newTerrainCollision:1}]){
    assert.equal(d.checkedCoastalLeg(obs,ok,{}),null);
  }
  assert.equal(d.checkedCoastalLeg({...obs,torpedoes:[{}]},ok,{}),null);
});

test('the bank alongside cannot choose a tactical throttle on either secondary class',()=>{
  for(const id of profiles){
    const p=new SustainedPlanner(modelFor(id)),o={own:{x:0,n:0,h:90,speed:26},enemies:[],
      combatProfile:fleet.combatProfile(id),terrainGap:()=>.6};
    assert.equal(p.openWaterGearFloor(o),p.openWaterGearFloor({...o,terrainGap:()=>5}));
    assert.equal(p.openWaterGearFloor(o),2);
    assert.equal(p.openWaterGearFloor({...o,grounded:true}),-1);
    assert.equal(p.openWaterGearFloor({...o,destroyerScreen:[{id:'D'}]}),3);
  }
});

test('Faroe 1070: a loaded spare retains its firing opportunity without erasing observed shell risk',()=>{
  const foe={id:'E',x:0,n:10,h:180,speed:0};
  for(const id of profiles){
    const m=modelFor(id),bank=seedBank(m,-90,10);
    bank[0].readyAt=30;
    const obs={now:10,bank,own:{x:0,n:0,h:90},executionFeedback:{mainShot:{target:'E',at:9}},mainRangeKm:19,
      secondaryRangeKnown:true,secondaryRangeKm:12,combatProfile:fleet.combatProfile(id),
      incomingReview:{checks:[]},lineOfFire:{mainClear:()=>true},
      impacts:new Map([[8,[{source:'other',x:0,n:.06,ux:0,un:1}]]])};
    const initial=structuredClone(bank),poses=Array.from({length:33},()=>[0,0,90]);
    const q=batteryWindow(obs,m,foe,poses);
    assert.equal(q.first,0);assert.ok(q.count>0);
    assert.ok(retainsWindow(q,q));
    assert.ok(!retainsWindow(q,{...q,first:null}));
    assert.ok(!retainsWindow(q,{...q,best:0}));
    assert.ok(!retainsWindow(q,{...q,first:4}));
    assert.deepEqual(initial,bank);
    assert.equal(batteryWindow({...obs,lineOfFire:{mainClear:()=>false}},m,foe,poses).first,null);
    const score=arrivalArc(obs,[],{incoming:()=>null},{axis:.23,beam:.03});
    assert.equal(score(poses),90);
    assert.equal(score(poses.map(()=>[0,0,20])),20);
    assert.equal(arrivalArc({...obs,impacts:null},[],{incoming:()=>null},{}),null);
    assert.equal(arrivalArc({...obs,torpedoCourse:{blocking:true}},[],{incoming:()=>null},{}),null);
  }
});
// Synthetic late helm and live map motion. Positions use only spawn and lane geometry.
const {destroyerScreen}=require('../wows_autopilot/battle_director');
const {incomingPass,passesIncoming,needCourse}=require('../wows_autopilot/engagement_course');
const {EngagementLine}=require('../wows_autopilot/engagement_line');
test('Ring 190: reaching a staging flank can retain a swept second leg without inventing an enemy',()=>{
  const {planApproach,nextApproach}=require('../wows_autopilot/formation_approach');
  const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  const name='IDS_SPACES/45_ZIGZAG',id=3539908432;
  const own={x:.65,n:14.92,h:180,speed:0,gear:0,yaw:0,rudder:0,power:0};
  const m=fleet.ownModel(base,null,id,4149199696);
  m.motion={...m.motion,turning_radius_km:.87,rudder_rate_per_second:1/4.331,
    propulsion:{...m.motion.propulsion,max_forward:36.225}};
  const line=new EngagementLine({spawn:own,teamOrigin:{x:0,n:14.91},
    objectives:[-12,0,12].map(x=>({x,n:0}))},map);
  const terrain=new TerrainField(maps,fields[name],{axis:.22398,beam:.03052});
  const router=new FieldRouter(terrain,{margin:margins.route_clearance_km,trackingKm:margins.envelope_tracking_km,
    manoeuvreKm:margins.manoeuvre_clearance_km,nearShoreSpeedRatio:margins.near_shore_speed_ratio});
  const shot=loadBallisticLine(name,undefined,map,4149199696,id);
  const obs={own,enemies:[],applied:{gear:0,rudder:0},now:5,
    allies:[-13,12].map(x=>({x,n:15,h:180,vx:0,vn:0})),mainRangeKm:19.8,
    secondaryRangeKnown:true,secondaryRangeKm:12.5,lineOfFire:createLineOfFire(terrain,[],shot)};
  const d={model:m,line,map,planner:new SustainedPlanner(m)};
  const first={kind:'staging_flank',point:{x:8.84,n:9.18},lane:1,heading:125,side:1};
  const leg=planApproach(obs,d,router,first);
  assert.ok(leg.approachPlan?.tested);
  assert.equal(leg.approachPlan.weaponReleaseAuthorized,false);
  assert.equal(leg.target,undefined);
  assert.ok(leg.follow.point.x>leg.point.x&&leg.follow.point.n<leg.point.n);
  const handoff={...obs,own:{...own,x:7.51,n:10,h:121,speed:42,gear:4},now:95,applied:{gear:4,rudder:0}};
  const q=nextApproach(handoff,d,router,leg);
  assert.ok(q?.room>=router.trackingKm&&q.projected.secondary>0);
  assert.deepEqual(obs.enemies,[]);
  assert.equal(line.seen.size,0);
  assert.equal(d.planner.swingCache.size,0);
  for(const patch of [{evasionCommitted:true},{grounded:true},{executionFeedback:{collision:true}},
      {enemies:[{id:'new',active:true}]},{terminalThreat:{}},{unresolvedTorpedoCount:1},
      {offlineTransitGoal:{}},{allies:[]},{secondaryRangeKnown:false}]){
    assert.equal(nextApproach({...handoff,...patch},d,router,leg),null);
  }
  assert.equal(nextApproach(handoff,d,router,{...leg,completed:true}),null);
  assert.equal(nextApproach(handoff,d,{...router,segment:()=>false},leg),null);
  d.model={...m,combatProfile:{solver:'knife_destroyer'}};
  assert.equal(planApproach(obs,d,router,first),first);
  assert.equal(nextApproach(handoff,d,router,leg),null);
});
test('Ring: equal openings differ in usable output if the turn at the second one collapses',()=>{
  const {screenedOutlet}=require('../wows_autopilot/formation_approach');
  const a={primary:1,secondary:.8,divided:0,trapped:.2,load:1.1};
  const b={primary:.8,secondary:.8,divided:1.84,trapped:.82,load:2.21};
  const c={primary:1,secondary:.75,divided:.05,trapped:0,load:.96};
  const d={primary:1,secondary:.75,divided:.04,trapped:0,load:.95};
  const ref={centre:a,future:b,score:-1.07},other={centre:c,future:d,score:1.36};
  assert.ok(screenedOutlet(ref,other));
  assert.ok(!screenedOutlet({...ref,future:{...b,divided:0}},other));
  assert.ok(!screenedOutlet({...ref,future:{...b,trapped:0}},other));
  for(const patch of [{future:{...d,secondary:0}},{centre:{...c,primary:.6}},
    {centre:{...c,secondary:.1}},{future:{...d,load:2.5}},{score:-2}])
    assert.ok(!screenedOutlet(ref,{...other,...patch}));
});
test('An open two-base middle still compares a reachable firing approach before contact',()=>{
  const {planApproach,nextApproach}=require('../wows_autopilot/formation_approach');
  const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  const name='IDS_SPACES/14_ATLANTIC',id=3539908432;
  const own={x:-10.593,n:9.76758,h:135,speed:0,gear:0,yaw:0,rudder:0,power:0};
  const m=fleet.ownModel(base,null,id,4149199696),square={...map,widthKm:42,heightKm:42};
  m.motion={...m.motion,turning_radius_km:.87,rudder_rate_per_second:1/4.331,
    propulsion:{...m.motion.propulsion,max_forward:36.225}};
  const line=new EngagementLine({spawn:own,teamOrigin:{x:-9.714,n:10.544},
    objectives:[-8.25,8.25].map(x=>({x,n:-x}))},square);
  const terrain=new TerrainField(maps,fields[name],{axis:.22398,beam:.03052});
  const router=new FieldRouter(terrain,{margin:margins.route_clearance_km,trackingKm:margins.envelope_tracking_km,
    manoeuvreKm:margins.manoeuvre_clearance_km,nearShoreSpeedRatio:margins.near_shore_speed_ratio});
  const shot=loadBallisticLine(name,undefined,square,4149199696,id);
  const obs={own,enemies:[],applied:{gear:0,rudder:0},now:5,controlLag:.75,battleId:'demo',
    allies:[[-13.8,6.4],[-15.93,4.29],[-5.46,14.74],[-2.78,17.53]].map(([x,n])=>({x,n,h:135,vx:0,vn:0})),
    mainRangeKm:20.1,secondaryRangeKnown:true,secondaryRangeKm:12.5,lineOfFire:createLineOfFire(terrain,[],shot)};
  const d={model:m,line,map:square,planner:new SustainedPlanner(m)};
  const leg=planApproach(obs,d,router,null);
  assert.ok(leg?.follow&&leg.approachPlan.tested>1);
  assert.equal(leg.approachPlan.weaponReleaseAuthorized,false);
  assert.ok(leg.approachPlan.selected.entry.secondary>0);
  const point={...own,x:leg.point.x,n:leg.point.n,h:leg.heading,speed:39,gear:4,power:2.9};
  const pass=nextApproach({...obs,now:90,own:point,applied:{gear:4,rudder:0}},d,router,leg);
  assert.ok(pass?.until>pass.at&&pass.battle===obs.battleId);
  for(const patch of [{enemies:[{active:true}]},{secondaryRangeKnown:false},{grounded:true},{allies:[]}])
    assert.equal(planApproach({...obs,...patch},d,router,null),null);
  assert.equal(line.seen.size,0);
});
test('A clear screened inlet retains its actual second leg with a late-input sweep',()=>{
  const {planApproach,nextApproach}=require('../wows_autopilot/formation_approach');
  const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  const name='IDS_SPACES/R01_MILITARY_NAVIGATION',id=3539908432;
  const own={x:9.049968,n:11.69117,h:225,speed:0,gear:0,yaw:0,rudder:0,power:0};
  const m=fleet.ownModel(base,null,id,4149199696),square={...map,widthKm:42,heightKm:42};
  m.motion={...m.motion,turning_radius_km:.87,rudder_rate_per_second:1/4.331,
    propulsion:{...m.motion.propulsion,max_forward:36.225}};
  const line=new EngagementLine({spawn:own,teamOrigin:{x:9.77993,n:10.89716},
    objectives:[-9,0,9].map(x=>({x,n:-x}))},square);
  const terrain=new TerrainField(maps,fields[name],{axis:.22398,beam:.03052});
  const router=new FieldRouter(terrain,{margin:margins.route_clearance_km,trackingKm:margins.envelope_tracking_km,
    manoeuvreKm:margins.manoeuvre_clearance_km,nearShoreSpeedRatio:margins.near_shore_speed_ratio});
  const shot=loadBallisticLine(name,undefined,square,4149199696,id);
  const obs={own,enemies:[],applied:{gear:0,rudder:0},now:5,controlLag:.7,
    allies:[[2.51,18.07],[17.37,3.28],[1.49,19.21],[18.48,2.23]].map(([x,n])=>({x,n,h:225,vx:0,vn:0})),
    mainRangeKm:20.1,secondaryRangeKnown:true,secondaryRangeKm:12.5,lineOfFire:createLineOfFire(terrain,[],shot)};
  const d={model:m,line,map:square,planner:new SustainedPlanner(m)};
  const first={kind:'covered_entry',point:{x:.5123974,n:9.033544},lane:1,heading:252.709,side:-1,direct:true};
  const leg=planApproach(obs,d,router,first);
  assert.deepEqual(leg.point,first.point);
  assert.ok(leg.approachPlan?.tested&&leg.follow?.point.x<first.point.x);
  assert.equal(leg.approachPlan.weaponReleaseAuthorized,false);
  const reached={...obs,now:88.4,own:{...own,x:1.90031,n:9.465,h:253.98,speed:43.32,gear:4,power:2.85,
    boostRemainingS:158.39,cruising:true},applied:{gear:4,rudder:0}};
  const next=nextApproach(reached,d,router,leg);
  assert.ok(next?.room>=router.trackingKm&&next.heading>270);
  assert.equal(nextApproach({...reached,impacts:new Map([[1,[{}]]])},d,router,leg),null);
  assert.equal(nextApproach({...reached,enemies:[{id:'E',active:true}]},d,router,leg),null);
  assert.equal(nextApproach(reached,d,{...router,segment:()=>false},leg),null);
  assert.equal(line.seen.size,0);
});
test('Sea of Hope and Greece: a confined middle gets a screened lateral approach before first sight',()=>{
  const {approachInnerLane}=require('../wows_autopilot/engagement_course');
  const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  for(const [name,width,across,spawn,heading,ally]of [
    ['IDS_SPACES/25_SEA_HOPE',48,8.31,{x:-.01137,n:15.0074},180,12.6],
    ['IDS_SPACES/51_GREECE',42,11.4,{x:-.1473,n:-15.016},0,10.45]]){
    const id=3539908432,own={...spawn,h:heading,speed:0},m=fleet.ownModel(base,null,id,4149199696);
    m.motion={...m.motion,turning_radius_km:.87};
    const dimensions={widthKm:width,heightKm:width};
    const line=new EngagementLine({spawn,teamOrigin:spawn,objectives:[-across,0,across].map(x=>({x,n:0}))},dimensions);
    const terrain=new TerrainField(maps,fields[name],{axis:.22398,beam:.03052});
    const router=new FieldRouter(terrain,{margin:margins.route_clearance_km,trackingKm:margins.envelope_tracking_km,
      manoeuvreKm:margins.manoeuvre_clearance_km,nearShoreSpeedRatio:margins.near_shore_speed_ratio});
    const shot=loadBallisticLine(name,undefined,dimensions,4149199696,id);
    const obs={own,allies:[-ally,ally].map(x=>({x,n:own.n})),enemies:[],
      secondaryRangeKnown:true,secondaryRangeKm:12.5,lineOfFire:createLineOfFire(terrain,[],shot)};
    const propose=()=>approachInnerLane(own,line.lanes[1],1,line,router,m,obs);
    const move=propose();
    assert.equal(move?.kind,'staging_flank');
    assert(Math.abs(move.point.x-own.x)>4*m.motion.turning_radius_km);
    assert(move.room>m.motion.turning_radius_km&&move.exits>0&&move.flankGuns>0);
    assert(router.segment(own,move.point,router.manoeuvreKm));
    assert.equal(move.target,undefined);
    // No real contact, no activation of a weapon or commitment to a lane.
    assert.equal(line.seen.size,0);assert.deepEqual(obs.enemies,[]);
    obs.allies.push({x:(own.x+move.point.x)/2,n:own.n});
    assert.notEqual(propose()?.side,move.side);
    line.seen.add('seen');assert.equal(propose(),null);
  }
});
function approach(name,entry,own,objectives,shipId=3539908432){
  const m=modelFor(shipId);
  const turn=.87;
  m.motion={...m.motion,turning_radius_km:turn,propulsion:{...m.motion.propulsion,max_forward:43}};
  const terrain=new TerrainField(maps,fields[name],{axis:.22398,beam:.03052});
  const router=new FieldRouter(terrain,{margin:margins.route_clearance_km,trackingKm:margins.envelope_tracking_km,
    manoeuvreKm:margins.manoeuvre_clearance_km,nearShoreSpeedRatio:margins.near_shore_speed_ratio});
  const line=new EngagementLine({spawn:{x:-1,n:15},teamOrigin:{x:0,n:15},objectives},map);
  const planner={motion:{},advance:function(s,controls,enemies,order,dt){
    if(controls.navigationWait>0){controls.navigationWait-=dt;return s;}
    const h=order.heading*Math.PI/180;
    return {...s,h:order.heading,x:s.x+.102*Math.sin(h)*dt,n:s.n+.102*Math.cos(h)*dt};
  }};
  const obs={own,applied:{gear:4,rudder:0},enemies:[],now:5,secondaryRangeKnown:true,secondaryRangeKm:12.5,
    lineOfFire:{secondaryClear:()=>true,mainClear:()=>true}};
  const d={line,model:m,planner};
  const leg={kind:'covered_entry',point:entry,lane:line.current,side:-1};
  return {check:()=>coveredContinuation(obs,d,router,leg),obs,d,leg};
}
const normal=()=>approach('IDS_SPACES/15_NE_NORTH',{x:-3.3782,n:6.75},{x:-3.07,n:8.164,h:192.31,speed:42.6},
  [{x:-12.75,n:0},{x:-.48,n:0},{x:11.22,n:0}]);
test('North and North Winter: one shoulder has a usable second leg, the other closes on land',()=>{
  const a=normal(),q=a.check();
  assert.equal(q?.kind,'covered_passage');assert.ok(q.point.x<a.leg.point.x);
  assert.equal(q.lane,a.leg.lane);assert.equal(q.side,a.leg.side);
  assert.ok(q.clearanceKm>margins.manoeuvre_clearance_km);
  assert.ok(q.delayedClearanceKm>margins.manoeuvre_clearance_km);
  const winter=approach('IDS_SPACES/35_NE_NORTH_WINTER',{x:-3.50,n:6.75},
    {x:-2.87,n:8.04,h:204,speed:43.3},[{x:2.4,n:9.3},{x:2.4,n:-9.3}]);
  assert.equal(winter.check(),null);
});
test('contact, binding, control owner, previous visits and emergency remove the provisional opening',()=>{
  const {check,obs,d,leg}=normal();
  for(const extra of [{enemies:[{active:true}]},{grounded:true},{secondaryRangeKnown:false},
    {lineOfFire:{mainClear:()=>true,secondaryClear:()=>false}},
    {torpedoCourse:{blocking:true}},{terminalThreat:{}},{offlineTransitGoal:{x:0,n:0}}]){
    const save={...obs};
    Object.assign(obs,extra);assert.equal(check(),null);
    for(const k of Object.keys(extra))delete obs[k];Object.assign(obs,save);
  }
  d.line.seen.add('1');assert.equal(check(),null);d.line.seen.clear();
  leg.completed=true;assert.equal(check(),null);leg.completed=false;
  d.model.combatProfile={solver:'other'};assert.equal(check(),null);
});
test('the same projected salvo can interrupt the turn at a new position, never authorise a new hit',()=>{
  const hull={axis:.24,beam:.035},impact={x:0,n:.06,ux:0,un:1};
  const shots=new Map([[1,[impact]]]);
  const run=(x,h)=>incomingPass(shots,[[0,0,0],[x,0,h]],hull);
  assert.ok(passesIncoming(run(0,67),run(0,33)));
  assert.ok(passesIncoming(run(0,78),run(0,55)));
  assert.ok(!passesIncoming(run(0,55),run(0,78)));
  assert.ok(!passesIncoming(run(0,25),run(0,66)));
  assert.ok(!passesIncoming(run(1,0),run(0,0)));
  assert.ok(passesIncoming(run(1,0),run(1,80)));
  assert.equal(incomingPass(shots,[[0,0,0]],hull),null);
  assert.equal(incomingPass(new Map([[1,[{}]]]),[[0,0,0],[0,0,0]],hull),null);
});
test('a measured receding destroyer astern remains observed; a new approach immediately reinstates the screen',()=>{
  const foe={id:'D',active:true,visible:true,kind:'Destroyer',profile:{torpedoCapable:true,torpedoRangeKm:12},
    x:0,n:-10,h:180,speed:25,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:-.067}};
  const p=new SustainedPlanner(modelFor(profiles[0]));
  const screen=(e,extra={})=>{
    const obs={own:{h:0,x:0,n:0,speed:32},enemies:[e],combatProfile:fleet.combatProfile(profiles[0]),...extra};
    obs.destroyerScreen=destroyerScreen(obs);
    assert.equal(obs.destroyerScreen.length,1);
    return p.openWaterGearFloor(obs);
  };
  assert.equal(screen(foe),2);
  assert.equal(screen({...foe,motionEstimate:{...foe.motionEstimate,northKmPerSecond:.067}}),3);
  assert.equal(screen({...foe,visible:false,lastSeenAge:15}),3);
  assert.equal(screen({...foe,n:-4}),3);
  assert.equal(screen({...foe,n:10}),3);
  assert.equal(screen({...foe,motionEstimate:null}),3);
});
test('review a thinning stern station early but retain a closing group and a productive reverse',()=>{
  const own={x:0,n:0,h:0,speed:30};
  const a={id:'A',x:0,n:-9.8,h:180,speed:15,active:true,visible:true,kind:'Cruiser'};
  const decision={strategy:{},combo:{mode:'track',gear:3,angle:135,target:'A',side:-1}};
  for(const id of profiles){
    const m=modelFor(id);
    const obs={own,enemies:[a],engagementLine:{courseSubject:'A'},combatProfile:m.combatProfile,
      mainRangeKm:20,secondaryRangeKm:12.5,secondaryRangeKnown:true,lineOfFire:{secondaryClear:()=>true}};
    assert.ok(needCourse(obs,decision,m)?.fading);
    assert.ok(!needCourse({...obs,enemies:[a,{...a,id:'B',h:0,speed:40}]},decision,m)?.fading);
    assert.ok(!needCourse({...obs,own:{...own,speed:-6}},
      {...decision,combo:{...decision.combo,gear:-1}},m)?.fading);
    assert.equal(needCourse({...obs,evasionCommitted:true},decision,m),null);
  }
});

test('a working stern contact can conceal the loss of the next secondary position',()=>{
  const own={x:0,n:0,h:0,speed:30};
  const a={id:'A',x:0,n:-9.7,h:0,speed:30,active:true,visible:true,kind:'Cruiser'};
  const b={...a,id:'B',x:1.3,n:-12.1,speed:8};
  const decision={strategy:{},combo:{mode:'track',gear:4,angle:140,target:'A',side:1}};
  for(const id of profiles){
    const m=modelFor(id);
    const obs={own,enemies:[a,b],engagementLine:{courseSubject:'A'},combatProfile:m.combatProfile,
      mainRangeKm:18,secondaryRangeKm:12.5,secondaryRangeKnown:true,lineOfFire:{secondaryClear:()=>true}};
    const plan=needCourse(obs,decision,m);
    assert.ok(plan?.working&&plan.link);
    assert.equal(plan.subject.enemy.id,'A');
    assert.equal(plan.reason,'return_to_battery_range');
    assert.ok(plan.contacts[1].d<plan.sustained&&plan.contacts[1].future>plan.sustained);
    for(const patch of [{enemies:[a]},{enemies:[a,{...b,speed:30}]},
      {enemies:[a,{...b,visible:false}]},{lineOfFire:{secondaryClear:(p,e)=>e.id==='A'}},
      {combatProfile:{solver:'other'}},{torpedoCourse:{blocking:true}},{terminalDestination:a}]){
      assert.equal(needCourse({...obs,...patch},decision,m),null);
    }
  }
});

test('a real turn in progress outranks the pre-interruption preference in either direction',()=>{
  const {returnTurn}=require('../wows_autopilot/engagement_course');
  for(const sign of [1,-1]){
    const own={x:0,n:0,h:0,speed:25,yaw:sign*1.8,rudder:0};
    const intent={reason:'return_to_battery_range',subject:{rel:162,project:{x:3,n:-11}}};
    const prior={direction:-sign};
    const result=returnTurn({own},intent,prior);
    assert.equal(result.direction,sign);
    assert.equal(result.established,true);
    assert.equal(returnTurn({own:{...own,yaw:0}},intent,prior).direction,-sign);
    assert.equal(returnTurn({own},{...intent,reason:'isolate_flank'},prior),null);
  }
});

test('verified normal and late coastal continuations do not claim a navigation override',()=>{
  const d=new BattleDirector(modelFor(profiles[0]),{...map});
  d.setFieldRouter({trackingKm:.061,margin:.095,manoeuvreKm:.339,
    field:{capsule:()=>[.24]}});
  d.shoreRelease.observeField=()=>null;
  const own={x:0,n:0,h:0,speed:28},obs={own,now:7,applied:{gear:2,rudder:1},torpedoes:[]};
  for(const gear of [2,3,4]){
    const combo={mode:'track',gear,angle:143,side:-1,target:'A'};
    const decision={combo,strategy:{}};
    const waits=[];
    d.navigationRollout=(v,c)=>{
      waits.push(v.applied.navigationWait||0);
      return {combo:c,freedom:'free',minClear:.24,maxDualRun:0,flightExposure:0,collision:0,torpedoRisk:0};
    };
    d.protectNavigation(obs,decision,{x:0,n:-8});
    assert.deepEqual(waits,[0,.5]);
    assert.equal(decision.combo,combo);
    assert.equal(decision.strategy.navigationGuard,undefined);
    assert.equal(decision.strategy.coastalReview.gear,gear);
  }
});
// Motion guards use the observed geometry. Changing who is under the
// reticle must not change the reserve requested for this encounter.
const {needsTurnRoom}=require('../wows_autopilot/sustained_tactics');
const {sternPaceUntil}=require('../wows_autopilot/engagement_course');
const {waterTracks,possibleBeam}=require('../wows_autopilot/last_seen_battleships');
const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
test('reserve the swing for a closing opponent, not a coastline or a harmless torpedo track',()=>{
  const own={x:0,n:0,h:0,speed:34},ship={id:'T',x:0,n:12,h:180,speed:30,
    active:true,visible:true,kind:'Battleship',profile:{range:20}};
  const obs={own,enemies:[ship],secondaryRangeKnown:true,secondaryRangeKm:12.5,
    terrainGap:()=>.24,lineOfFire:{mainClear:()=>true},torpedoes:[{}],torpedoCourse:{blocking:false}};
  for(const id of profiles){
    const model=modelFor(id);
    const check=extra=>needsTurnRoom({...obs,...extra},model);
    assert.equal(check({enemies:[]}),false);
    assert.equal(check({enemies:[],torpedoCourse:{blocking:true}}),true);
    assert.equal(check({enemies:[{...ship,h:0,speed:36}]}),false);
    assert.equal(check({enemies:[{...ship,visible:false}]}),false);
    assert.equal(check({enemies:[{...ship,n:4,kind:'Cruiser'}]}),true);
    for(const target of ['T','elsewhere',null]){
      assert.ok(check({commitment:{target}}));
      assert.ok(check({commitment:{target},enemies:[],destroyerScreen:[{rangeKm:5.1}]}));
      assert.ok(!check({commitment:{target},enemies:[],destroyerScreen:[{rangeKm:5.1,departing:true}]}));
    }
    const behind={enemies:[{...ship,incomingBlocked:true,incomingReviewed:true}],
       incomingForecast:()=>false,waterGap:()=>1};
    assert.equal(check(behind),false);
    assert.equal(check({...behind,incomingForecast:()=>true}),true);
    assert.equal(check({...behind,incomingForecast:()=>true,waterGap:()=>-1}),false);
  }
});
test('the angling envelope uses the hidden BB gun, ship slip and its water hypotheses, not our gun',()=>{
  const own={x:0,n:0,h:6,courseSlip:6,speed:26};
  const unseen={id:'B',parameterId:4181669872,x:9,n:0,h:270,active:true,visible:false,
    kind:'Battleship',lastSeenAge:4,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:-.04,northKmPerSecond:0}};
  const field={width:44,height:44,at:()=>2},obs={own,enemies:[unseen],secondaryRangeKnown:true,secondaryRangeKm:12};
  const tracks=waterTracks(obs,field);
  let calls=0;
  function check(clear){
    const line=createLineOfFire(null,[],{arc(){throw Error('outgoing gun was used')},
      incoming(source,ship,project,short){
        calls++;
        assert.equal(source.parameterId,unseen.parameterId);
        assert.ok(short);
        const o=project(5);
        assert.equal(o.x,ship.x);
        assert.ok(o.n>ship.n+.30);
        return clear==null?null:{clear};
      }});
    assert.equal(possibleBeam(own,tracks,4,line),clear!==false);
    const model=modelFor(profiles[0]);
    return needsTurnRoom({...obs,lastSeenBattleships:tracks,lineOfFire:line},model);
  }
  assert.ok(check(true));
  assert.ok(!check(false));
  assert.ok(check(null));
  assert.ok(calls>0);
  assert.equal(possibleBeam(own,[{...tracks[0],operational:false}],4,{mainClear:()=>true}),false);
  assert.equal(unseen.visible,false);
});
test('a fading measured pursuer can be paced across a target handoff; recovery time never drifts',()=>{
  const obs={own:{x:0,n:0,speed:26},now:100};
  const strategy={gearFloor:2},ref={sec:.45};
  const pursuit={inRange:true,d:11.8,rel:-144,future:13.3,project:{x:0,n:-11},
    enemy:{id:'following',motionEstimate:{speedIsMeasured:true}}};
  const plan={top:40,radius:.85,sustained:12.5,helm:6,subject:{rel:-146,id:'primary'},contacts:[pursuit]};
  const recoverAt=sternPaceUntil(obs,strategy,plan,ref);
  assert.ok(recoverAt>obs.now&&recoverAt<obs.now+16);
  const slower={...obs,now:105,own:{...obs.own,speed:12}};
  assert.equal(sternPaceUntil(slower,strategy,plan,ref),null);
  assert.equal(sternPaceUntil(slower,strategy,plan,ref,{recoverAt}),recoverAt);
  assert.equal(sternPaceUntil({...obs,now:recoverAt},strategy,plan,ref,{recoverAt}),null);
  for(const patch of [{inRange:false},{enemy:{motionEstimate:null}},{rel:45},
      {future:11},{project:{x:0,n:-14}},{d:7}]){
    assert.equal(sternPaceUntil(obs,strategy,{...plan,contacts:[{...pursuit,...patch}]},ref),null);
  }
  for(const extra of [{impacts:new Map([[10,[{}]]])},{destroyerScreen:[{id:2}]}])
    assert.equal(sternPaceUntil({...obs,...extra},strategy,plan,ref),null);
  assert.equal(sternPaceUntil(obs,{gearFloor:3},plan,ref),null);
  assert.equal(sternPaceUntil(obs,strategy,plan,{sec:1}),null);
});
test('Okinawa 633: preserve a verified local full salvo over a stable distant substitute',()=>{
  const {windowChoice}=require('../wows_autopilot/firing_position');
  const near={id:'07',tier:0,rangeKm:10.8,salvosToKill:2,shootable:true,kind:'Battleship'};
  const far={...near,id:'08',tier:1,rangeKm:15.85,shootable:true};
  const shot={blocked:false,readySeconds:7.5,courseUncertain:false,
    window:{stable:false,currentClear:false,clearSides:2}};
  const reward={id:'07',main:12520,secondary:3913,terrainBlocked:false,secondaryTerrainUncertain:false};
  const local={rangeKm:12.5,yields:[reward],fullAtReload:new Set(['07'])};
  const rank=(override={},profile=local,extra=far)=>
    windowChoice([near,extra],new Map([['07',{...shot,...override}]]),'08',profile);
  assert.deepEqual(rank(),[near,far]);
  assert.equal(shot.window.currentClear,false);
  for(const patch of [{blocked:true},{readySeconds:0},{courseUncertain:true},{courseUncertain:undefined},
      {window:{...shot.window,clearSides:1}}])assert.deepEqual(rank(patch),[far]);
  for(const alt of [null,{...local,fullAtReload:new Set()},{...local,rangeKm:10},
    ...[{secondary:0},{secondaryTerrainUncertain:true},{terrainBlocked:true}]
      .map(update=>({...local,yields:[{...reward,...update}]}))])assert.deepEqual(rank({},alt),[far]);
  const eligible={...far,tier:0};
  assert.deepEqual(rank({},local,eligible),[eligible]);
});

test('North 255: extra firing opportunities never consume a sooner, verified local opening',()=>{
  const {openingOpportunity}=require('../wows_autopilot/engagement_line');
  const plan={fireWhileTransiting:true,engagementSubject:'far',blockedApproach:'local',fireCandidates:['far']};
  const opening={secondary:true,projectedClear:true,path:'direct',target:'local',
    openingBearing:224,arrivalSeconds:15.33};
  const near={range:10.4,readySeconds:3.5,blocked:true};
  const far={range:18.57,readySeconds:18,blocked:false};
  const local={active:true,visible:true,id:'local'};
  const review=(o={},p={},l={},n={},f={})=>openingOpportunity({
    combatProfile:{solver:'secondary_surface'},secondaryRangeKnown:true,secondaryRangeKm:12.5,
    enemies:[local],lineReview:new Map([['local',{...near,...n}],['far',{...far,...f}]]),...o},
    {...plan,...p},{...opening,...l});
  for(const id of profiles){
    const q=review({combatProfile:fleet.combatProfile(id)});
    assert.equal(q.next,15.33);assert.equal(q.other,18);
    assert.equal(q.alternative,'far');assert.equal(q.heading,224);
    assert.equal(q.weaponReleaseAuthorized,false);
  }
  for(const x of [{combatProfile:{solver:'knife_destroyer'}},{secondaryRangeKnown:false},
    {enemies:[]},{trainedTarget:'far'},{torpedoViewTarget:'far'},{torpedoCourse:{blocking:true}}])
    assert.equal(review(x),null);
  for(const p of [{courseSubject:'far'},{fireWhileTransiting:false},{homeDefense:{returning:true}},
    {exception:{}},{finishingTarget:{}},{blockedApproach:null},{fireCandidates:[]},
    {fireCandidates:['fast','far']}])assert.equal(review({},p),null);
  for(const e of [{arrivalSeconds:19},{secondary:false},{path:'water_route'},
    {projectedClear:false},{target:'other'}])assert.equal(review({},{},e),null);
  for(const u of [{range:14},{blocked:false},{readySeconds:20},{readySeconds:null}])
    assert.equal(review({},{},{},u),null);
  for(const v of [{range:9},{blocked:true},{readySeconds:0},{readySeconds:15},{readySeconds:null}])
    assert.equal(review({},{},{},{},v),null);
  assert.deepEqual(plan.fireCandidates,['far']);
});

test('a serial input fixture still steps the allowed axis first on the escape path',()=>{
  const calls=[];
  const phys={step(s,g,r,dt){calls.push([g,r]);return {...s,n:s.n+.1*dt}}};
  const obs={terrainGap:()=>.7,trackingKm:.061,manoeuvreKm:.34};
  const a=escapeFrom({x:0,n:0,h:0,speed:28},obs,phys,null,
    {gear:2,rudder:0,axis:.22,wait:0,interval:.5,independent:false});
  assert.ok(a.viable);
  assert.deepEqual(calls.slice(0,4),[[2,1],[2,2],[3,2],[4,2]]);
});
test('Atlantic 786: release forecasts walk the engine as well as the rudder and do not share different starts',()=>{
  const p=new SustainedPlanner(modelFor(profiles[0])),calls=[];
  p.independentHelm=true;
  p.motion={step(s,g,r){calls.push([g,r]);return {...s,n:s.n+g*.01,yaw:0,rudder:0}}};
  const ship={x:0,n:0,h:0,speed:7.57,gear:4,rudder:-1,yaw:0};
  const memo=new Map();
  const run=(gear,wait=0)=>p.releaseSwing(ship,0,-2,wait,2,memo,gear);
  const held=run(4);
  assert.deepEqual(calls,[[3,-1],[3,-1],[2,0]]);
  calls.length=0;
  assert.deepEqual(held,run(4));assert.equal(calls.length,0);
  const coast=run(0);
  assert.deepEqual(calls,[[0,-1],[0,-1],[0,0]]);
  assert.ok(held.forward>coast.forward);
  calls.length=0;
  run(4,.5);
  assert.deepEqual(calls.slice(0,4),[[4,-2],[4,-2],[3,-1],[3,-1]]);
  calls.length=0;
  p.independentHelm=false;
  run(4);
  assert.deepEqual(calls.slice(0,3),[[3,-2],[3,-2],[2,-2]]);
  assert.equal(ship.gear,4);
});

test('the single-pose clearance and exact occupied squares agree with the full path implementation',()=>{
  const f=new TerrainField(maps,fields['IDS_SPACES/22_TIERRA_DEL_FUEGO'],{axis:.22398,beam:.03052});
  const {hullGap,sweptPixelGap}=require('../wows_autopilot/alpha_capsule');
  const {grid,mask}=f.alpha;
  for(let j=0;j<120;j++){
    const [x,n]=f.edges[(j*97)%f.edges.length],h=(j*31)%360;
    const a={x:x+.07,north:n,heading_deg:h},b={x:x+.04,north:n+.035,heading_deg:(h+4)%360};
    const make=p=>({x:p.x,n:p.north,h:p.heading_deg});
    const first=hullGap(a,grid,mask,f.hull),second=hullGap(b,grid,mask,f.hull);
    const initial=sweptPixelGap(a,b,first,second,grid,mask,0,Infinity,f.hull);
    assert.equal(f.pixelSweep(make(a),make(b)),initial.contact?Math.min(0,initial.lower):initial.lower);
    assert.equal(f.poseGap(x,n,h),f.capsule([[x,n,h]])[0]);
  }
  assert.throws(()=>f.poseGap(1,Infinity,2),/invalid hull pose/);
});
test('a new route reuses only the failed fixed exit, never a previous destination',()=>{
  const s={x:0,n:0,h:0,speed:24};
  const c={gear:4,rudder:0,interval:.5,wait:0,axis:.23,independent:true};
  let steps=0;
  const physics={step:(p,g,r)=>{steps++;return {...p,n:p.n+.045,r}}};
  const obs={terrainGap:p=>p.n>.01?-.2:.65,manoeuvreKm:.34,trackingKm:.061};
  const first=escapeFrom(s,obs,physics,null,c);
  assert.ok(!first.viable);
  const fixedSteps=steps;
  const route=key=>({key,heading:()=>12});
  assert.equal(escapeFrom(s,obs,physics,route('one'),c).viable,false);
  const cost=steps-fixedSteps;
  assert.ok(cost>0&&cost<fixedSteps);
  escapeFrom(s,obs,physics,route('one'),c);
  assert.equal(steps,fixedSteps+cost);
  escapeFrom(s,obs,physics,route('two'),c);
  assert.equal(steps,fixedSteps+2*cost);
  escapeFrom(s,obs,physics,null,{...c,gear:3});
  assert.equal(steps,2*fixedSteps+2*cost);
});
test('a return proposal reports the first reason for declining it without changing acceptance',()=>{
  const {permitted}=require('../wows_autopilot/engagement_course');
  const ref={dead:false,unknown:false,gap:.81,margin:.061,minShip:7,score:1,beam:0,
    near:25,peak:.2,overlap:.1,stack:0,away:1,gain:-1,sec:.3,end:{speed:20}};
  const mode='return_to_battery_range',ok={...ref,gain:1};
  for(const [patch,cause]of [[{},null],[{unknown:true},'unseen_battery'],
    [{dead:true,gap:-1},'torpedo'],[{gap:.03},'terrain'],[{minShip:.5},'ship'],
    [{beam:2},'broadside'],[{near:60},'close_angle'],[{peak:1},'peak_fire'],
    [{overlap:.7},'crossfire'],[{stack:1},'crossfire'],[{gain:-1},'no_reentry_gain']]){
    const outcomes=[],option={...ok,...patch};
    assert.equal(permitted(option,ref,mode),cause===null);
    assert.equal(permitted(option,ref,mode,result=>outcomes.push(result)),cause===null);
    assert.deepEqual(outcomes,cause?[cause]:[]);
  }
});
function acceleratorFixture(){
  const f=require('./fixtures/latouche-release-951.json');
  const model=require('../wows_autopilot/shared_motion').createDynamics(f.bundle);
  const ctx={...structuredClone(f.ctx),forwardTransit:true,independent_helm:true,
    pending_axes:[],jammed_axes:[],existingHazards:[],contacts:[],obstacles:[],fieldBufferKm:margins.envelope_tracking_km,
    terrainField:new TerrainField(maps,fields[f.map],f.ctx.ownHull)};
  return {model,ctx,order:{...f.order}};
}

test('parallel spawn: a position tie retains the intended turn without trusting an unknown allied course',()=>{
  const safety=require('../wows_autopilot/platform_safety');
  const {model,ctx}=acceleratorFixture();
  const x=9.16,north=38.19;
  Object.assign(ctx.initial,{x,north,heading_deg:180,speed_knots:0,rudder_fraction:0,yaw_rate_deg_s:0,
    engine_power:0,engine_previous_gear:0,engine_downshift:false,course_slip_deg:0,turn_drag_fraction:0,
    boost_remaining_s:0,contact_velocity:[0,0]});
  Object.assign(ctx,{tracks:[],current:{telegraph:0,rudder:0},safeSpeed:0,age:.12});
  for(const side of [1,-1]){
    const ally={id:1,x:x-1.5*side,n:north,h:180,vx:0,vn:0,known:false,team_relation:'ally',hull:[.25,.04]};
    const order={telegraph:4,rudder:2*side};
    ctx.contacts=[ally];
    const nominal=safety.steeringSafety(model,ctx,order);
    assert.ok(!nominal.allowed&&nominal.branches.some(b=>b.hazards.includes('visible_ship_path')));
    const result=safety.selectPlatformControl(model,ctx,order);
    assert.equal(result.state,'alternative_checked');
    assert.deepEqual(result.selected,{telegraph:0,rudder:side});
    assert.ok(safety.steeringSafety(model,ctx,result.selected).allowed);
    ctx.contacts=[{...ally,known:true}];
    assert.deepEqual(safety.selectPlatformControl(model,ctx,order).selected,order);
  }
});

test('Tierra del Fuego 951: a passing upshift cannot remove the first safe release of hard rudder',()=>{
  const {model,ctx,order}=acceleratorFixture();
  const safety=require('../wows_autopilot/platform_safety');
  assert.equal(safety.steeringSafety(model,ctx,order).allowed,true);
  assert.ok(ctx.tracks.length>0);
  const q=safety.selectPlatformControl(model,ctx,order);
  assert.equal(q.selectionReason,'keep_power_for_helm_release');
  assert.deepEqual(q.selected,{telegraph:2,rudder:2});
  assert.equal(q.releaseReserve.trialGear,3);
  assert.ok(q.releaseReserve.currentKm>.15&&q.releaseReserve.unwindKm<0);
  const free={...ctx,tracks:[]};
  assert.equal(safety.releaseReserve(model,free,order).selectionReason,q.selectionReason);
  assert.ok(safety.steeringSafety(model,ctx,q.selected).branches.every(v=>v.field>=ctx.fieldBufferKm&&!v.waived?.length));
});

test('a coastal upshift is still available in open water and never takes over a live evasion or failed axis',()=>{
  const {model,ctx,order}=acceleratorFixture();
  const {releaseReserve}=require('../wows_autopilot/platform_safety');
  const near={...ctx.tracks[0],x:ctx.initial.x,n:ctx.initial.north,vx:0,vn:0};
  const ally={id:1,x:ctx.initial.x,n:ctx.initial.north,h:5,vx:0,vn:0,known:true};
  for(const patch of [{tracks:[near]},{contacts:[ally]},{forwardTransit:false},{independent_helm:false},
    {jammed_axes:['rudder']},{pending_axes:[{axis:'telegraph',remaining_s:.5,value:3}]},
    {existingHazards:['public_obstacle']},{confirmed_contact:true},{degradedIntent:order},
    {terrainField:{at:()=>10,capsule(){throw Error('open water should not require a turn check')}}}]){
    assert.equal(releaseReserve(model,{...ctx,...patch},order),null);
  }
  assert.equal(releaseReserve(model,ctx,{...order,rudder:1}),null);
});
