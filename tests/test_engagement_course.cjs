'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {flankExposure,needCourse,reviewCourse,physical,permitted}=require('../wows_autopilot/engagement_course');
const {BattleDirector}=require('../wows_autopilot/battle_director');
const {model:base}=require('../output/board-planner-input.json');
const fleet=require('../wows_autopilot/fleet_weapons');
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics');
function ship(x,n,id='A',kind='Cruiser'){
  return {x,n,h:0,speed:0,id,kind,visible:true,active:true,profile:{range:21,torpedoCapable:true}};
}
function opening(id=3539908432){
  const {EngagementLine}=require('../wows_autopilot/engagement_line');
  const own={x:0,n:15,h:180,speed:0},objective={x:0,n:0};
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[{x:-16,n:0},objective,{x:16,n:0}]},
    {widthKm:46,heightKm:46});
  const router={field:{},segment:(from,to,margin)=>margin>=.34,clearance:()=>5,margin:.1,manoeuvreKm:.34};
  const model=fleet.ownModel(base,null,id);
  const obs={own,enemies:[],secondaryRangeKnown:true,secondaryRangeKm:12.5,combatProfile:model.combatProfile,
    lineOfFire:{secondaryClear:()=>true,mainClear:()=>true}};
  const propose=()=>require('../wows_autopilot/engagement_course').approachInnerLane(own,objective,1,line,router,model,obs);
  return {propose,own,obs,model,router,line};
}
test('an unknown inner line gets two real approach options, never a speculative target',()=>{
  for(const id of [3539908432,3760109296,4074714928,4284429648]){
    const {own,obs,propose,router}=opening(id);
    const q=propose();
    assert.equal(q.kind,'inner_flank');
    assert.ok(q.openings>0&&q.point.n<own.n&&q.orbit<=obs.secondaryRangeKm);
    assert.ok(!q.target);
    const side=Math.sign(q.point.x);
    router.segment=(a,b)=>Math.sign(b.x)!==side;
    assert.equal(propose().side,-q.side);
    assert.deepEqual(obs.enemies,[]);
    router.segment=()=>false;
    assert.equal(propose(),null);
  }
});
test('a shore blocking the outer edge or the continuation vetoes a cap-centre solution',()=>{
  const {obs,router,propose}=opening();
  assert.ok(propose());
  for(const key of ['secondaryClear','mainClear']){
    obs.lineOfFire[key]=(a,b)=>b.n>=-2;
    assert.equal(propose(),null);
    obs.lineOfFire[key]=()=>true;
  }
  router.clearance=p=>Math.abs(p.x)>3?1:5;
  assert.equal(propose(),null);
  router.clearance=()=>5;
  router.segment=(a,b)=>a.n===15;
  assert.equal(propose(),null);
});
test('an opening flank never re-opens an engagement, transfer, terminal or uncalibrated approach',()=>{
  for(const patch of [{enemies:[ship(0,-8)]},{terminalDestination:{x:0,n:0}}, {torpedoCourse:{blocking:true}},
    {secondaryRangeKnown:false},{offlineTransitGoal:{x:0,n:0}},{grounded:true}]){
    const p=opening();Object.assign(p.obs,patch);
    assert.equal(p.propose(),null);
  }
  const p=opening();p.line.seen.add('A');
  assert.equal(p.propose(),null);
  const q=opening();q.obs.sustainedSecondaryRangeKm=10;
  assert.ok(q.propose().orbit<7);
  q.model.combatProfile={...q.model.combatProfile,solver:'other'};
  assert.equal(q.propose(),null);
});

test('a divided centre uses an accessible shoulder with a clear exit and two real lines of fire',()=>{
  for(const id of [3539908432,4284429648]){
    const {obs,router,propose}=opening(id);
    // An island interrupts the centreline and forces the line through
    // the near side of the pass. The outer cap centre is itself rock.
    router.clearance=p=>Math.abs(p.x)<.2&&p.n<=0?-1:3;
    router.segment=(a,b)=>!(a.n>1&&b.n<1&&Math.abs(b.x)<.2);
    const q=propose();
    assert.equal(q.kind,'covered_entry');
    assert.ok(q.front>=1&&q.openings>=1&&q.direct);
    assert.ok(q.point.n>0&&Math.abs(q.point.x)>1);
    obs.lineOfFire.secondaryClear=(a,b)=>b.n>=0;
    assert.equal(propose(),null);
  }
});
test('a projected detour, missing route or dead-end after the waypoint cannot be a flank',()=>{
  const {router,propose}=opening();
  router.clearance=p=>Math.abs(p.x)<.2&&p.n<=0?-1:3;
  router.segment=(a,b)=>a.n<8&&b.n>1;
  const path=(from,end)=>({reachable:true,points:[{x:end.x,n:end.n+2},end]});
  assert.equal(propose(),null);
  router.route=(a,b)=>({...path(a,b),projectedDestination:true});
  assert.equal(propose(),null);
  router.route=(a,b)=>({...path(a,b),clearanceRecovery:true});
  assert.equal(propose(),null);
  router.route=path;
  const corner=propose();
  assert.equal(corner.kind,'covered_entry');assert.ok(!corner.direct);
  assert.equal(corner.heading,180);
  router.segment=()=>false;
  assert.equal(propose(),null);
});
function point(id=3539908432){
  const model=fleet.ownModel(base,null,id);
  const own={x:0,n:0,h:180,speed:32,rudder:0,yaw:0,gear:4,power:2.2,down:false};
  const enemy=ship(3,14);
  const line={goal:'engage_current_line',courseSubject:'A',fireCandidates:['A']};
  const obs={battleId:'check',now:211,own,applied:{gear:4,rudder:0},bank:model.mounts.map(()=>({available:true})),
    secondaryRangeKm:12.5,secondaryRangeKnown:true,mainRangeKm:20,
    enemies:[enemy],combatProfile:model.combatProfile,engagementLine:line,
    lineOfFire:{mainClear:()=>true,secondaryClear:()=>true}};
  const decision={combo:{target:'A',mode:'heading',heading:180,gear:4,side:-1},strategy:{engagementLine:line},
    forecast:{terminalTargetDistance:17}};
  return {obs,model,enemy,decision};
}
test('unproductive withdrawal is not owned by a single ship ID or a view lock',()=>{
  for(const id of [3539908432,3760109296,4074714928,4284429648]){
    const {obs,model,decision}=point(id);
    assert.equal(needCourse(obs,decision,model)?.reason,'return_to_battery_range');
    assert.equal(needCourse({...obs,own:{...obs.own,h:15}},{...decision,combo:{...decision.combo,heading:15},forecast:{}},model),null);
    assert.equal(needCourse({...obs,secondaryRangeKnown:false},decision,model),null);
  }
});
test('known reload, crossed paths, held return and terminal owners stay independent',()=>{
  const {obs,model,decision}=point();
  for(const patch of [{own:{...obs.own,obstructed:true}},{torpedoViewTarget:'A'},
      {torpedoCourse:{blocking:true}},{impacts:new Map([[4,[{}]]])},
      {terminalDestination:{arrival:'stop'}},{engagementLine:{...obs.engagementLine,homeDefense:{returning:true}}}]){
    assert.equal(needCourse({...obs,...patch},decision,model),null);
  }
  assert.ok(needCourse({...obs,torpedoCourse:{blocking:false,observed:23}},decision,model));
  const e=ship(8,0,'B','Battleship');
  const loaded=flankExposure(obs,obs.own,[e],2);
  assert.equal(loaded.beam,1);
  const r={...e,fireCycle:{mounts:4,until:[16,16,16,16],guardIn:16,ramp:4}};
  assert.equal(flankExposure(obs,obs.own,[r],2).beam,0);
  assert.equal(flankExposure(obs,obs.own,[r],17).beam,1);
});
test('a genuinely productive stern chase or a close target never orders a broad return',()=>{
  const {obs,model,decision,enemy}=point();
  enemy.n=9;enemy.h=180;enemy.speed=35;
  assert.equal(needCourse(obs,{...decision,forecast:{terminalTargetDistance:8}},model),null);
  enemy.n=2;
  assert.equal(needCourse(obs,decision,model),null);
});
test('the same hull and set of incoming arcs produce the same risk for any gun target',()=>{
  const {obs}=point();
  const es=[ship(8,2,'B','Battleship'),ship(1,-7,'C','Battleship')];
  const a=flankExposure({...obs,focus:'B'},obs.own,es,10);
  const b=flankExposure({...obs,focus:'C'},obs.own,es.slice().reverse(),10);
  assert.deepEqual(a,b);assert.ok(a.focused>.5);
  const shielded=flankExposure({...obs,lineOfFire:{mainClear:src=>src.id==='B'}},obs.own,es,10);
  assert.equal(shielded.focused,0);assert.equal(shielded.live,1);
});
test('a clearer path to an island exit cannot waive collision and exposure checks',()=>{
  const safe={collision:0,newTerrainCollision:0,torpedoRisk:0,nearTorpedo:0,shipCollision:0,
    flightExposure:0,exposedSeconds:0,bbExposure:0,maxDualRun:0,peakCloseAngle:30};
  assert.ok(physical(safe,safe,'open_secondary_route'));
  for(const k of ['collision','newTerrainCollision','torpedoRisk','shipCollision','flightExposure','bbExposure','marginConflict'])
    assert.ok(!physical({...safe,[k]:1},safe,'return_to_battery_range'));
  assert.equal(physical({...safe,peakCloseAngle:65},safe,'return_to_battery_range'),false);
});
test('a bank alongside the ship does not choose the throttle before steering is simulated',()=>{
  const {obs,model,enemy}=point(),p=new SustainedPlanner(model);
  enemy.n=-5;obs.lineSearch={urgent:true,chosen:'A'};obs.manoeuvreKm=.35;
  obs.terrainGap=s=>.63-s.n*.5;
  const sea=p.openWaterGearFloor({...obs,terrainGap:()=>8});
  assert.equal(sea,2);
  for(const extra of [{},{terrainGap:()=>.7},{torpedoCourse:{blocking:true}},{lineSearch:null}]){
    assert.equal(p.openWaterGearFloor({...obs,...extra}),sea);
  }
  assert.equal(p.openWaterGearFloor({...obs,destroyerScreen:[enemy]}),3);
  assert.equal(p.openWaterGearFloor({...obs,grounded:true}),-1);
});
test('Greece: a nearby group behind a headland keeps a distant gun solution from owning movement',()=>{
  const {obs,model,decision}=point();
  const remembered={...ship(-1,7,'B','Battleship'),visible:false,lastSeenAge:4};
  assert.equal(needCourse({...obs,enemies:[...obs.enemies,remembered]},decision,model),null);
  assert.ok(needCourse({...obs,enemies:[...obs.enemies,{...remembered,active:false}]},decision,model));
  assert.ok(needCourse({...obs,enemies:[...obs.enemies,{...remembered,lastSeenAge:100}]},decision,model));
  assert.equal(needCourse({...obs,enemies:[...obs.enemies,{...remembered,visible:true}],
    lineOfFire:{...obs.lineOfFire,secondaryClear:(a,e)=>e.id!=='B'}},decision,model),null);
});
test('Greece: forward exit is compared against stalling without spending a close broadside or impact margin',()=>{
  const base={maxDualRun:0,bbExposure:0,peakCloseAngle:8,exposedSeconds:2.6,rangedExposure:0,flightExposure:0,terminalSpeed:0};
  const exit={...base,terminalSpeed:20,peakCloseAngle:20,exposedSeconds:6};
  assert.equal(physical(exit,base,'regain_sea_room'),true);
  assert.equal(physical(exit,base,'open_secondary_route'),false);
  for(const patch of [{flightExposure:1},{peakCloseAngle:61},{rangedExposure:1},{torpedoRisk:.5},{freedom:'pinned'},{shipCollision:.5},{marginConflict:true}]){
    assert.equal(physical({...exit,...patch},base,'regain_sea_room'),false);
  }
});
test('far reentry produces a steering direction and never changes targets or authorizes a shot',()=>{
  const {obs,model,decision}=point();
  const director=new BattleDirector(model,{widthKm:50,heightKm:50,obstacles:[]});
  const goal={x:0,n:8};
  const router={field:{capsule:s=>s.map(()=>5)},margin:.3,trackingKm:.061,manoeuvreKm:.34,clearance:()=>5,route:(a,b)=>({reachable:true,points:[b]})};
  const chosen=reviewCourse(obs,decision,director,router,goal);
  assert.ok(chosen);assert.equal(chosen.target,'A');assert.equal(chosen.gear,4);
  assert.equal(decision.strategy.engagementCourse.weaponReleaseAuthorized,false);
  assert.ok(decision.strategy.engagementCourse.selected.endRange<decision.strategy.engagementCourse.reference.endRange);
  assert.equal(reviewCourse({...obs,torpedoCourse:{blocking:true}},decision,director,router,goal),null);
  assert.equal(director.attackLeg,null);
});

test('Canada 441: the forecast contact can leave navigable water while a checked firing point is still open',()=>{
  const {checkedRoute}=require('../wows_autopilot/engagement_course');
  const own={x:20,n:1},water={x:11,n:-2},land={x:7,n:3};
  let calls=0;
  const router={route:(s,d)=>{calls++;return d===water?{reachable:true,points:[water]}:{reachable:false,points:[]}}};
  assert.equal(checkedRoute(router,own,[null,land,water]).aim,water);
  assert.equal(calls,2);
  assert.equal(checkedRoute(router,own,[land,null]),null);
  assert.equal(checkedRoute({route:()=>({reachable:true,clearanceRecovery:true,points:[water]})},own,[water]),null);
});
test('a moving turn uses its safe side across the signed stern discontinuity',()=>{
  const {returnTurn}=require('../wows_autopilot/engagement_course');
  const {signed}=require('../wows_autopilot/sustained_tactics');
  for(const sign of [-1,1]){
    const own={x:0,n:0,h:37,yaw:sign*1.25};
    for(const d of [179.8,180.2]){
      const b=(own.h+d)*Math.PI/180;
      const intent={reason:'return_to_battery_range',subject:{rel:signed(d),project:{x:12*Math.sin(b),n:12*Math.cos(b)}}};
      const r=returnTurn({own},intent,null);
      assert.equal(Math.sign(signed(r.heading-own.h)),sign);
      assert.equal(Math.sign(signed(r.opposite-own.h)),-sign);
      assert.ok(Math.abs(signed(r.heading-own.h))<180);
    }
  }
});
test('a distant pass does not waive a near battery or an overlapping armed second battery',()=>{
  const before={flightExposure:0,maxDualRun:0,bbExposure:0,peakCloseAngle:0,exposedSeconds:0};
  const pass={...before,exposedSeconds:9,bbExposure:.5,terminalSpeed:30,closestArmedPass:13.3,armedOverlap:0};
  assert.ok(physical(pass,before,'return_to_battery_range',true));
  for(const change of [{closestArmedPass:11.9},{armedOverlap:.5},{torpedoRisk:1},{flightExposure:.5},{terminalSpeed:0}]){
    assert.equal(physical({...pass,...change},before,'return_to_battery_range',true),false);
  }
});
test('an uncertain old local fix cannot take the return path away from a fresh enemy. Neither is fireable',()=>{
  const {EngagementLine}=require('../wows_autopilot/engagement_line');
  const own={x:9,n:6,h:355,speed:30};
  const line=new EngagementLine({spawn:own,teamOrigin:{x:0,n:10},objectives:[],enemyRoster:['gone','A','B']},
    {widthKm:48,heightKm:48});
  line.seen.add('A');line.seen.add('B');
  const stale={...ship(9,-1),visible:false,lastSeenAge:263,uncertainty:39};
  const fresh={...ship(-4,0,'B','Battleship'),visible:false,lastSeenAge:5,uncertainty:.7};
  const obs={now:580,own,enemies:[stale,fresh],confirmedRemovedIds:['gone'],mainRangeKm:20.1,secondaryRangeKm:12.5,bank:[]};
  const first=line.review(obs,new Set());
  assert.equal(first.searchContact,'B');
  assert.deepEqual(first.fireCandidates,[]);
  assert.equal(line.review({...obs,now:581},new Set(['B'])).searchContact,'A');
});
test('the return horizon includes the end of the turn and a closing leg, with a bounded projection',()=>{
  const {returnHorizon}=require('../wows_autopilot/engagement_course');
  const own={x:0,n:0,h:0,speed:21};
  const intent={top:43,radius:.87,horizon:24,helm:5,subject:{project:{x:3,n:-11}}};
  const settled=returnHorizon(own,intent,{established:true,direction:1},32);
  const longWay=returnHorizon(own,intent,{established:true,direction:-1},32);
  assert.ok(settled>24&&longWay>settled&&longWay<=45);
  assert.ok(returnHorizon({...own,speed:42},intent,{established:true,direction:1},32)<settled);
  assert.equal(returnHorizon(own,{...intent,subject:{project:{x:1,n:9}}},{established:false},32),24);
});
test('two-leg clearance cannot force a shot, defeat the helm owner, or extend its first leg every frame',()=>{
  const {roundHeadland}=require('../wows_autopilot/engagement_course');
  const {obs,model,decision,enemy}=point();
  enemy.n=10;enemy.x=0;
  obs.engagementLine={blockedApproach:enemy.id,phase:'transit'};
  obs.lineOfFire={mainClear:a=>a.x>.9,secondaryClear:a=>a.x>.9};
  decision.combo.target=null;
  const director=new BattleDirector(model,{widthKm:50,heightKm:50,obstacles:[]});
  // Simulate a current veto on every direct first heading. The second
  // leg may be forecast, but will need a new authorization on arrival.
  director.intentBlocked=opt=>opt.heading<60||opt.heading>300;
  const g={x:1,n:5};
  const router={field:{capsule:s=>s.map(()=>1)},clearance:()=>1,trackingKm:.10,manoeuvreKm:.34};
  const run=(patch={})=>roundHeadland({...obs,...patch},decision,director,router,g);
  const first=run();
  assert.ok(first);
  assert.equal(first.target,null);
  assert.equal(decision.strategy.engagementCourse.weaponReleaseAuthorized,false);
  const deadline=director.around.changeAt;
  assert.ok(deadline>obs.now);
  assert.ok(run({now:obs.now+.5}));
  assert.ok(director.around.changeAt<=deadline+1e-8);
  for(const patch of [{torpedoCourse:{blocking:true}},{impacts:new Map([[2,[{}]]])},{grounded:true},
    {engagementLine:{...obs.engagementLine,homeDefense:{returning:true}}},{enemies:[enemy,ship(-1,1,'C')]},
    {lineOfFire:{...obs.lineOfFire,mainClear:()=>true}}]){
    assert.equal(run(patch),null);assert.equal(director.around,null);
  }
  router.field.capsule=points=>points.map(()=>-.5);
  assert.equal(run(),null);
});
test('Britain C spawn: search the water outside the lane before accepting an inward fallback',()=>{
  const {TerrainField}=require('../wows_autopilot/terrain_field');
  const {FieldRouter}=require('../wows_autopilot/field_router');
  const {EngagementLine}=require('../wows_autopilot/engagement_line');
  const {loadBallisticLine}=require('../wows_autopilot/ballistic_line');
  const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
  const map={widthKm:48,heightKm:48,obstacles:[]},space='IDS_SPACES/52_BRITAIN';
  const bound=require('../output/wp-reports/WP14-packed-fields.json')[space];
  const params=require('../output/wp-reports/WP14-measured-margins.json');
  const spawn={x:-2.57850945,n:17.71069689,h:135,speed:0},teamOrigin={x:-10.01094,n:10.26335};
  const objectives=[{x:-10.5,n:-10.5},{x:0,n:0},{x:10.5,n:10.5}];
  const field=new TerrainField(require('node:path').join(__dirname,'../output/map-distance-fields/packed'),bound);
  const router=new FieldRouter(field,{margin:params.route_clearance_km,trackingKm:params.envelope_tracking_km,
    manoeuvreKm:params.manoeuvre_clearance_km});
  const {outerPass}=require('../wows_autopilot/engagement_course');
  for(const id of [3539908432,3760109296,4074714928,4284429648]){
    const model=fleet.ownModel(base,null,id);
    const ammo=fleet.battery(id).shells[model.combatProfile.main_ammunition==='HE'?'HE':'AP'].id;
    const fire=createLineOfFire(field,[],loadBallisticLine(space,undefined,map,ammo,id));
    const line=new EngagementLine({spawn,teamOrigin,objectives},map),i=line.current,anchor=line.lanes[i];
    const obs={enemies:[],own:spawn,secondaryRangeKm:12.5,secondaryRangeKnown:true,lineOfFire:fire};
    const option=outerPass(spawn,anchor,i,line,router,model,obs);
    assert.ok(option&&option.outward&&option.side===1&&option.heading<spawn.h);
    assert.equal(line.index(option.point),i);
    assert.ok(router.segment(spawn,option.point,router.manoeuvreKm));
    assert.ok(fire.mainClear(option.point,anchor)&&fire.secondaryClear(option.point,anchor));
    const director=new BattleDirector(model,map);
    director.setFieldRouter(router);director.line=line;
    const pt=director.flankApproach(spawn,anchor,i,obs);
    assert.equal(director.openingFlank.kind,'outer_pass');
    assert.deepEqual(pt,option.point);
    assert.equal(outerPass(spawn,anchor,i,line,router,model,{...obs,enemies:[ship(0,8)]}),null);
    assert.equal(outerPass(spawn,anchor,i,line,router,model,{...obs,secondaryRangeKnown:false}),null);
    assert.equal(outerPass(spawn,anchor,i,line,router,model,
      {...obs,lineOfFire:{...fire,secondaryClear:()=>false}}),null);
    line.seen.add('prior');
    assert.equal(outerPass(spawn,anchor,i,line,router,model,obs),null);
  }
});
test('an overtaking target with sustained salvo opportunities does not need a return turn',()=>{
  const {productiveIntercept}=require('../wows_autopilot/engagement_course');
  const intent={sustained:12.5,radius:.87};
  const v={gain:3.99,dist:6.41,lateSide:1,lateSpan:3,beam:0,near:0,stack:0,overlap:0,
    minShip:4,gap:1.39,margin:.3,dead:false,unknown:false,score:2.85};
  assert.ok(productiveIntercept(v,intent));
  assert.ok(productiveIntercept({...v,dist:9,gain:3.19},intent));
  for(const patch of [{gain:-1},{dist:12.48},{lateSide:0},{lateSpan:1},{beam:1},{near:65},
    {overlap:.55},{stack:.3},{dead:true},{unknown:true},{gap:.1},{minShip:.7}]){
    assert.equal(productiveIntercept({...v,...patch},intent),false);
  }
});
test('a solo pursuit considers both possible turns, and unknown motion or an island cannot create a track',()=>{
  const {pursuitTracks}=require('../wows_autopilot/engagement_course');
  const {obs,enemy}=point();
  obs.waterGap=()=>5;
  assert.equal(pursuitTracks(obs,enemy,40),null);
  enemy.motionEstimate={eastKmPerSecond:0,northKmPerSecond:.03,speedIsMeasured:true};
  const a=pursuitTracks(obs,enemy,40);
  assert.equal(a.length,3);
  for(let i=0;i<=40;i++){
    assert.ok(Math.abs(a[1][i].x+a[2][i].x-2*enemy.x)<1e-8);
    assert.ok(Math.abs(a[1][i].n-a[2][i].n)<1e-8);
  }
  assert.equal(pursuitTracks({...obs,waterGap:p=>p.n>=14.5?0:1},enemy,40),null);
});
test('the last ship may be pursued on an open mirror, with live safety checks and no firing authority',()=>{
  const {chaseCorridor}=require('../wows_autopilot/engagement_course');
  const {obs,model,decision,enemy}=point();
  Object.assign(enemy,{x:0,n:14,motionEstimate:{eastKmPerSecond:0,northKmPerSecond:-.025,speedIsMeasured:true}});
  obs.own.h=0;obs.engagementLine.account={notConfirmedSunk:1,currentlyVisible:1};obs.waterGap=()=>2;
  obs.lineOfFire={flightSeconds:()=>6,mainClear:p=>p.x<.5,secondaryClear:p=>p.x<.5};
  const director=new BattleDirector(model,{widthKm:50,heightKm:50,obstacles:[]});
  const goal={x:1,n:8};
  const router={field:{capsule:s=>s.map(()=>2)},clearance:()=>1,trackingKm:.061,manoeuvreKm:.34};
  decision.combo={target:'A',mode:'heading',heading:34,gear:4,side:-1};
  const run=(patch={})=>chaseCorridor({...obs,...patch},decision,director,router,goal);
  const pick=run();
  assert.ok(pick&&pick.heading>270&&pick.side===1);
  assert.equal(pick.target,'A');
  assert.equal(decision.strategy.engagementCourse.weaponReleaseAuthorized,false);
  for(const patch of [{engagementLine:{...obs.engagementLine,account:{notConfirmedSunk:2,currentlyVisible:1}}},
     {enemies:[enemy,ship(-6,2,'B','Battleship')]},{impacts:new Map([[7,[{}]]])},
     {torpedoCourse:{blocking:true}},{grounded:true},{secondaryRangeKnown:false},{torpedoViewTarget:'X'}]){
    assert.equal(run(patch),null);
  }
  assert.equal(run({lineOfFire:{...obs.lineOfFire,mainClear:()=>true,secondaryClear:()=>true}}),null);
  router.field.capsule=points=>points.map(()=>-.5);
  assert.equal(run(),null);
});
