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
