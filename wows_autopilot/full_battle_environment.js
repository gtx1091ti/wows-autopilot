/* Pure offline environment. All maps, routes, visibility limits and effective
   incoming damage are explicit synthetic assumptions, never live game facts.
   Planner observations never contain hidden positions or future commands. */
'use strict';
const {RepairPartyModel}=require('./repair_party_model.js');
const K=.0026854,rad=a=>a*Math.PI/180,deg=a=>a*180/Math.PI;
const clone=x=>structuredClone(x),clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
const wrap=a=>(a%360+360)%360,signed=a=>wrap(a+180)-180;
const distance=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const bearing=(a,b)=>wrap(deg(Math.atan2(b.x-a.x,b.n-a.n)));
const velocity=s=>({x:Math.sin(rad(s.h))*s.speed*K,n:Math.cos(rad(s.h))*s.speed*K});
const finite=(x,label)=>{if(!Number.isFinite(x))throw Error('finite '+label+' required');return x;};
function segmentDistance(point,a,b){
  const dx=b.x-a.x,dn=b.n-a.n,l=dx*dx+dn*dn;
  const t=l?clamp(((point.x-a.x)*dx+(point.n-a.n)*dn)/l,0,1):0;
  return Math.hypot(point.x-a.x-t*dx,point.n-a.n-t*dn);
}
function mapClearance(map,p){
  const edge=Math.min(map.widthKm/2-Math.abs(p.x),map.heightKm/2-Math.abs(p.n));
  return Math.min(edge,...(map.obstacles||[]).map(o=>distance(p,o)-o.radiusKm));
}
function segmentClear(map,a,b,margin=.15){
  if(mapClearance(map,a)<margin||mapClearance(map,b)<margin)return false;
  return !(map.obstacles||[]).some(o=>segmentDistance(o,a,b)<o.radiusKm+margin);
}
function lineOfSight(map,a,b){return !(map.obstacles||[]).some(o=>segmentDistance(o,a,b)<o.radiusKm);}
function constrainOwnMotion(map,previous,proposed,margin=.18){
  if(segmentClear(map,previous,proposed,margin))return {pose:clone(proposed),collision:false};
  let lo=0,hi=1;
  for(let i=0;i<32;i++){
    const t=(lo+hi)/2,p={x:previous.x+(proposed.x-previous.x)*t,n:previous.n+(proposed.n-previous.n)*t};
    if(segmentClear(map,previous,p,margin))lo=t;else hi=t;
  }
  return {pose:{...clone(proposed),x:previous.x+(proposed.x-previous.x)*lo,n:previous.n+(proposed.n-previous.n)*lo,speed:0,power:0},
    collision:true,kind:Math.abs(proposed.x)>map.widthKm/2-margin||Math.abs(proposed.n)>map.heightKm/2-margin?'map_boundary':'island',
    traveledFraction:lo};
}
const ASSUMPTIONS=Object.freeze({
  id:'synthetic_full_battle_environment_v2_main_gun_bloom',calibrated:false,
  ownVisibilityKm:13.5,torpedoObservationKm:4,shipCollisionRadiusKm:.09,
  mainGunBloomSeconds:20,mainGunBloomLostLOSSeconds:2,ownMainRangeKm:16,tierXSpottingRangeKm:35,
  sources:[{url:'https://wiki.worldofwarships.com/Ship:Detection',accessed:'2026-12-05',
    scope:'Surface main-gun bloom reaches current main-gun range; detected bloom lasts 20 seconds, LOS loss resets after 2 seconds, undetected firing resets immediately. Torpedoes and surface-ship secondaries do not create main-gun bloom.'}],
  incomingShells:{Battleship:{reloadSeconds:27,nominalDamage:5000,rangeKm:20},
    Cruiser:{reloadSeconds:9,nominalDamage:1500,rangeKm:16},Destroyer:{reloadSeconds:7,nominalDamage:500,rangeKm:12}},
  incomingShellFlightSecondsPerKm:.75,shellHitRadiusBaseKm:.10,shellHitRadiusPerKm:.02,
  torpedoReloadSeconds:100,torpedoRangeKm:8,torpedoSpeedKnots:60,torpedoDamage:10000,torpedoSpreadDegrees:[-3,0,3],
  torpedoOwnCollisionRadiusKm:.09,torpedoInitialDelaySeconds:30,
  notes:['Incoming expected damage is not actual shell penetration, dispersion, flood or repair simulation.',
    'Enemy speed, turn-rate and braking are bounded surrogates; player propulsion belongs to the offline actuator.',
    'Islands are opaque circular obstacles for both sight and these simplified projectiles; no over-island ballistics.',
    'An announced removal is a simulated public kill feed. No visible enemies alone never ends the battle.',
    'Friendly ships, aircraft, ship-to-ship ramming damage, consumables, fires and flooding are outside this environment.',
    'Gun bloom is modeled symmetrically. Smoke, air spotting, proximity spotting and the separate minimum acquisition-render grace are not modeled.']
});
function ship(id,kind,x,n,h,speed,route,extra={}){
  const facts=kind==='Battleship'?{parameterId:4276041424,maxHealth:97200,name:'Yamato'}:
    kind==='Cruiser'?{parameterId:4273911792,maxHealth:50600,name:'Des Moines'}:
    {parameterId:4282267344,maxHealth:17900,name:'Shimakaze'};
  return {id,kind,...facts,x,n,h,speed,health:facts.maxHealth,
    spotRange:kind==='Destroyer'?7:kind==='Cruiser'?14:20,
    route,behavior:'patrol',cruiseSpeed:speed,maxTurnDegS:kind==='Battleship'?1.8:3,maxAccelerationKnotsS:1.2,
    profile:{main:kind==='Battleship'?1:kind==='Cruiser'?.65:.3,brawl:kind==='Destroyer'?4:.5,
      closeRange:kind==='Destroyer'?8:9,range:20,maxSpeed:kind==='Destroyer'?42:34,maxTurn:kind==='Battleship'?1.8:3,
      maxAcceleration:1.2,opportunity:1,torpedoCapable:kind==='Destroyer',binding:{kind,baseHealth:facts.maxHealth}},...extra};
}
function scenarios(){
  const map=(id,widthKm,heightKm,obstacles,searchWaypoints)=>({id,widthKm,heightKm,frame:'centered_east_north_km',
    calibration:'synthetic_layout_not_a_verified_WoWS_map',obstacles,searchWaypoints});
  return [
    {id:'open-32-complete',title:'32 km 开放水域：接敌、消敌、结束',duration:1200,
      map:map('synthetic-open-32',32,32,[],[{x:-6,n:3},{x:-6,n:10},{x:6,n:10},{x:8,n:-2},{x:0,n:-9}]),
      own:{id:'own',kind:'Battleship',parameterId:4074714928,x:-5.5,n:-11.5,h:0,speed:0,maxHealth:76100},
      enemies:[ship('B','Battleship',-6,9,180,20,[{x:-6,n:-6},{x:-10,n:-8},{x:-10,n:8}]),
        ship('D','Destroyer',4,10,180,30,[{x:4,n:-7},{x:8,n:-9},{x:8,n:10}],{behavior:'approach'})]},
    {id:'islands-36-complete',title:'36 km 岛群通道：绕岛与失联搜索',duration:1500,
      map:map('synthetic-islands-36',36,36,[{id:'center',x:0,n:-1,radiusKm:3},{id:'west',x:-6,n:2,radiusKm:1.8},{id:'east',x:6,n:4,radiusKm:2.2}],
        [{x:-11,n:-4},{x:-11,n:7},{x:-4,n:12},{x:10,n:11},{x:11,n:0},{x:8,n:-10}]),
      own:{id:'own',kind:'Battleship',parameterId:4074714928,x:-11,n:-13,h:0,speed:0,maxHealth:76100},
      enemies:[ship('C','Cruiser',-11,10,180,18,[{x:-11,n:-5},{x:-13,n:-9},{x:-13,n:9}]),
        ship('B','Battleship',-3,13,90,14,[{x:10,n:13},{x:12,n:8},{x:12,n:-8},{x:6,n:-12},{x:-3,n:-12}]),
        ship('D','Destroyer',11,10,180,25,[{x:11,n:-7},{x:9,n:-11},{x:12,n:10}],{behavior:'approach'})]},
    {id:'wide-48x36-transfer',title:'48×36 km 分散战场：连续转场全歼',duration:1800,
      map:map('synthetic-wide-48x36',48,36,[{id:'middle-south',x:-1,n:-1,radiusKm:2.5},{id:'middle-north',x:6,n:8,radiusKm:2}],
        [{x:-17,n:8},{x:-7,n:12},{x:1,n:13},{x:14,n:12},{x:19,n:3},{x:13,n:-8},{x:1,n:-10},{x:-13,n:-10}]),
      own:{id:'own',kind:'Battleship',parameterId:4074714928,x:-18,n:-12,h:0,speed:0,maxHealth:76100},
      enemies:[ship('C','Cruiser',-17,9,180,12,[{x:-17,n:-2},{x:-13,n:-6},{x:-13,n:10}]),
        ship('B','Battleship',0,13,270,15,[{x:-8,n:13},{x:-8,n:5},{x:-10,n:-7},{x:6,n:-11},{x:16,n:-7}]),
        ship('D','Destroyer',17,11,180,22,[{x:17,n:-5},{x:20,n:-8},{x:20,n:10}],{behavior:'kite',kiteRangeKm:8})]},
    {id:'torpedo-run-crossing-32',title:'32 km 雷击压力：三艘驱逐舰展开后发雷',duration:1200,stressOnly:true,
      map:map('synthetic-torpedo-run-32',32,32,[],[{x:0,n:2},{x:-9,n:8},{x:9,n:8},{x:9,n:-7},{x:-9,n:-7}]),
      own:{id:'own',kind:'Battleship',parameterId:4074714928,x:0,n:-10.5,h:0,speed:0,maxHealth:76100},
      enemies:[ship('D1','Destroyer',-6,9,180,32,[{x:-6,n:-7},{x:-10,n:-8},{x:-10,n:9}],{behavior:'torpedo_run',torpedoRunSide:1}),
        ship('D2','Destroyer',5.5,10,180,34,[{x:5.5,n:-7},{x:10,n:-8},{x:10,n:9}],{behavior:'torpedo_run',torpedoRunSide:-1}),
        ship('D3','Destroyer',0,13,180,30,[{x:0,n:-7},{x:7,n:-9},{x:7,n:11}],{behavior:'torpedo_run',torpedoRunSide:1})]}
  ].map(s=>({...s,assumptions:['All spawn positions, routes, detection limits and obstacle geometry are synthetic.',
    'Roster identities and base HP use the local ship fact bundle; selected cruise speeds are scenario inputs.',
    'Full completion requires own ship alive and confirmed HP=0 for every declared opponent.']}));
}
class FullBattleEnvironment{
  #enemies;#memory;#knownVisible;#projectiles;#seenOutgoingIds;#announcedDead;#ownPrevious;#serial;#ownGunBloom;
  constructor(scene,options={}){
    this.sceneId=scene.id;this.map=clone(scene.map);this.now=0;this.events=[];
    if(!Number.isFinite(this.map.widthKm)||!Number.isFinite(this.map.heightKm)||this.map.widthKm<=0||this.map.heightKm<=0)throw Error('positive map dimensions required');
    for(const o of this.map.obstacles||[])if(!Number.isFinite(o.x)||!Number.isFinite(o.n)||!Number.isFinite(o.radiusKm)||o.radiusKm<=0)throw Error('finite positive circular obstacle required');
    for(const key of ['x','n','h','speed'])finite(scene.own[key],'own spawn '+key);
    if(mapClearance(this.map,scene.own)<.18)throw Error('own spawn inside obstruction or boundary');
    if(!scene.enemies?.length)throw Error('complete nonempty enemy roster required');
    const ids=new Set();
    this.#enemies=scene.enemies.map(s=>{
      if(typeof s.id!=='string'||ids.has(s.id))throw Error('unique enemy id required');ids.add(s.id);
      for(const key of ['x','n','h','speed'])finite(s[key],'enemy spawn '+key);
      if(!Number.isFinite(s.maxHealth)||s.maxHealth<=0||!Number.isFinite(s.health??s.maxHealth)||(s.health??s.maxHealth)<=0||(s.health??s.maxHealth)>s.maxHealth)throw Error('living enemy initial health required');
      if(s.mainSalvoLimit!==undefined&&(!Number.isInteger(s.mainSalvoLimit)||s.mainSalvoLimit<0))throw Error('nonnegative optional main salvo limit required');
      if(mapClearance(this.map,s)<.18)throw Error('enemy spawn inside obstruction or boundary');
      return {...clone(s),h:wrap(s.h),yaw:0,active:true,health:s.health??s.maxHealth,routeIndex:0,
        nextShellAt:0,mainSalvosFired:0,mainGunBloom:{expiresAt:0,rangeKm:s.spotRange,losLostAt:null,lastFiredAt:null},
        nextTorpedoAt:ASSUMPTIONS.torpedoInitialDelaySeconds,lastObservedOwn:null,grounded:false};
    });
    this.ownMaxHealth=scene.own.maxHealth??76100;if(!Number.isFinite(this.ownMaxHealth)||this.ownMaxHealth<=0)throw Error('positive own health required');this.ownHealth=this.ownMaxHealth;
    this.repair=options.repair?new RepairPartyModel({...options.repair,maxHealth:this.ownMaxHealth}):null;
    this.ownBaseDetectabilityKm=options.ownBaseDetectabilityKm??ASSUMPTIONS.ownVisibilityKm;
    this.ownMainRangeKm=options.ownMainRangeKm??ASSUMPTIONS.ownMainRangeKm;
    this.ownSpottingRangeKm=options.ownSpottingRangeKm??Math.max(ASSUMPTIONS.tierXSpottingRangeKm,this.ownMainRangeKm*1.25,this.ownMainRangeKm+3);
    for(const name of ['ownBaseDetectabilityKm','ownMainRangeKm','ownSpottingRangeKm'])if(!Number.isFinite(this[name])||this[name]<=0)throw Error('positive '+name+' required');
    this.#ownGunBloom={expiresAt:0,rangeKm:this.ownBaseDetectabilityKm,losLostAt:null,lastFiredAt:null};
    this.#ownPrevious=clone(scene.own);this.#memory=new Map();this.#knownVisible=new Set();this.#projectiles=[];this.#seenOutgoingIds=new Set();this.#announcedDead=new Set();this.#serial=0;
    this.incomingEnabled=options.incomingEnabled===true;
    this.incomingDamageScale=options.incomingDamageScale??1;
    if(!Number.isFinite(this.incomingDamageScale)||this.incomingDamageScale<0)throw Error('nonnegative incoming damage scale required');
    this.assumptions={...clone(ASSUMPTIONS),incomingEnabled:this.incomingEnabled,incomingDamageScale:this.incomingDamageScale,
      ownBaseDetectabilityKm:this.ownBaseDetectabilityKm,ownMainRangeKm:this.ownMainRangeKm,ownSpottingRangeKm:this.ownSpottingRangeKm,
      repair:options.repair?clone(options.repair):null};
    this.battleStatus='active';
  }
  #event(kind,details={}){const event={t:this.now,kind,...clone(details)};this.events.push(event);return event;}
  #bloomRange(base,state){return this.now<state.expiresAt?Math.max(base,state.rangeKm):base;}
  #enemySeesOwn(e,own){return e.active&&distance(e,own)<=Math.min(this.#bloomRange(this.ownBaseDetectabilityKm,this.#ownGunBloom),e.spottingRangeKm??ASSUMPTIONS.tierXSpottingRangeKm)&&lineOfSight(this.map,e,own);}
  #visible(own,e){return this.ownHealth>0&&e.active&&distance(own,e)<=Math.min(this.#bloomRange(e.spotRange,e.mainGunBloom),this.ownSpottingRangeKm)&&lineOfSight(this.map,own,e);}
  #startBloom(state,rangeKm,subject,observers,source){
    const spotted=observers.some(o=>o.active!==false&&distance(subject,o)<=Math.min(rangeKm,o.spottingRangeKm??ASSUMPTIONS.tierXSpottingRangeKm)&&lineOfSight(this.map,subject,o));
    state.rangeKm=rangeKm;state.lastFiredAt=this.now;state.losLostAt=null;
    state.expiresAt=spotted?this.now+ASSUMPTIONS.mainGunBloomSeconds:this.now;
    this.#event('main_gun_bloom',{source,rangeKm,detectedAtFire:spotted,expiresAt:state.expiresAt,
      resetImmediately:!spotted});
  }
  #updateBlooms(own){
    const update=(state,subject,observers,source)=>{
      if(this.now>=state.expiresAt){state.losLostAt=null;return;}
      const hasLOS=observers.some(o=>o.active!==false&&distance(subject,o)<=(o.spottingRangeKm??ASSUMPTIONS.tierXSpottingRangeKm)&&lineOfSight(this.map,subject,o));
      if(hasLOS){state.losLostAt=null;return;}
      if(state.losLostAt===null)state.losLostAt=this.now;
      if(this.now-state.losLostAt>=ASSUMPTIONS.mainGunBloomLostLOSSeconds-1e-8){
        state.expiresAt=this.now;this.#event('main_gun_bloom_reset',{source,reason:'line_of_sight_lost_for_two_seconds'});
      }
    };
    const observer={...own,active:this.ownHealth>0,spottingRangeKm:this.ownSpottingRangeKm};
    for(const e of this.#enemies.filter(e=>e.active))update(e.mainGunBloom,e,[observer],e.id);
    update(this.#ownGunBloom,own,this.#enemies.filter(e=>e.active),'own');
  }
  #publicEnemy(e){return {id:e.id,kind:e.kind,parameterId:e.parameterId,x:e.x,n:e.n,h:e.h,speed:e.speed,yaw:e.yaw,
    active:true,visible:true,hp:100*e.health/e.maxHealth,health:e.health,hpAbsolute:e.health,maxHealth:e.maxHealth,
    healthFraction:e.health/e.maxHealth,profile:clone(e.profile),seenAt:this.now};}
  observe(own){
    for(const k of ['x','n','h','speed'])finite(own[k],'own '+k);
    this.#updateBlooms(own);
    const contacts=[];this.#knownVisible.clear();
    for(const e of this.#enemies){
      if(!e.active){this.#memory.delete(e.id);continue;}
      if(this.#visible(own,e)){
        const row=this.#publicEnemy(e);this.#memory.set(e.id,clone(row));this.#knownVisible.add(e.id);contacts.push(row);
      }else if(this.#memory.has(e.id)){
        const old=this.#memory.get(e.id),age=this.now-old.seenAt;
        contacts.push({...clone(old),visible:false,speed:0,yaw:0,lastSpeed:old.speed,lastSeenAge:age,
          uncertainty:.05+old.profile.maxSpeed*K*age});
      }
    }
    return {now:this.now,map:clone(this.map),roster:this.#enemies.map(e=>({id:e.id,kind:e.kind,parameterId:e.parameterId,maxHealth:e.maxHealth})),
      enemies:contacts,confirmedRemovedIds:[...this.#announcedDead],ownHealth:this.ownHealth,ownHealthFraction:this.ownHealth/this.ownMaxHealth,
      ownDetected:this.ownHealth>0&&this.#enemies.some(e=>this.#enemySeesOwn(e,own)),
      ownDetection:{seaDetectabilityKm:this.#bloomRange(this.ownBaseDetectabilityKm,this.#ownGunBloom),
        mainGunBloomActive:this.now<this.#ownGunBloom.expiresAt,bloomExpiresAt:this.#ownGunBloom.expiresAt},
      battleStatus:this.battleStatus,repair:this.repair?.observe(this.now,this.ownHealth)||null,
      torpedoes:this.#projectiles.filter(p=>p.type==='incoming_torpedo'&&distance(own,p)<=ASSUMPTIONS.torpedoObservationKm&&lineOfSight(this.map,own,p))
        .map(p=>({id:p.id,x:p.x,n:p.n,h:p.h,speed:ASSUMPTIONS.torpedoSpeedKnots,observedAt:this.now})),
      truthOrFutureEnemyCommandsIncluded:false};
  }
  #queueOutgoing(input,own){
    const releaseVisible=new Set(this.#knownVisible);
    let mainFired=input.mainGunFired===true;
    for(const p of input.projectiles||[]){
      if(typeof p.id!=='string'||!p.id)throw Error('outgoing projectile unique id required');
      if(this.#seenOutgoingIds.has(p.id))continue;
      if(!Number.isFinite(p.damage)||p.damage<0||!Number.isFinite(p.arrivalAt)||p.arrivalAt<this.now)throw Error('valid projectile damage and future arrival required');
      if(!releaseVisible.has(p.targetId))throw Error('outgoing projectile target must be currently observed at release');
      this.#seenOutgoingIds.add(p.id);this.#projectiles.push({...clone(p),type:'outgoing_shell'});
      mainFired=true;
      this.#event('own_projectile_launched',{id:p.id,targetId:p.targetId,arrivalAt:p.arrivalAt,damage:p.damage,
        damageModel:p.aimPoint?'spatial_expected_damage':'expected_target_damage_no_dispersion'});
    }
    if(mainFired)this.#startBloom(this.#ownGunBloom,Math.max(this.ownBaseDetectabilityKm,this.ownMainRangeKm),own,this.#enemies.filter(e=>e.active),'own');
    for(const d of input.secondary||[]){
      if(!Number.isFinite(d.damage)||d.damage<0)throw Error('nonnegative secondary tick damage required');
      if(!releaseVisible.has(d.targetId))throw Error('secondary target must be currently observed');
      if(d.id&&this.#seenOutgoingIds.has(d.id))continue;
      if(d.id)this.#seenOutgoingIds.add(d.id);
      this.#damageEnemy(d.targetId,d.damage,'secondary');
    }
  }
  #damageEnemy(id,damage,weapon){
    const e=this.#enemies.find(e=>e.id===id);
    if(!e?.active)return;
    const applied=Math.min(e.health,damage);e.health-=applied;
    if(applied>0)this.#event('enemy_damage',{targetId:id,damage:applied,weapon,remainingHealth:e.health});
    if(e.health<=0){e.health=0;e.active=false;this.#announcedDead.add(id);this.#memory.delete(id);this.#knownVisible.delete(id);this.#event('confirmed_enemy_removed',{targetId:id,source:'environment_HP_zero'});}
  }
  #desiredEnemyCommand(e,own){
    const sawOwn=this.#enemySeesOwn(e,own);
    if(sawOwn)e.lastObservedOwn={x:own.x,n:own.n,seenAt:this.now};
    const canUseOwn=e.lastObservedOwn&&this.now-e.lastObservedOwn.seenAt<=25;
    const route=e.route||[];
    if(route.length&&distance(e,route[e.routeIndex])<.7)e.routeIndex=(e.routeIndex+1)%route.length;
    let waypoint=route[e.routeIndex]||{x:0,n:0},speed=e.cruiseSpeed??e.speed;
    if(e.behavior==='hold')return {heading:e.h,speed:0};
    if(canUseOwn&&e.behavior==='approach')waypoint=e.lastObservedOwn;
    if(canUseOwn&&e.behavior==='kite'&&distance(e,e.lastObservedOwn)<(e.kiteRangeKm||8)){
      const away=bearing(e.lastObservedOwn,e);waypoint={x:e.x+Math.sin(rad(away))*5,n:e.n+Math.cos(rad(away))*5};
    }
    if(canUseOwn&&e.behavior==='torpedo_run'){
      const range=distance(e,e.lastObservedOwn),oldPhase=e.attackPhase||'approach';
      e.attackPhase=oldPhase;
      if(e.attackPhase==='withdraw'&&this.now>=e.nextTorpedoAt)e.attackPhase='approach';
      if(e.attackPhase==='present_launcher'&&range>9.5)e.attackPhase='approach';
      if(e.attackPhase==='approach'&&range<=7.5&&this.now>=e.nextTorpedoAt)e.attackPhase='present_launcher';
      if(e.attackPhase!==oldPhase)this.#event('enemy_private_maneuver_phase',{source:e.id,phase:e.attackPhase});
      let desired=bearing(e,e.lastObservedOwn);
      if(e.attackPhase==='present_launcher')desired=wrap(desired+(e.torpedoRunSide===-1?-1:1)*75);
      if(e.attackPhase==='withdraw')desired=bearing(e.lastObservedOwn,e);
      waypoint={x:e.x+Math.sin(rad(desired))*6,n:e.n+Math.cos(rad(desired))*6};
    }
    let heading=bearing(e,waypoint);
    const stopping=e.speed*e.speed*K/(2*Math.max(.1,e.maxAccelerationKnotsS||1.2));
    const ahead={x:e.x+Math.sin(rad(e.h))*Math.max(2,stopping+1.4),n:e.n+Math.cos(rad(e.h))*Math.max(2,stopping+1.4)};
    if(!segmentClear(this.map,e,ahead,.35)||mapClearance(this.map,e)<.8){
      const choices=[heading,wrap(heading-45),wrap(heading+45),wrap(heading-90),wrap(heading+90),wrap(heading+180),bearing(e,{x:0,n:0})];
      const candidateSpeed=Math.min(speed,Math.max(5,e.speed*.65));
      const score=h=>{
        let q={...e},minimum=Infinity,progress=0;
        for(let i=0;i<12;i++){
          q.h=wrap(q.h+clamp(signed(h-q.h),-(e.maxTurnDegS||2)*2,(e.maxTurnDegS||2)*2));
          const next={...q,x:q.x+Math.sin(rad(q.h))*candidateSpeed*K*2,n:q.n+Math.cos(rad(q.h))*candidateSpeed*K*2};
          if(!segmentClear(this.map,q,next,.2))return -1e6+i;
          q=next;minimum=Math.min(minimum,mapClearance(this.map,q));
        }
        progress=distance(e,waypoint)-distance(q,waypoint);
        return Math.min(2,minimum)+progress*.2-Math.abs(signed(h-e.h))*.001;
      };
      heading=choices.sort((a,b)=>score(b)-score(a))[0];speed=score(heading)<-100?0:candidateSpeed;
    }
    return {heading,speed};
  }
  #advanceEnemies(dt,own){
    for(const e of this.#enemies.filter(e=>e.active)){
      const wish=this.#desiredEnemyCommand(e,own),turn=clamp(signed(wish.heading-e.h),-(e.maxTurnDegS||2)*dt,(e.maxTurnDegS||2)*dt);
      const desiredSpeed=wish.speed*(1-.15*Math.abs(turn/dt)/(e.maxTurnDegS||2));
      const speed=e.speed+clamp(desiredSpeed-e.speed,-(e.maxAccelerationKnotsS||1.2)*dt,(e.maxAccelerationKnotsS||1.2)*dt);
      const mid=e.h+turn/2,next={x:e.x+Math.sin(rad(mid))*(e.speed+speed)/2*K*dt,n:e.n+Math.cos(rad(mid))*(e.speed+speed)/2*K*dt};
      e.h=wrap(e.h+turn);e.yaw=turn/dt;
      if(segmentClear(this.map,e,next,.18)){
        Object.assign(e,next,{speed});if(e.grounded)this.#event('enemy_navigation_resumed',{id:e.id});e.grounded=false;
      }else{
        // A contact stops motion at the current legal position. It does not
        // teleport the ship, delete it, end the battle, or reset its route.
        e.speed=0;if(!e.grounded)this.#event('enemy_navigation_contact',{id:e.id});e.grounded=true;
      }
    }
  }
  #launchIncoming(own){
    if(this.ownHealth<=0)return;
    for(const e of this.#enemies.filter(e=>e.active)){
      const d=distance(e,own);if(!this.#enemySeesOwn(e,own))continue;
      const shell=ASSUMPTIONS.incomingShells[e.kind];
      if(shell&&e.mainGunsEnabled!==false&&(e.mainSalvoLimit===undefined||e.mainSalvosFired<e.mainSalvoLimit)&&d<=shell.rangeKm&&this.now>=e.nextShellAt){
        const flight=Math.max(.5,d*ASSUMPTIONS.incomingShellFlightSecondsPerKm),v=velocity(own);
        this.#startBloom(e.mainGunBloom,Math.max(e.spotRange,shell.rangeKm),e,[{...own,active:this.ownHealth>0,spottingRangeKm:this.ownSpottingRangeKm}],e.id);
        if(this.incomingEnabled){
          this.#projectiles.push({id:'incoming-shell-'+(++this.#serial),type:'incoming_shell',source:e.id,
            origin:{x:e.x,n:e.n},aimPoint:{x:own.x+v.x*flight,n:own.n+v.n*flight},arrivalAt:this.now+flight,
            damage:shell.nominalDamage*this.incomingDamageScale,hitRadiusKm:ASSUMPTIONS.shellHitRadiusBaseKm+d*ASSUMPTIONS.shellHitRadiusPerKm});
          this.#event('enemy_shell_launched',{source:e.id,arrivalAt:this.now+flight});
        }else this.#event('enemy_main_dry_cycle',{source:e.id,purpose:'same_enemy_main_gun_bloom_without_incoming_damage'});
        e.nextShellAt=this.now+shell.reloadSeconds;e.mainSalvosFired++;
      }
      if(e.profile.torpedoCapable&&d<=ASSUMPTIONS.torpedoRangeKm&&this.now>=e.nextTorpedoAt){
        const relative=Math.abs(signed(bearing(e,own)-e.h));
        if(relative<25||relative>160)continue; // broad launcher-arc assumption
        const flight=d/(ASSUMPTIONS.torpedoSpeedKnots*K),v=velocity(own);
        const aim={x:own.x+v.x*flight,n:own.n+v.n*flight},heading=bearing(e,aim);
        if(this.incomingEnabled){
          for(const offset of ASSUMPTIONS.torpedoSpreadDegrees)this.#projectiles.push({id:'incoming-torpedo-'+(++this.#serial),type:'incoming_torpedo',
            source:e.id,x:e.x,n:e.n,h:wrap(heading+offset),traveledKm:0,damage:ASSUMPTIONS.torpedoDamage*this.incomingDamageScale});
          this.#event('enemy_torpedoes_launched',{source:e.id,count:ASSUMPTIONS.torpedoSpreadDegrees.length});
        }else if(e.behavior==='torpedo_run')this.#event('enemy_torpedo_dry_cycle',{source:e.id,
          purpose:'same_enemy_maneuver_cycle_without_incoming_damage'});
        e.nextTorpedoAt=this.now+ASSUMPTIONS.torpedoReloadSeconds;
        if(e.behavior==='torpedo_run'){
          e.attackPhase='withdraw';e.lastTorpedoLaunchAt=this.now;
          this.#event('enemy_private_maneuver_phase',{source:e.id,phase:'withdraw'});
        }
      }
    }
  }
  #damageOwn(amount,source,weapon){
    const damage=Math.min(this.ownHealth,amount);this.ownHealth-=damage;
    if(this.repair)this.repair.recordDamage(damage);
    if(damage>0)this.#event('own_damage',{source,weapon,damage,remainingHealth:this.ownHealth});
  }
  #resolveProjectiles(dt,previousOwn,own){
    const remaining=[];
    for(const p of this.#projectiles){
      if(p.type==='incoming_torpedo'){
        const travel=ASSUMPTIONS.torpedoSpeedKnots*K*dt,next={x:p.x+Math.sin(rad(p.h))*travel,n:p.n+Math.cos(rad(p.h))*travel};
        const relativeStart={x:p.x-previousOwn.x,n:p.n-previousOwn.n},relativeEnd={x:next.x-own.x,n:next.n-own.n};
        if(!lineOfSight(this.map,p,next)){this.#event('torpedo_obstacle_impact',{id:p.id});continue;}
        if(segmentDistance({x:0,n:0},relativeStart,relativeEnd)<=ASSUMPTIONS.torpedoOwnCollisionRadiusKm){
          this.#damageOwn(p.damage,p.source,'torpedo');this.#event('torpedo_hit',{id:p.id});continue;
        }
        p.x=next.x;p.n=next.n;p.traveledKm+=travel;
        if(p.traveledKm<=ASSUMPTIONS.torpedoRangeKm&&mapClearance(this.map,p)>=0)remaining.push(p);
        continue;
      }
      if(p.arrivalAt>this.now){remaining.push(p);continue;}
      if(p.type==='outgoing_shell'){
        const e=this.#enemies.find(e=>e.id===p.targetId);
        const obstructed=p.origin&&p.aimPoint&&!lineOfSight(this.map,p.origin,p.aimPoint);
        const hit=e?.active&&!obstructed&&(!p.aimPoint||distance(e,p.aimPoint)<=(p.hitRadiusKm??.3));
        if(hit)this.#damageEnemy(e.id,p.damage,'main');
        this.#event(hit?'own_projectile_arrived':'own_projectile_missed',{id:p.id,targetId:p.targetId});
      }else if(p.type==='incoming_shell'){
        const hit=lineOfSight(this.map,p.origin,p.aimPoint)&&distance(own,p.aimPoint)<=p.hitRadiusKm;
        if(hit){const angle=Math.abs(signed(bearing(own,p.origin)-own.h)),axis=Math.min(angle,180-angle);
          this.#damageOwn(p.damage*(.2+.8*Math.sin(rad(axis))**3),p.source,'main');}
        this.#event(hit?'enemy_shell_arrived':'enemy_shell_missed',{id:p.id,source:p.source});
      }
    }
    this.#projectiles=remaining;
  }
  step(dt,own,input={}){
    if(!Number.isFinite(dt)||dt<=0||dt>1)throw Error('environment step must be in (0,1] game seconds');
    for(const k of ['x','n','h','speed'])finite(own[k],'own '+k);
    const start=this.events.length;
    if(this.battleStatus!=='active')return {now:this.now,ownHealth:this.ownHealth,battleStatus:this.battleStatus,newEvents:[]};
    const ownConstraint=constrainOwnMotion(this.map,this.#ownPrevious,own),actualOwn=ownConstraint.pose;
    for(const request of input.consumables||[])if(request.kind==='repair'){
      const accepted=this.repair?.activate(this.now,this.ownHealth)||false;
      this.#event(accepted?'repair_activated':'repair_request_rejected',{requestId:request.id||null});
    }
    this.#updateBlooms(actualOwn);this.#queueOutgoing(input,actualOwn);
    this.#advanceEnemies(dt,actualOwn);this.now+=dt;
    this.#updateBlooms(actualOwn);
    this.#resolveProjectiles(dt,this.#ownPrevious,actualOwn);this.#launchIncoming(actualOwn);
    if(this.repair){const recovered=this.repair.advance(this.now-dt,dt,this.ownHealth);this.ownHealth+=recovered;
      if(recovered>0)this.#event('own_repair_recovered',{amount:recovered,remainingHealth:this.ownHealth});}
    if(ownConstraint.collision)this.#event('own_navigation_contact',{kindOfContact:ownConstraint.kind});
    this.#ownPrevious=clone(ownConstraint.pose);
    if(this.ownHealth<=0){this.battleStatus='defeat';this.#event('battle_defeat',{reason:'own_HP_zero'});}
    else if(this.#enemies.every(e=>!e.active)){this.battleStatus='victory';this.#event('battle_victory',{reason:'complete_declared_roster_HP_zero'});}
    return {now:this.now,ownHealth:this.ownHealth,ownHealthFraction:this.ownHealth/this.ownMaxHealth,
      battleStatus:this.battleStatus,ownConstraint,newEvents:clone(this.events.slice(start))};
  }
  stateForReport(){return {now:this.now,sceneId:this.sceneId,map:clone(this.map),ownHealth:this.ownHealth,ownMaxHealth:this.ownMaxHealth,
    repair:this.repair?.observe(this.now,this.ownHealth)||null,
    ownGunBloom:clone(this.#ownGunBloom),
    enemies:clone(this.#enemies),pendingProjectiles:clone(this.#projectiles),battleStatus:this.battleStatus,
    confirmedRemovedIds:[...this.#announcedDead],events:clone(this.events),assumptions:clone(this.assumptions),
    use:'posthoc_truth_report_never_planner_input',gameInputs:0};}
}
module.exports={FullBattleEnvironment,scenarios,ASSUMPTIONS,K,bearing,distance,signed,wrap,mapClearance,segmentClear,lineOfSight,constrainOwnMotion};
