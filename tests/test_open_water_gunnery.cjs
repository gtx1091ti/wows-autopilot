'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {resolve}=require('node:path');
const {BattleDirector,targetPredictor}=require('../wows_autopilot/battle_director');
const {ownModel,battery}=require('../wows_autopilot/fleet_weapons');
const {seedBank,signed,bearing,moveControls,distance,K,trainBank}=require('../wows_autopilot/sustained_tactics');
const {legalContact,gunWindows,makeTrack,envelopeFor,fleetRisk,roundsInFlight,
       shellCost,pathFor}=require('../wows_autopilot/open_water_gunnery');
const {model:defaults}=require('../output/board-planner-input.json');
const [marceau,barbiano,khabarovsk,delny]=[4074649424,3550361328,4179506640,3864933840];
const roster=[marceau,barbiano,khabarovsk,delny];
// Use the real motion recipe and armament, including traverse time and dead sectors.
const motion=JSON.parse(execFileSync(process.env.PYTHON||'python',['-B','-c',
  'import json;from wows_autopilot.fleet_motion import fleet_model, resolve;'+
  'print(json.dumps({p:fleet_model(resolve(p))[1] for p in ['+roster+']}))'],
  {cwd:resolve(__dirname,'..'),encoding:'utf8'}));
function foe(id,x,n,kind='Battleship',h=0,speed=27){
  return {id,x,n,h,kind,speed,active:true,visible:true,parameterId:4276041424,yaw:0,
    profile:{binding:{kind,mainBatteryAvailable:true},main:1,range:20,baseSpeedKnots:30,
      torpedoCapable:kind==='Destroyer'}};
}
function setup(id=marceau,enemies=[foe('B',9,0)],initial={}){
  const model=ownModel(defaults,motion[id],id);
  const director=new BattleDirector(model,{mapName:'IDS_SPACES/00_CO_OCEAN',widthKm:36,heightKm:36,
      obstacles:[],searchWaypoints:[{x:0,n:8}]},{navigationIntervalSeconds:.5});
  director.planner.independentHelm=true;
  const own={x:0,n:0,h:0,speed:model.motion.propulsion.max_forward*.9,yaw:0,rudder:0,gear:4,
      enginePreviousGear:4,turnDrag:0,courseSlip:0,power:1,down:false,cruising:true,...initial};
  const bank=seedBank(model,enemies.length?signed(bearing(own,enemies[0])-own.h):0);
  const obs={battleId:'control',now:20,own,enemies,bank,allies:[],torpedoes:[],healthFraction:1,
    mainRangeKm:battery(id).main_range_m/1000,applied:{rudder:0,gear:4},combatProfile:model.combatProfile,
    mapBounds:{xmin:-18,xmax:18,nmin:-18,nmax:18}};
  return {director,obs,model};
}

test('both usable banks come from actual working mounts on each open-water hull',()=>{
  const rows=[[marceau,8,28,153,27,153],[barbiano,16,71,109,71,109],
              [khabarovsk,8,40,148,40,148],[delny,6,28,152,28,152]];
  for(const [id,count,lo,hi,rlo,rhi]of rows){
    const {model,obs,director}=setup(id);
    assert.equal(model.combatProfile.solver,'open_water_gunnery');
    assert.equal(model.mainAmmoId,battery(id).shells[id===barbiano?'CS':'HE'].id);
    const a=gunWindows(model,obs.bank);
    assert.deepEqual(a.spans.map(w=>[w.side,w.barrels,w.lo,w.hi]),[[-1,count,lo,hi],[1,count,rlo,rhi]]);
    const d=director.decide(obs);
    assert.equal(d.strategy.openWater.gunWindows.possible,count);
    assert.equal(d.combo.target,'B');
    assert.equal(d.strategy.openWater.fullBankFraction,1);
    assert.equal(d.strategy.phase,'parallel');
    assert.equal(d.weaponReleaseAuthorized,false);
    assert.equal(d.execute,false);
    obs.bank[1].available=false;
    assert.equal(director.decide(obs).strategy.openWater.gunWindows.possible,count-model.mounts[1].barrels);
  }
});
test('tactical dispersion, arcs, and SAP penetration agree with the observed battery',()=>{
  const {gunFor,plate,flight,dispersion}=require('../wows_autopilot/gunnery');
  for(const pid of roster){
    const b=battery(pid);
    for(const s of Object.values(b.shells)){
      const gun=gunFor(pid,s.id);
      assert.deepEqual(gun.arcs,b.main.map(({base,dead,barrels,sector,rotation})=>
        ({base,dead,barrels,sector,rotation})));
      assert.ok(dispersion(gun,8).horizontal>0);
      assert.ok(flight(s.id,8).seconds>0);
    }
  }
  const normal=4193239792,high=4192191216;
  const a=flight(normal,9),b=flight(high,9);
  assert.equal(a.seconds,b.seconds);
  assert.deepEqual([a.penetration,b.penetration],[26,34]);
  assert.equal(plate(normal,a,32,0).pass,0);
  assert.equal(plate(high,b,32,45).pass,1);
  assert.equal(plate(high,b,32,75).pass,0);
  assert.equal(gunFor(barbiano,high).reload,3.71);
});
test('a destroyer beyond 8 km remains a legal lower-priority target',()=>{
  const dd=foe('D',0,8,'Destroyer');
  const {obs,director}=setup(barbiano,[foe('B',9,0),dd]);
  assert.equal(legalContact(dd,obs.own,12),true);
  assert.equal(legalContact({...dd,visible:false},obs.own,12),false);
  assert.equal(legalContact({...dd,n:8.001},obs.own,12),true);
  assert.equal(legalContact({...dd,n:12.001},obs.own,12),false);
  assert.equal(legalContact({...dd,observedRangeKm:8.001},obs.own,12),true);
  assert.equal(legalContact({...dd,observedRangeKm:12.001},obs.own,12),false);
  assert.equal(legalContact({...dd,observedRangeKm:NaN},obs.own,12),false);
  assert.equal(legalContact(dd,obs.own,7),false);
  obs.trainedTarget='B';
  const select=director.decide(obs);
  assert.equal(select.combo.target,'B');
  assert.ok(select.strategy.openWater.firingCandidates.includes('D'));
  obs.enemies=[dd];obs.now++;
  const inside=director.decide(obs);
  assert.equal(inside.combo.target,'D');
  obs.commitment=inside.combo;obs.now++;dd.n=8.002;
  const outside=director.decide(obs);
  assert.equal(outside.combo.target,'D');
  assert.ok(outside.strategy.openWater.currentPressure.seen>0);
  assert.deepEqual(outside.strategy.openWater.firingCandidates,['D']);
  assert.equal(outside.strategy.openWater.supplementalTarget,'D');
  obs.enemies=[dd,foe('B',9,0)];
  obs.trainedTarget='D';obs.now++;
  assert.equal(director.decide(obs).combo.target,'B');
  obs.enemies=[dd];
  dd.visible=false;dd.n=6;dd.lastSeenAge=3;
  assert.equal(director.decide(obs).combo.target,null);
});
test('Marceau frame 1059 can shoot Oland without steering away from the returning BB',()=>{
  const bb=foe('B',13.86,0,'Battleship',90,19);
  const dd=foe('D',0,9.62,'Destroyer',180,28);
  const {obs,director}=setup(marceau,[bb,dd]);
  const a=director.decide(obs);
  assert.equal(a.combo.target,'D');
  assert.equal(a.strategy.openWater.reference,'B');
  assert.equal(a.strategy.openWater.supplementalTarget,'D');
  assert.equal(a.strategy.goal,'approach_open_flank');
  assert.equal(a.weaponReleaseAuthorized,false);
  const blocked=setup(marceau,[bb,dd]);
  blocked.director.ballistic=null;
  blocked.director.map.obstacles=[{x:0,n:4.5,radiusKm:1.45}];
  assert.equal(blocked.director.decide(blocked.obs).combo.target,null);
  const hidden=setup(marceau,[bb,{...dd,visible:false}]);
  assert.equal(hidden.director.decide(hidden.obs).combo.target,null);
});
test('physical danger is independent of selected gun victim, side or broadside',()=>{
  const {obs,model}=setup();
  const close=foe('1',8,0),flank=foe('2',8,.4);
  const tracks=[close,flank].map(e=>makeTrack(e,targetPredictor));
  const env=envelopeFor(obs,model,tracks);
  const danger=(rows,pose=obs.own)=>fleetRisk(obs,rows,pose,0,env);
  const local=danger(tracks);
  assert.ok(local.loss>danger(tracks.slice(0,1)).loss);
  const cross=danger([tracks[0],makeTrack(foe('3',-8,.4),targetPredictor)]);
  assert.ok(cross.loss>local.loss&&cross.cross>local.cross);
  assert.ok(danger([makeTrack(foe('X',4,0),targetPredictor)]).loss>local.loss);
  obs.trainedTarget='2';obs.commitment={side:-1,target:'1'};
  assert.deepEqual(danger(tracks,{...obs.own,h:90}),local);
  obs.commitment={side:1,target:'2'};
  assert.deepEqual(danger(tracks,{...obs.own,h:270}),local);
  const masked={...close,incomingReviewed:true,incomingBlocked:true};
  assert.equal(danger([makeTrack(masked,targetPredictor)]).seen,0);
});
test('a salvo window cannot admit a still obstructed target or a hidden one',()=>{
  const {obs,director}=setup();
  director.ballistic=null;
  director.map.obstacles=[{x:4.5,n:0,radiusKm:1.45}];
  const hold=director.decide(obs);
  assert.equal(hold.combo.target,null);
  assert.equal(hold.strategy.goal,'open_gun_lane');
  assert.ok(hold.strategy.navigation.reachable);
  assert.ok(hold.strategy.openWater.clearOffers>0);
  director.map.obstacles=[];obs.now++;
  assert.equal(director.decide(obs).combo.target,'B');
  obs.enemies[0].visible=false;obs.enemies[0].lastSeenAge=2;obs.now++;
  assert.equal(director.decide(obs).combo.target,null);
});

test('the same hull can press or open range on the same flank, without a tactical hard angle',()=>{
  for(const id of roster){
    for(const retreat of [true,false]){
      const e=foe('B',0,retreat?6:11,'Battleship',retreat?180:0,27);
      const {obs,director}=setup(id,[e],{h:retreat?90:32});
      const d=director.decide(obs),atStart=distance(obs.own,e);
      const path=pathFor(director.planner,obs,{...d.combo,next:d.strategy.openWater.transition},36);
      const projected=distance(path.at(-1),makeTrack(e,targetPredictor).at(36));
      assert.ok(d.strategy.openWater.clearOffers>0);
      assert.ok(retreat?projected>atStart:projected<atStart,
        JSON.stringify({id,retreat,projected,atStart,order:d.combo}));
    }
  }
});
test('both calibre groups enter the same physical dodge, which leaves the gun/route plan intact',()=>{
  const {obs,director}=setup(marceau);
  const reference=director.decide(obs);
  const path=pathFor(director.planner,obs,reference.combo,18);
  const p=path[20];
  const shell={eta:10,x:p.x,n:p.n,ux:0,un:-1,heightM:4,horizontalKmS:1.25,slope:.2};
  const light={...shell,eta:10.15,n:p.n+.03};
  const waves={impacts:new Map([[20,[shell]]]),otherGunfire:new Map([[20,[light]]])};
  assert.equal(roundsInFlight(waves).length,2);
  const first=shellCost([shell],path,director.planner.torpedoHull);
  assert.ok(first.total>0);
  for(const group of ['impacts','otherGunfire']){
    const sim=setup();
    sim.obs[group]=waves[group];
    const d=sim.director.decide(sim.obs);
    assert.deepEqual(d.combo,reference.combo);
    assert.equal(d.strategy.shortManeuver.selected,true);
    assert.ok(d.strategy.shortManeuver.projected.total<d.strategy.shortManeuver.baseline.total);
    assert.ok(d.salvoPreview.length>=31);
    assert.equal(d.steeringCombo.target,'B');
    const cmd=sim.director.command(sim.obs.own,sim.obs.enemies,d.steeringCombo,sim.obs.now,sim.obs.applied);
    const input=d.strategy.shortManeuver.input;
    assert.deepEqual(cmd,{gear:input.gear,rudder:input.rudder});
    // Restore the underlying command on the first clean observation.
    sim.obs.now+=.5;sim.obs.commitment=d.combo;sim.obs[group]=new Map();
    const done=sim.director.decide(sim.obs);
    assert.equal(done.steeringCombo,undefined);
    assert.equal(done.combo.target,'B');
    assert.equal(done.combo.heading,reference.combo.heading);
  }
  const miss=setup();
  miss.obs.impacts=new Map([[20,[{...shell,x:p.x+1}]]]);
  const hold=miss.director.decide(miss.obs);
  assert.deepEqual(hold.combo,reference.combo);
  assert.equal(hold.steeringCombo,undefined);
  assert.equal(hold.strategy.shortManeuver.selected,false);
});
test('a committed approach into a closing fork becomes a sustained attack from outside',()=>{
  const {obs,director,model}=setup(delny,[
    foe('L',-7.8,9.8,'Battleship',150,32),foe('R',7.8,9.8,'Battleship',210,32),
    foe('C',0,14,'Cruiser',180,31)]);
  let min=Infinity,eligible=0,all=0;
  for(let i=0;i<60;i++){
    const d=director.decide(obs);
    const cmd=director.command(obs.own,obs.enemies,d.combo,obs.now,obs.applied);
    obs.commitment=d.combo;
    const target=obs.enemies.find(e=>e.id===d.combo.target);
    if(target)eligible++;
    if(d.strategy.openWater.fullBankFraction>.75)all++;
    for(let j=0;j<2;j++){
      moveControls(obs.applied,cmd,true,.5);
      obs.own=director.planner.motion.step(obs.own,obs.applied.gear,obs.applied.rudder,.5);
      for(const e of obs.enemies){
        e.x+=Math.sin(e.h*Math.PI/180)*e.speed*K/2;
        e.n+=Math.cos(e.h*Math.PI/180)*e.speed*K/2;
        min=Math.min(min,distance(e,obs.own));
      }
      if(target)trainBank(model,obs.bank,signed(bearing(obs.own,target)-obs.own.h),.5);
      obs.now+=.5;
    }
  }
  assert.ok(min>7.2&&Math.abs(obs.own.x)>1.5,JSON.stringify({min,own:obs.own}));
  assert.ok(eligible>50&&all>30,JSON.stringify({eligible,all}));
});

const {standOff,quietUntil,travel,bindApproach}=require('../wows_autopilot/gunboat_space');
const {bindSalvos}=require('../wows_autopilot/salvo_cycle');
const {advancePlan}=require('../wows_autopilot/gunboat_courses');
function discharge(e,number,opts={}){
  const light=e.kind!=='Battleship';
  const baseReload=light?27:30;
  return {id:e.id,parameterId:e.parameterId,mounts:3,baseReload,light,
    fired:Array.from({length:number},(_,index)=>({index,interval:baseReload,age:1})),...opts};
}
function bind(obs,sources){
  const salvoObservation={state:'observed',clock:obs.now,sources,lag:.2,shells:[]};
  return bindSalvos({...obs,salvoObservation});
}
test('the gunboat publishes a single current, validated salvo receipt to the sandbox',()=>{
  const {obs,director}=setup(marceau);
  const log={state:'observed',clock:obs.now,sources:[discharge(obs.enemies[0],3)],lag:.2,shells:[]};
  const {strategy:s}=director.decide({...obs,salvoObservation:log});
  assert.equal(s.salvoObservation.state,'observed');
  assert.equal(s.salvoObservation.serverTimersKnown,false);
  assert.equal(s.salvoObservation.sources.length,1);
  assert.equal(s.salvoObservation.sources[0].id,obs.enemies[0].id);
  assert.equal(s.salvoReview,undefined);
  const stale=director.decide({...obs,now:obs.now+3,salvoObservation:log}).strategy;
  assert.equal(stale.salvoObservation.state,'unavailable');
  assert.equal(stale.salvoObservation.shells,undefined);
});
test('floor checks the continuous sweep, partial salvo, separate flanks and exact expiry',()=>{
  const a=foe('A',0,0,'Battleship',0,0),b=foe('B',0,16.1,'Battleship',0,0);
  const {obs}=setup(marceau,[a,b]);
  const toTrack=e=>makeTrack(e,targetPredictor);
  const p=s=>({x:0,n:s}),dip=[p(8.01),p(7.99),p(8.01)];
  const plain=toTrack(a);
  assert.equal(standOff([plain],[p(8),p(8)]).blocked,0);
  assert.equal(standOff([plain],dip).blocked,1);
  assert.equal(standOff([plain],[{x:-.05,n:7.99992},{x:.05,n:7.99992}]).blocked,1);
  const partial=toTrack(bind(obs,[discharge(a,2)]).enemies[0]);
  assert.equal(quietUntil(partial),0);
  assert.equal(standOff([partial],dip).newContacts,1);
  const full=bind(obs,[discharge(a,3)]).enemies.map(toTrack);
  assert.ok(quietUntil(full[0])>18);
  assert.equal(standOff(full,dip).blocked,0);
  const other=standOff(full,[p(8.05),p(8.15),p(8.05)]);
  assert.equal(other.blocked,1);
  assert.equal(other.firstContact,'B');
  const early=quietUntil(full[0])-.7;
  assert.equal(standOff(full,dip,early).blocked,1);
  assert.equal(standOff(full,dip,early-.2).blocked,0);
  const late=bind(obs,[discharge(a,3,{mounts:2})]);
  assert.equal(standOff(late.enemies.map(toTrack),dip).blocked,1);
});
test('8 km is a slow-speed guard, not a ban on a fast passing arc with an exit',()=>{
  const e=foe('A',0,0,'Battleship',0,0);
  const tr=makeTrack(e,targetPredictor);
  const escape={footprint:.14,radius:.7,displacement:.08,response:3};
  const path=(speed)=>[8.01,7.97,7.96,7.994,8.03].map(n=>({x:0,n,speed}));
  const risk=p=>standOff([tr],p,0,escape);
  const fast=risk(path(46));
  assert.equal(fast.blocked,0);
  assert.ok(fast.fastSeconds>0);
  assert.equal(risk(path(5)).blocked,1);
  assert.equal(risk(path(-46)).blocked,1);
  assert.equal(risk(path(46).slice(0,4)).blocked,1);
  const braking=path(46);braking[2].speed=0;
  assert.equal(risk(braking).blocked,1);
  const linger=path(46);
  linger.splice(3,0,...Array.from({length:40},()=>({...linger[2]})));
  assert.equal(risk(linger).blocked,1);
});
test('only a verified, reachable, equipped close pass can affect the gunboat route',()=>{
  const {admit}=require('../wows_autopilot/gunboat_pass');
  const e=foe('A',3.85,0);e.observedRangeKm=3.85;
  const list=[{tr:{e},d:3.85}];
  const q={id:e.id,parameter:e.parameterId,range:3.85,side:1,indices:[0],near:36,far:130,
           aim:90,speed:65*K,reach:9,train:1,arm:4,release:2};
  const args={own:{x:0,n:0},encounterOffer:q,torpedoPostureAuthorized:true,torpedoFit:{id:124,speed:65,rangeKm:9},
              torpedoAmmoId:124,readyTorpedoLaunchers:[0]};
  const m={torpedoMounts:[{arcs:{1:[35,131]},projectile:{id:124,armingTime:4}}]};
  const pass=(diff={},coast=false)=>admit({...args,...diff},m,list,{waterLine:()=>!coast});
  assert.equal(pass().target,list[0]);
  assert.equal(pass({},true),null);
  for(const diff of [{readyTorpedoLaunchers:[]},{readyTorpedoLaunchers:undefined},
     {torpedoPostureAuthorized:false},{torpedoAmmoId:63},{encounterOffer:{...q,indices:[0,0]}},
     {encounterOffer:{...q,side:-1}},{encounterOffer:{...q,parameter:123}}])assert.equal(pass(diff),null);
  e.observedRangeKm=4.01;
  assert.equal(pass(),null);
});
test('cruiser fire affects the open-water clock only with a verified mount set',()=>{
  const x=foe('X',0,10,'Cruiser',0,0);
  x.parameterId=3539908432;
  const {obs,model}=setup(khabarovsk,[x]);
  const before=makeTrack(x,targetPredictor);
  const after=makeTrack(bind(obs,[discharge(x,3)]).enemies[0],targetPredictor);
  const some=makeTrack(bind(obs,[discharge(x,1)]).enemies[0],targetPredictor);
  const wrong=makeTrack(bind(obs,[discharge(x,2,{mounts:2})]).enemies[0],targetPredictor);
  assert.ok(quietUntil(after)>15);
  assert.equal(quietUntil(some),0);
  assert.equal(quietUntil(wrong),0);
  const env=envelopeFor(obs,model,[before]);
  const power=r=>fleetRisk(obs,[r],obs.own,0,env);
  assert.ok(power(before).mass>power(some).mass&&power(some).mass>power(after).mass);
  assert.equal(fleetRisk(obs,[after],obs.own,30,env).mass,power(before).mass);
  const asCruiser=bind({...obs,combatProfile:{solver:'secondary_surface'}},[discharge(x,3)]);
  assert.equal(asCruiser.enemies[0].fireCycle,undefined);
  assert.ok(travel(before,10)>travel(before,8));
  assert.notEqual(travel(before,10),travel(bindApproach({parameterId:4276041424}),10));
});
test('only spend an engagement reserve when relative motion opens the firing lane',()=>{
 const {rangeReserve,returnSeconds}=require('../wows_autopilot/gunboat_continuity');
 const env={top:45,radius:.76,response:3,spool:3.8,cycle:3.,reach:13.5};
 const ship={x:0,n:0,h:0,speed:0};
 const contact=v=>({large:true,at:t=>({x:0,n:12.7+t*v})});
 const away=contact(.072),toward=contact(-.072);
 assert.ok(rangeReserve(away,ship,0,0,.8,env)<rangeReserve(toward,ship,0,0,.8,env));
 assert.equal(rangeReserve(away,ship,0,0,4,env),1);
 const end={...ship,h:180,speed:39};
 const reverse={...end,speed:-16};
 assert.ok(returnSeconds([away],reverse,0,env)<returnSeconds([away],end,0,env));
 assert.equal(returnSeconds([],end,0,env),0);
 // A better opportunity opening on the other side also counts.
 const second={large:true,at:()=>({x:0,n:-9})};
 assert.equal(returnSeconds([away,second],end,0,env),0);
});

test('a distant carrier affects positioning only when no current contact is sustainable',()=>{
 const {nextStation,stationCost}=require('../wows_autopilot/gunboat_continuity');
 const dying={tr:{life:{seconds:13,spread:6}},aim:{flight:7}};
 const q={x:0,n:28},env={reach:15.7,top:46,radius:.76,spool:3.8};
 const far={large:true,e:{active:true,visible:true,id:'CV'},at:()=>q};
 const obs={own:{x:0,n:0,h:0,speed:0}};
 const api={route:()=>({reachable:true,points:[q]})};
 const next=nextStation([far],[dying],[],obs,env,api);
 assert.equal(next.tr.e.id,'CV');
 assert.ok(stationCost(next,obs.own,{x:0,n:2,h:0,speed:29},env,api).loss<
     stationCost(next,obs.own,{x:0,n:-1,h:0,speed:-16},env,api).loss);
 assert.equal(nextStation([far],[dying,{tr:{life:null}}],[],obs,env,api),null);
 assert.equal(nextStation([far],[dying],[],obs,env,{route:()=>({reachable:false})}),null);
 assert.equal(nextStation([{...far,e:{...far.e,visible:false}}],[dying],[],obs,env,api),null);
 assert.equal(nextStation([{...far,large:false}],[dying],[],obs,env,api),null);
});

test('a receding battleship is followed through its turn and another nearer lane can take over',()=>{
  const enemy=foe('B',0,11,'Battleship',180,25);
  const {director,obs,model}=setup(khabarovsk,[enemy],{h:125,speed:-16,gear:-1,
    enginePreviousGear:-1,power:-2.3});
  obs.mainRangeKm=13.488;
  obs.applied.gear=-1;
  let pressure,switched=false,rejoined=false,near=Infinity,max=0;
  for(let t=0;t<212;t+=2){
    if(t===80){
      const a=bearing(obs.own,enemy)*Math.PI/180+.30;
      pressure=foe('C',obs.own.x+9.35*Math.sin(a),obs.own.n+9.35*Math.cos(a),
                   'Cruiser',a*180/Math.PI+180,31);
      obs.enemies.push(pressure);
    }
    if(t===114)obs.enemies=[enemy];
    const d=director.decide(obs);
    obs.commitment=d.combo;
    const target=obs.enemies.find(e=>e.id===d.combo.target);
    if(t<80)max=Math.max(max,distance(obs.own,enemy));
    if(t>=80&&t<114&&target===pressure)switched=true;
    if(t>114&&switched&&target===enemy)rejoined=true;
    for(let i=0;i<4;i++){
      const cmd=director.command(obs.own,obs.enemies,d.steeringCombo||d.combo,obs.now,obs.applied);
      if(target)trainBank(model,obs.bank,signed(bearing(obs.own,target)-obs.own.h),.5);
      moveControls(obs.applied,cmd,true,.5);
      obs.own=director.planner.motion.step(obs.own,obs.applied.gear,obs.applied.rudder,.5);
      for(const e of obs.enemies){
        const omega=e===enemy&&t>=18&&t<78?-3:0;
        e.h+=omega*.5;
        const az=e.h*Math.PI/180;
        const east=Math.sin(az)*e.speed*K,north=Math.cos(az)*e.speed*K;
        e.x+=east*.5;e.n+=north*.5;
        e.motionEstimate={speedIsMeasured:true,headingDeg:e.h,turnRateDegS:omega,
          turnRateSpanSeconds:8,turnRateResidualDeg:0,eastKmPerSecond:east,northKmPerSecond:north};
        near=Math.min(near,distance(obs.own,e));
      }
      obs.now+=.5;
    }
  }
  assert.ok(switched&&rejoined&&near>7.5&&max<obs.mainRangeKm,JSON.stringify({switched,rejoined,near,max}));
});

test('nominal timed change is consumed once without pinning a later target or a helm pulse',()=>{
  const committed={mode:'heading',clock:10,heading:140,gear:0,next:{after:8,gear:4,heading:120}};
  const q=advancePlan(committed,14);
  assert.equal(q.gear,0);assert.equal(q.next.after,4);
  const resumed=advancePlan(committed,18);
  assert.equal(resumed.gear,4);assert.equal(resumed.heading,120);assert.equal(resumed.next,undefined);
  assert.equal(advancePlan(committed,9),null);
  assert.equal(committed.next.after,8);
});

test('a coasting heading supplies the ranking reference, never a ship-path waiver',()=>{
  // Marceau on Shards, frame 105. A short five-degree correction and
  // 16 seconds with a latched helm have different collision envelopes.
  const {createDynamics}=require('../wows_autopilot/shared_motion');
  const {steeringSafety,selectPlatformControl}=require('../wows_autopilot/platform_safety');
  const fitted=JSON.parse(execFileSync(process.env.PYTHON||'python',['-B','-c',
    'import json;from wows_autopilot.fleet_motion import fleet_model,resolve;'+
    'print(json.dumps(fleet_model(resolve(4074649424,["PCM024_Engine_Mod_II","PCEF007_ID_SignalFlag"],boost=True))[1]))'],
    {cwd:resolve(__dirname,'..'),encoding:'utf8'}));
  const ship=ownModel(defaults,fitted,marceau),physics=createDynamics(fitted);
  const b=new BattleDirector(ship,{widthKm:42,heightKm:42,obstacles:[],searchWaypoints:[]});
  b.planner.independentHelm=true;
  const current={telegraph:4,rudder:0};
  const initial={x:18.226317,north:38.291135,heading_deg:170.349562,speed_knots:42.52126,
    rudder_fraction:0,yaw_rate_deg_s:-.09,engine_power:5.438,engine_previous_gear:4,
    engine_downshift:false,course_slip_deg:.397,turn_drag_fraction:.000277,engine_cruising:false,
    boost_remaining_s:223.96,engine_rebuilding:false};
  const ally={id:2,x:19.35194,n:37.97297,h:179.47266,vx:.00069,vn:-.075856,
              hull:[.2408,.037],team_relation:'ally',known:true};
  const ctx={initial,current,width:42,height:42,ownHull:{axis:.1278,beam:.0132},age:.023,
     terrainField:{capsule:p=>p.map(()=>2)},fieldBufferKm:.061,tracks:[],contacts:[ally],obstacles:[],
     independent_helm:true,pending_axes:[],existingHazards:[],jammed_axes:[],safeSpeed:42.5};
  const order={telegraph:4,rudder:-2};
  const bad=steeringSafety(physics,ctx,order,true,true);
  assert.equal(bad.allowed,false);
  assert.ok(bad.branches.some(q=>q.hazards.includes('visible_ship_path')));
  const own={x:initial.x-21,n:initial.north-21,h:initial.heading_deg,speed:initial.speed_knots,
    yaw:initial.yaw_rate_deg_s,power:initial.engine_power,gear:4,enginePreviousGear:4,rudder:0,
    turnDrag:initial.turn_drag_fraction,courseSlip:initial.course_slip_deg,boostRemainingS:223.96};
  const nominal=pathFor(b.planner,{own,applied:{gear:4,rudder:0},enemies:[],now:10},
      {mode:'heading',gear:4,heading:165},17);
  const original=selectPlatformControl(physics,ctx,order);
  assert.ok(original.selected.telegraph<4);
  const keep=selectPlatformControl(physics,ctx,order,nominal);
  assert.deepEqual(keep.selected,current);
  assert.equal(steeringSafety(physics,ctx,keep.selected,true,true).allowed,true);
  assert.deepEqual(selectPlatformControl(physics,ctx,order,nominal.slice(1)),original);
});
