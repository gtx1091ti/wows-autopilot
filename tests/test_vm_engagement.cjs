'use strict';
const test=require('node:test'), assert=require('node:assert/strict');
const {BattleDirector,destroyerScreen}=require('../wows_autopilot/battle_director.js');
const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
const {rankTargets,chooseFocus}=require('../wows_autopilot/target_priority.js');
const {bindProfile}=require('../wows_autopilot/decision_foundation.js');
const own={x:0,n:-8,h:0,speed:20};
const ship=id=>({id,x:0,n:0,h:180,speed:15,visible:true,active:true,kind:'Battleship',hpAbsolute:40000,hp:80,
  profile:{range:20,main:1,brawl:.5,closeRange:6,binding:{kind:'Battleship',baseHealth:50000}}});
const director=()=>new BattleDirector({},{widthKm:42,heightKm:42,obstacles:[]},{planner:{}});
test('same-side alternatives replace a subject only after its viable courses run out',()=>{
  const {compareSameFlank}=require('../wows_autopilot/sustained_tactics.js');
  const course=(target,score,earlyBeamSeconds)=>({combo:{target},score,earlyBeamSeconds,
    firstUseful:2,targetSecondarySeconds:0,collision:0,torpedoHits:0,
    maxDualBeamRun:0,closeTorpedoExposureSeconds:0,terminalThreatRisk:1});
  const risky=course('A',5,6),safe=course('A',2,0),other=course('B',6,0);
  assert.equal(compareSameFlank([risky,safe,other],'A').selected,'A');
  assert.equal(compareSameFlank([risky,other],'A').selected,'B');
  assert.equal(compareSameFlank([risky,{...other,collision:1}],'A').selected,'A');
  assert.equal(compareSameFlank([risky,{...other,terminalThreatRisk:30}],'A').selected,'A');
  assert.equal(compareSameFlank([{...safe,firstUseful:null},other],'A').selected,'B');
});
test('temporary waypoints record passage without ending the collision rollout early',()=>{
  const d=director();
  d.planner.advance=state=>({...state,n:state.n+.05});
  const obs={own,applied:{gear:4,rudder:0},enemies:[]};
  const course={mode:'heading',heading:0,gear:4,side:1};
  const point={x:0,n:-7.2};
  const path=d.navigationRollout(obs,course,point,point);
  assert(path.passedAt>0&&path.passedAt<16);
  assert(path.terminalPosition.n>point.n+.5);
  assert.equal(d.navigationRollout(obs,course,point).passedAt,null);
  assert.equal(d.navigationRollout(obs,course,point,{x:1,n:-7.2}).passedAt,null);
});
test('wide same-side contacts never trigger the two-flank focus or speed override',()=>{
  const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
  const planner=new SustainedPlanner(require('../output/board-planner-input.json').model);
  for(const side of [-1,1]){
    const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[]},{widthKm:48,heightKm:48});
    const a={...ship('A'),x:side,n:0},b={...ship('B'),x:side*7,n:-8};
    const obs={own,enemies:[a,b],engagementLine:{}};
    const estimates=new Map([
      ['A',{id:'A',rangeKm:8.06,ownRelativeBearingDeg:side*7,enemyBowAngleDeg:145}],
      ['B',{id:'B',rangeKm:7,ownRelativeBearingDeg:side*90,enemyBowAngleDeg:1}]
    ]);
    assert.equal(line.crossfireFocus(obs,[a,b],a,estimates),null);
    assert.equal(planner.crossfireCourse(obs),null);
  }
});
test('a newly visible head-on battleship changes the relationship before it becomes nearest',()=>{
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[]},{widthKm:48,heightKm:48});
  const a={...ship('K'),x:5.4,n:-1.8},b={...ship('H'),x:-5,n:-.5};
  const obs={own,enemies:[a,b]};
  const estimates=new Map([
    ['K',{id:'K',rangeKm:8.24,ownRelativeBearingDeg:41,enemyBowAngleDeg:80,closingKmPerSecond:.01}],
    ['H',{id:'H',rangeKm:9.04,ownRelativeBearingDeg:-33,enemyBowAngleDeg:1,closingKmPerSecond:.1}]
  ]);
  b.visible=false;
  assert.equal(line.crossfireFocus(obs,[a],a,estimates),null);
  b.visible=true;
  assert.equal(line.crossfireFocus(obs,[a,b],a,estimates).id,'H');
  assert.equal(line.crossfireFocus(obs,[a,b],b,estimates).id,'H');
  assert.equal(line.crossfireFocus(obs,[a,b],a,estimates).id,'K');
});
test('crossfire evaluation is independent of focus and ends with the split approach',()=>{
  const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
  const planner=new SustainedPlanner(require('../output/board-planner-input.json').model);
  const obs={own:{...own,x:0,n:0,h:0},engagementLine:{},applied:{gear:4},
    enemies:[{...ship('L'),x:-5,n:5},{...ship('R'),x:5,n:5}]};
  const approach=planner.crossfireCourse(obs);
  assert.equal(approach.heading,0);
  const receding=obs.enemies.map(e=>({...e,battleshipTrend:{trend:'declining',rangeKm:7,projectedRangeKm:8}}));
  assert.equal(planner.crossfireCourse({...obs,enemies:receding}),null);
  for(const id of ['L','R']){
    const decision={...obs,crossfireCourse:approach,lineSearch:{chosen:id,alternate:id==='L'?'R':'L'}};
    const choices=planner.candidates(decision,{});
    for(const [target,side] of [['L',-1],['R',1]]){
      assert(choices.some(c=>c.target===target&&c.side===side&&c.mode==='heading'&&c.heading===0&&c.gear===0));
    }
  }
  obs.enemies[0].active=false;
  assert.equal(planner.crossfireCourse(obs),null);
});
test('Canada frame 359: compare reachable progress and protect an imminent finish',()=>{
  const common={shootable:true,healthKnown:true,tier:0};
  const bb={...common,id:'B',kind:'Battleship',rangeKm:9.38,hp:50601,salvosToKill:6,value:1.1853};
  const cruiser={...common,id:'C',kind:'Cruiser',rangeKm:7.99,hp:36246,salvosToKill:8,value:.5911};
  const yields=[{id:'B',main:9507,secondary:0,firstImpactSeconds:22.16},
    {id:'C',main:4400,secondary:4658,firstImpactSeconds:21.12}];
  const choose=id=>chooseFocus([bb,cruiser],id,20,0,{yields,secondaryRangeKm:12.5});
  assert.equal(choose('B').focus,'C');
  assert.equal(choose('C').focus,'C');
  yields[1].terrainBlocked=true;
  assert.equal(choose('B').focus,'B');
  yields[1].terrainBlocked=false;
  bb.salvosToKill=1;
  assert.equal(choose('B').focus,'B');
});
test('two-base defense follows the home end, suppresses stale detours and expires after loss',()=>{
  for(const sign of [-1,1]){
    const spawn={...own,x:12,n:15*sign},home={x:0,n:8*sign},away={x:0,n:-8*sign};
    const line=new EngagementLine({spawn,teamOrigin:spawn,objectives:[away,home]},
      {widthKm:42,heightKm:42});
    const bases=[{...away,enemy:true},{...home,enemy:false}];
    const obs={own:spawn,enemies:[],now:1,executionFeedback:{basePressure:bases},bank:[]};
    const review=()=>line.review(obs,new Set(),(_,point)=>point);
    assert.equal(review().homeDefense,null);
    obs.enemies=['A','B'].map(id=>({...ship(id),n:sign*3,h:sign>0?0:180}));
    obs.now=2;
    assert.deepEqual(review().destination.point,home);
    obs.enemies=[];obs.now=10;
    assert.equal(review().goal,'return_to_home_base');
    obs.now=15;
    assert.equal(review().homeDefense,null);
    bases[1].enemy=true;obs.now=16;
    assert.equal(review().homeDefense.reason,'enemy_capturing');
  }
});
test('North 809–811: do not erase the last defender when the roster leads the cap by one sample',()=>{
  for(const sign of [-1,1]){
    const spawn={...own,x:12,n:15*sign},home={x:0,n:8*sign},away={x:0,n:-8*sign};
    const foe={...ship('opponent'),n:home.n},other={...ship('next'),n:home.n};
    function play({gone=true,contest=false,still=false,missing=false,late=false,near=[]}={}){
      const l=new EngagementLine({spawn,teamOrigin:spawn,objectives:[away,home]},{widthKm:42,heightKm:42});
      const base={...home,enemy:true,contested:false};
      const obs={own:spawn,now:1,executionFeedback:{basePressure:[away,base]}};
      assert.ok(l.reviewHome(obs,[foe])?.returning);
      if(gone)l.sunk.add(foe.id);
      obs.now=1.5;
      assert.ok(l.reviewHome(obs,[])?.returning);
      obs.now=late?4:2;
      if(missing)delete base.enemy;
      else base.enemy=still;
      base.contested=contest;
      return l.reviewHome(obs,near);
    }
    assert.equal(play(),null);
    for(const u of [{gone:false},{contest:true},{missing:true},{still:true},{late:true},{near:[other]}])
      assert.ok(play(u)?.returning);
  }
});
test('transit keeps the selected flank as the bow swings past a waypoint',()=>{
  const d=director();d.hasMadeWay=true;
  for(const side of [-1,1]){
    const decision={combo:{target:null,side,heading:283},strategy:{}};
    d.watchSector({own:{...own,h:187},enemies:[],now:1},decision,{point:{x:1,n:0}},null);
    assert.equal(decision.strategy.watchBearing.heading,187+side*35);
  }
});
test('transit follows hull yaw through north without jumping as the destination crosses abeam',()=>{
  const d=director();d.hasMadeWay=true;
  function heading(now,h,point){
    const decision={combo:{target:null,side:1,heading:30},strategy:{}};
    d.watchSector({own:{x:0,n:0,h},enemies:[],now},decision,{point},point);
    return decision.strategy.watchBearing.heading;
  }
  assert.equal(heading(0,358,{x:1,n:.1}),73);
  assert.equal(heading(.5,2,{x:1,n:-.2}),77);
  assert.equal(heading(1,5,{x:0,n:1}),75);
  assert.equal(heading(4,5,{x:0,n:1}),40);
});
test('a blocked finishing subject cannot return via sighting grace or ranking',()=>{
  const a={...ship('A'),hpAbsolute:10},b=ship('B');
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:['A','B']},{widthKm:42,heightKm:42});
  const obs={enemies:[a,b],own,now:5,mainRangeKm:18,secondaryRangeKm:12,bank:[{reloadSeconds:27}],commitment:{target:'A'},
    contactAssessments:[{id:'A',damage:{mainFirstImpactSeconds:2,nominalMainSalvoDamage:16000}}]};
  const review=()=>line.review(obs,new Set(),(_s,p)=>p);
  assert.equal(review().finishingTarget.id,'A');
  obs.now++;obs.blockedFireIds=new Set(['A']);
  const next=review();
  assert.equal(next.engagementSubject,'B');
  assert.equal(next.finishingTarget,null);
  assert.deepEqual(next.fireCandidates,['B']);
  assert.deepEqual(next.targetPriority.ranking.map(r=>r.id),['B']);
  obs.now++;obs.lineOfFire={mainClear:()=>false};
  const none=review();
  assert.equal(none.engagementSubject,null);
  assert.equal(none.destination.goal,'establish_firing_position');
  assert.deepEqual(none.fireCandidates,[]);
  assert.deepEqual(rankTargets(own,[a,b],{blocked:()=>true}),[]);
  obs.now++;obs.lineOfFire={mainClear:()=>true};obs.blockedFireIds.clear();
  assert.deepEqual(review().fireCandidates,['A','B']);
});
test('last position changes side and yaw, but never the fire target',()=>{
  const d=director(),decision={combo:{target:null,side:1},strategy:{}};
  const e={...ship('E'),x:-7,n:-8,visible:false,lastSeenAge:12,uncertainty:1};
  d.watchSector({own,enemies:[e]},decision,{sourceTarget:'E'},{x:0,n:0});
  assert.equal(decision.combo.side,-1);assert.equal(decision.combo.target,null);
  assert.equal(decision.strategy.watchBearing.heading,270);
  d.searchedContacts.set('E',true);
  d.watchSector({own,enemies:[e]},decision,{sourceTarget:'E'},{x:0,n:0});
  assert.equal(decision.strategy.watchBearing.source,'route');
});
test('variant range covers recorded destroyers; memory expires, dead and distant ships are excluded',()=>{
  const catalog=require('../output/live-expanded-ship-catalog.json');
  const policy={source:'test',version:'1',effectiveRangeKm:15,advantageRangeKm:7,closePressure:1,
    speedUpperKnots:50,turnRateUpperDegS:10,accelerationUpperKnotsS:4,torpedoThreatBoundDeclared:true};
  const ownProfile=bindProfile(catalog,4074714928,policy);
  assert.equal(ownProfile.torpedoRangeKm,13.5);
  for(const name of ['PGSD207_Z_31','PWSD107_Skane']){
    const facts=Object.values(catalog.ships).find(s=>s.name===name);
    const profile=bindProfile(catalog,facts.parameter_id,policy);
    assert(Math.abs(profile.torpedoRangeKm-(name.includes("Skane")?12:10))<.02);
    const e={...ship(name),kind:'Destroyer',profile};
    const check=patch=>destroyerScreen({own,enemies:[{...e,...patch}]}).length;
    assert.equal(check({}),1);
    assert.equal(check({visible:false,lastSeenAge:19}),1);
    assert.equal(check({visible:false,lastSeenAge:46}),0);
    assert.equal(check({active:false}),0);
    assert.equal(check({n:5}),0);
  }
});
test('avoid a straight slow course near a destroyer; do not undo obstacle recovery or observed evasion',()=>{
  const d=director(),obs={own,now:14,destroyerScreen:[{id:'DD'}]};
  const decision=()=>({combo:{mode:'heading',heading:0,side:1,gear:0,target:'B'},strategy:{}});
  d.navigationRollout=(_obs,c)=>({combo:c,terminalHeading:c.heading,minClear:2,bbExposure:0,maxDualRun:0,remaining:5});
  const active=decision();d.retainMobility(obs,active,{});
  assert.equal(active.combo.gear,4);assert.notEqual(active.combo.heading,0);assert.equal(active.combo.target,'B');
  const again=decision();d.retainMobility({...obs,now:15},again,{});
  assert.deepEqual(again.combo,active.combo);
  for(const patch of [{grounded:true},{torpedoes:[{}]},{unresolvedTorpedoCount:1}]){
    const safe=decision();d.retainMobility({...obs,...patch},safe,{});
    assert.equal(safe.combo.gear,0);
  }
  const stop=decision();d.navigationRollout=()=>({minClear:.1,terminalHeading:0});
  d.retainMobility(obs,stop,{});assert.equal(stop.combo.gear,0);
});
test('transit measures actual hull crossings once instead of counting every near miss',()=>{
  const d=director();d.planner.advance=s=>({...s});
  const count=n=>d.navigationRollout({own,applied:{},enemies:[],torpedoes:[{x:-1,n,h:90,speed:60}]},
    {mode:'heading',heading:0,gear:0},{x:1,n:0}).torpedoRisk;
  assert.equal(count(-8),1);
  assert.equal(count(-7.76),1); // 240 m forward is still on the 282 m half-length hull
  assert.equal(count(-7.68),0);
});

test('Canada: predicted obstruction is independent of the other contacts',()=>{
  const review=director().firingLineReview,a=ship('A'),b=ship('B');
  const line={arc:(_,point)=>({clear:point.x!==1,source:'test_geometry'})};
  const predict=e=>({positionAt:()=>({x:e===a?1:0,n:0})});
  review.update(1,own,[a,b],line,16,predict);
  assert(review.blocked('A'));
  assert(!review.blocked('B'));
  review.update(2,own,[a],line,16,predict);
  assert(review.blocked('A'));
  assert(!review.current.has('B'));
  review.update(3,own,[a],{arc:()=>({clear:true})});
  assert(!review.blocked('A'));
});
test('Faroe: unanswered opening commands do not divert to a recovery waypoint at the map edge',()=>{
  const spawn={x:-1.1,n:-20.6,h:45,speed:0};
  const objectives=[{x:-9.9,n:9.9,label:'A'},{x:0,n:0,label:'B'},{x:9.9,n:-9.9,label:'C'}];
  const line=new EngagementLine({spawn,teamOrigin:{x:-10,n:-10},objectives,enemyRoster:['x']},{widthKm:48,heightKm:48});
  const planned={x:9.07,n:-18.576},edge={x:5.4375,n:-22.3125};
  const check=(now,waiting)=>line.review({now,enemies:[],own:spawn,applied:{gear:waiting?0:1},bank:[{reloadSeconds:27}],
    commitment:{gear:4,mode:'heading',target:null,side:1},awaitingDeparture:waiting},new Set(),()=>planned,()=>edge);
  for(const clock of [0,27.4,36,80]){
    const result=check(clock,true);
    assert.equal(result.label,'C');assert.deepEqual(result.destination.point,planned);
    assert.equal(result.progress.recovery,null);
    assert.equal(result.progress.lastEvidence,'awaiting_first_helm_response');
  }
  assert.equal(check(81,false).progress.stalled,false);
  assert.equal(check(107,false).progress.recovery,null);
  assert.deepEqual(check(109,false).progress.recovery.point,edge);
});

test('Sleeping Giant: the next opening pretrains the wide view, without issuing a target or helm',()=>{
  const d=director();d.hasMadeWay=true;
  const approach={point:{x:2,n:1},goal:'move_to_clear_firing_position',sourceTarget:'A'};
  const s={own:{x:0,n:-8,h:236},enemies:[ship('A')],now:10};
  const combo={mode:'heading',heading:270,gear:3,side:1,target:null};
  const decision={combo:{...combo},strategy:{}};
  d.openingFirePosition={target:'A',openingBearing:205,arrivalSeconds:18,projectedClear:true};
  d.watchSector(s,decision,approach,approach.point);
  assert.deepEqual(decision.combo,combo);
  assert.equal(decision.strategy.watchBearing.source,'opening_sector');
  assert.equal(decision.strategy.watchBearing.contactId,null);
  assert.equal(decision.strategy.watchBearing.heading,205);
  d.openingFirePosition.openingBearing=230;
  d.watchSector({...s,now:10.5},decision,approach,approach.point);
  assert.equal(decision.strategy.watchBearing.heading,210);
  d.watchSector({...s,now:11,torpedoes:[{}]},decision,approach,approach.point);
  assert.notEqual(decision.strategy.watchBearing.source,'opening_sector');
  d.openingFirePosition.projectedClear=false;
  d.watchSector({...s,now:12},decision,approach,approach.point);
  assert.notEqual(decision.strategy.watchBearing.source,'opening_sector');
});

test('Faroe: brief obstruction or target loss keeps the camera off the detour',()=>{
  const d=director();d.hasMadeWay=true;
  const decision={combo:{target:null,side:1},strategy:{}};
  const origin={x:0,n:0,h:61},aft={x:.1,n:-1};
  d.lastContactSector={at:435,heading:9};
  for(const now of [437,442,446]){
    d.watchSector({own:origin,enemies:[],now},decision,{point:aft},aft);
    assert.equal(decision.strategy.watchBearing.heading,9);
    assert.equal(decision.strategy.watchBearing.source,'recent_sector');
    assert.equal(decision.strategy.watchBearing.contactId,null);
  }
  d.watchSector({own:origin,enemies:[],now:451},decision,{point:aft},aft);
  assert.equal(decision.strategy.watchBearing.heading,61);
  assert.equal(decision.combo.target,null);
});
