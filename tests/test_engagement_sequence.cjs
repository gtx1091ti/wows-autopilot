'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const seq=require('../wows_autopilot/engagement_sequence');
const fleet=require('../wows_autopilot/fleet_weapons');
const roles=require('../assets/fleet/roles.json').roles;
const {model:base}=require('../output/board-planner-input.json');
const T=require('../wows_autopilot/sustained_tactics');
const {mountCoverage}=require('../wows_autopilot/secondary_battery');
const {hullPairGap,steeringSafety}=require('../wows_autopilot/platform_safety');
function fit(id){
  const b=fleet.battery(id);
  const equipment=b.hulls?{identity:{hull:'A_Hull'},kinematics:{}}:null;
  return fleet.ownModel(base,equipment,id);
}
function view(id=3539908432){
  return {battleId:'local',now:100,secondaryRangeKm:12.5,own:{x:0,n:0,h:0,speed:24},
    combatProfile:fleet.combatProfile(id),enemies:[{id:'a',visible:true,active:true,x:5,n:9},
      {id:'b',visible:true,active:true,x:6,n:9}]};
}
const motion={turning_radius_km:.87,rudder_rate_per_second:.23,propulsion:{max_forward:42}};
const step={model:{motion}},order={gear:3,mode:'track',angle:32,target:'a',side:1};
test('home defence in contact preserves only its own leg until transit or a change of mission',()=>{
  for(const id of [4074714928,3539908432]){
    const line={homeDefense:{returning:true,home:{x:0,n:4}}};
    const plain=view(id),a={...plain,engagementLine:line};
    const obs={...a,homeApproach:{base:line.homeDefense.home,point:{x:1,n:2},contacts:['b']}};
    const plan=seq.capture(null,obs,{strategy:{engagementLine:line}},order,step);
    assert.equal(plan.defending,true);
    assert.equal(seq.remaining(plan,{...obs,now:100.5}),plan);
    assert.equal(seq.remaining(plan,a),null);
    assert.equal(seq.remaining(plan,plain),null);
    assert.equal(seq.remaining(plan,{...obs,battleId:'another'}),null);
    assert.equal(seq.capture(plan,a,{strategy:{engagementLine:line}},order,step),null);
    assert.equal(seq.remaining({...plan,defending:false},obs),null);
    assert.equal(seq.remaining(plan,{...obs,enemies:[]}),null);
  }
});
test('Greece first sighting: the planned outer position remains a candidate with no weapon authority',()=>{
  const {openingOutlet}=require('../wows_autopilot/formation_approach');
  const o={...view(),engagementLine:{account:{rosterTotal:12,neverObserved:8}}};
  const d={line:{current:1}},point={x:6,n:4};
  const selected={entry:{pincer:.1,secondary:1},exit:{pincer:.2,secondary:.8},seconds:145,value:1.2};
  const reference={entry:{pincer:1.2},exit:{pincer:1},value:.4};
  const leg={completed:true,lane:1,follow:{kind:'firing_approach',heading:55,lane:1,point,side:-1},
    approachPlan:{battle:o.battleId,clock:10,selected,reference}};
  const candidate=openingOutlet(o,d,leg);
  assert.ok(candidate.advantage>0);
  assert.equal(candidate.until,155);
  const next={...leg.follow,at:o.now,until:o.now+5,approachPlan:leg.approachPlan};
  const second=openingOutlet(o,d,next);
  assert.equal(second.advantage,candidate.advantage);
  assert.equal(second.until,next.until);
  assert.equal(second.uncertainty,8/12);
  assert.equal(openingOutlet({...o,now:next.until},d,next),null);
  assert.equal(candidate.target,undefined);
  assert.equal(candidate.weaponReleaseAuthorized,false);
  assert.equal(seq.openingOrder(o,candidate,o.enemies[0]).target,'a');
  for(const patch of [{battleId:'new'},{now:155},{terminalThreat:{}},{grounded:true},
      {own:{...o.own,x:10,n:8}},{combatProfile:{solver:'open_water_gunnery'}},
      {engagementLine:{account:{rosterTotal:12,neverObserved:0}}}])
    assert.equal(openingOutlet({...o,...patch},d,leg),null);
  assert.equal(openingOutlet(o,{line:{current:0}},leg),null);
  assert.equal(openingOutlet(o,d,{...leg,approachPlan:{...leg.approachPlan,reference:selected}}),null);
});
test('losing a fully discharged battleship preserves only its diminishing defensive time',()=>{
  const {dischargeMemory,waterTracks}=require('../wows_autopilot/last_seen_battleships');
  const foe={id:'r',x:0,n:10,visible:true,parameterId:4074714928,active:true,kind:'Battleship',
    motionEstimate:{speedIsMeasured:true,eastKmPerSecond:.022,northKmPerSecond:.005},
    fireCycle:{allFired:true,mounts:2,guardIn:13.618}};
  const record={id:foe.id,total:2,observed:2,fired:[{age:9.348},{age:9.765}],masked:[]};
  const a={battleId:'trial',now:100,own:{x:0,n:0},enemies:[foe],salvoReview:{lag:.2,sources:[record]}};
  const held=dischargeMemory(a);
  assert.equal(held.rows.size,1);
  const hidden={...foe,visible:false,lastSeenAge:.5,fireCycle:null};
  const b={...a,now:100.5,enemies:[hidden],salvoReview:{lag:.4,sources:[]}};
  const next=dischargeMemory(b,held);
  assert.ok(Math.abs(next.rows.get('r').until-12.918)<1e-6);
  const field={at:()=>1,width:42,height:42};
  assert.equal(waterTracks({...b,dischargeMemory:next},field)[0].until,next.rows.get('r').until);
  assert.equal(b.enemies[0].fireCycle,null);
  assert.equal(b.salvoReview.unseenBatteries,undefined);
  assert.equal(dischargeMemory({...b,salvoReview:null},held),null);
  for(const patch of [{now:99},{battleId:'else'},{now:103},{enemies:[]},
    {enemies:[{...hidden,parameterId:100}]},{enemies:[{...hidden,lastSeenAge:4}]},
    {enemies:[{...hidden,visible:true}]}]){
    assert.equal(dischargeMemory({...b,...patch},held).rows.size,0);
  }
  for(const shot of [{masked:[1]},{fired:[{age:1},{age:16}]},{observed:1}])
    assert.equal(dischargeMemory({...a,salvoReview:{lag:.2,sources:[{...record,...shot}]}}).rows.size,0);
  const v=dischargeMemory({...b,now:101,salvoReview:{lag:.05,sources:[]}},next);
  assert.ok(v.rows.get('r').expires<=next.rows.get('r').expires);
});
test('a re-entry across one quarter may outlive a lost gun subject, never acquire a hidden ship',()=>{
  const {needCourse}=require('../wows_autopilot/engagement_course');
  for(const id of [3539908432,4074714928]){
    const o=view(id),m=fit(id),a={...o.enemies[0],x:7,n:-10,visible:false,lastSeenAge:.5};
    const b={...o.enemies[1],x:13,n:-11,h:135,speed:11,kind:'Cruiser'};
    Object.assign(o,{enemies:[a,b],engagementLine:{courseSubject:a.id},secondaryRangeKnown:true,
      mainRangeKm:20.1,lineOfFire:{secondaryClear:()=>true}});
    const plan={battle:o.battleId,now:99.5,reason:'return_to_battery_range',response:13,
      direction:1,id:a.id,sector:{x:a.x,n:a.n}};
    const choice={combo:{target:a.id,side:1,mode:'heading',heading:340,gear:2},strategy:{}};
    const kept=p=>needCourse(o,choice,m,p);
    assert.equal(kept(plan)?.subject.enemy.id,b.id);
    assert.equal(kept({...plan,id:b.id,sector:{x:b.x,n:b.n}})?.subject.enemy.id,b.id);
    for(const bad of [{now:80},{direction:-1},{battle:'other'},{sector:null}])
      assert.equal(kept({...plan,...bad}),null);
    assert.equal(needCourse({...o,evasionCommitted:true},choice,m,plan),null);
    assert.equal(needCourse({...o,enemies:[a,{...b,visible:false}]},choice,m,plan),null);
    assert.equal(needCourse({...o,lineOfFire:{secondaryClear:()=>false}},choice,m,plan),null);
    assert.equal(choice.combo.target,'a');assert.equal(a.visible,false);
  }
});
test('a station cache hit must describe the same course, not just the same gun target',()=>{
  const o=view();
  const c={...order,mode:'heading',heading:359};
  const memo={h:359,side:c.side,gear:c.gear,target:c.target,returning:false};
  assert.ok(seq.sameApproach(memo,{...c,heading:1},o,.12,39));
  for(const patch of [{heading:21},{heading:NaN},{gear:4},{side:-1},{target:'b'}])
    assert.equal(seq.sameApproach(memo,{...c,...patch},o,.12,39),false);
  assert.equal(seq.sameApproach(memo,c,{...o,reentry:{drifting:true}},.12,39),false);
  const tracking={...memo,h:seq.anchorFor(order,o)};
  assert.equal(seq.sameApproach(tracking,order,o,.12,39),true);
  o.enemies[0].x+=5;
  assert.equal(seq.sameApproach(tracking,order,o,.12,39),false);
});
test('first sight makes a screened approach a candidate only for a live subject in this battle',()=>{
  for(const id of [3539908432,4074714928]){
    const o=view(id),foe=o.enemies[0];
    const stage={kind:'firing_approach',point:{x:1,n:5},heading:10,side:1,
      at:90,battle:o.battleId,until:120};
    const q=seq.openingOrder(o,stage,foe);
    assert.equal(q.target,foe.id);assert.ok(Math.abs(q.heading-11.31)<.01);
    assert.equal(seq.openingOrder(o,stage,o.enemies[1]).heading,q.heading);
    for(const patch of [{battle:'B'},{until:99},{completed:true},{point:{x:0,n:-3}},{point:{x:0,n:1}}])
      assert.equal(seq.openingOrder(o,{...stage,...patch},foe),null);
    assert.equal(seq.openingOrder(o,stage,{...foe,visible:false}),null);
    assert.equal(seq.openingOrder({...o,evasionCommitted:true},stage,foe),null);
    assert.equal(seq.openingOrder(view(4074649424),stage,foe),null);
  }
});
test('incoming manoeuvres and their baseline evaluate the same second leg on the original clock',()=>{
  const {stationTail}=require('../wows_autopilot/engagement_space');
  const o=view(),d={combo:order,strategy:{engagementCourse:{active:true,goal:'sustained_exchange'}}};
  const a={battle:o.battleId,at:o.now,target:order.target,order,follow:{heading:285,gear:2},handoff:112,end:132};
  const next=stationTail(a,o,d);
  assert.equal(next.at,112);assert.equal(next.order.heading,285);
  assert.equal(next.order.target,order.target);assert.equal(next.order.mode,'heading');
  for(const q of [{target:'b'},{at:o.now-1},{battle:'B'},{end:112},{follow:null}])
    assert.equal(stationTail({...a,...q},o,d),null);
  d.strategy.engagementCourse.superseded='navigation';
  assert.equal(stationTail(a,o,d),null);
  d.strategy={};
  const relay={heading:103,gear:3,due:108,end:115};
  const pending={...a,relay,order:null,detail:{relay}};
  assert.equal(stationTail(pending,o,d).at,108);
  assert.equal(stationTail({...pending,detail:{}},o,d),null);
  assert.equal(stationTail(pending,{...o,evasionCommitted:true},d),null);
});
test('seventeen surface profiles derive the hold from the mounted side without borrowing another ship',()=>{
  let n=0;
  for(const r of Object.values(roles))for(const id of r.ships){
    if(r.solver!=='secondary_surface')continue;
    const m=fit(id),a=T.salvoPostures(m),bundle=fleet.secondaryFor(fleet.battery(id),m.installedHull);
    for(const sign of [-1,1])for(const front of [true,false]){
      const p=seq.firingBand(m,a,sign,front);
      assert.equal(p.salvo,front?a.bow:a.stern);
      assert.ok((p.hold-p.guard)*(p.hold-p.salvo)<=0);
      const coverage=mountCoverage(bundle,sign*T.steeringAngle(p.hold),{angularUncertaintyDegrees:2}).fraction;
      assert.equal(p.coverage,coverage);
    }
    n++;
  }
  assert.equal(n,17);
  const a=fit(3539908432),b=fit(3760109296);
  assert.equal(seq.firingBand(a,T.salvoPostures(a),1,true).coverage,1);
  assert.notEqual(seq.firingBand(a,T.salvoPostures(a),1,true).hold,seq.firingBand(b,T.salvoPostures(b),1,true).hold);
  assert.equal(seq.firingBand(fit(4074649424),{},1,true),null);
});
test('the gun preference clock is settled only by a currently admitted firing reference',()=>{
  const {EngagementLine}=require('../wows_autopilot/engagement_line');
  const own={x:0,n:0,h:0,speed:20},line=new EngagementLine({spawn:own,teamOrigin:own,
    objectives:[],enemyRoster:['A','B']},{widthKm:42,heightKm:42});
  const view={fireCandidates:['A','B'],allowedTargetIds:['A','B']};
  line.recordFireChoice(1,'B',view);
  line.lastSubject='A';line.subjectSince=1.5;
  line.recordFireChoice(1.5,'B',view);
  assert.equal(line.lastSubject,'B');assert.equal(line.subjectSince,1);
  for(const patch of [{exception:'defense'},{fireCandidates:['B']},{allowedTargetIds:['B']}]){
    line.recordFireChoice(2,'A',{...view,...patch});
    assert.equal(line.lastSubject,'B');
  }
  line.recordFireChoice(3,'A',view);
  assert.deepEqual(line.fireChoice,{id:'A',at:3,since:3});
  assert.equal(line.subjectSince,3);
});
test('a continuing hull order cannot give its target the dwell time of a new gun subject',()=>{
  const {EngagementLine}=require('../wows_autopilot/engagement_line');
  const own={x:0,n:0,h:10,speed:24};
  const enemy=(id,d,kind,hp)=>({id,kind,x:0,n:d,visible:true,active:true,h:165,speed:21,hp:80,hpAbsolute:hp,
    profile:{range:20,main:kind==='Battleship'?1:.5,brawl:.5,closeRange:6,binding:{kind,baseHealth:hp}}});
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const a=enemy('new',5.5,'Cruiser',49000),b=enemy('old',9.04,'Battleship',64000);
    const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:[a.id,b.id]},{widthKm:42,heightKm:42});
    const commitment={target:'old'};
    let now=100;
    const subject=list=>line.review({now:now+=.4,own,enemies:list,mainRangeKm:19.8,secondaryRangeKm:12.5,
      secondaryRangeKnown:true,combatProfile:{solver:'secondary_surface',role},
      commitment,contactAssessments:[],bank:[]},new Set(),(_q,p)=>p).engagementSubject;
    assert.equal(subject([b]),'old');
    for(const d of [9.04,8.98,9.02,8.97]){
      b.n=d;assert.equal(subject([a,b]),'new');assert.equal(commitment.target,'old');
    }
    assert.equal(subject([b]),'old');
  }
});
test('a tactical pulse cannot renew a turn, issue fire or bind a naval gun to a stale sample',()=>{
  const o=view(),old=seq.capture(null,o,{strategy:{}},order,step);
  const pulse={strategy:{shortManeuver:{selected:true}}};
  o.now+=.5;
  const b=seq.capture(old,o,pulse,{...order,target:'b',gear:1},step);
  assert.equal(b.reference,'a');assert.equal(b.end,old.end);assert.equal(b.suspended,true);
  const path=seq.continuingOrder(b,o,o.enemies[1]);
  assert.equal(path.target,'b');assert.equal(path.gear,3);
  assert.equal(path.heading,seq.anchorFor(order,o));
  for(const patch of [{battleId:'other'},{now:99},{now:b.end},{grounded:true},{enemies:[]},
      {executionFeedback:{collision:true}},{combatProfile:fleet.combatProfile(4074649424)}])
    assert.equal(seq.remaining(b,{...o,...patch}),null);
  assert.equal(seq.continuingOrder(b,{...o,torpedoCourse:{blocking:true}},o.enemies[1]),null);
});
test('a cycle is evaluated at actual turret times and must be recomputed after serialization',()=>{
  const o=view(),w={side:1,target:'a'},b={hold:30,salvo:39,coverage:.9};
  const cycle=seq.firingCycle(o,w,b,{openSeconds:4,recoverSeconds:6},12,3,1);
  const action=seq.bind({...order,angle:30},cycle,o.now);
  assert.equal(seq.scheduled(action,106).angle,30);
  assert.equal(seq.scheduled(action,107).angle,39);
  assert.equal(seq.scheduled(action,112.9).angle,39);
  assert.equal(seq.scheduled(action,113).angle,30);
  assert.equal(cycle.weaponReleaseAuthorized,false);
  const cached=JSON.parse(JSON.stringify(action));
  assert.equal(seq.scheduled(cached,107).angle,30);
  assert.equal(seq.firingCycle(o,{...w,returnDue:true},b,{openSeconds:4,recoverSeconds:5},0,3,.5),null);
  const fresh=seq.firingCycle(o,w,b,{openSeconds:4,recoverSeconds:5},0,3,.5);
  assert.equal(fresh.legs[0].angle,b.salvo);
});
test('a paced kite and an imminent loss of secondary contact have different successors',()=>{
  const o=view(),w={target:'a',d:11.6,turnBack:22,helm:5,recover:6,closure:-25,front:false,
    sustainedSecondaryRangeKm:12.5,pacedClosure:2};
  const paced=seq.returnWindow(o,w);
  assert.equal(paced.urgent,false);assert.equal(paced.drifting,true);
  const lost=seq.returnWindow(o,{...w,pacedClosure:-20});
  assert.equal(lost.urgent,true);assert.ok(lost.rejoinIn<0);
  assert.equal(seq.returnWindow(view(4074649424),w),null);
  assert.equal(seq.returnWindow(o,{...w,front:true}),null);
});
test('traffic uses the two installed hulls without altering the legacy fallback',()=>{
  const own={axis:.16,beam:.02};
  const actual=hullPairGap(0,0,0,0,.6,180,own,[.20,.03]);
  assert.ok(Math.abs(actual-.19)<1e-9);
  assert.ok(hullPairGap(0,0,0,0,.6,180)<actual);
});
test('combat and transit test identical lost-axis coast branches',()=>{
  const dyn={parameters:{propulsion:{max_forward:42}},
    advance:(s,a,t)=>({...s,x:s.x+.1*t*a.telegraph,north:s.north+t*(a.rudder+1)*.14})};
  const ctx={initial:{x:10,north:10,heading_deg:0,speed_knots:20},age:0,current:{telegraph:1,rudder:-1},
    width:20,height:20,ownHull:{axis:.22,beam:.04},fieldBufferKm:.061,independent_helm:true,
    existingHazards:[],tracks:[],contacts:[],obstacles:[],terrainField:{at:()=>.8,
    capsule:poses=>poses.map(([x,n])=>x>3&&n<.05?.02:.7)}};
  for(const forwardTransit of [true,false]){
    const w={...ctx,forwardTransit},v=steeringSafety(dyn,w,{telegraph:2,rudder:0});
    assert.equal(v.allowed,false);
    assert.ok(v.branches.some(p=>p.mode==='only_telegraph'&&p.hazards.includes('public_obstacle')));
    assert.equal(steeringSafety(dyn,w,{telegraph:1,rudder:0}).allowed,true);
  }
});

test('Faroe 190: an ally in deep water still needs an independent engine-only check',()=>{
  const dyn={parameters:{propulsion:{max_forward:42}},
    advance:(s,a,t)=>({...s,x:s.x+t*(a.telegraph===3?.1:.03),north:s.north+t*(a.rudder+1)*.066})};
  const start={x:10,north:10,heading_deg:90,speed_knots:29};
  const ctx={initial:start,age:0,current:{telegraph:2,rudder:-1},width:20,height:20,
    ownHull:{axis:.1,beam:.02},fieldBufferKm:.061,independent_helm:true,
    existingHazards:[],tracks:[],obstacles:[],terrainField:{at:()=>8,capsule:poses=>poses.map(()=>8)}};
  const contact={id:'ally',x:11.8,n:10,vx:0,vn:0,h:0,hull:[.12,.015],known:true};
  const order={telegraph:3,rudder:0};
  const run=(c,extra={})=>steeringSafety(dyn,{...ctx,contacts:[c],...extra},order);
  for(const forwardTransit of [true,false]){
    const a=run(contact,{forwardTransit});
    assert.ok(!a.allowed);
    assert.deepEqual(a.branches.filter(v=>v.hazards.length).map(v=>v.mode),['only_telegraph']);
    assert.ok(a.branches.at(-1).hazards.includes('visible_ship_path'));
    assert.ok(steeringSafety(dyn,{...ctx,contacts:[contact]},{telegraph:2,rudder:0}).allowed);
  }
  assert.equal(run({...contact,x:18}).branches.length,2);
  assert.ok(run({...contact,x:14.4,known:false}).branches.length>2);
  assert.ok(run({...contact,x:13.7,vx:-.113}).branches.length>2);
  assert.ok(run({...contact,n:16}).allowed);
});
