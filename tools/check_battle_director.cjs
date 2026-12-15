/* Causal lifecycle and public-map navigation tests. No native input. */
const fs=require('node:fs'),assert=require('node:assert/strict');
const {BattleDirector,routeTo,segmentClear,clearance}=require('../wows_autopilot/battle_director.js');
const {seedBank,bearing,signed}=require('../wows_autopilot/sustained_tactics.js');
const {create}=require('../wows_autopilot/board_planner.js');
const {run}=require('./rehearse_full_battle.cjs');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const clone=x=>structuredClone(x),checks=[],evidence=[];
function check(name,fn){try{fn();checks.push({name,passed:true});}catch(error){checks.push({name,passed:false,error:error.message});}}
function map(changes={}){return {id:'synthetic-director-check',widthKm:40,heightKm:30,obstacles:[],searchWaypoints:[{x:0,n:8},{x:12,n:8},{x:12,n:-8}],...changes};}
function enemy(id='A',changes={}){return {id,kind:'Battleship',parameterId:4276041424,x:0,n:8,h:180,speed:20,yaw:0,
  active:true,visible:true,hp:100,hpAbsolute:97200,health:97200,maxHealth:97200,
  profile:{main:1,brawl:.5,closeRange:9,range:20,maxSpeed:34,maxTurn:2,maxAcceleration:1.2,
    torpedoCapable:false,binding:{kind:'Battleship',baseHealth:97200}},...changes};}
function observation(changes={}){
  const own=create(model).initial({id:'own',x:0,n:-8,h:0,speed:20});
  return {now:0,own,bank:seedBank(model,40),applied:{gear:own.gear,rudder:0},enemies:[],commitment:null,
    healthFraction:1,duelStrength:1,mainRangeKm:16,mainAmmo:'AP',battleStatus:'active',...changes};
}
function desiredHeading(d,obs){const target=obs.enemies.find(e=>e.id===d.combo.target);
  return d.combo.mode==='track'&&target?bearing(obs.own,target)-d.combo.side*d.combo.angle:d.combo.heading;}

check('relative range and exposure must corroborate a retreat before pressing forward',()=>{
  const director=new BattleDirector(model,map()),obs=observation();
  obs.own.speed=12;
  const bb=enemy('B',{n:10,h:0,speed:30});obs.enemies=[bb];
  assert.equal(director.reviewBattleshipTrend(obs)[0].trend,'steady');
  obs.now=6;bb.n+=.5;
  const trend=director.reviewBattleshipTrend(obs)[0];
  assert.equal(trend.trend,'declining');assert(trend.projectedRangeKm>trend.rangeKm);
  obs.now=12;bb.h=180;bb.n-=1;
  assert.equal(director.reviewBattleshipTrend(obs)[0].trend,'rising');
});
check('asymmetric close combat prefers full-ahead oblique attack outside eight km',()=>{
  for(const healthFraction of [1,.25]){
    const director=new BattleDirector(model,map()),target=enemy('A',{x:6,n:0,h:180,speed:0});
    const obs=observation({enemies:[target],healthFraction,trainedTarget:'A'});
    const d={combo:{target:'A',side:1,mode:'track',angle:38,gear:0},
      strategy:{mode:healthFraction<.4?'survival_first':'prevent_intervention',
        engagementLine:{phase:'battle',principalTargetId:'A',engagementSubject:'A'},
        battleshipTrends:director.reviewBattleshipTrend(obs)}};
    director.preserveMobileFire(obs,d,{x:6,n:0});
    assert.equal(d.combo.gear,4);assert.equal(d.combo.mode,'track');
    assert(d.combo.angle>=30&&d.combo.angle<=40);
    assert.equal(d.strategy.mobileFireReview.reason,'close_to_effective_brawling_range');
  }
});
check('low health retains speed at an oblique angle to a close battleship',()=>{
  const director=new BattleDirector(model,map()),bb=enemy('B',{x:-5,n:0,h:50,speed:0});
  const obs=observation({enemies:[bb],healthFraction:.22,trainedTarget:'B'}),side=-1;
  const d={combo:{target:'B',gear:0,side,mode:'heading',heading:obs.own.h},
    strategy:{mode:'survival_first',engagementLine:{phase:'battle',principalTargetId:'B'},
      battleshipTrends:director.reviewBattleshipTrend(obs)}};
  director.preserveMobileFire(obs,d,{x:0,n:4});
  assert.equal(d.combo.gear,4);
  assert(Math.abs(Math.abs(signed(bearing(obs.own,bb)-d.combo.heading))-35)<.001);
});
check('mobility adjustment preserves the chosen new side while turning toward a second battleship',()=>{
  const director=new BattleDirector(model,map()),target=enemy('V',{x:-.835,n:-5.94,speed:0}),
    other=enemy('N',{x:.975,n:-7.94,speed:0});
  const obs=observation({own:create(model).initial({x:0,n:0,h:215,speed:23}),
    enemies:[target,other],healthFraction:.22,trainedTarget:'V'});
  const d={combo:{target:'V',side:1,mode:'track',angle:38,gear:4},strategy:{mode:'survival_first',
    engagementLine:{phase:'battle',principalTargetId:'V',engagementSubject:'V'},battleshipTrends:director.reviewBattleshipTrend(obs)}};
  director.preserveMobileFire(obs,d,{x:target.x,n:target.n});
  assert.equal(d.combo.target,'V');assert.equal(d.combo.side,1);assert.equal(d.combo.gear,4);
});
check('existing shoreline overlap keeps one backing direction until maneuvering clearance is restored',()=>{
  const m=map({obstacles:[{x:0,n:0,radiusKm:.9}]}),director=new BattleDirector(model,m);
  director.lastClearPosition={x:2.5,n:0};
  let own=create(model).initial({x:.75,n:0,h:270,speed:0}),applied={gear:0,rudder:0};
  const gears=[];let intent=null;
  for(let i=0;i<200&&clearance(own,m)<=1.3;i++){
    const obs=observation({own,applied,now:i*.5,enemies:[]});
    const d={combo:{target:null,side:1,mode:'heading',heading:270,gear:0},strategy:{phase:'transit'}};
    director.protectNavigation(obs,d,{x:-5,n:0},{force:true});
    assert(d.strategy.navigationGuard.sustainedRecovery);
    if(intent)assert.deepEqual(director.clearanceRecoveryIntent,intent);
    intent=clone(director.clearanceRecoveryIntent);gears.push(d.combo.gear);
    own=director.planner.advance(own,applied,[],d.combo,.5,director.planner.motion,i*.5);
  }
  assert(gears.length>10);assert(gears.every(g=>g===-1));assert(clearance(own,m)>1.3);
  evidence.push({name:'persistent-backing-recovery',steps:gears.length,finalClearanceKm:clearance(own,m),intent});
});
check('no visible enemies searches a public sector rather than declaring completion',()=>{
  const m=map(),d=new BattleDirector(model,m).decide(observation());
  assert.equal(d.strategy.phase,'transit');assert.notEqual(d.strategy.mode,'battle_complete');
  assert(m.searchWaypoints.some(p=>p.x===d.strategy.navigation.destination.x&&p.n===d.strategy.navigation.destination.n));assert.equal(d.combo.target,null);
});
check('only explicit environment terminal status ends the battle',()=>{
  for(const status of ['victory','defeat']){
    const d=new BattleDirector(model,map()).decide(observation({battleStatus:status,enemies:[enemy()]}));
    assert.equal(d.strategy.mode,'battle_complete');assert.equal(d.strategy.terminalEvidence,status);
    assert.equal(d.combo.target,null);assert.equal(d.combo.gear,0);
  }
  const d=new BattleDirector(model,map()).decide(observation({enemies:[enemy('dead',{active:false,health:0,hpAbsolute:0})]}));
  assert.notEqual(d.strategy.mode,'battle_complete');
});
check('confirmed inactive old opponent is released and next known engagement is selected',()=>{
  const obs=observation({own:create(model).initial({x:0,n:0,h:0,speed:20}),
    enemies:[enemy('A',{active:false,health:0,hpAbsolute:0}),enemy('B',{x:3,n:18,speed:0})],
    commitment:{target:'A',side:1,mode:'track',angle:38,gear:3}});
  const d=new BattleDirector(model,map()).decide(obs);
  assert.notEqual(d.combo.target,'A');assert.equal(d.strategy.navigation.sourceTarget,'B');
});
check('distant flank sightings keep the opening line and yield to a local contact',()=>{
  const director=new BattleDirector(model,map({searchWaypoints:[{x:0,n:7}]}));
  const far=enemy('other-flank',{x:16,n:14});
  const obs=observation({own:create(model).initial({x:-6,n:-8,h:0,speed:20}),enemies:[far]});
  obs.mainRangeKm=19.8;
  assert.equal(director.selectDestination(obs).goal,'approach_opening_contact_line');
  const near=enemy('local',{x:-3,n:-1});obs.enemies.push(near);
  obs.commitment={target:far.id,side:1,mode:'track',angle:38,gear:4};
  assert.equal(director.selectDestination(obs).sourceTarget,near.id);
  const decision=director.decide(obs);assert.equal(decision.combo.target,near.id);
});
check('strategy owns the lane until the local opponent is removed, including during loss of vision',()=>{
  const m=map(),director=new BattleDirector(model,m);
  const own=create(model).initial({x:-9,n:-9,h:0,speed:24});
  const lineLayout={spawn:own,teamOrigin:{x:0,n:-9},objectives:[{x:-10,n:0,label:'A'},{x:0,n:0,label:'B'},{x:10,n:0,label:'C'}]};
  const local=enemy('local',{x:-9,n:4}),other=enemy('adjacent',{x:0,n:-4,h:90,health:500,hpAbsolute:500});
  const directorObs=observation({own,lineLayout,enemies:[local,other],mainRangeKm:19.8});
  const first=director.decide(directorObs);assert.equal(first.strategy.engagementLine.label,'A');
  // feedback §18 (WP12 target-first) + §29.2 nearest band: a ship of another line threatening us inside main range
  // is a legitimate fire candidate and the target priority decides; 'adjacent' (10.3 km) outranks 'local' (13 km).
  // The lane (label) is still owned by strategy until the local opponent is confirmed removed.
  assert.equal(first.combo.target,'adjacent');assert.deepEqual([...first.strategy.engagementLine.allowedTargetIds].sort(),['adjacent','local']);
  const lost=director.decide({...directorObs,now:1,enemies:[{...local,visible:false,lastSeenAge:1},other],commitment:first.combo});
  assert.equal(lost.strategy.engagementLine.label,'A');assert.equal(lost.combo.target,'adjacent');
  const next=director.decide({...directorObs,now:2,enemies:[other],confirmedRemovedIds:['local'],commitment:lost.combo});
  assert.equal(next.strategy.engagementLine.label,'B');assert.equal(next.strategy.engagementLine.transfer.reason,'local_opponents_confirmed_removed');
  assert.equal(next.combo.target,'adjacent');
});
check('an empty two-base flank advances along its own map-scaled lane before transferring',()=>{
  const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
  for(const size of [24,48]){
    const spawn={x:-.27*size,n:-.36*size},goals=[{x:0,n:-size*.3,label:'1'},{x:0,n:size*.3,label:'2'}];
    const line=new EngagementLine({spawn,teamOrigin:{x:0,n:-size*.3},objectives:goals},{widthKm:size,heightKm:size});
    const cross=enemy('other',{x:.24*size,n:-.2*size,speed:0});
    // h/speed: feedback §18 WP12 ranks targets with engagement_damage, which needs a full own pose (real obs always has it).
    const obs={own:{...spawn,h:0,speed:0},mainRangeKm:19.8,enemies:[cross]};
    // feedback §18 (WP12): an other-line ship that can shoot us from inside our main range is a legitimate target,
    // so on the 24 km map (cross at 12.8 km, its range 20 km) the flank is no longer "empty".
    const inReach=Math.hypot(cross.x-spawn.x,cross.n-spawn.n)<=obs.mainRangeKm;
    const threatening=line.review(obs,new Set());
    if(inReach){assert.equal(threatening.goal,'engage_current_line');assert.deepEqual(threatening.fireCandidates,['other']);}
    // The opening course remains committed, but a clear opportunity still gets a target.
    const quiet=new EngagementLine({spawn,teamOrigin:{x:0,n:-size*.3},objectives:goals},{widthKm:size,heightKm:size});
    const quietObs={...obs,enemies:[{...cross,profile:{...cross.profile,range:8}}]};
    const first=quiet.review(quietObs,new Set());assert.equal(first.goal,'advance_current_line');
    assert.deepEqual(first.fireCandidates,inReach?['other']:[]);
    assert.equal(first.destination.sourceTarget,null);
    const arrived=quiet.review({...quietObs,own:{...first.anchor,h:0,speed:0}},new Set());assert.equal(arrived.transfer.reason,'local_contact_line_searched');
  }
});
check('finish the current low-health opponent before a higher raw damage target, then transfer on removal or lost access',()=>{
  const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
  // h/speed: §18 WP12 ranking needs a full pose
  const own={x:0,n:-8,h:0,speed:0},a=enemy('A',{x:0,n:-2,hpAbsolute:7000}),b=enemy('B',{x:1,n:1});
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:['A','B']},map());
  const assessment=(id,hp,main,secondary)=>({id,damage:{targetHealth:hp,nominalMainSalvoDamage:main,
    nominalSecondaryDps:secondary,mainFirstImpactSeconds:5},processingTime:{nominal:120}});
  const obs={now:0,own,enemies:[a,b],mainRangeKm:19.8,secondaryRangeKm:12.5,bank:[{reloadSeconds:27}],
    commitment:{target:'A',side:-1,mode:'track',angle:38,gear:4},
    contactAssessments:[assessment('A',7000,2000,100),assessment('B',97200,12000,200)]};
  const chosen=line.review(obs,new Set());assert.equal(chosen.engagementSubject,'A');assert.equal(chosen.finishingTarget.id,'A');
  const turning=line.review({...obs,now:1,contactAssessments:[assessment('A',7000,0,0),assessment('B',97200,12000,200)]},new Set());
  assert.equal(turning.engagementSubject,'A','Temporary arc loss during a turn must not abandon the finishing objective.');
  // feedback §27.1-3 / §29.2 (user target doctrine): A at 16 km is still inside main range and a one-salvo kill, so it
  // remains the subject even with no current arc (the target is posture-independent, §18). Finishing itself ends.
  const outOfArc=line.review({...obs,now:2,enemies:[{...a,n:8},b],contactAssessments:[assessment('A',7000,0,0),assessment('B',97200,12000,200)]},new Set());
  assert.equal(outOfArc.engagementSubject,'A');assert.equal(outOfArc.finishingTarget,null);
  // A visible opponent beyond range is known to be unavailable. The four
  // second grace protects missing observations only, never a known obstruction.
  const lostObs={...obs,enemies:[{...a,n:13},b],contactAssessments:[assessment('A',7000,0,0),assessment('B',97200,12000,200)]};
  assert.equal(line.review({...obs,now:2.5,enemies:[{...a,visible:false},b]},new Set()).engagementSubject,'A');
  assert.equal(line.review({...lostObs,now:3},new Set()).engagementSubject,'B');
  const unavailable=line.review({...lostObs,now:8},new Set());
  assert.equal(unavailable.engagementSubject,'B');
  const removed=line.review({...obs,now:9,enemies:[{...a,active:false},b],confirmedRemovedIds:['A']},new Set());
  assert.equal(removed.engagementSubject,'B');assert.equal(removed.finishingTarget,null);
});
check('a protected current bow never prunes the opposite firing side for the same strategic subject',()=>{
  const director=new BattleDirector(model,map()),obs=observation({enemies:[enemy('A')],
    commitment:{target:'A',side:-1,mode:'heading',heading:0,gear:4},
    lineSearch:{chosen:'A',quiet:false,urgent:false,canHoldSide:true}});
  const candidates=director.planner.candidates(obs,{mode:'sustain_duel'});
  assert(candidates.some(c=>c.target==='A'&&c.side===1&&c.mode==='track'&&c.angle===38));
  assert(candidates.some(c=>c.target==='A'&&c.side===-1&&c.mode==='track'&&c.angle===38));
});
check('changing poses alone never advances a stalled engagement; a verified shot restores the attack',()=>{
  const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
  const own={x:-9,n:-8,h:0,speed:0},target=enemy('A',{x:-9,n:2}),roster=['A','B','C'];  // h/speed: §18 WP12 ranking needs a full pose
  const line=new EngagementLine({spawn:own,teamOrigin:{x:0,n:-8},objectives:[],enemyRoster:roster},map());
  const base={own,mainRangeKm:19.8,enemies:[target],bank:[{reloadSeconds:20}],now:0};
  const checkAt=(t,extra={})=>line.review({...base,now:t,commitment:{target:'A',side:t%2?1:-1,mode:'track'},...extra},
    new Set(),null,()=>({x:-11,n:-4}));
  const first=checkAt(0);assert.equal(first.phase,'battle');assert.equal(first.account.neverObserved,2);
  checkAt(1);checkAt(2);checkAt(3);
  const stuck=checkAt(32);assert.equal(stuck.task,'establish_firing_position');assert.equal(stuck.progress.recovery.reason,'repeated_choices_without_progress');
  assert.equal(stuck.account.notConfirmedSunk,3);assert.deepEqual(stuck.fireCandidates,['A']);
  const shooting=checkAt(33,{executionFeedback:{mainShot:{target:'A',at:32.9}}});assert.equal(shooting.task,'engage_current_line');
  assert.equal(shooting.progress.lastEvidence,'first_main_shot_pending_outcome');
  const secondary=checkAt(34,{executionFeedback:{secondaryHitAt:33.9}});assert.equal(secondary.progress.lastEvidence,'observed_secondary_hit');
  checkAt(50,{executionFeedback:{mainShot:{target:'A',at:49.9}}});
  const firingWithoutProgress=checkAt(70,{executionFeedback:{mainShot:{target:'A',at:69.9}}});
  assert(firingWithoutProgress.progress.stalled);
  target.hpAbsolute-=1000;
  assert.equal(checkAt(71).progress.lastEvidence,'selected_target_health_reduced');
});
check('a shared approach keeps contact identities and flags a turn-away and subsequent return',()=>{
  const {FlowObserver,flowForecast}=require('../wows_autopilot/battle_flow.js');
  const {enemyForecast}=require('../wows_autopilot/sustained_tactics.js');
  const flow=new FlowObserver(),own={x:0,n:0,h:0,speed:22};
  const contacts=[enemy('A',{x:1,n:16,h:181,speed:24}),enemy('B',{x:2,n:17,h:178,speed:26}),
    enemy('principal',{x:3,n:14,h:178,speed:23})];
  const obs={own,enemies:contacts,now:100,mapBounds:{xmin:-21,xmax:21,nmin:-21,nmax:21}};
  const initial=flow.review(obs,'principal');assert.deepEqual(initial.report.groups[0].members,['A','B']);
  assert.deepEqual(initial.report.individuallyTracked,['principal']);
  const projected=flowForecast(initial,obs,30,1,'hold',enemyForecast).at(-1);
  const a=projected.find(e=>e.id==='A'),b=projected.find(e=>e.id==='B');
  assert(Math.abs(a.x-b.x+1)<1e-9&&Math.abs(a.n-b.n+1)<1e-9);
  contacts[1].h=15;obs.now++;const change=flow.review(obs,'principal');
  assert.equal(change.report.changes[0].to,'withdrawing');assert(change.report.individuallyTracked.includes('B'));
  contacts[1].h=177;obs.now++;assert.equal(flow.review(obs,'principal').report.changes[0].to,'approaching');
});
check('circular-island route contains only clear segments',()=>{
  const m=map({obstacles:[{id:'middle',x:0,n:0,radiusKm:2}]}),start={x:-8,n:0},destination={x:8,n:0};
  const route=routeTo(start,destination,m);assert(route.reachable);assert(route.points.length>1);
  let last=start;for(const point of route.points){assert(segmentClear(last,point,m,1.2));last=point;}
  assert(Math.hypot(last.x-destination.x,last.n-destination.n)<1e-8);
});
check('overlapping island buffers resolve a remembered destination to reachable water near that destination',()=>{
  const archived=JSON.parse(fs.readFileSync('evidence/telemetry/trials/asymmetric-battle-20261206T110517292028Z/asymmetric-bound-plan.json','utf8'));
  const m=archived.public_map,start={x:18.86,n:15.42},destination={x:8.8188343,n:-2.23946};
  assert(clearance(destination,m)<1.2);
  const route=routeTo(start,destination,m);assert(route.reachable);assert(route.projectedDestination);
  let last=start;for(const point of route.points){assert(segmentClear(last,point,m,1.2));last=point;}
  assert(Math.hypot(last.x-destination.x,last.n-destination.n)<4,'Do not repeatedly push the destination back toward spawn.');
  evidence.push({name:'recorded-overlapping-islands',start,destination,route});
});
check('combat posture cannot overwrite a strategic transit or stalled-line reposition',()=>{
  const director=new BattleDirector(model,map()),target=enemy('A',{x:6,n:0,h:180,speed:0});
  const obs=observation({enemies:[target],trainedTarget:'A'});
  for(const reposition of [false,true]){
    const d={combo:{target:'A',side:1,mode:'heading',heading:25,gear:4},
      strategy:{phase:reposition?'combat':'transit',mode:'strategic_transit',
        engagementLine:{phase:'battle',principalTargetId:'A',engagementSubject:'A',
          progress:{recovery:reposition?{point:{x:0,n:8}}:null}}}};
    const prior=clone(d.combo);director.preserveMobileFire(obs,d,{x:0,n:8});assert.deepEqual(d.combo,prior);
  }
});
check('future no-fire forecast does not cancel current fire but live terrain blockage can require reposition',()=>{
  for(const blocked of [false,true]){
    const director=new BattleDirector(model,map());
    const target=enemy('A',{x:0,n:2,h:180,speed:0});
    const obs=observation({enemies:[target],secondaryRangeKm:12.5,
      executionFeedback:{mainShot:{target:'A',at:0}},
      lineLayout:{spawn:{x:0,n:-8},teamOrigin:{x:0,n:-8},objectives:[{x:-10,n:0},{x:0,n:0},{x:10,n:0}],enemyRoster:['A']}});
    director.ballistic={arc:()=>({source:'test_map_boxes',clear:!blocked}),flightSeconds:()=>5};
    director.planner.decide=o=>({combo:{target:'A',side:1,mode:'track',angle:38,gear:4},
      strategy:{mode:'prevent_intervention',phase:'combat',
        engagementLine:{...o.engagementLine,allowedTargetIds:['A'],principalTargetId:'A'}},
      forecast:{firstUseful:null,secondaryRawSeconds:0}});
    const d=director.decide(obs);
    assert.equal(d.strategy.phase,blocked?'transit':'combat');
    assert.equal(d.strategy.mode,blocked?'strategic_transit':'prevent_intervention');
  }
});
check('rectangular maps retain independent east-west and north-south limits',()=>{
  const m=map({widthKm:48,heightKm:24,obstacles:[]});
  assert(clearance({x:20,n:0},m)>0);assert(clearance({x:0,n:13},m)<0);
  const route=routeTo({x:18,n:0},{x:30,n:20},m);assert(route.reachable);
  assert(route.points.at(-1).x<=22.8+1e-8);assert(route.points.at(-1).n<=10.8+1e-8);
});
check('unreachable clearance barrier is reported rather than a fictional path',()=>{
  const m=map({widthKm:20,heightKm:20,obstacles:[-7,0,7].map(n=>({x:0,n,radiusKm:3.6}))});
  const route=routeTo({x:-8,n:0},{x:8,n:0},m);assert.equal(route.reachable,false);assert.deepEqual(route.points,[]);
});
check('navigation contact recovery starts from actual constrained pose without teleporting',()=>{
  const m=map({obstacles:[{x:0,n:0,radiusKm:2}]}),own={x:2.3,n:0},route=routeTo(own,{x:10,n:0},m);
  assert(route.reachable);assert(route.clearanceRecovery);
  assert(segmentClear(own,route.points[0],m,.28));assert(Math.hypot(route.points[0].x-own.x,route.points[0].n-own.n)<=2.5+1e-8);
});
check('reaching a public search sector advances the search cycle',()=>{
  const m=map(),director=new BattleDirector(model,m),obs=observation({own:create(model).initial({x:0,n:8,h:0,speed:0})});
  const selected=director.selectDestination(obs);assert.deepEqual(selected.point,m.searchWaypoints[1]);assert.equal(director.completedVisits.length,1);
});
check('reaching an extrapolated lost-contact search point eventually leaves that stale area',()=>{
  const director=new BattleDirector(model,map()),hidden=enemy('A',{x:0,n:0,h:0,speed:0,visible:false,lastSpeed:35,lastSeenAge:30,uncertainty:3});
  const obs=observation({now:30,own:create(model).initial({x:0,n:-8,h:0,speed:20}),enemies:[hidden],commitment:{target:'A',side:1,mode:'track',angle:38,gear:3}});
  const first=director.selectDestination(obs);assert.equal(first.goal,'search_last_observed_area');
  const arrived=clone(obs);arrived.own.x=first.point.x;arrived.own.n=first.point.n;
  let later;
  for(let i=1;i<=12;i++){arrived.now=30+i*5;arrived.enemies[0].lastSeenAge=arrived.now;later=director.selectDestination(arrived);}
  evidence.push({name:'extrapolated-lost-contact-search',first,later,arrivedOwn:arrived.own});
  assert.notEqual(later.sourceTarget,'A','Completing a search at its extrapolated destination must not require reaching a different old point.');
  assert.notEqual(later.goal,'search_last_observed_area');
});
check('loss of visibility cannot force full-speed approach over an unresolved nearby threat',()=>{
  const director=new BattleDirector(model,map()),hidden=enemy('A',{x:0,n:6,speed:0,visible:false,lastSpeed:30,lastSeenAge:15,uncertainty:1.3});
  hidden.profile={...hidden.profile,main:2,brawl:5,closeRange:11};
  const obs=observation({now:30,own:create(model).initial({x:0,n:0,h:180,speed:26}),enemies:[hidden],
    commitment:{target:'A',side:1,mode:'track',angle:140,gear:3},healthFraction:.25});
  const d=director.decide(obs),heading=desiredHeading(d,obs),toward=Math.abs(signed(bearing(obs.own,hidden)-heading))<60;
  evidence.push({name:'near-hidden-threat-transit-override',combo:d.combo,strategy:d.strategy});
  assert(!(d.combo.gear===4&&toward),'Missing visibility must not erase a near remembered threat and force full-speed approach.');
});
check('an island-clipped lost-contact search is completed at its reachable search endpoint',()=>{
  const m=map({obstacles:[{x:0,n:0,radiusKm:3}]}),director=new BattleDirector(model,m);
  const hidden=enemy('A',{x:0,n:5,h:180,speed:0,visible:false,lastSpeed:30,lastSeenAge:60,uncertainty:6});
  const obs=observation({now:60,own:create(model).initial({x:-8,n:8,h:0,speed:0}),enemies:[hidden]});
  const first=director.decide(obs),endpoint=first.strategy.navigation.route.at(-1);assert(endpoint);
  obs.own.x=endpoint.x;obs.own.n=endpoint.n;
  let later;for(let i=1;i<=12;i++){obs.now=60+i*5;obs.enemies[0].lastSeenAge=obs.now;later=director.decide(obs);}
  assert.notEqual(later.strategy.navigation.sourceTarget,'A','An island-invalid extrapolation cannot remain the only search task indefinitely.');
});
check('an out-of-map lost-contact extrapolation is completed at its reachable boundary endpoint',()=>{
  const m=map(),director=new BattleDirector(model,m),hidden=enemy('A',{x:19,n:0,h:90,speed:0,visible:false,lastSpeed:40,lastSeenAge:60,uncertainty:7});
  const obs=observation({now:60,own:create(model).initial({x:10,n:0,h:90,speed:0}),enemies:[hidden]});
  const first=director.decide(obs),endpoint=first.strategy.navigation.route.at(-1);assert(endpoint);
  obs.own.x=endpoint.x;obs.own.n=endpoint.n;
  let later;for(let i=1;i<=12;i++){obs.now=60+i*5;obs.enemies[0].lastSeenAge=obs.now;later=director.decide(obs);}
  assert.notEqual(later.strategy.navigation.sourceTarget,'A');
});
check('navigation override invalidates the old tactical forecast and records the actual new tuple',()=>{
  const m=map({obstacles:[{x:0,n:0,radiusKm:2}]}),director=new BattleDirector(model,m);
  const obs=observation({own:create(model).initial({x:-8,n:0,h:90,speed:20}),enemies:[enemy('A',{x:8,n:0,speed:0})]});
  const d=director.decide(obs);
  if(d.originalTacticalProposal){
    assert.equal(d.forecast,null);assert.equal(d.strategy.engagementBasis.previousTacticalForecastInvalidated,true);
    assert.equal(d.strategy.engagementBasis.target,d.combo.target);assert.equal(d.strategy.engagementBasis.side,d.combo.side);
    assert.equal(d.strategy.engagementBasis.heading,d.combo.heading??null);
  }else if(d.forecast)assert.deepEqual(d.forecast.combo,d.combo);
});
check('distant empty-sector transit overcomes the short-horizon incentive to reverse forever',()=>{
  const m=map({searchWaypoints:[{x:0,n:8}]}),director=new BattleDirector(model,m,{navigationIntervalSeconds:1});
  let own=create(model).initial({x:0,n:-8,h:180,speed:-13}),applied={gear:-1,rudder:0},combo=null,decision=null;
  const destination=clone(m.searchWaypoints[0]);let nearest=Infinity,initialDecision=null;
  for(let i=0;i<480;i++){
    const t=i*.5;
    if(i%10===0){
      decision=director.decide(observation({now:t,own,applied,commitment:combo}));combo=decision.combo;
      if(!initialDecision)initialDecision=clone(combo);
    }
    nearest=Math.min(nearest,Math.hypot(own.x-destination.x,own.n-destination.n));
    own=director.planner.advance(own,applied,[],combo,.5);
  }
  const reverseOnlyRemaining=16-Math.abs(model.motion.propulsion.max_reverse)*.0026854*240;
  evidence.push({name:'reverse-to-cruise-transit',initialDecision,nearest,reverseOnlyRemaining,visits:director.completedVisits.length});
  assert(initialDecision.gear>0);assert(nearest<reverseOnlyRemaining-1);
  assert(director.completedVisits.length>0,'Long transit should complete a sector instead of staying in perpetual reverse.');
});
check('public-route transit preference does not ban valid tactical reversing near an enemy',()=>{
  const director=new BattleDirector(model,map()),obs=observation({own:create(model).initial({x:0,n:0,h:10,speed:8}),
    enemies:[enemy('B',{x:-7,n:10,speed:24})]});
  const d={combo:{target:'B',side:-1,mode:'heading',heading:10,gear:-1},strategy:{mode:'control_distance',phase:'combat'}};
  const before=clone(d.combo);director.protectNavigation(obs,d,{x:0,n:8},{force:false});assert.deepEqual(d.combo,before);
});
check('a searched long-lost contact does not prevent physically covering two subsequent public sectors',()=>{
  const m=map({widthKm:48,heightKm:36,searchWaypoints:[{x:15,n:0},{x:15,n:12}]}),
    director=new BattleDirector(model,m,{navigationIntervalSeconds:1,motionFactors:[1]});
  let own=create(model).initial({x:0,n:2.81967,h:0,speed:20}),applied={gear:own.gear,rudder:0},
    combo={target:'A',side:1,mode:'track',angle:38,gear:3};
  const hidden=enemy('A',{x:0,n:0,h:0,speed:0,visible:false,lastSpeed:35,lastSeenAge:30,uncertainty:3});
  let decision;const minimumPerSector=m.searchWaypoints.map(()=>Infinity);
  for(let i=0;i<800;i++){
    const t=i*.5;
    if(i%10===0){hidden.lastSeenAge=30+t;hidden.uncertainty=.05+35*.0026854*hidden.lastSeenAge;
      decision=director.decide(observation({now:30+t,own,applied,enemies:[hidden],commitment:combo}));combo=decision.combo;}
    own=director.planner.advance(own,applied,[hidden],combo,.5);
    m.searchWaypoints.forEach((p,j)=>{if(segmentClear(own,p,m,0))minimumPerSector[j]=Math.min(minimumPerSector[j],Math.hypot(own.x-p.x,own.n-p.n));});
  }
  evidence.push({name:'searched-memory-two-sector-loop',visits:director.completedVisits,minimumPerSector,own,mode:decision.strategy.mode});
  assert(minimumPerSector.every(d=>d<=5.5));assert.equal(hidden.active,true);
  assert(!['victory','battle_complete'].includes(decision.strategy.mode));
});
check('a lost primary target is not retained indefinitely when a current visible opponent is available',()=>{
  const director=new BattleDirector(model,map()),obs=observation({own:create(model).initial({x:0,n:0,h:0,speed:20}),
    enemies:[enemy('A',{x:-5,n:10,visible:false,lastSpeed:20,lastSeenAge:30,uncertainty:2}),enemy('B',{x:6,n:8})],
    commitment:{target:'A',side:-1,mode:'track',angle:38,gear:3}});
  const before=JSON.stringify(obs),d=director.decide(obs);
  assert.notEqual(d.combo.target,'A');assert.equal(JSON.stringify(obs),before);
  assert.equal(obs.enemies[0].active,true);assert.equal(d.strategy.navigation.sourceTarget,'B');
});

function runnerScene({hiddenX=15,hiddenN=12,health=97200,visible=false}={}){
  const e=enemy('A',{x:visible?5:hiddenX,n:visible?0:hiddenN,speed:0,health,hpAbsolute:health,spotRange:visible?20:4,
    behavior:'hold',route:[],cruiseSpeed:0,maxTurnDegS:2,maxAccelerationKnotsS:1.2});
  return {id:'director-runner-check',title:'explicit test fixture',duration:3,map:map(),
    own:{id:'own',kind:'Battleship',x:0,n:0,h:0,speed:0,maxHealth:76100},enemies:[e]};
}
check('changing unseen enemy coordinates cannot alter the opening control trajectory',()=>{
  const a=run(runnerScene({hiddenX:15}),{duration:3}),b=run(runnerScene({hiddenX:-15}),{duration:3});
  assert.deepEqual(a.rows.map(r=>r.own),b.rows.map(r=>r.own));
  assert.deepEqual(a.plans.map(p=>p.combo),b.plans.map(p=>p.combo));
  assert.equal(a.summary.battleStatus,'active');assert.equal(b.summary.battleStatus,'active');
});
check('runner applies navigation at no more than one control per second',()=>{
  const result=run(runnerScene(),{duration:8}),events=result.executionEvents.filter(e=>e.kind==='navigation_applied');
  assert(events.length>0);for(let i=1;i<events.length;i++)assert(events[i].at-events[i-1].at>=1-1e-8);
  assert.equal(result.summary.clientInputs,0);
});
check('terminal report row reflects confirmed environment death and current clock',()=>{
  const result=run(runnerScene({visible:true,health:1}),{duration:3});
  assert.equal(result.summary.battleStatus,'victory');assert(result.summary.allEnemiesEliminated);
  const last=result.rows.at(-1);evidence.push({name:'terminal-row',summary:result.summary,last});
  assert.equal(last.t,result.summary.clock);assert(last.confirmedRemovedIds.includes('A'));
  assert(!last.enemies.some(e=>e.id==='A'&&e.active));
});
check('fast terrain recovery rechecks retained reverse; 9.5 kn boundary (§17) and infeasible forward are preserved',()=>{
  function choose(speed,forwardAllowed) {
    const director=new BattleDirector(model,map({obstacles:[{x:0,n:.6,radiusKm:.4}]}));
    const obs=observation();Object.assign(obs.own,{x:0,n:0,h:0,speed});
    director.clearanceRecoveryIntent={point:{x:0,n:-4},gear:-1};
    director.navigationRollout=(_obs,combo)=>({combo,minClear:.2,terminalClear:.8,
      clearanceRestoredAt:null,newTerrainCollision:combo.gear>0&&!forwardAllowed?1:0,
      shipCollision:0,torpedoRisk:0,bbExposure:0});
    const decision={combo:{gear:4,side:1,mode:'heading',heading:0},strategy:{}};
    director.protectNavigation(obs,decision,{x:0,n:4});
    return decision;
  }
  // feedback §17 (-rel, 12-08) / §12 WP8 user rule: above 9.5 kn (first-gear speed) recovery is forward only;
  // the former 17 kn reverse boundary was replaced. 17 kn now recovers forward.
  assert.equal(choose(9.5,true).combo.gear,-1);
  assert.ok(choose(9.501,true).combo.gear>0);
  assert.ok(choose(17,true).combo.gear>0);
  const blocked=choose(22,false);
  assert.equal(blocked.strategy.navigationGuard.eligibleForwardTurns,0);
  assert.equal(blocked.combo.gear,-1);
});
const report={schema:1,passed:checks.every(c=>c.passed),checks,checked:checks.length,failed:checks.filter(c=>!c.passed),
  evidence,gameInputs:0,limits:['Tests use explicit synthetic fixtures and public map topology.','They establish navigation/lifecycle causality, not calibrated damage or survival.']};
fs.writeFileSync('output/battle-director-checks.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({passed:report.passed,checked:checks.length,failed:report.failed,gameInputs:0},null,2));
if(!report.passed)process.exitCode=1;
