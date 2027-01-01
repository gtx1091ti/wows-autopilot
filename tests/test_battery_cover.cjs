'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {prospective,forecast,offers,safeStation}=require('../wows_autopilot/battery_cover');
test('cover can reuse the real secondaries on another visible ship during a turn',()=>{
  const {jointBattery,preservesGroup}=require('../wows_autopilot/battery_cover');
  const active={visible:true,active:true,motionEstimate:{speedIsMeasured:true},x:6,n:0};
  const a={...active,id:'a'},b={...active,id:'b',x:-6};
  const targets=[];
  const allocate=(_o,contact,preferred)=>{
    targets.push([preferred,contact.map(q=>q.id)]);
    return {allocations:contact.map(e=>({fraction:.5,targetId:e.id}))};
  };
  allocate.poseDeterministic=true;
  const obs={own:{x:0,n:0},enemies:[a,b],secondaryRangeKnown:true,secondaryRangeKm:12,
    lineOfFire:{secondaryClear:()=>true}};
  const points=Array.from({length:33},()=>({...obs.own,h:0}));
  const measure=patch=>jointBattery({secondaryAllocator:allocate},{...obs,...patch},{points},a,
     e=>({positionAt:()=>({x:e.x,n:e.n})}));
  const full=measure();
  assert.equal(full.total,8);assert.equal(full.through,3);
  assert.ok(targets.every(([id,v])=>id==='a'&&v.join()==='a,b'));
  for(const patch of [{active:false},{visible:false},{motionEstimate:null}])
    assert.equal(measure({enemies:[a,{...b,...patch}]}),null);
  const inside=measure({lineOfFire:{secondaryClear:(_,e)=>e.id==='a'}});
  assert.equal(inside.total,4);
  assert.ok(!preservesGroup(full,inside));
  assert.ok(preservesGroup(inside,full));
  for(const change of [{through:0},{weighted:0},{active:2},{total:3}])
    assert.ok(!preservesGroup(inside,{...full,...change}));
  allocate.poseDeterministic=false;
  assert.equal(measure(),null);
});
test('a reversible cover window is assessed across the same release times for all ships',()=>{
  const {sharedCover,retainsExchange}=require('../wows_autopilot/battery_cover');
  const left={id:1,aimed:true,peak:2,critical:1,first:2};
  const right={id:2,aimed:true,peak:1,critical:0,first:5};
  const before={lines:[left,right],peak:3,value:3,squeeze:1};
  const after={lines:[{...left,peak:.8},right],peak:1.4,value:1,squeeze:0};
  const trial=x=>sharedCover(before,x,{cost:2},{cost:1});
  assert.ok(trial(after));
  assert.ok(!trial({...after,lines:[left]}));
  assert.ok(!trial({...after,lines:[left,{...right,critical:1}]}));
  assert.ok(!trial({...after,lines:[left,{...right,peak:2}]}));
  assert.ok(!trial({...after,squeeze:2}));
  assert.ok(!trial({...after,value:3}));
  const a={guns:{first:2,count:4,at:3,best:6},end:9,min:8,secondary:1,close:Infinity};
  const b={...a,secondary:.88};
  const verify=(row,benefit=1)=>retainsExchange(a,row,12,.9,{before:3,after:benefit});
  assert.ok(verify(b));
  assert.ok(!verify(b,2.9));
  for(const patch of [{guns:{...a.guns,count:3}},{end:13},{min:1},{secondary:0}])
    assert.ok(!verify({...b,...patch}));
});
const {bindSalvos}=require('../wows_autopilot/salvo_cycle');
const {physicalPass}=require('../wows_autopilot/engagement_maneuver');
const {flight}=require('../wows_autopilot/gunnery');
const {K}=require('../wows_autopilot/sustained_tactics');

const X=4282333168,AP=4283417584;
function trial(h=45,speed=32,role='secondary_cruiser'){
  const e={id:'N',parameterId:X,x:0,n:7.1,h:180,speed:0,kind:'Battleship',active:true,
    visible:true,incomingReviewed:true,profile:{range:21,binding:{mainBatteryAvailable:true}}};
  const source={e,c:{ammo:AP,until:0,flight:flight(AP,7.1).seconds,power:1,d:7.1,aim:{age:.3}},
    vx:0,vn:0,limit:18};
  const plan={sources:[source],obs:{now:100,battleId:'test',own:{x:0,n:0,h,speed},
    combatProfile:{solver:'secondary_surface',role},salvoReview:{lag:.25}}};
  const program={batteries:[{id:'N',aimedNear:true}]};
  return {source,plan,program,w:{helm:4,radius:.9}};
}

test('the gun follows the lead until launch and never follows a turn made later',()=>{
  const {source}=trial();
  const straight={points:Array.from({length:33},(_,i)=>({x:.5*i*K*30,n:0,h:90,speed:30}))};
  const cutting={points:straight.points.map((p,i)=>i<=4?p:{...p,x:K*30*2,n:.5*(i-4)*K*30,h:0})};
  const a=forecast(straight,source,2),b=forecast(cutting,source,2),c=forecast(cutting,source,4);
  assert.deepEqual(a.line,b.line);
  assert.notDeepEqual(a.pose,b.pose);
  assert.notDeepEqual(c.line,b.line);
  assert.ok(Math.abs(a.pose.x-a.line.x)<.001);
  assert.equal(forecast(cutting,source,15),null);
});

test('onset depends on own speed, actual rudder, aspect and the individual battery',()=>{
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const {plan,source,program,w}=trial(45,35,role);
    source.c.until=19;
    assert.deepEqual(prospective(plan,program,w,null,[]),[]);
    source.c.until=2;
    const call=()=>prospective(plan,program,w,null,[])[0];
    const normal=call();
    plan.obs.own.speed=17;
    const slow=call();
    assert.ok(slow.effort>normal.effort);
    plan.obs.own.rudder=1;
    assert.ok(call().effort>slow.effort);
    source.e.incomingBlocked=true;
    assert.equal(call(),undefined);
    source.e.incomingBlocked=false;
    program.batteries[0].aimedNear=false;
    assert.equal(call(),undefined);
  }
});

test('polling cannot postpone a deadline, renewed aim can, and a launched round has its own time',()=>{
  const {plan,program,w,source}=trial();
  const now=plan.obs.now;
  const p=prospective(plan,program,w,null,[])[0];
  const prior={battle:'test',at:now,release:now+p.remaining,aimedAt:p.aimedAt,source:'N',parameter:X};
  plan.obs.now=now+.5;
  source.c.aim.age=.8;
  const same=prospective(plan,program,w,prior,[])[0];
  assert.ok(Math.abs(same.remaining-(p.remaining-.5))<1e-10);
  source.c.aim.age=0;
  assert.ok(prospective(plan,program,w,prior,[])[0].remaining>same.remaining);
  const real=prospective(plan,program,w,prior,[{source:'N',eta:2.2}])[0];
  assert.equal(real.remaining,2.2);
  assert.equal(real.evidence,'airborne');
  const other=prospective(plan,program,w,{...prior,battle:'ended'},[])[0];
  assert.equal(other.held,false);
});

test('independent power phases keep their absolute start and leave the same target and sector',()=>{
  for(const h of [45,-45,135,-135]){
    const {plan,program,w}=trial(h);
    const b={mode:'track',target:'T',side:-Math.sign(h),angle:Math.abs(h),gear:2};
    const threat=prospective(plan,program,w,null,[])[0];
    const list=offers(plan.obs.own,b,threat,w,null,100);
    assert.ok(list.some(c=>c.shift&&c.shift.combo.gear<c.action.gear));
    assert.ok(list.some(c=>c.shift&&c.shift.combo.gear>c.action.gear));
    const x=list.find(c=>c.shift);
    assert.ok(list.every(q=>q.action.target===b.target&&q.action.side===b.side));
    const prior={action:x.action,shiftAt:100+x.shift.at,nextGear:x.shift.combo.gear};
    const next=offers(plan.obs.own,b,{...threat,held:true},w,prior,100.5)[0];
    assert.equal(next.shift.at,x.shift.at-.5);
    const done=offers(plan.obs.own,b,{...threat,held:true},w,prior,prior.shiftAt)[0];
    assert.equal(done.action.gear,x.shift.combo.gear);
    assert.equal(done.shift,null);
  }
});

test('changing aim can release a preparation but cannot move a shot which has already left',()=>{
  const {plan,source,program,w}=trial();
  const prior={battle:'test',source:'N',parameter:X,at:99.5,release:106};
  const call=(shots=[])=>prospective(plan,program,w,prior,shots);
  program.batteries[0].aimedNear=false;
  Object.assign(source.c,{slew:4,yaw:0,mounts:3,aim:null});
  assert.ok(call()[0].held);
  source.c.aim={bearing:62,rangeError:5,plausible:false,age:.1};
  assert.equal(call().length,0);
  assert.equal(call([{source:'N',eta:3}])[0].evidence,'airborne');
  source.c.sync=[{index:0,bearing:180,age:.1},{index:1,bearing:180,age:.2}];
  assert.ok(call()[0].held);
});

test('a coarse old reference cannot initiate a plate-specific order',()=>{
  const {plan,source,program,w}=trial();
  source.c.aim=null;
  program.batteries[0]={id:'N',priorSalvoNear:true};
  assert.deepEqual(prospective(plan,program,w,null,[]),[]);
  program.batteries[0].measuredSalvoNear=true;
  assert.equal(prospective(plan,program,w,null,[])[0].evidence,'prior_wave');
});

test('sandbox distinguishes before-fire protection, measured arrival and missing old fields',()=>{
  const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
  const html=fs.readFileSync(path.join(__dirname,'../assets/battle-status.html'),'utf8');
  const text=html.slice(html.indexOf('function renderReceipts('),html.indexOf('function renderPanels('));
  const elements=new Map();
  const ctx={$:id=>{if(!elements.has(id))elements.set(id,{});return elements.get(id);},
    shipName:ship=>ship.name,fmt:(v,s,n)=>v.toFixed(n)+s};
  vm.runInNewContext(text,ctx);
  const roster=new Map([['3',{name:'北卡罗来纳'}]]);
  for(const reason of ['cover_before_discharge','carry_cover_through_arrival']){
    ctx.renderReceipts({tactical_program:{phase:reason,cover:{earliestArrival:3.7,powerChangeS:1.5,nextGear:2}},
      short_maneuver:{reason,source:'3',selected:true,apBefore:45,apAfter:31}},roster);
    const line=ctx.$('program-status').textContent;
    assert.match(line,/北卡罗来纳/);
    assert.match(line,/45° → 31°/);
    assert.match(line,/半速/);
    assert.equal(line.includes('3.7 秒'),reason==='carry_cover_through_arrival');
  }
  ctx.renderReceipts({tactical_program:{phase:'settle_after_salvo'},
    short_maneuver:{reason:'settle_after_salvo',selected:true,beforeShot:6,firstShot:2.5}},roster);
  assert.match(ctx.$('program-status').textContent,/平缓回舵.*6\.0 秒 → 2\.5 秒/);
  ctx.renderReceipts({tactical_program:{phase:'balance_approach'},
    short_maneuver:{reason:'balance_approach',selected:true,powerChangeS:3,nextGear:4,after:{coast:7.8}}},roster);
  assert.match(ctx.$('program-status').textContent,/控距.*3\.0 秒.*全速.*7\.8 公里/);
  ctx.renderReceipts({navigation_review:{evasion:'committed',
    torpedo_exit_review:{reason:'recover_while_covering_wave',robustAfter:.067}}},roster);
  assert.match(ctx.$('program-status').textContent,/避雷.*67 米/);
  ctx.renderReceipts({},roster);
  assert.equal(ctx.$('program-status').textContent,'');
  assert.equal(ctx.$('received-card').hidden,true);
});

test('a prior heading cannot authorize a reversed route, an obstacle or loss of the next firing window',()=>{
  const ref={points:[{h:180}],terminalHeading:145,terminalPosition:{x:1,n:1},terminalSpeed:23,
    remaining:3,nearTorpedo:0,minClear:.6,freedom:'free'};
  const next={...ref,terminalHeading:172};
  assert.equal(physicalPass(ref,next,.08,.9),false);
  assert.equal(physicalPass(ref,next,.08,.9,null,174),true);
  for(const patch of [{torpedoRisk:1},{marginConflict:true},{collision:1},{minClear:.01},
      {terminalHeading:192},{freedom:'dead_end'}])
    assert.equal(physicalPass(ref,{...next,...patch},.08,.9,null,174),false);
  const a={guns:{first:4,count:8,at:4,best:8},secondary:1,min:6,end:7,angle:31,close:5};
  assert.ok(safeStation(a,a,10,.9));
  for(const patch of [{guns:{...a.guns,count:4}},{secondary:.5},{end:11},{close:4},{angle:56}])
    assert.ok(!safeStation(a,{...a,...patch},10,.9));
});

test('no hidden cooldown without all distinct, recent, bound mounts',()=>{
  const {source}=trial();
  const hidden={...source.e,visible:false,lastSeenAge:12,uncertainty:1};
  const row={id:'N',parameterId:X,sourceVehicle:77,mounts:3,
    fired:[0,1,2].map(index=>({index,age:5,interval:30}))};
  const view=(list,e=hidden)=>bindSalvos({now:20,enemies:[e],own:{x:0,n:0,h:0},
    salvoObservation:{state:'observed',clock:20,lag:.1,unseenBatteries:list,sources:[],shells:[]}}).salvoReview;
  const good=view([row]);
  assert.ok(good.unseenBatteries[0].until>0);
  assert.deepEqual(good.sources,[]);
  assert.deepEqual(good.batteries,[]);
  for(const patch of [{sourceVehicle:0},{mounts:4},{parameterId:12},
    {fired:row.fired.slice(0,2)},{fired:[row.fired[0],row.fired[1],row.fired[0]]},
    {fired:row.fired.map(r=>({...r,age:25}))}])
    assert.equal(view([{...row,...patch}]).unseenBatteries,undefined);
  assert.equal(view([row,{...row}]).unseenBatteries,undefined);
  assert.equal(view([row],{...hidden,visible:true}).unseenBatteries,undefined);
});

test('return review remembers an expiring opportunity, never a stale command or a new gun lock',()=>{
  const {returnWindow}=require('../wows_autopilot/battery_cover.js');
  const {obs:q}=trial().plan;
  const e=trial().source.e;
  const o={...q,enemies:[e],bank:[{readyAt:108,available:true}],trainedTarget:'N'};
  const w={helm:4,radius:.9,target:'N',side:1},s={engagementWindow:w};
  const c={mode:'track',gear:2,side:1,target:'N',angle:45};
  const shell={eta:5,shotId:1,descending:[[0,0,0]]},wave=new Map([[10,[shell]]]);
  const seed=returnWindow(o,s,c,null,true,wave);
  assert.equal(seed.until,112);
  assert.equal(seed.action,undefined);
  assert.equal(returnWindow(o,s,c,null,false,wave),null);
  for(const patch of [{light:true},{descending:null},{eta:0},{shotId:undefined}]){
    assert.equal(returnWindow(o,s,c,null,true,new Map([[10,[{...shell,...patch}]]])),null);
  }
  const lost=returnWindow({...o,now:101,trainedTarget:null},s,c,seed,false,null);
  assert.equal(lost.until,seed.until);
  for(const patch of [{now:102},{now:99},{battleId:'other'},{trainedTarget:'other'},
     {executionFeedback:{mainShot:{at:100}}},{grounded:true},{evasionCommitted:true},
     {salvoReview:null},{combatProfile:{solver:'knife_destroyer'}},{enemies:[]}]){
    assert.equal(returnWindow({...o,...patch},s,c,seed,false,null),null);
  }
  for(const patch of [{urgentContact:'N'},{navigationGuard:{}},{openingDeparture:{active:true}},
     {torpedoPostureHull:true},{crossfireCourse:{controlled:true}},{withholdMainForEmergency:true}])
    assert.equal(returnWindow(o,{...s,...patch},c,seed,false,null),null);
  for(const patch of [{target:'T'},{side:-1},{gear:0},{mode:'route'},{releaseRudder:0}])
    assert.equal(returnWindow(o,s,{...c,...patch},seed,false,null),null);
  assert.equal(returnWindow({...o,now:112.5},s,c,{...seed,at:112},false,null),null);
});

test('return trim preserves power and waits for the flight to clear, with full controls reviewed at both lags',()=>{
  const {settleReturn}=require('../wows_autopilot/battery_cover.js');
  const planner={torpedoHull:{axis:.224,beam:.031},
    model:{mounts:[{base:0,sector:[0,0],dead:[],barrels:4,rotationSpeedDegS:9}]},
    secondaryAllocator:()=>({allocations:[{fraction:1}]})};
  const e=trial().source.e;
  const w={helm:4,radius:.9,target:'N',side:1},s={engagementWindow:w};
  for(const role of ['secondary_cruiser','secondary_battleship'])for(const side of [1,-1]){
    const c={mode:'track',gear:2,side,target:'N',angle:45};
    const o=bindSalvos({...trial(45,30,role).plan.obs,enemies:[e],own:{x:0,n:0,h:side*-30,speed:30},
      mainRangeKm:19,bank:[{readyAt:102,yaw:side*30}],trainedTarget:'N',
      incomingForecast:()=>true,lineOfFire:{arc:()=>true,mainClear:()=>true,secondaryClear:()=>true},
      secondaryRangeKnown:true,secondaryRangeKm:12.5,
      salvoObservation:{state:'observed',lag:.25,clock:100,shells:[],
        sources:[{id:'N',parameterId:X,mounts:3,baseReload:30,
          fired:[0,1,2].map(index=>({index,age:2,interval:30}))}]}
    });
    const review=(patch={},block={},deny=false,window=null)=>{
      const roll=(action,resume,lag)=>{
        const points=Array.from({length:33},(_,i)=>({x:0,n:i*.025,h:-side*(30+Math.min(15,i*(resume?1:2))),speed:30}));
        return {points,terminalHeading:points.at(-1).h,terminalSpeed:30,terminalPosition:points.at(-1),minClear:.9,
          remaining:2,nearTorpedo:0,maxDualRun:0,freedom:'free',...(resume&&lag?block:{})};
      };
      return settleReturn(planner,{...o,...patch},s,c,roll,.08,()=>({positionAt:()=>e}),()=>deny,window);
    };
    // A 9°/s mount can follow the 4°/s untrimmed course. A 3°/s
    // mount must pay the traverse, and gains time by settling.
    planner.model.mounts[0].rotationSpeedDegS=9;
    assert.equal(review(),null);
    planner.model.mounts[0].rotationSpeedDegS=3;
    const result=review();
    assert.equal(result.note.reason,'settle_after_salvo');
    assert.equal(result.note.firstShot,2);
    assert.ok(result.note.beforeShot>2);
    assert.equal(result.action.gear,2);
    assert.equal(result.action.side,side);
    assert.equal(result.action.target,'N');
    assert.equal(result.note.weaponReleaseAuthorized,undefined);
    const temporary=review({trainedTarget:null},{},false,{trimUntil:o.now+.4});
    assert.ok(temporary.note.continued);
    assert.ok(temporary.note.plannedReturnS<=.401);
    assert.ok(!review({trainedTarget:null},{},false,{trimUntil:o.now}));
    assert.ok(!review({trainedTarget:'other'},{},false,{trimUntil:o.now+.4}));
    for(const patch of [{trainedTarget:null},{otherGunfire:new Map([[2,[]]])},{impacts:new Map([[2,[]]])},
      {lastSeenBattleships:[{}]},{mainRangeKm:2},{secondaryRangeKnown:false}])
      assert.equal(review(patch),null);
    for(const patch of [{torpedoRisk:1},{minClear:.06},{shipCollision:1},{marginConflict:true},{freedom:'pinned'}])
      assert.ok(!review({},patch));
    assert.ok(!review({},{},true));
  }
});
