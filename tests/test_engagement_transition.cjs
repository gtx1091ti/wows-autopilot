'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {EngagementLine,planNextEngagement}=require('../wows_autopilot/engagement_line');
const {productiveAstern,improvesStation,transitionCourse,coveredContinuation,returnTurn,
  flankExposure,needCourse,approachInnerLane}=require('../wows_autopilot/engagement_course');
const {BattleDirector,destroyerScreen,followingBattery,evasionFireReview}=require('../wows_autopilot/battle_director');
const {protectedRelease,planEvasion}=require('../wows_autopilot/torpedo_evasion');
const {approachExposure}=require('../wows_autopilot/salvo_cycle');
const {SustainedPlanner,seedBank,enemyForecast}=require('../wows_autopilot/sustained_tactics');
const fleet=require('../wows_autopilot/fleet_weapons');
const {model:base}=require('../output/board-planner-input.json');
const ids=[4074714928,3319740208,4284429648,3760109296,3676223216,3539908432];
function encounter(id=3539908432){
  const model=fleet.ownModel(base,null,id);
  const own={x:0,n:0,h:0,speed:27,rudder:0,yaw:0,gear:3};
  const contact=(id,x,n,hp)=>({id,x,n,h:180,speed:15,kind:'Battleship',hpAbsolute:hp,
    visible:true,active:true,profile:{range:18},motionEstimate:{speedIsMeasured:true,
      northKmPerSecond:-.04,eastKmPerSecond:0}});
  const front=contact('near',2,5,2400),next=contact('far',7,-10,45600);
  const obs={now:12,battleId:'a',own,applied:{gear:3,rudder:0},mainRangeKm:20,
    secondaryRangeKnown:true,secondaryRangeKm:12.5,combatProfile:model.combatProfile,
    bank:model.mounts.map(()=>({reloadSeconds:25,readyAt:32,available:true,yaw:0})),
    enemies:[front,next],lineOfFire:{secondaryClear:()=>true,mainClear:()=>true}};
  const cards=[{id:front.id,ownWindowDamage:11000,observedHealthFinishSeconds:3,
    sustainedLossSeconds:5,removal:true},{id:next.id,ownWindowDamage:6400}];
  const tracks=new Map([[front.id,Array.from({length:8},(_,i)=>({at:i+5,hp:9400-i*1000}))]]);
  const run=(prior=null,removed=new Set())=>planNextEngagement(obs,obs.enemies,
    obs.enemies[0],cards,tracks,prior,removed);
  return {obs,model,front,next,run,tracks,cards};
}
test('a dying target keeps its weapons and threat while planning the next station for all secondary roles',()=>{
  for(const id of ids){
    const {obs,front,next,run}=encounter(id);
    obs.commitment={mode:'track',target:'near',side:1};
    const hazard=flankExposure(obs,obs.own,obs.enemies,0);
    const p=run();
    assert.equal(p.from,front.id);assert.equal(p.to,next.id);
    assert.equal(p.phase,'prepare');assert.equal(p.killGuaranteed,false);
    assert.equal(p.weaponReleaseAuthorized,false);assert.equal(obs.commitment.target,'near');
    assert.equal(obs.enemies.length,2);
    assert.deepEqual(flankExposure(obs,obs.own,obs.enemies,0),hazard);
    assert.ok(front.hpAbsolute>0&&front.active);
  }
});
test('a forecast splits output without replacing any incoming fire, current guns, or physical risk',()=>{
  for(const id of [3539908432,4074714928]){
    const {model,obs,front,next,run}=encounter(id);
      let followCalls=0;
      const secondaryAllocator=(_,ships,priority)=>{
        if(priority===next.id)followCalls++;
        return {allocations:ships.some(e=>e.id===priority)?
          [{targetId:priority,fraction:priority===front.id?1:.4}]:[]};
      };
    const planner=new SustainedPlanner(model,{horizon:20,adaptiveHorizon:false,motionFactors:[1],secondaryAllocator});
    obs.own=planner.motion.initial({x:0,n:0,speed:0,h:0});
    Object.assign(next,{x:7,n:2});
    for(const e of obs.enemies){
      Object.assign(e,{speed:0,yaw:0,lastSpeed:0,lastSeenAge:0,hp:100});
      Object.assign(e.profile,{main:1,brawl:.3,closeRange:8,binding:{kind:'Battleship'}});
    }
    Object.assign(obs,{healthFraction:1,bounds:25,obstacles:[],applied:{gear:0,rudder:0},
      bank:seedBank(model,22,obs.now),engagementLine:{}});
    obs.lineOfFire.mainProbability=()=>1;
    const saved=structuredClone(obs.bank),c={target:front.id,gear:0,mode:'heading',heading:0,side:1};
    const project=()=>planner.simulate(obs,c,enemyForecast(obs.enemies,20,.5,'hold',obs.own),{horizonSeconds:20});
    const ref=project();
    obs.engagementLine.nextEngagement=run();
    const after=project();
    assert.equal(after.followUp.to,next.id);
    assert.ok(after.followUp.secondary>0&&after.followUp.scoreDelta!==0);
    assert.ok(Math.abs(after.score-ref.score-after.followUp.scoreDelta)<1e-5);
    for(const k of ['risk','collision','broadsideExposureSeconds','firstUseful','secondaryRawSeconds','opportunity']){
      assert.ok(Number.isFinite(ref[k]),k);
      assert.equal(after[k],ref[k],k);
    }
    assert.deepEqual(obs.bank,saved);
    assert.equal(after.weaponReleaseAuthorized,false);
      const {RolloutMemo}=require('../wows_autopilot/sustained_tactics');
      const memo=new RolloutMemo(.5,2*model.motion.turning_radius_km+.65);
      const timeline=enemyForecast(obs.enemies,20,.5,'hold',obs.own);
      const reused=()=>planner.simulate(obs,c,timeline,{horizonSeconds:20,memo});
      secondaryAllocator.poseDeterministic=true;
      assert.deepEqual(reused(),after);
      const calls=followCalls;
      assert.ok(calls>0);
      assert.deepEqual(reused(),after);
      assert.equal(followCalls,calls);
      secondaryAllocator.poseDeterministic=false;
      assert.deepEqual(reused(),after);
      assert.ok(followCalls>calls);
    obs.torpedoCourse={blocking:true};
    assert.equal(project().followUp,undefined);
  }
});
test('a heal, stale loss, observation gap, lost line or uncertain opening cannot own the next leg',()=>{
  for(const change of [
    x=>{x.obs.combatProfile={solver:'other'};},
    x=>{x.obs.secondaryRangeKnown=false;},
    x=>{x.obs.grounded=true;},
    x=>{x.obs.terminalDestination={};},
    x=>{x.tracks.get('near').at(-1).hp+=2500;},
    x=>{x.tracks.get('near').splice(3,3);},
    x=>{x.tracks.get('near').forEach(q=>q.hp=198);},
    x=>{x.next.visible=false;},
    x=>{x.next.active=false;},
    x=>{x.cards[1].terrainBlocked=true;},
    x=>{x.obs.lineReview=new Map([['far',{courseUncertain:true}]]);}
  ]){
    const x=encounter();change(x);assert.equal(x.run(),null);
  }
});
test('a confirmed removal can bridge a real contact but never extends the original release deadline',()=>{
  const {obs,run}=encounter();const p=run();obs.enemies.shift();obs.now++;
  assert.equal(run(p),null);
  const removed=new Set(['near']),q=run(p,removed);
  assert.equal(q.phase,'handoff');assert.equal(q.to,'far');
  obs.now++;assert.equal(run(q,removed).until,q.until);
  obs.battleId='b';assert.equal(run(q,removed),null);
  obs.battleId='a';obs.now=q.until+1;assert.equal(run(q,removed),null);
});
test('another vessel on the same line can be the next contact without being forced into the gun slot',()=>{
  const {obs,next,front,cards,tracks,run}=encounter();
  const low={...next,id:'other',hpAbsolute:1500,n:-8};
  obs.enemies.push(low);cards.push({...cards[0],id:low.id});tracks.set(low.id,tracks.get(front.id));
  assert.equal(run().to,next.id);
  obs.enemies=[front,low,next];
  assert.equal(run().to,next.id);
});
test('a productive reverse station survives a geometrically wider but weaker exit',()=>{
  const cur={dead:false,unknown:false,gap:.35,margin:.061,minShip:3,score:1,near:32,
    beam:0,overlap:.1,stack:0,cost:.3,gun:.75,sec:.85,lateSide:.82};
  const c={target:'near',gear:-1},base={collision:0,freedom:'free'};
  for(const id of ids){
    const {obs}=encounter(id);assert.equal(productiveAstern(obs,c,cur,base),true);
    assert.equal(productiveAstern(obs,{...c,gear:0},cur,base),false);
    assert.equal(productiveAstern(obs,c,{...cur,sec:0},base),false);
    for(const key of ['shipCollision','newTerrainCollision','torpedoRisk','flightExposure','maxDualRun'])
      assert.equal(productiveAstern(obs,c,cur,{...base,[key]:1}),false);
  }
  assert.equal(improvesStation(cur,{...cur,gap:1,sec:.5}),false);
  assert.equal(improvesStation(cur,{...cur,gap:1,near:68}),false);
  assert.equal(improvesStation(cur,{...cur,gap:1,cost:.07,sec:.72}),true);
});
test('the same advancing screen can be followed by a battery, a masked ship, or no ship',()=>{
  for(const id of ids){
    const {obs,front,next,model}=encounter(id);
    front.kind='Destroyer';front.profile={torpedoCapable:true,torpedoRangeKm:8};
    next.x=1;next.n=7;next.speed=30;next.motionEstimate.northKmPerSecond=-.08;
    obs.destroyerScreen=destroyerScreen(obs);
    const mark=followingBattery(obs,model);
    assert.equal(mark.screen,front.id);assert.equal(mark.battery,next.id);
    const planner=new SustainedPlanner(model);
    assert.equal(planner.openWaterGearFloor(obs),3);
    assert.equal(planner.openWaterGearFloor({...obs,followingBattery:mark}),2);
    for(const patch of [{enemies:[front]},{torpedoCourse:{blocking:true}},
      {combatProfile:{solver:'other'}},{lineOfFire:{mainClear:()=>false}},
      {destroyerScreen:[{...obs.destroyerScreen[0],ageSeconds:1}]}])
      assert.equal(followingBattery({...obs,...patch},model),null);
    for(const e of [next,front]){
      const before=e.motionEstimate.northKmPerSecond;
      e.motionEstimate.northKmPerSecond=.08;
      assert.equal(followingBattery(obs,model),null);
      e.motionEstimate.northKmPerSecond=before;
    }
  }
});
test('crossing destroyer still closes on a moving ship, genuine range opening ends the allowance',()=>{
  for(const id of ids){
    const {obs,front,next,model}=encounter(id);
    front.kind='Destroyer';front.profile={torpedoCapable:true,torpedoRangeKm:8};
    front.x=0;next.x=1;next.n=7;next.motionEstimate.northKmPerSecond=-.08;
    front.motionEstimate={speedIsMeasured:true,eastKmPerSecond:.04,northKmPerSecond:.005};
    obs.destroyerScreen=destroyerScreen(obs);
    assert.equal(followingBattery(obs,model).battery,next.id);
    front.motionEstimate.northKmPerSecond=.09;
    assert.equal(followingBattery(obs,model),null);
    // Faster own ship overtakes a stable retreat. A measured sustained
    // turn across the line is distinct from that parallel chase.
    front.motionEstimate.northKmPerSecond=.05;
    assert.equal(followingBattery(obs,model),null);
    front.motionEstimate.course={eastKmPerSecond:.04,northKmPerSecond:0};
    assert.equal(followingBattery(obs,model),null);
    Object.assign(front.motionEstimate,{turnRateSpanSeconds:8,turnRateDegS:5});
    assert.equal(followingBattery(obs,model).battery,next.id);
    front.motionEstimate.course={eastKmPerSecond:0,northKmPerSecond:.04};
    assert.equal(followingBattery(obs,model),null);
    front.motionEstimate.northKmPerSecond=.005;
    obs.own.courseSlip=90;
    assert.equal(followingBattery(obs,model),null);
    obs.own.courseSlip=0;
    front.motionEstimate.northKmPerSecond=NaN;
    assert.equal(followingBattery(obs,model),null);
  }
});
test('a closing group consumes response space before the two bearings split',()=>{
  const window={radius:.87,helm:5,cruise:42},ship={speed:28};
  const a={closingKmS:.16,distance:5.6,bearing:4,fireWeight:1};
  const b={...a,bearing:9};
  const run=(g,st=ship)=>approachExposure(st,g,0,window);
  assert.ok(run([a,b])>0);assert.equal(run([a]),0);
  assert.equal(run([a,b].map(z=>({...z,closingKmS:-.04}))),0);
  assert.equal(run([a,b].map(z=>({...z,distance:14}))),0);
  assert.ok(run([a,b],{speed:10})>run([a,b]));
  assert.ok(run([a,{...b,bearing:77}])>run([a,b]));
});
test('evasion uses all live unmasked batteries and the corner to centre transform, independently of focus',()=>{
  for(const id of ids){
    const {model,obs,front,next}=encounter(id);
    const map={widthKm:48,heightKm:42};
    const points=Array.from({length:65},()=>({x:24,north:21,heading_deg:0,speed_knots:25}));
    const measure=()=>evasionFireReview(obs,map,model)(points,.25,.15);
    front.incomingReviewed=next.incomingReviewed=true;
    next.x=8;next.n=0;
    obs.torpedoes=[{}];obs.incomingForecast=()=>true;
    const risk=measure();assert.ok(risk.peak>85&&risk.beam>=15);
    obs.trainedTarget=next.id;
    assert.deepEqual(measure(),risk);
    obs.incomingForecast=e=>e.id===front.id;
    assert.equal(measure().beam,0);
    obs.incomingForecast=()=>true;next.fireCycle={guardIn:22};
    assert.equal(measure().beam,0);
    next.fireCycle.guardIn=0;next.motionEstimate.speedIsMeasured=false;
    assert.equal(measure(),null);
    for(const extra of [{combatProfile:{solver:'other'}},{impacts:new Map([[1,[]]])},
      {unresolvedTorpedoCount:1},{torpedoes:[]},{incomingForecast:null}]){
      assert.equal(evasionFireReview({...obs,...extra},map,model),null);
    }
  }
});
test('a helm release may improve a saturated tie, never trade clearance or change the first order',()=>{
  const points=Array(97).fill({}),early=points.slice();
  const before={peak:86,beam:11,nearest:5.2,radius:.9};
  const after={...before,peak:38,beam:0,nearest:5};
  const base={points,gear:2,rudder:2,phases:[{telegraph:2,rudder:2}],raw:.63,robust:.41};
  const candidate={...base,points:early,gear:3,release:4,raw:.67,robust:.46};
  const ctx={age:.15,fireReview:p=>p===points?before:after};
  const testOrder=(other={},first={},check=()=>true,c=ctx)=>
    protectedRelease({...base,...first},[base,{...candidate,...other}],c,check);
  const winner=testOrder();
  assert.deepEqual(winner.best,candidate);
  assert.equal(winner.receipt.peakAfter,38);
  for(const patch of [{raw:.62},{robust:.40},{rudder:-2},{phases:[{telegraph:4}]},
    {release:null},{points:early.slice(1)}])assert.equal(testOrder(patch),null);
  assert.equal(testOrder({}, {robust:.14}),null);
  assert.equal(testOrder({}, {},()=>false),null);
  assert.equal(testOrder({}, {},undefined,{}),null);
  for(const limit of [{beam:1},{peak:53},{nearest:2}]){
    const c={...ctx,fireReview:p=>p===points?before:{...after,...limit}};
    assert.equal(testOrder({}, {},undefined,c),null);
  }
});
test('only the unmasked battery changes a tied wave plan and both plans start on the same helm',()=>{
  // A deterministic rotating hull isolates the ranking from the motion
  // fit. Both programmes are well clear of the individual test track.
  const {obs,model,front}=encounter();
  const map={widthKm:40,heightKm:40};
  obs.enemies=[front];front.incomingReviewed=true;front.x=0;front.n=8;
  obs.torpedoes=[{}];
  const sim={advance:(s,c,dt)=>({...s,heading_deg:s.heading_deg+2*c.rudder*dt})};
  const ctx={initial:{x:20,north:20,heading_deg:0,speed_knots:22},age:0,
    current:{telegraph:2,rudder:2},independent_helm:true,
    tracks:[{id:[1],x:21.2,n:24,vx:0,vn:-.20,uncertainty:.05}]};
  const solve=(visible,terrainCheck=()=>true)=>{
    obs.incomingForecast=()=>visible;
    return planEvasion(sim,{...ctx,fireReview:evasionFireReview(obs,map,model)},ctx.current,{terrainCheck});
  };
  const covered=solve(false),open=solve(true);
  assert.equal(covered.best.release,null);
  assert.ok(open.best.release>0);
  assert.deepEqual(open.best.phases[0],covered.best.phases[0]);
  assert.ok(open.best.robust>=covered.best.robust&&open.best.raw>=covered.best.raw);
  assert.ok(open.release.peakBefore>=60&&open.release.peakAfter<=45);
  const bank=solve(true,(_,phases)=>phases.every(p=>p.rudder!==0));
  assert.deepEqual(bank.best.phases,covered.best.phases);
});
test('opening and handoff do not override navigation emergencies, hidden contacts or home defence',()=>{
  const {obs,model,run}=encounter();obs.engagementLine={nextEngagement:run(),account:{notConfirmedSunk:2}};
  const d={strategy:{gearFloor:2},combo:{mode:'track',gear:4,side:1,angle:32,target:'near'}};
  const director={model,planner:new SustainedPlanner(model)};
  for(const extra of [{engagementLine:{...obs.engagementLine,homeDefense:{returning:true}}},
    {terminalDestination:{}},{torpedoCourse:{blocking:true}},{grounded:true},{own:{...obs.own,obstructed:true}},
    {torpedoViewTarget:'near'},{secondaryRangeKnown:false},{enemies:[obs.enemies[0]]}]){
    assert.equal(transitionCourse({...obs,...extra},d,director,{},{}),null);
  }
  assert.equal(d.combo.gear,4);
});

function departure(id){
  const model=fleet.ownModel(base,null,id);
  const director=new BattleDirector(model,{widthKm:48,heightKm:48,obstacles:[]});
  const own={x:0,n:0,h:0,yaw:0,rudder:0,speed:Math.round(model.motion.propulsion.max_forward*.5),power:.5,gear:2,down:false};
  const a=director.planner.salvoPostures.stern,rad=a*Math.PI/180;
  const enemy={id:'aft',x:11*Math.sin(rad),n:11*Math.cos(rad),speed:24,h:a,
    active:true,visible:true,kind:'Battleship',profile:{range:18,binding:{kind:'Battleship'}},
    motionEstimate:{speedIsMeasured:true}};
  const obs={own,applied:{gear:2,rudder:0},now:100,battleId:'aft',enemies:[enemy],
    combatProfile:model.combatProfile,engagementLine:{account:{notConfirmedSunk:1}},
    secondaryRangeKnown:true,secondaryRangeKm:12.5,mainRangeKm:20,
    bank:seedBank(model,a,100).map(b=>({...b,readyAt:125})),
    lineOfFire:{mainClear:()=>true,secondaryClear:()=>true},obstacles:[],allies:[],torpedoes:[]};
  const router={field:{capsule:g=>g.map(()=>2)},trackingKm:.061,manoeuvreKm:.34};
  const decision=()=>({combo:{mode:'track',angle:a,gear:2,side:1,target:enemy.id},strategy:{gearFloor:2}});
  return {model,obs,director,router,decision,run:d=>transitionCourse(obs,d,director,router,{x:8,n:0})};
}
test('a measured outgoing last target can be paced through reload with a fixed restart',()=>{
  for(const id of ids){
    const {obs,decision,director,run}=departure(id);
    const d=decision(),before=structuredClone(obs.bank);
    const order=run(d);
    assert.equal(order.gear,1);
    assert.equal(order.target,d.combo.target);
    assert.equal(order.side,d.combo.side);
    assert.deepEqual(before,obs.bank);
    const receipt=d.strategy.engagementCourse;
    assert.equal(receipt.weaponReleaseAuthorized,false);
    assert.ok(receipt.continuity.proposed>receipt.continuity.reference);
    assert.equal(receipt.resume.gear,2);
    const end=director.paceLeg.release;
    obs.now++;
    run(decision());
    assert.equal(director.paceLeg.release,end);
    obs.now=end+.1;
    assert.equal(run(decision()),null);
  }
});
test('no speed concession without an observed departure, a valid escape and a free gun window',()=>{
  for(const patch of [
    x=>{x.obs.bank[0].readyAt=x.obs.now;},
    x=>{x.obs.enemies[0].motionEstimate.speedIsMeasured=false;},
    x=>{x.obs.engagementLine.account.notConfirmedSunk=2;},
    x=>{x.obs.torpedoCourse={blocking:true};},
    x=>{x.obs.destroyerScreen=[{id:'other'}];},
    x=>{x.obs.impacts=new Map([[4,[]]]);},
    x=>{x.router.field.capsule=q=>q.map(()=>.02);},
    x=>{x.obs.lineReview=new Map([['aft',{blocked:true}]]);}
  ]){
    const x=departure(3539908432);
    patch(x);
    const d=x.decision();
    assert.equal(x.run(d),null);
    assert.equal(d.strategy.gearFloor,2);
  }
});
test('only a checked return can bridge a counter-rudder and influence a new heading',()=>{
  const own={x:0,n:0,h:0,yaw:.8,rudder:.1},intent={reason:'return_to_battery_range',subject:{rel:163,project:{x:2,n:-15}}};
  assert.equal(returnTurn({own},intent,{direction:-1}).direction,1);
  assert.equal(returnTurn({own},intent,{direction:-1,swing:true}).direction,-1);
  const {obs,model,next}=encounter();
  obs.enemies=[{...next,n:-15}];obs.engagementLine={courseSubject:'far'};
  const d={strategy:{},combo:{target:'far',mode:'heading',heading:0,gear:4}};
  assert.ok(needCourse(obs,d,model)?.detached);
  obs.torpedoCourse={blocking:true};
  assert.equal(needCourse(obs,d,model),null);
});
test('an open centre line can still use a reachable firing station, with no synthetic enemy or lane change',()=>{
  for(const id of [3539908432,4074714928]){
    const own={x:0,n:15,h:180,speed:0},anchor={x:0,n:0};
    const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[{x:-14,n:0},anchor,{x:14,n:0}]},
      {widthKm:44,heightKm:44});
    const model=fleet.ownModel(base,null,id),obs={own,enemies:[],combatProfile:model.combatProfile,
      lineOfFire:{mainClear:()=>true,secondaryClear:()=>true},secondaryRangeKnown:true,secondaryRangeKm:12.5};
    const router={field:{capsule:g=>g.map(()=>4)},clearance:()=>4,segment:(a,b)=>a.n!==15||b.n>=8.4,
      margin:.25,manoeuvreKm:.34};
    const choose=()=>approachInnerLane(own,anchor,1,line,router,model,obs);
    const station=choose();
    assert.equal(station.kind,'contact_station');assert.equal(line.current,1);
    assert.deepEqual(obs.enemies,[]);assert.ok(!station.target);
    assert.ok(Math.abs(station.point.x)>3&&station.front&&station.openings);
    const director={line,model,planner:new SustainedPlanner(model)};
    assert.equal(coveredContinuation({...obs,enemies:[{active:true}]},director,router,station),null);
    // If the middle itself opens into usable water, side travel has to
    // remove at least one potential crossing lane. No target is invented.
    router.segment=(a,b)=>a.n!==15||b.n>=8.4||Math.abs(b.x)<.01;
    assert.equal(choose(),null);
    obs.lineOfFire.secondaryClear=(p,t)=>!(p.x>1&&t.x< -5);
    const masked=choose();
    assert.ok(masked.point.x>1);
    assert.equal(masked.kind,'contact_station');
    router.segment=()=>false;
    assert.equal(choose(),null);
  }
});
