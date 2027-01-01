'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {interceptRay,bindSalvos}=require('../wows_autopilot/salvo_cycle.js');
const {usableReload}=require('../wows_autopilot/sustained_tactics.js');
const {retainsWindow}=require('../wows_autopilot/engagement_course.js');
const {contactChange,salvoRisk,sweepRay,sameWave}=require('../wows_autopilot/engagement_maneuver.js');
const {impactHull,sectionGap}=require('../wows_autopilot/impact_hull.js');
const {prepareExchange,pathPressure,coversPass,protectedThrough,turnPass,directionalLoad,insideSweep}=require('../wows_autopilot/exchange_clock.js');
const {equalContactExit}=require('../wows_autopilot/torpedo_evasion.js');
const {reviewIncoming}=require('../wows_autopilot/incoming_fire.js');
const {exchangeProgram,fireAttention,schedule,exchangeOffers,guardedPass}=require('../wows_autopilot/exchange_program.js');
const {projectileProfile}=require('../wows_autopilot/gunnery.js');

const hull={axis:.22398,beam:.03052};
const near={source:'N',group:8,eta:5,ux:0,un:-1,x:0,n:0,shotId:10,heightM:0,ammo:4238328784,
  travelKm:9,slope:.13,horizontalKmS:1.6,profile:projectileProfile(4238328784)};
const obs=(count,role='secondary_cruiser',angle=180)=>{
  const obs={now:50,battleId:'f',own:{x:0,n:0,speed:30,h:0},incomingForecast:()=>true,
    combatProfile:{solver:'secondary_surface',role},bank:[{available:true,readyAt:62,yaw:0}],
    secondaryRangeKm:12,secondaryRangeKnown:true,
    enemies:[{id:'N',kind:'Battleship',active:true,visible:true,h:180,speed:0,x:0,n:9,parameterId:4181669840,
      incomingReviewed:true,profile:{range:20,binding:{mainBatteryAvailable:true}}}],
    salvoObservation:{state:'observed',clock:50,lag:.21,shells:[],
      aimHints:angle==null?[]:[{id:'N',parameterId:4181669840,bearing:angle,age:.5,distance:8.6}],
      sources:[{id:'N',parameterId:4181669840,mounts:3,baseReload:25,
        fired:Array.from({length:count},(_,index)=>({index,age:1,interval:25}))}]}};
  return bindSalvos(obs);
};

test('a timed crossing needs all available groups, no unobserved or masked mount is a reload',()=>{
  for(const role of ['secondary_battleship','secondary_cruiser']){
    const a=obs(3,role),b=obs(2,role);
    assert.ok(protectedThrough(a.enemies[0].exchangeClock,9)>20);
    assert.equal(protectedThrough(b.enemies[0].exchangeClock,9),0);
    const side=Array.from({length:33},()=>({x:0,n:0,h:90,speed:30}));
    assert.equal(pathPressure(prepareExchange(a,hull),side).close,0);
    const hot=prepareExchange(b,hull);
    assert.equal(pathPressure(hot,side).close,90);
    const bow=side.map(p=>({...p,h:25}));
    assert.ok(!coversPass(pathPressure(hot,bow),pathPressure(hot,side)));
    assert.deepEqual(pathPressure(hot,bow),pathPressure({...hot,obs:{...b,fireTarget:'unrelated'}},bow));
    assert.equal(prepareExchange({...a,combatProfile:{solver:'knife_destroyer'}},hull),null);
  }
});

test('a reactive speed change must keep the entire swept hull clear before the shell arrives',()=>{
  const nominal={x:0,n:0,h:359};
  assert.ok(insideSweep({...nominal,h:1},nominal,hull,.01));
  assert.ok(!insideSweep({...nominal,h:20},nominal,hull,.05));
  assert.ok(!insideSweep({...nominal,h:350,x:.03},nominal,hull,.05));
  const states=Array.from({length:33},(_,i)=>({i,x:0,n:.044*i,h:i===19?90:0,speed:33}));
  const e={id:'N',x:0,n:12};
  const plan={sources:[{e,c:{flight:8,d:12,ammo:4238328784,power:1,until:0},vx:0,vn:0,limit:18}],
    hull,obs:{salvoReview:{lag:.12},incomingAtImpact:()=>true}};
  const v={states,steps:states.map(()=>[2,0]),poses:states.map(s=>[s.x,s.n,s.h]),gap:.3,
    minShip:8,end:states.at(-1),closing:true,away:0};
  const model={motion:{turning_radius_km:.87,propulsion:{max_forward:38}}};
  const pass=offset=>turnPass(plan,v,model,{step(p){
    const i=p.i+1;
    return {...states[i],x:i===19?.17:i===18?offset:0};
  }},{trackingKm:.08});
  assert.equal(pass(0).openSamples,1);
  assert.equal(pass(.255),null);
});
test('a loaded masked bow gun cannot trigger the rear salvo preparation clock',()=>{
  const model={mounts:[{base:0,sector:[-138,138],dead:[],rotationSpeedDegS:6},
    {base:180,sector:[-145,145],dead:[],rotationSpeedDegS:6}]};
  const bank=[{yaw:136,readyAt:3},{yaw:-35,readyAt:65}];
  assert.equal(usableReload(model,bank,50,145,151),15);
  assert.equal(usableReload(model,bank,50,145,135),0);
  assert.equal(usableReload(model,bank,50,-145,-135),15);
});
test('a distant gun outside its flight table cannot erase other clocks or enter an unverified crossing',()=>{
  const a=obs(3),far={...a.enemies[0],id:'F',x:29,n:0,exchangeClock:null};
  const both={...a,enemies:[...a.enemies,far]};
  assert.equal(prepareExchange(both,hull,45),null);
  const plan=prepareExchange(both,hull,45,false,true);
  assert.equal(plan.sources.length,1);
  assert.equal(plan.remote.length,1);
  assert.equal(plan.sources[0].c.until,a.enemies[0].exchangeClock.until);
  const states=Array.from({length:33},(_,j)=>({x:0,n:.04*j,h:j===19?90:0,speed:33}));
  const v={states,steps:states.map(()=>[4,0]),poses:states.map(p=>[p.x,p.n,p.h]),gap:1,
    minShip:7,end:states.at(-1),closing:true,away:0};
  const m={motion:{turning_radius_km:.8,rudder_rate_per_second:.25,propulsion:{max_forward:33}}};
  const check=()=>turnPass(plan,v,m,{step:p=>p},{trackingKm:.08});
  assert.equal(check().reloadSamples,1);
  far.x=19;
  assert.equal(check(),null);
  far.x=15;
  assert.equal(prepareExchange(both,hull,45,false,true),null);
  far.x=29;far.visible=false;
  assert.equal(prepareExchange(both,hull,45,false,true),null);
});

test('a common natural turn can spoil two incoming leads, a separate reaction to each cannot',()=>{
  const a=obs(0),e=a.enemies[0];
  const p=prepareExchange({...a,enemies:[e,{...e,id:'other'}]},hull,16,false,true);
  for(const q of p.sources)q.c={...q.c,flight:14};
  const model={motion:{turning_radius_km:.8,rudder_rate_per_second:.25,propulsion:{max_forward:35}}};
  const make=dist=>{
    const states=Array.from({length:33},(_,i)=>({i,x:i===19?dist:0,n:.044*i,h:i===19?90:0,speed:33}));
    return {states,steps:states.map(()=>[2,0]),poses:states.map(s=>[s.x,s.n,s.h]),gap:1,
      minShip:7,end:states.at(-1),closing:true,away:0};
  };
  const one=make(0),two=make(.24),step=s=>({...two.states[s.i+1]});
  const test=v=>turnPass(p,v,model,{step},{trackingKm:.08});
  assert.equal(test(two)?.openSamples,2);
  assert.equal(test(one),null);
  p.sources.pop();
  assert.equal(test(one)?.openSamples,1);
});

test('a distant missing battery contributes its reachable sector without disabling the measured opponent',()=>{
  const source=obs(3);
  const hidden={...source.enemies[0],id:'X',x:19.4,n:0,visible:false,lastSeenAge:40,uncertainty:4,
    profile:{...source.enemies[0].profile,maxSpeed:32},fireCycle:null,exchangeClock:null};
  const scene={...source,enemies:[...source.enemies,hidden]};
  const known=prepareExchange(source,hull,16,true);
  const plan=prepareExchange(scene,hull,16,true);
  assert.ok(plan?.shadows[0].disk);
  assert.equal(plan.shadows[0].until,undefined);
  assert.equal(plan.sources[0].c.until,known.sources[0].c.until);
  const line=h=>Array.from({length:33},()=>({x:0,n:0,h,speed:19}));
  assert.ok(pathPressure(plan,line(0)).value>pathPressure(known,line(0)).value);
  assert.equal(prepareExchange(scene,hull,16,false),null);
  assert.equal(prepareExchange(scene,hull,20,true),null);
  for(const patch of [{x:9},{uncertainty:0},{lastSeenAge:-1},{parameterId:0}]){
    assert.equal(prepareExchange({...source,enemies:[...source.enemies,{...hidden,...patch}]},hull,16,true),null);
  }
});
test('losing one flank preserves the other battery clock without granting the hidden ship a reload',()=>{
  for(const role of ['secondary_cruiser','secondary_battleship']){
    const q=obs(3,role);
    const lost={...q.enemies[0],id:'X',x:8,n:0,visible:false};
    q.enemies.push(lost);
    const track={id:'X',parameterId:lost.parameterId,age:4,operational:true,
      poses:Array.from({length:33},()=>[{x:8,n:0},{x:7.9,n:.1}])};
    q.lastSeenBattleships=[track];
    // Neither the long turn nor a proactive power change can lean on a guess.
    assert.equal(prepareExchange(q,hull),null);
    const timing=prepareExchange(q,hull,16,true);
    assert.equal(timing.sources.length,1);
    assert.equal(timing.shadows.length,1);
    const straight=h=>Array.from({length:33},()=>({x:0,n:0,speed:32,h}));
    const a=pathPressure(timing,straight(90)),b=pathPressure(timing,straight(0));
    assert.equal(a.lines[0].quiet,16);
    assert.equal(b.lines[1].near,90);
    assert.equal(b.lines[1].hot,16);
    assert.ok(!coversPass(a,b));
    assert.deepEqual(b,pathPressure({...timing,obs:{...q,fireTarget:'X'}},straight(0)));
    track.poses=track.poses.map(p=>p.concat(p));
    assert.deepEqual(pathPressure(timing,straight(0)),b);
    assert.equal(prepareExchange(q,hull,17,true),null);
    for(const invalid of [{operational:false},{age:70},{id:'N'},{parameterId:0},{poses:[]}]){
      assert.equal(prepareExchange({...q,lastSeenBattleships:[{...track,...invalid}]},hull,16,true),null);
    }
  }
});

test('a possible water track can add a broadside even when the stationary fix is bow on',()=>{
  const q=obs(3);
  const lost={...q.enemies[0],id:'lost',visible:false,x:0,n:3};
  q.enemies.push(lost);
  const track={id:'lost',parameterId:lost.parameterId,age:30,operational:true,
    poses:Array.from({length:33},()=>[{x:3,n:0},{x:1,n:1}])};
  q.lastSeenBattleships=[track];
  const p=prepareExchange(q,hull,16,true);
  const positions=Array.from({length:33},()=>({x:0,n:0,h:0,speed:32}));
  const result=pathPressure(p,positions);
  assert.equal(result.lines[1].near,90);
  assert.equal(result.lines[1].armed,16);
  assert.equal(result.dual,0);
});

test('a forced turn away from crossfire can keep power on the same heading, without overriding a planned stop',()=>{
  const pl={torpedoHull:hull,model:{ownParameterId:3539908432,motion:{turning_radius_km:.87},
    mounts:[{base:0,sector:[-140,140],dead:[],barrels:4,rotationSpeedDegS:8}]},
    secondaryAllocator:()=>({allocations:[{fraction:1}]})};
  const q=obs(0);
  q.lineOfFire={mainClear:()=>true,secondaryClear:()=>true};
  q.mainRangeKm=20;
  q.impacts.set(10,[{...near,slope:.1,horizontalKmS:1.5,
    descending:[[-.4,-.6,60],[-.2,-.3,30],[0,0,0]]}]);
  const path=(gear,heading=0)=>({combo:{mode:'heading',target:'N',side:1,gear,heading},
    terminalSpeed:gear*11,minClear:.82,freedom:'free',maxDualRun:0,remaining:4+.03*gear,bbExposure:0,
    points:Array.from({length:33},(_,i)=>({x:0,n:0,h:0,speed:i<13?22:gear*11}))});
  const request={...path(4,130),maxDualRun:8};
  const run=(patch={},change={},test=()=>({}),candidate=path(1))=>
    guardedPass(pl,{...q,...patch},{...request,...change},path(0),[candidate],.09,
      (c,delay)=>({...path(c.gear),...test(c.gear,delay)}));
  assert.equal(run().note.selectedGear,1);
  assert.equal(run().note.stoppedSpeed,0);
  for(const gear of [0,-1])assert.equal(run({},{combo:path(gear).combo}),null);
  for(const patch of [{maxDualRun:0},{collision:1},{newTerrainCollision:1},{nearTorpedo:.001}])
    assert.equal(run({},patch),null);
  for(const patch of [{evasionCommitted:true},{grounded:true},{impacts:new Map()},
      {secondaryRangeKnown:false},{combatProfile:{solver:'knife_destroyer'}}])
    assert.equal(run(patch),null);
  for(const fail of [{minClear:.08},{maxDualRun:3},{freedom:'dead_end'},{shipCollision:.5},
      {torpedoRisk:.5},{remaining:6},{terminalSpeed:0}]){
    assert.equal(run({},{},(gear,delay)=>gear&&delay?fail:{}),null);
  }
  assert.equal(run({},{},undefined,path(2,4)),null);
  assert.equal(run({},{},undefined,path(-1)),null);
  assert.equal(run({},{},(g,d)=>g&&d?{points:path(g).points.map(p=>({...p,h:90}))}:{}),null);
});
test('earlier equivalent fire remains usable when more barrels come to bear later',()=>{
  const prior={first:4,at:4,count:4,best:4};
  assert.ok(retainsWindow(prior,{first:2.5,at:5.5,count:4,best:12}));
  assert.ok(!retainsWindow({...prior,best:8},{first:2.5,at:5.5,count:4,best:12}));
  assert.ok(retainsWindow({...prior,best:8},{first:2.5,at:5.5,count:4,best:12,opportunities:[{t:4,guns:8}]}));
});
test('partial fire at another target cannot command propulsion; a nearby salvo belongs to this battle only',()=>{
  const q=obs(2,undefined,null),d={strategy:{engagementWindow:{target:'N',side:1,angle:35,front:true,
    cruise:38,radius:.9,recover:2,helm:5}}},c={target:'N',mode:'track',angle:35,side:1,gear:2};
  const pl={model:{mounts:[{base:0,sector:[0,0],dead:[],rotationSpeedDegS:6}]}};
  q.enemies[0].fireCycle.batteryIn=4;
  const initial=fireAttention(q,hull);
  assert.equal(schedule(q,pl,d,c,initial).cycle,null);
  q.impacts.set(9,[near]);const fired=fireAttention(q,hull,initial);
  q.impacts.clear();
  const next=fireAttention({...q,now:51},hull,fired);
  assert.equal(schedule(q,pl,d,c,next).cycle,'restore_steerage');
  for(const patch of [{now:53},{now:49},{battleId:'other'},{salvoReview:null}])
    assert.equal(fireAttention({...q,...patch},hull,fired).threats.size,0);
  assert.equal(fireAttention({...q,battleId:undefined},hull).threats.size,0);
  assert.equal(exchangeProgram(pl,{...q,combatProfile:{solver:'knife_destroyer'}},{...d,combo:c}),null);
});
test('a fresh aim hint can justify preparing, never grants immunity on an empty record',()=>{
  const a=obs(0),b=obs(0,undefined,90);
  assert.equal(a.enemies[0].exchangeClock.aim.plausible,true);
  assert.equal(b.enemies[0].exchangeClock.aim.plausible,false);
  assert.equal(protectedThrough(b.enemies[0].exchangeClock,9),0);
  const unknown={...a.salvoObservation,aimHints:a.salvoObservation.aimHints.map(x=>({...x,age:3}))};
  const c=bindSalvos({...a,salvoObservation:unknown});
  assert.equal(c.enemies[0].exchangeClock.aim,undefined);
});
test('power, cover and firing candidates are mirrored for a chase and a retreat and keep side and target',()=>{
  for(const front of [false,true])for(const side of [-1,1]){
    const a={side,target:'E',mode:'track',angle:front?38:140,gear:2};
    const w={front,side,cruise:40,guardAngle:front?29:151,angle:a.angle,match:2,target:'E'};
    const orders=exchangeOffers({cycle:'restore_steerage',imminent:true,firing:false},w,a,{speed:20});
    assert.ok(orders.some(o=>o.angle===w.guardAngle&&o.gear===4));
    assert.ok(orders.every(o=>o.target===a.target&&o.side===side));
  }
});
test('an observed cruiser SAP volley uses its own ricochet limits without relabelling HE or AP',()=>{
  const shot={...near,light:true,ammo:4262445808,profile:projectileProfile(4262445808)};
  assert.equal(shot.profile.type,'CS');
  const hit=(p,h)=>salvoRisk([p],Array.from({length:33},()=>({x:0,n:0,h})),hull);
  const from=hit(shot,27),to=hit(shot,8);
  assert.deepEqual(from.contact,to.contact);
  assert.ok(from.total>to.total);
  assert.ok(contactChange([shot],from,to)?.drop>0);
  const ap={...shot,ammo:4276076880,profile:projectileProfile(4276076880)};
  const he={...shot,profile:{...shot.profile,type:'HE'}};
  assert.equal(ap.profile.type,'AP');
  assert.equal(contactChange([he],hit(he,27),hit(he,8)),null);
  assert.ok(hit(ap,65).total>hit(ap,10).total);
});

test('a fresh distant torpedo fix has to miss the entire powered turn, including its middle',()=>{
  const {clearForTurn}=require('../wows_autopilot/torpedo_course');
  const obs={own:{x:0,n:0,speed:32},torpedoCourse:{blocking:false,uncertain:false},torpedoes:[],
    unresolvedTorpedoCount:1,unresolvedTorpedoPositions:[{x:25.3,n:0}]};
  assert.ok(clearForTurn(obs,hull,36));
  assert.ok(!clearForTurn(obs,hull,45));
  assert.ok(!clearForTurn({...obs,unresolvedTorpedoPositions:[]},hull,36));
  const shot={x:7,n:0,h:270,speed:150};
  const moving={...obs,unresolvedTorpedoCount:0,unresolvedTorpedoPositions:[],torpedoes:[shot]};
  assert.ok(!clearForTurn(moving,hull,40));
  assert.ok(clearForTurn({...moving,torpedoes:[{...shot,h:90}]},hull,40));
  for(const patch of [{torpedoCourse:null},{torpedoCourse:{blocking:true}},
    {evasionCommitted:true},{torpedoes:[{...shot,speed:NaN}]}])
    assert.ok(!clearForTurn({...moving,...patch},hull,40));
});
test('an AP exposure can improve with identical contact count; a harmless passing ray creates no such credit',()=>{
  const shot={...near,eta:4},points=h=>Array.from({length:33},()=>({x:0,n:0,h}));
  const before=salvoRisk([shot],points(42),hull),after=salvoRisk([shot],points(26),hull);
  assert.deepEqual(before.contact,after.contact);
  assert.equal(contactChange([shot],before,after).corrected,0);
  assert.equal(contactChange([shot],after,before),null);
  assert.equal(contactChange([shot],salvoRisk([shot],points(29),hull),after),null);
  const he={...shot,profile:{type:'HE'}};
  assert.equal(contactChange([he],salvoRisk([he],points(42),hull),salvoRisk([he],points(26),hull)),null);
});
test('per-shot arrival precedes splash and is measured on the correct ship, even from a late reverse reference',()=>{
  const terminal={ux:0,un:-1,dt:.22,dk:.30,horizontalKmS:1.5,slope:.12,
    knots:[[-.4,-.60,75],[-.3,-.45,53],[-.2,-.30,36],[-.1,-.15,18],[0,0,0]]};
  const ray=interceptRay({...near,ux:0,un:1,n:.12,terminal});
  assert.equal(ray.n,-.18);assert.equal(ray.un,-1);assert.equal(ray.eta,5.22);
  const h=impactHull(3539908432,hull);
  assert.ok(h.shape&&h.shape.columns>50);
  assert.ok(sectionGap(h.shape,0,0,6,0,0,7)<0);
  assert.equal(impactHull(4074714928,hull).shape,undefined);
  const centre=sweepRay(ray,Array(33).fill({x:0,n:0,h:90}),h);
  assert.ok(centre.gap<=0&&centre.time<ray.eta);
  const away=sweepRay(ray,Array(33).fill({x:.5,n:0,h:90}),h);
  assert.ok(away.gap>0);
  const bad={...near,terminal:{...terminal,knots:[]}};
  assert.equal(interceptRay(bad),bad);
});
test('ripple delivery rechecks the same programme without extending a light salvo over a new heavy one',()=>{
  const old={at:1,release:4,waves:new Set(['N/8/10']),arrivals:[{id:'N',at:6}]};
  const arriving={...near,group:9,shotId:11};
  assert.ok(sameWave(old,[near,arriving],1.5));
  assert.ok(sameWave(old,[arriving],2));
  assert.ok(!sameWave(old,[arriving],4));
  assert.ok(!sameWave(old,[{...near,light:true},{...arriving,source:'S'}],1.5));
  assert.ok(!sameWave(old,[{...near,source:'S'}],1.5));
});
test('a moving hull at the arrival timestamp is not led a second time across the next island',()=>{
  const q=obs(0),seen=[];
  const reviewed=reviewIncoming({...q,applied:{gear:3,rudder:1}},{incoming:(e,p,lead)=>{
    seen.push(lead);return {clear:!lead};}},{motion:{step:s=>s}});
  assert.equal(typeof seen[0],'function');
  assert.equal(reviewed.incomingAtImpact(q.enemies[0],q.own),true);
  assert.equal(seen[1],null);
});
test('gun direction, delayed release and unknown mounts remain distinct inputs',()=>{
  const e=obs(0).enemies[0].exchangeClock;
  assert.ok(e.slew>0);
  const away={...e,aim:{age:.1,bearing:75,rangeError:3,plausible:false}};
  const earlier=directionalLoad(away,180,9,0);
  assert.ok(earlier>0&&earlier<1);
  assert.equal(directionalLoad(away,180,9,60),1);
  assert.equal(protectedThrough(away,9),0);
  assert.ok(directionalLoad({...away,sync:[{index:0,bearing:180,age:.1}]},180,9,0)>earlier);
  assert.equal(directionalLoad({...away,aim:null},180,9,0),1);
});
test('a turn is possible with long flight and sufficient measured hull movement even without observed fire',()=>{
  const q=obs(0),M={motion:{turning_radius_km:.8,propulsion:{max_forward:35}}};
  const plan=prepareExchange(q,hull),r={trackingKm:.08};
  const point=t=>({x:t*.09,n:0,h:t<1?40:t<6?90:25,speed:33,courseSlip:0});
  const states=Array.from({length:33},(_,j)=>point(j*.5));
  const value={states,steps:states.map(()=>[4,0]),poses:states.map(p=>[p.x,p.n,p.h]),closing:true,gap:1,
    end:states.at(-1),minShip:7,away:0};
  const sim={step:p=>p};
  plan.sources[0].c.flight=14;
  assert.equal(turnPass(plan,value,M,sim,r),null);
  const s2=states.map((p,j)=>({...p,h:j<17?0:j<25?90:18,x:j<17?0:j*.06}));
  const turn={...value,states:s2,poses:s2.map(p=>[p.x,p.n,p.h]),end:s2.at(-1)};
  assert.ok(turnPass(plan,turn,M,sim,r)?.openSamples>0);
  plan.sources[0].c.flight=.7;
  assert.equal(turnPass(plan,turn,M,sim,r),null);
  plan.sources[0].c.until=28;
  assert.ok(turnPass(plan,turn,M,sim,r).reloadSamples>0);
  assert.equal(turnPass(plan,{...turn,gap:.04},M,sim,r),null);
});
test('a torpedo tie-break cannot change a viable evasion, reduce a clearance or bypass the shore',()=>{
  const ctx={current:{telegraph:4,rudder:0},age:0,ownHull:hull,
    fireReview:points=>({peak:points.at(-1).heading_deg,beam:0,pressure:points.at(-1).heading_deg,radius:.9})};
  const start={heading_deg:15,x:0,north:0};
  const model={advance:(s,c)=>({...s,heading_deg:s.heading_deg+Math.abs(c.rudder)})};
  const base={phases:[{at:0,rudder:-2,telegraph:4}],gear:4,rudder:-2,points:Array(33).fill(start),
    raw:-.03,robust:-.123,byId:{a:{raw:-.03,robust:-.123}}};
  const other={...base,rudder:-1,phases:[{at:0,rudder:-1,telegraph:4},{at:4,rudder:0,telegraph:4}]};
  const run=(p=other,allow=true)=>equalContactExit(base,[base,p],model,start,ctx,[],()=>allow);
  assert.equal(run().best,other);
  assert.equal(run(other,false),null);
  assert.equal(run({...other,raw:.01}),null);
  assert.equal(run({...other,robust:-.13}),null);
  assert.equal(run({...other,byId:{a:{raw:-.04,robust:-.13}}}),null);
});
