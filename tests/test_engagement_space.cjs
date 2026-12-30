'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {K}=require('../wows_autopilot/sustained_tactics.js');
const roles=require('../assets/fleet/roles.json').roles;
const {isolatedForecast,observeBatteries,lightPressure,contactTrack,scene,propagate,
  routeFits,launchWindow,launchPrior,pressure,convergingFire,prospects,stationOrder,contactResponse}=require('../wows_autopilot/engagement_space.js');

const hit=(group=1,ammo=4241474544)=>({source:40164,sourceVehicle:386120,sourceVisible:true,
  light:true,group,shotId:group*4,ammo,eta:6,travelKm:9,x:0,n:0,ux:0,un:-1});
test('the same possible discharge cannot consume a second reload before that battery cycles',()=>{
  const c={until:0,reload:34,aim:{plausible:true,age:.1}};
  const use=launchWindow(c),start=use(0,8,1);
  let sum=start.spent,prev=start.spent;
  for(let t=3;t<=24;t+=3){
    const q=use(t,8,1);
    assert.ok(q.spent>0&&q.spent<prev);
    sum+=q.spent;
    prev=q.spent;
  }
  assert.ok(sum<=1);
  assert.deepEqual(launchWindow(c)(0,8,1),start);
  assert.equal(launchWindow({...c,until:10})(5,8,1).weight,0);
  assert.ok(use(27.5,8,1).spent>prev);
  assert.equal(c.until,0);
});
test('aim and distance give a transient prior, never a blind side or a fictitious immunity',()=>{
  const at={reload:30,until:0,aim:{plausible:true,age:0}};
  const away={...at,aim:{plausible:false,age:0}},unknown={...at,aim:null};
  for(const d of [6,10,13,17]){
    const [a,b,c]=[at,unknown,away].map(source=>launchWindow(source)(0,d,1).weight);
    assert.ok(a>b&&b>c&&c>0);
    assert.ok(Math.abs(launchPrior(away,40,d).probability-launchPrior(at,40,d).probability)<1e-5);
  }
  assert.ok(Math.abs(launchPrior(unknown,0,10.01).probability-launchPrior(unknown,0,9.99).probability)<.001);
  const cold=launchWindow(unknown);
  assert.equal(cold(0,11,0).spent,0);
  assert.equal(cold(3,11,1).spent,launchWindow(unknown)(3,11,1).spent);
});
function observed(parameterId=4076779504){
  return {now:100,battleId:'run',own:{x:0,n:0,h:0,speed:0},
    enemies:[{id:40164,parameterId,kind:'Cruiser',visible:true,active:true,x:0,n:9}],
    salvoReview:{shells:[],ownBurning:false}};
}

test('additional rollouts never populate, evict or replace the navigation swing cache',()=>{
  const main=new Map([[10,'steady']]),p={swingCache:main};
  const value=isolatedForecast(p,()=>{
    assert.notEqual(p.swingCache,main);
    p.swingCache.set(10,'bend');
    assert.throws(()=>isolatedForecast(p,()=>{p.swingCache.clear();throw Error('stop');}),/stop/);
    assert.equal(p.swingCache.get(10),'bend');
    return 5;
  });
  assert.equal(value,5);
  assert.equal(p.swingCache,main);
  assert.deepEqual([...main],[[10,'steady']]);
});
test('interleaved Cleveland packets 25/240 cannot restart an old clock or alter a measured HE round',()=>{
  const o=observed(),e=o.enemies[0];
  o.salvoReview.shells=[hit(2),hit(3)];
  const book=observeBatteries(o),third=book.shots.get(e.id);
  assert.equal(third.group,3);
  assert.equal(third.type,'HE');
  assert.equal(lightPressure(o,book,e),null);
  o.now+=.5;
  o.salvoReview.ownBurning=true;
  o.salvoReview.shells=[{...hit(3),eta:5.7},hit(2)];
  observeBatteries(o,book);
  assert.equal(book.shots.get(e.id),third);
  const next=lightPressure(o,book,e);
  assert.equal(next.card.type,'AP');
  assert.equal(next.evidence,'burning_after_observed_HE');
  assert.equal(third.type,'HE');
  assert.deepEqual(o.salvoReview.shells.map(v=>v.ammo),[4241474544,4241474544]);
  o.salvoReview.shells.push(hit(4));
  observeBatteries(o,book);
  assert.equal(book.shots.get(e.id).group,4);
  o.now+=.01;
  o.salvoReview.shells=[];
  assert.equal(observeBatteries({...o,battleId:'other'},book).shots.size,0);
  assert.equal(observeBatteries({...o,now:o.now+3},book).shots.size,0);
  assert.equal(observeBatteries({...o,now:o.now-1},book).shots.size,0);
  assert.equal(observeBatteries({...o,enemies:[]},book).shots.size,0);
});
test('AP and SAP pressure requires a verified main salvo from that ship into the receiver corridor',()=>{
  for(const [id,ammo,type]of [[4181636432,4276076880,'AP'],[4181636848,4262445808,'CS']]){
    const o=observed(id),e=o.enemies[0],round=hit(4,ammo);
    for(const bad of [{x:1.3},{sourceVisible:false},{confirmedLate:true},{eta:0},{ammo:0},
      {source:1111},{light:false},{group:undefined},{shotId:null},{sourceVehicle:0}]){
      o.salvoReview.shells=[{...round,...bad}];
      assert.equal(observeBatteries(o).shots.size,0);
    }
    o.salvoReview.shells=[round];
    const b=observeBatteries(o);
    assert.equal(lightPressure(o,b,e).card.type,type);
    assert.equal(lightPressure(o,b,{...e,visible:false}),null);
    assert.equal(lightPressure(o,b,{...e,parameterId:4076779504}),null);
    assert.equal(lightPressure({...o,now:210},b,e),null);
  }
});
function scenario(role='secondary_cruiser',id=3539908432){
  const foe={kind:'Battleship',active:true,visible:true,id:'a',x:0,n:9,h:180,speed:0,
    profile:{binding:{mainBatteryAvailable:true},range:18},exchangeClock:{d:9,power:1,flight:5,until:0,
      scatter:.08,reload:25,ammo:4238328784,aim:{plausible:true}}};
  const o={now:100,battleId:'run',own:{x:0,n:0,speed:30,h:0},applied:{gear:4,rudder:0},
    combatProfile:{solver:roles[role].solver,role},enemies:[foe],salvoReview:{lag:.1},secondaryRangeKnown:true,
    engagementLine:{},lineReview:new Map([['a',{blocked:false}]]),secondaryRangeKm:12.5,mainRangeKm:20,
    incomingAtImpact:()=>true,lineOfFire:{arc:true,mainClear:()=>true,secondaryClear:()=>true},
    bank:[{available:true,readyAt:111,yaw:0,reloadSeconds:22}]};
  const r={field:{capsule:()=>[.4]},trackingKm:.12};
  const d={model:{ownParameterId:id,motion:{rudder_rate_per_second:.15,turning_radius_km:.9,
    propulsion:{max_forward:36}},mounts:[{base:0,sector:[-135,135],dead:[],rotationSpeedDegS:12,barrels:3}]},
    map:{widthKm:48,heightKm:48},planner:{torpedoHull:{axis:.2,beam:.026},salvoPostures:{bow:35,stern:139},
      secondaryAllocator:()=>({allocations:[{fraction:.75}]}),advance:(own,ctrl,ships,order,dt)=>{
        const v=own.speed*K*dt,h=own.h*Math.PI/180;
        ctrl.navigationWait=0;
        return {...own,x:own.x+v*Math.sin(h),n:own.n+v*Math.cos(h)};
      }}};
  const c={target:'a',mode:'heading',heading:0,side:1,gear:4};
  const s=scene(o,d,r);
  return {o,d,r,s,foe,c};
}
test('the same incoming line applies to all secondary roles, independent of weapon preference',()=>{
  let count=0;
  for(const [role,g]of Object.entries(roles))for(const id of g.ships){
    if(g.solver!=='secondary_surface')continue;
    const {o,d,r,s,foe,c}=scenario(role,id);
    const leg=propagate(s,null,c,s.first);
    const complete=propagate(s,leg,c,s.span);
    assert.ok(s.span>=44&&s.span<=68&&s.first<s.span);
    assert.equal(leg.points.length,s.first*2+1);
    assert.equal(complete.points.length,s.span*2+1);
    assert.ok(routeFits(s,complete));
    const calm=pressure(s,leg);
    o.fireTarget='other';
    assert.deepEqual(pressure(s,leg),calm);
    const beam={points:leg.points.map(v=>({...v,h:90,speed:0}))};
    const crossed=pressure(s,beam);
    assert.ok(crossed.worst>calm.worst&&crossed.low>calm.low);
    const firing=prospects(s,leg);
    assert.ok(firing.late>0&&firing.tailGun>0);
    o.incomingAtImpact=()=>false;
    assert.equal(pressure(s,beam).cost,0);
    assert.ok(pressure(s,beam).screen>0);
    o.incomingAtImpact=()=>true;
    foe.exchangeClock.until=s.first+1;
    assert.equal(pressure(s,beam).cost,0);
    delete foe.exchangeClock;
    assert.equal(scene(o,d,r),null);
    count++;
  }
  assert.ok(count>=6);
});
test('a pressure estimate depends on overlapping arrival windows, not on the chosen target or just the count',()=>{
  const {o,d,r,foe}=scenario();
  const second={...foe,id:'b',x:8,n:0,exchangeClock:{...foe.exchangeClock}};
  o.enemies.push(second);
  const s=scene(o,d,r),sample=()=>convergingFire(s,o.own,10);
  const load=sample();
  assert.ok(load>0);
  o.fireTarget='b';
  assert.equal(sample(),load);
  second.exchangeClock.until=16;
  assert.equal(sample(),0);
  second.exchangeClock.until=0;
  o.incomingAtImpact=e=>e!==second;
  assert.equal(sample(),0);
  o.incomingAtImpact=()=>true;
  assert.equal(convergingFire(s,o.own,1),0);
  assert.ok(convergingFire(s,{...o.own,speed:0},10)>load);
});
test('an unclocked cruiser can add fire over a crossing but cannot invent an AP shot',()=>{
  const {o,d,r}=scenario();
  o.enemies.push({id:'ca',active:true,visible:true,h:270,kind:'Cruiser',x:6,n:0,
    profile:{binding:{mainBatteryAvailable:true},range:15},parameterId:4076779504});
  const s=scene(o,d,r);
  assert.equal(s.light.length,0);
  assert.ok(convergingFire(s,o.own,12)>0);
  o.lineOfFire.mainClear=()=>false;
  assert.equal(convergingFire(s,o.own,12),0);
  assert.equal(o.salvoReview.shells,undefined);
});
test('a shore mask that only covers one side removes only that battery, not the opportunity on the other side',()=>{
  const {o,d,r,c,foe}=scenario();
  o.enemies.push({...foe,id:'b',x:9,n:0});
  const s=scene(o,d,r),path=propagate(s,null,c,16);
  const both=pressure(s,path);
  o.incomingAtImpact=e=>e.id==='a';
  const one=pressure(s,path);
  assert.ok(one.cost>0&&one.peak<both.peak&&one.screen>0);
  assert.ok(prospects(s,path).sec>0);
  o.lineOfFire.secondaryClear=()=>false;
  assert.equal(prospects(s,path).sec,0);
});
test('forecast clips contact at its shore and rejects navigation through banks, allies and torpedoes',()=>{
  const {o,s,foe,c,r}=scenario();
  const moving={...foe,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:.1,northKmPerSecond:0}};
  const track=contactTrack(moving,{...o,waterGap:p=>.35-p.x},44);
  assert.equal(track.end,3);
  assert.deepEqual(track.pos(5),track.pos(3));
  const path=propagate(s,null,c,16);
  r.field.capsule=()=>[.1];
  assert.equal(routeFits(s,path),false);
  r.field.capsule=()=>[1];
  o.allies=[{x:0,n:.1,h:0,vx:0,vn:0}];
  assert.equal(routeFits(s,path),false);
  o.allies=[];
  o.torpedoes=[{x:0,n:.5,h:180,speed:50}];
  assert.equal(routeFits(s,path),false);
  assert.deepEqual(o.applied,{gear:4,rudder:0});
});
test('no station or pulse may displace an urgent torpedo, grounding or another solver',()=>{
  for(const extra of [{evasionCommitted:true},{torpedoViewTarget:'B'},{grounded:true},
      {unresolvedTorpedoCount:1},{combatProfile:{solver:'knife_destroyer'}}]){
    const {o,d,r,c}=scenario(),m={...o,...extra},decision={combo:c,strategy:{engagementWindow:{}}};
    assert.equal(stationOrder(m,decision,d,r,{x:1,n:2}),null);
    assert.equal(contactResponse(m,d,r,decision,c,{x:1,n:2},new Map()),null);
    assert.deepEqual(decision.strategy,{engagementWindow:{}});
  }
});

test('same projected crossing is costly at the same time and free when a friendly has already passed',()=>{
  const {s,o}=scenario();
  const {formationTraffic}=require('../wows_autopilot/formation_approach');
  o.allies=[{x:0,n:0,h:0,vx:0,vn:32*K}];
  const poses=Array.from({length:81},(_,i)=>[-1+.05*i,.86,90]);
  assert.equal(formationTraffic(s,poses),Infinity);
  assert.equal(formationTraffic(s,poses,85),0);
  o.allies[0].active=false;
  assert.equal(formationTraffic(s,poses),0);
  o.allies[0].active=true;delete o.allies[0].h;
  assert.equal(formationTraffic(s,poses),Infinity);
});

test('an unrelated report cannot cancel a move away from it, but an effective contact can',()=>{
  const {outsideApproach}=require('../wows_autopilot/formation_approach');
  for(const [role,group]of Object.entries(roles))for(const id of group.ships){
    if(group.solver!=='secondary_surface')continue;
    const {o,d,foe}=scenario(role,id);
    const line={seen:new Set([foe.id]),engaged:new Set(),belongs:()=>false};
    const leg={point:{x:-13.30,n:6.16}};
    Object.assign(o.own,{x:-7.33,n:8.91});
    Object.assign(foe,{x:11.98,n:-7.22,profile:{range:24.135,maxSpeed:45}});
    const check=()=>outsideApproach(o,line,d.model,leg);
    assert.equal(check(),true);
    assert.equal(outsideApproach(o,line,d.model,{point:{x:0,n:0}}),false);
    const copy={...foe,x:7,id:'closer'};o.enemies.push(copy);
    assert.equal(check(),false);
    o.enemies.pop();o.impacts=new Map([['a',[]]]);
    assert.equal(check(),false);
    o.impacts.clear();foe.visible=false;foe.lastSeenAge=24;
    assert.equal(check(),false);
    foe.visible=true;line.belongs=()=>true;
    assert.equal(check(),false);
    line.belongs=()=>false;line.seen.add('unknown');
    assert.equal(check(),false);
  }
});

test('routed reference compares a real bend, never invents a crossing on a projected destination',()=>{
  const {routedReference}=require('../wows_autopilot/formation_approach');
  const {o,d,r}=scenario();
  const point={x:0,n:9},via={x:0,n:4.6},leg={kind:'covered_entry',direct:false,point};
  const s={obs:o,director:d,radius:.9,speed:30*K,router:r,edge:r.trackingKm};
  const route={points:[via,point],reachable:true};
  r.route=()=>route;o.allies=[];
  const result=routedReference(s,leg);
  assert.ok(result?.routed&&result.ship.n>=7.5&&result.clear>.12);
  for(const key of ['clearanceRecovery','projectedDestination']){
    route[key]=true;assert.equal(routedReference(s,leg),null);delete route[key];
  }
  r.field.capsule=()=>[.01];
  assert.equal(routedReference(s,leg),null);
});

test('a reference exit must expire on its own clock and cannot be replayed after a gap',()=>{
  const {continuationClock}=require('../wows_autopilot/engagement_space');
  const relay={due:116,end:120,heading:116,gear:2};
  const state={at:100,battle:'A',relay};
  for(let now=101;now<=119;now++){
    assert.equal(continuationClock(state,now,'A').due,116);
    state.at=now;
  }
  assert.equal(continuationClock(state,120,'A'),null);
  assert.equal(continuationClock(state,119,'B'),null);
  assert.equal(continuationClock(state,118,'A'),null);
  assert.equal(continuationClock({...state,at:115},119,'A'),null);
  assert.equal(continuationClock({...state,relay:{...relay,gear:NaN}},119,'A'),null);
});
