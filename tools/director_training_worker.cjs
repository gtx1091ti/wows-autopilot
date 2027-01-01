// Passive actual-BattleDirector adapter. No native/backend/client imports.
const fs = require('node:fs');
const readline = require('node:readline');
const path = require('node:path');
const crypto = require('node:crypto');
const {DecisionFoundation} = require('../wows_autopilot/decision_foundation.js');
const {BattleDirector,supersedeSecondaryForecast} = require('../wows_autopilot/battle_director.js');
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const fleet=require('../wows_autopilot/fleet_weapons.js');
const {terrainSteeringAt}=require('../wows_autopilot/sustained_tactics.js');
const {CloseQuartersReverse}=require('../wows_autopilot/close_quarters_reverse.js');
const {selectPlatformControl,steeringSafety,checkPath,STALL_KN,STALL_S,ESCAPE_REVERSE_HOLD_S}=require('../wows_autopilot/platform_safety.js');
const {TorpedoEvasion,project:projectProgram,advanceAge,DT:evasionDt}=require('../wows_autopilot/torpedo_evasion.js');
const {bindTorpedoCourse,interruptsManeuver}=require('../wows_autopilot/torpedo_course.js');
const {BattleTerrainBinding}=require('../wows_autopilot/terrain_field.js');
const {FieldRouter}=require('../wows_autopilot/field_router.js');
// WP14: route clearance measured from the live forecast audit (tools/wp14_measured_margins.py).
function measuredRouteClearance(){
  const m=JSON.parse(require('fs').readFileSync(path.resolve('output/wp-reports/WP14-measured-margins.json'),'utf8'));
  if(!(m.route_clearance_km>0&&m.route_clearance_km<1))throw Error('invalid measured route clearance');
  if(!(m.envelope_tracking_km>0&&m.envelope_tracking_km<m.route_clearance_km))throw Error('invalid measured tracking margin');
  if(!(m.manoeuvre_clearance_km>m.envelope_tracking_km&&m.manoeuvre_clearance_km<1))throw Error('invalid manoeuvre clearance');
  return {margin:m.route_clearance_km,trackingKm:m.envelope_tracking_km,manoeuvreKm:m.manoeuvre_clearance_km,
    nearShoreSpeedRatio:m.near_shore_speed_ratio};
}
const {TerminalArrival}=require('../wows_autopilot/terminal_arrival.js');
const intentApi=require('../wows_autopilot/intent.js');
const revision=require('../wows_autopilot/client_revision');
const {loadSurfaceShipCatalog} = require('../wows_autopilot/surface_ship_catalog.js');
const {validateBundle,canBear} = require('../wows_autopilot/secondary_battery.js');

const clone = value => JSON.parse(JSON.stringify(value));
function loadSecondaryBundle(root=path.resolve(__dirname,'..'),parameter=fleet.REFERENCE,hull) {
  if(!fleet.reviewed(parameter)){
    const name='assets/fleet/weapons.json',payload=fs.readFileSync(path.join(root,name));
    const data=JSON.parse(payload),bundle=validateBundle(fleet.secondaryFor(data.ships[parameter],hull));
    if(data.build!==bundle.build||bundle.parameterId!==parameter||bundle.mounts.length===0)
      throw Error('secondary fleet identity mismatch');
    return {bundle,provenance:{file:name,sha256:crypto.createHash('sha256').update(payload).digest('hex'),
      gameParamsSha256:data.source_sha256,physicalMountCount:bundle.mounts.length,horizontalOnly:true,
      liveMountAvailabilityKnown:false,effectiveDamageCalibrated:false,liveVerified:false}};
  }
  const name='output/schlieffen-secondary-mounts.json',payload=fs.readFileSync(path.join(root,name));
  const bundle=validateBundle(JSON.parse(payload));
  if(bundle.build!=='13699633'||bundle.parameterId!==4074714928||bundle.mounts.length!==20)
    throw Error('source-bound Schlieffen secondary bundle required');
  const required=['assets/parameters/13699633/PGSB210_Schlieffen.json','output/shiptool-schlieffen-reference.json'];
  for(const source of required){
    if(crypto.createHash('sha256').update(fs.readFileSync(path.join(root,source))).digest('hex')!==bundle.sourceHashes?.[source])
      throw Error('secondary mount source hash changed: '+source);
  }
  return {bundle,provenance:{file:name,sha256:crypto.createHash('sha256').update(payload).digest('hex'),
    sourceHashes:clone(bundle.sourceHashes),physicalMountCount:bundle.mounts.length,
    horizontalOnly:true,liveMountAvailabilityKnown:false,effectiveDamageCalibrated:false,liveVerified:false}};
}
const {clearShot:proxyLineClear}=require('../wows_autopilot/sustained_tactics.js');

// Every mount has constant coverage on the open interval between two adjacent
// sector/dead-zone edges. At the edges use the original inclusivity and
// wrap arithmetic, including its floating-point behavior around 0 degrees.
function indexMountCoverage(mounts) {
  const wrap=deg=>(deg%360+360)%360;
  const edges=new Set([0,360]);
  for(const m of mounts)for(const limit of [...m.sectorDegrees,...m.deadZonesDegrees.flat()])
    edges.add(wrap(m.baseDegrees+limit));
  const sorted=[...edges].sort((a,b)=>a-b);
  const coverage=angle=>mounts.map((mount,i)=>canBear(mount,angle)?i:-1).filter(i=>i>=0);
  const entry=(key,indices)=>({key,indices,bits:indices.reduce((s,i)=>s|(1<<i),0)});
  const intervals=sorted.slice(1).map((end,i)=>entry(i,coverage((sorted[i]+end)/2)));
  return angle=>{
    const bearing=wrap(angle);
    let low=0,high=sorted.length-1;
    while(high-low>1){
      const mid=Math.floor((low+high)/2);
      if(sorted[mid]<=bearing)low=mid;else high=mid;
    }
    if(Math.min(bearing-sorted[low],sorted[high]-bearing)<1e-8)
      return entry('edge/'+angle,coverage(angle));
    return intervals[low];
  };
}

function createSecondaryAllocation(bundle) {
  validateBundle(bundle);
  const mounts=clone(bundle.mounts),fullSideReference=bundle.fullSideReference;
  let range=null,declaredRange=null,rangeRole='unavailable',cache=new Map(),stats={};
  const coverageAt=indexMountCoverage(mounts),byCalibre=new WeakMap();
  const reset=(packet)=>{
    declaredRange=typeof packet.secondaryRangeKm==='number'&&Number.isFinite(packet.secondaryRangeKm)&&packet.secondaryRangeKm>0?packet.secondaryRangeKm:null;
    range=packet.ownWeaponRanges&&packet.ownWeaponRanges.secondaryKnown!==true?null:declaredRange;
    rangeRole=range===null?'unavailable':packet.ownWeaponRanges?.roles?.secondary||'explicit_packet_planning_range';
    cache=new Map();stats={calls:0,cacheHits:0,physicalEvaluations:0,cacheEntries:0,largeSetCacheBypasses:0};
  };
  const allocation=(own,contacts,priority,obstacles=[],lineClear=null)=>{
    stats.calls++;
    if(range===null)return {allocations:[],totalAssignedFraction:0,opportunityKnown:false,reason:'secondary_range_unavailable'};
    // Cache exact relevant physical inputs for this single decision only. No
    // position quantization or reuse after another source observation.
    const eligible=[];
    for(const c of contacts){
      if(c.visible!==true||(c.active!==true&&c.alive!==true)||c.active===false||c.alive===false||c.own===true||
        own.teamId!==undefined&&c.teamId===own.teamId||Number.isFinite(c.hpAbsolute)&&c.hpAbsolute<=0||
        Number.isFinite(c.health)&&c.health<=0||Number.isFinite(c.hp)&&c.hp<=0)continue;
      const distance=Math.hypot(c.x-own.x,c.n-own.n);
      if(distance<=range&&distance>1e-8)eligible.push({contact:c,id:String(c.id),distance});
    }
    if(!eligible.length)return {allocations:[],totalAssignedFraction:0,opportunityKnown:true};
    const priorityId=priority==null?null:String(priority);
    // A single ship can carry two secondary calibres. Only their own
    // projectile arcs can grant individual mounts a route over an island.
    const ballistic=typeof lineClear?.mask==='function'&&typeof lineClear?.bitFor==='function';
    // Inspect a target's projectiles only while a mount can still be
    // assigned to it. Sorting and then skipping a masked recipient is
    // equivalent to discarding it before sorting. A bit identifies a
    // physical mount in this bundle, independently of its ammunition.
    const fast=ballistic&&mounts.length<=30;
    const ordered=fast?eligible:ballistic?eligible.filter(e=>(e.ammoMask=lineClear.mask(own,e.contact))!==0):
      typeof lineClear==='function'?eligible.filter(e=>lineClear(own,e.contact)):
      obstacles.length?eligible.filter(e=>proxyLineClear(own,e.contact,obstacles)):eligible;
    ordered.sort((a,b)=>(a.id===priorityId?-1:0)-(b.id===priorityId?-1:0)||a.distance-b.distance||a.id.localeCompare(b.id));
    let key=null;
    if(fast){
      let groups=byCalibre.get(lineClear);
      if(!groups){
        const bank=new Map();
        for(let k=0;k<mounts.length;k++){
          const bit=lineClear.bitFor(mounts[k]);
          if(!bit)throw Error('secondary projectile identity mismatch');
          bank.set(bit,(bank.get(bit)||0)|(1<<k));
        }
        groups=Array.from(bank,([bit,guns])=>({bit,guns}));
        byCalibre.set(lineClear,groups);
      }
      let remaining=(1<<mounts.length)-1,n=0;
      key='arc';
      for(const target of ordered){
        const e=target.contact,angle=(Math.atan2(e.x-own.x,e.n-own.n)*180/Math.PI+360)%360-own.h;
        const free=coverageAt(angle).bits&remaining;
        if(!free)continue;
        let needed=0;
        for(const group of groups)if(group.guns&free)needed|=group.bit;
        const open=lineClear.mask(own,e,needed);
        if(!open)continue;
        let seats=0;
        for(const group of groups)if(open&group.bit)seats|=free&group.guns;
        if(!seats)continue;
        remaining&=~seats;
        target.seats=seats;ordered[n++]=target;
        if(n<=4)key+='|'+(typeof e.id==='number'?'n':'s')+target.id.length+':'+target.id+'='+seats;
        if(!remaining)break;
      }
      ordered.length=n;
    }else for(const target of ordered){
      const angle=(Math.atan2(target.contact.x-own.x,target.contact.n-own.n)*180/Math.PI+360)%360-own.h;
      target.coverage=coverageAt(angle);
    }
    const occlusionSource=ballistic?'secondary_projectile_arc':typeof lineClear==='function'?
      'calibrated_terrain_field_line':'conservative_navigation_circle_line_proxy';
    if(ordered.length>4)key=null;
    else if(!fast)key=JSON.stringify([occlusionSource,ordered.map(t=>[t.contact.id,t.coverage.key,t.ammoMask])]);
    if(key!==null&&cache.has(key)){stats.cacheHits++;return cache.get(key);}
    if(key===null)stats.largeSetCacheBypasses++;
    const used=new Set(),allocations=[];
    for(const target of ordered){
      const ids=[];let fraction=0;
      if(fast){
        for(let bits=target.seats;bits;bits&=bits-1){
          const mount=mounts[31-Math.clz32(bits&-bits)];
          ids.push(mount.id);fraction+=mount.nominalAlphaPerSecond/fullSideReference;
        }
      }else for(const i of target.coverage.indices)if(!used.has(i)&&(!ballistic||(target.ammoMask&lineClear.bitFor(mounts[i])))){
        used.add(i);ids.push(mounts[i].id);fraction+=mounts[i].nominalAlphaPerSecond/fullSideReference;
      }
      if(ids.length)allocations.push({targetId:target.contact.id,fraction,mountIds:ids});
      if(used.size===mounts.length)break;
    }
    stats.physicalEvaluations++;
    const compact={allocations,totalAssignedFraction:allocations.reduce((n,r)=>n+r.fraction,0),opportunityKnown:true,
      horizontalOnly:!ballistic,occlusionSource,
      physicalBallisticClearanceVerified:false,damagedMountStateKnown:false};
    if(key!==null&&cache.size<20000)cache.set(key,compact);
    stats.cacheEntries=cache.size;
    return compact;
  };
  // For a single source packet, identical poses, contacts and priority
  // produce the same physical allocation. Counters measure actual calls.
  allocation.poseDeterministic=true;
  allocation.visibleOnly=true;
  reset({});
  return {reset,allocation,diagnostics:()=>({...stats,rangeKm:range,declaredRangeKm:declaredRange,rangeSource:rangeRole,
    rangeKnown:range!==null,cacheScope:'one_source_packet_exact_inputs',cacheLimit:20000,
    allocationImplementation:'source mount arc intervals with exact boundary checks, unique priority/distance allocation',
    damageOrHitProbabilityVerified:false,disabledSecondaryMountsObserved:false,
    occlusionModel:'conservative navigation circle line proxy; over-island firing remains unknown'})};
}
function validateMap(map, packet) {
  if (!map || map.frame !== 'centered_east_north_km' || !map.mapName || !map.calibrationId || !map.source)
    throw Error('explicit public map identity and provenance required');
  if (map.widthKm !== packet.map?.widthKm || map.heightKm !== packet.map?.heightKm ||
      map.calibrationId !== packet.map?.calibrationId) throw Error('public map calibration mismatch');
  if (!Array.isArray(map.obstacles) || map.obstacles.length > 128 ||
      !Array.isArray(map.searchWaypoints) || !map.searchWaypoints.length || map.searchWaypoints.length > 64)
    throw Error('bounded explicit public map geometry required');
  for (const point of [...map.obstacles, ...map.searchWaypoints]) {
    if (!Number.isFinite(point.x) || !Number.isFinite(point.n) ||
        Math.abs(point.x) >= map.widthKm/2 || Math.abs(point.n) >= map.heightKm/2)
      throw Error('public map point outside dimensions');
  }
  for (const obstacle of map.obstacles) if (!Number.isFinite(obstacle.radiusKm) || obstacle.radiusKm <= 0)
    throw Error('positive obstacle radius required');
  return clone(map);
}

function secondaryRangeTime(points,packet,targetId){
  const observed=packet.ownWeaponRanges;
  const radius=observed?.observation?.secondary_range_km;
  const target=packet.visibleEnemies?.find(e=>e.id===targetId);
  const motion=target?.motionEstimate;
  if(!target||!observed?.secondaryKnown||observed.sourceSequence!==packet.sequence||
     !Number.isFinite(radius)||radius<=0||!motion?.speedIsMeasured||
     ![target.x,target.n,motion.eastKmPerSecond,motion.northKmPerSecond].every(Number.isFinite))return null;
  let previous=null,insideSeconds=0;
  for(const p of points){
    const x=target.x+motion.eastKmPerSecond*p.seconds-p.x,n=target.n+motion.northKmPerSecond*p.seconds-p.n;
    if(previous){
      const dx=x-previous.x,dn=n-previous.n,a=dx*dx+dn*dn;
      const b=previous.x*dx+previous.n*dn,c=previous.x**2+previous.n**2-radius**2;
      let fraction=Number(c<=0);
      if(a>1e-16){
        const disc=b*b-a*c;
        const root=Math.sqrt(Math.max(0,disc));
        fraction=disc>0?Math.max(0,Math.min(1,(-b+root)/a)-Math.max(0,(-b-root)/a)):0;
      }
      insideSeconds+=fraction*(p.seconds-previous.seconds);
    }
    previous={x,n,seconds:p.seconds};
  }
  return {targetId,rangeKm:radius,insideSeconds,horizonSeconds:points.at(-1).seconds,
    targetMotion:'constant_observed_velocity'};
}

function headingForecast(planner,packet,proposal,salvoPreview=null){
  const combo=proposal.tactical,feedback=proposal.execution.intentFeedback;
  if(!combo||combo.releaseRudder!=null||packet.own.obstructed||
     !feedback?.feasible||!planner.independentHelm||
     (proposal.strategy?.torpedoCourse?.uncertain??(packet.unresolvedTorpedoCount>0)))return null;
  const subject=proposal.execution.fireTarget??combo.target;
  if(proposal.strategy?.shortManeuver?.selected||proposal.strategy?.openWater?.transition){
    // The strategic combo is deliberately unchanged. Display the actual
    // deflection and rejoin, never a nominal trajectory on a different helm.
    if(!salvoPreview||salvoPreview.length<31)return null;
    const points=salvoPreview.slice(0,31).map((p,i)=>({seconds:i*.5,x:p.x,n:p.n,
      heading:p.h,gear:p.gear,rudder:p.rudder}));
    return {sourceSequence:proposal.sourceSequence,issuedAt:proposal.issuedAt,mode:combo.mode,
      target:combo.target,points,terrainBreakAt:null,secondaryRange:secondaryRangeTime(points,packet,subject)};
  }
  if(!['heading','track'].includes(combo.mode)||combo.reloadHull)return null;
  const contact=packet.visibleEnemies?.find(e=>e.id===combo.target);
  const velocity=contact?.motionEstimate;
  if(combo.mode==='track'&&(!velocity?.speedIsMeasured||
     ![contact.x,contact.n,contact.h,contact.speed,velocity.eastKmPerSecond,velocity.northKmPerSecond].every(Number.isFinite)))return null;
  let own={...packet.own};
  const applied={...packet.applied},points=[];
  const enemies=combo.mode==='track'?[{...contact,active:true,visible:true}]:[];
  const terrain=proposal.strategy?.terrainBreak;
  const hasBreak=!proposal.strategy?.engagementBasis?.previousTacticalForecastInvalidated&&
    terrain?.due===false&&Number.isFinite(terrain.plannedAt)&&terrain.plannedAt>=0&&terrain.plannedAt<15&&Number.isFinite(terrain.heading);
  const program=hasBreak?{...combo,breakAt:terrain.plannedAt,breakHeading:terrain.heading}:combo;
  for(let i=0;i<=30;i++){
    points.push({seconds:i*.5,x:own.x,n:own.n,heading:own.h,gear:applied.gear,rudder:applied.rudder});
    if(enemies.length){
      enemies[0].x=contact.x+i*.5*velocity.eastKmPerSecond;
      enemies[0].n=contact.n+i*.5*velocity.northKmPerSecond;
    }
    if(i<30){
      const steer=hasBreak?terrainSteeringAt(program,i*.5,planner.routeGuide):combo;
      own=planner.advance(own,applied,enemies,steer,.5,planner.motion,proposal.issuedAt+i*.5);
    }
  }
  return {sourceSequence:proposal.sourceSequence,issuedAt:proposal.issuedAt,mode:combo.mode,target:combo.target,points,
    terrainBreakAt:hasBreak?terrain.plannedAt:null,secondaryRange:secondaryRangeTime(points,packet,subject)};
}

class DirectorFoundation extends DecisionFoundation {
  constructor(model, catalog) {
    super(model, catalog);
    this.directorMapSignature = null;
    this.director = null;
    this.lastDirectorDecision = null;
    if(model.combatProfile?.solver==='open_water_gunnery'){
      this.secondaryProvenance={physicalMountCount:0,applicable:false};
      this.secondaryAllocation={allocation:null,reset(){},diagnostics(){return {};}};
      return;
    }
    const secondary=loadSecondaryBundle(undefined,model.ownParameterId,model.installedHull);
    this.secondaryProvenance=secondary.provenance;
    this.secondaryAllocation=createSecondaryAllocation(secondary.bundle);
  }
  // User ruling 2026-12-13 (battle 3): observed torpedoes get one committed manoeuvre program, planned on the
  // shared calibrated model with the Python guard's tracks; it overrides the strategic helm until the wave is past.
  torpedoEvasionStep(packet,proposal,safety,now){
    this.torpedoEvasion??=new TorpedoEvasion();
    if(this.torpedoEvasionContext!==packet.battleId){this.torpedoEvasion.reset();this.torpedoEvasionContext=packet.battleId;}
    const steering=proposal.execution?.steeringProposal;
    if(!safety||!this.model.sharedMotion||safety.initial?.obstructed||safety.confirmed_contact||!steering){this.torpedoEvasion.reset();return null;}
    if(safety.source_sequence!==packet.sequence)throw Error('steering safety context mismatch');
    this.platformDynamics??=createDynamics(this.model.sharedMotion);
    const model=this.platformDynamics,ctx={...safety,tracks:safety.tracks||[]};
    // Never take a callback from the input packet or another observation.
    ctx.fireReview=this.context===packet.battleId&&this.sequence===packet.sequence?
      this.director?.evasionFireReview:null;
    ctx.waveComparison=this.context===packet.battleId&&this.sequence===packet.sequence?
      this.director?.waveComparison:null;
    const leg=proposal.strategy?.tacticalProgram?.leg;
    const anchor=leg&&packet.visibleEnemies?.find(e=>e.id===leg.reference&&e.visible!==false&&e.active!==false);
    ctx.rejoin=ctx.waveComparison&&leg?.phase==='return_to_battery_range'&&anchor&&
      leg.status==='temporary'&&Number.isFinite(leg.heading)&&leg.from<=now&&now<leg.until?
      {heading:leg.heading,left:leg.until-now-ctx.age,id:leg.reference}:null;
    // An overriding programme must clear the full navigation horizon. A
    // deteriorating hold is not evidence of a safe path (Greece, frame 1025).
    const quiet={...ctx,tracks:[]},start=advanceAge(model,ctx);
    const terrainCheck=(points,phases,age=quiet.age)=>{
      const path=(points.length-1)*evasionDt>=16?points:projectProgram(model,start,ctx.current,phases,16,null,ctx);
      return checkPath(path,age===quiet.age?quiet:{...quiet,age},null).hazards.length===0;
    };
    const result=this.torpedoEvasion.update(model,ctx,{telegraph:steering.gear,rudder:steering.rudder},now,{terrainCheck});
    return result;
  }
  prepare(packet, now) {
    if (Object.hasOwn(packet,'forcedTrainingRoute')) throw Error('forced route is reserved for the island training host');
    // Validate before seeding a new context or touching existing per-battle state.
    this.validateShipIdentity(packet);
    const map = validateMap(packet.publicMap, packet), signature = JSON.stringify(map);
    const allies = packet.visibleAllies || [];
    if (!Array.isArray(allies) || allies.length > 64 || allies.some(a =>
      !['x','n','h','vx','vn'].every(k => Number.isFinite(a[k]))||
      a.hull!=null&&(!Array.isArray(a.hull)||a.hull.length!==2||
        !a.hull.every(v=>Number.isFinite(v)&&v>0&&v<1))))
      throw Error('bounded observed ally tracks required');
    this.currentAllies = clone(allies);
    const torpedoes = packet.observedTorpedoes || [];
    if (!Array.isArray(torpedoes) || torpedoes.length > 256 || torpedoes.some(t =>
      !['x','n','h','speed'].every(k => Number.isFinite(t[k])) || t.speed < 0 || t.speed > 150))
      throw Error('bounded observed torpedo tracks required');
    const unknown=packet.unresolvedTorpedoPositions??[];
    if (!Number.isInteger(packet.unresolvedTorpedoCount ?? 0) || (packet.unresolvedTorpedoCount ?? 0) < 0 ||
        !Array.isArray(unknown)||unknown.length>256||unknown.length>(packet.unresolvedTorpedoCount??0)||
        unknown.some(t=>!Number.isFinite(t?.x)||!Number.isFinite(t?.n))||
        [...unknown,...torpedoes].some(t=>t.uncertaintyKm!=null&&(!Number.isFinite(t.uncertaintyKm)||t.uncertaintyKm<0)))
      throw Error('invalid unresolved torpedo count');
    if (this.context !== packet.battleId) {
      // Existing DecisionFoundation exposes planner/state fields rather than a
      // planner factory. This contained seam seeds its clean battle context so
      // prepare() uses the actual director while retaining every validator.
      this.context = packet.battleId;
      this.ownParameterId = packet.ownParameterId;
      this.sequence = -1;
      this.lastClock = -Infinity;
      this.memory = new Map();
      this.mapSignature = JSON.stringify([packet.map.calibrationId, map.widthKm, map.heightKm]);
      this.directorMapSignature = signature;
      this.director = new BattleDirector(this.model, map, {navigationIntervalSeconds:.5,
        secondaryAllocator:this.secondaryAllocation.allocation});
      this.director.traceTerrainRanking=this.testTerrainField;
      this.fieldBinding=new BattleTerrainBinding(this.director.planner.torpedoHull);this.fieldRouter=null;
      this.arrival=new TerminalArrival();
      this.planner = {
        decide: obs => {
          obs=bindTorpedoCourse({...obs,torpedoes:this.currentTorpedoes,
            unresolvedTorpedoCount:this.unresolvedTorpedoCount,unresolvedTorpedoPositions:this.unknownPositions,
            evasionCommitted:this.torpedoEvasionContext===this.context&&!!this.torpedoEvasion?.active},this.director.planner);
          const threat=this.stopGoal && (interruptsManeuver(obs)||
            obs.enemies.some(e=>e.active&&Math.hypot(e.x-obs.own.x,e.n-obs.own.n)<=(obs.mainRangeKm||16)));
          this.terminalThreat=!!threat;
      const decision = this.director.decide({...obs, allies: this.currentAllies||[],
        controlLag:this.controlLag,
            intentFeedback:this.pendingIntentFeedback||null,
            offlineTransitGoal:this.testTerrainField?this.testDestination:null,
            terminalDestination:this.stopGoal,terminalThreat:this.terminalThreat});
          this.lastDirectorDecision = clone(decision);
          return decision;
        },
        command: (...args) => this.director.command(...args),
      };
    } else if (signature !== this.directorMapSignature) {
      throw Error('public map geometry changed within battle');
    }
    this.currentTorpedoes = clone(torpedoes);
    this.unknownPositions=clone(unknown);
    this.unresolvedTorpedoCount = packet.unresolvedTorpedoCount || 0;
    if(packet.offlineTransitGoal&&!this.testTerrainField)throw Error('offline navigation goal not enabled');
    this.testDestination=packet.offlineTransitGoal;
    if(this.testTerrainField){
      const source=this.fieldBinding.observe(path.resolve('output/map-distance-fields/packed'),
        packet.battleId,packet.sequence,packet.navigationTerrain);
      if(source!=='field')throw Error('verified navigation field required');
      if(!this.fieldRouter){
        const router=new FieldRouter(this.fieldBinding.field,measuredRouteClearance());
        this.director.setFieldRouter(router);
        this.fieldRouter=router;
      }
    }
    this.stopGoal=packet.terminalDestination||null;
    if(this.stopGoal && (this.stopGoal.arrival!=='stop'||!Number.isFinite(this.stopGoal.x)||!Number.isFinite(this.stopGoal.n)
       ||Math.abs(this.stopGoal.x)>=map.widthKm/2||Math.abs(this.stopGoal.n)>=map.heightKm/2))
      throw Error('invalid strategic stopping destination');
    if(!this.stopGoal)this.arrival.reset();
    this.secondaryAllocation.reset(packet);
    // WP7: the verdict on the previous intent, with the Python execution guard's result merged in.
    this.pendingIntentFeedback=this.lastIntentFeedback?{...this.lastIntentFeedback}:null;
    const verdict=packet.navigationVerdict;
    // Bound the second timing hypothesis to previously observed scheduling,
    // never change an observation or extend a lease to pay for planning.
    const lag=verdict?.acceptanceLag;
    this.controlLag=this.pendingIntentFeedback&&verdict?.sourceSequence===this.pendingIntentFeedback.sequence&&
      Number.isFinite(lag)&&lag>=0&&lag<=1.5?Math.max(.5,Math.ceil(lag*2)/2):.5;
    if(this.pendingIntentFeedback&&verdict&&verdict.allowed===false&&verdict.sourceSequence===this.pendingIntentFeedback.sequence)
      Object.assign(this.pendingIntentFeedback,{feasible:false,stage:'python_validation',reason:verdict.reason||'navigation_veto',alternative:null});
    this.director.planner.independentHelm=packet.steeringSafetyContext?.independent_helm===true;
    const proposal = super.prepare(packet, now);
    if(this.model.combatProfile?.solver==='secondary_surface'&&!proposal.strategy?.withholdMainForEmergency&&
       !proposal.strategy?.urgentContact&&!packet.torpedoViewTarget)
      this.director.line?.recordFireChoice(now,proposal.execution?.fireTarget,proposal.strategy?.engagementLine);
    if(this.model.combatProfile)proposal.diagnostics.combatProfile=this.model.combatProfile;
    const intentRequested=proposal.execution?.steeringProposal?{telegraph:proposal.execution.steeringProposal.gear,rudder:proposal.execution.steeringProposal.rudder}:null;
    let intentStage=null,intentReason=null;
    // The foundation's generic goal aliases must not erase a director-selected
    // opening/transfer/search goal or replace its route with the legacy center.
    const strategy = this.lastDirectorDecision.strategy;
    const safety=packet.steeringSafetyContext;
    if(this.testTerrainField)proposal.strategy.terrainModel=this.fieldBinding.receipt();
    if(safety&&this.fieldRouter){safety.terrainField=this.fieldRouter.field;safety.fieldBufferKm=this.fieldRouter.trackingKm;}
    this.closeQuarters??=new CloseQuartersReverse();
    const ordinary=!!(safety&&strategy.navigationGuard?.forwardTransit&&strategy.navigationGuard.reason==='follow_clear_public_route'&&!safety.initial.obstructed);
    if(this.stopGoal){
      const steering=proposal.execution.steeringProposal,normal={telegraph:steering.gear,rudder:steering.rudder};
      if(this.model.sharedMotion)this.platformDynamics??=createDynamics(this.model.sharedMotion);
      const arrival=this.arrival.decide({intent:this.stopGoal,navigation:strategy.navigation,guard:strategy.navigationGuard,
        context:this.platformDynamics?safety:null,model:this.platformDynamics,normal,now,
        threat:this.terminalThreat,executionVeto:packet.terminalExecutionVeto===true,sequence:packet.sequence});
      const differs=arrival.order.telegraph!==normal.telegraph||arrival.order.rudder!==normal.rudder;
      if((differs||arrival.certificate)&&!steeringSafety(this.platformDynamics,safety,arrival.order).allowed){
        this.arrival.reset();
        proposal.strategy.terminalArrival={reason:'steering_guard_veto'};
      }else{
        proposal.strategy.terminalArrival={reason:arrival.reason,diag:arrival.diag||null};
        if(differs){proposal.execution.steeringProposal={gear:arrival.order.telegraph,rudder:arrival.order.rudder};intentStage='terminal_arrival';intentReason=arrival.reason;}
        if(arrival.certificate)proposal.execution.terminalBrake=arrival.certificate;
      }
    }
    if(!ordinary)this.closeQuarters.reset();
    const evasion=this.torpedoEvasionStep(packet,proposal,safety,now);
    if(evasion?.order){
      const before=proposal.execution.steeringProposal;
      proposal.execution.steeringProposal={gear:evasion.order.telegraph,rudder:evasion.order.rudder};
      if(before?.gear!==evasion.order.telegraph||before?.rudder!==evasion.order.rudder){intentStage='torpedo_evasion';intentReason=evasion.report.state;}
      proposal.execution.platformSafety={state:'torpedo_evasion_program',selected:evasion.order,requested:before?{telegraph:before.gear,rudder:before.rudder}:null,
        pending:safety.pending_navigation,sourceSequence:packet.sequence};
      this.degradedIntent=null;this.degradedStall=null;
    }
    if(evasion)proposal.execution.torpedoEvasion=evasion.report;
    if(!evasion?.order&&safety&&this.model.sharedMotion&&!safety.initial.obstructed&&!strategy.navigationGuard?.inheritedObstacleIndices&&!strategy.navigationGuard?.inheritedShoreEdges){
      if(safety.source_sequence!==packet.sequence)throw Error('steering safety context mismatch');
      this.platformDynamics??=createDynamics(this.model.sharedMotion);
      const steering=proposal.execution.steeringProposal;
      const order={telegraph:safety.jammed_axes.includes('telegraph')?safety.current.telegraph:steering.gear,
                   rudder:safety.jammed_axes.includes('rudder')?safety.current.rudder:steering.rudder};
      safety.forwardTransit=strategy.navigationGuard?.forwardTransit===true;
      const short=safety.initial.contact_velocity?.[0];
      const safeSpeed=Number.isFinite(short)&&Number.isFinite(packet.own.hudSpeed)?Math.max(Math.abs(short),Math.abs(packet.own.hudSpeed)):Infinity;
      safety.safeSpeed=safeSpeed;safety.degradedIntent=this.degradedIntent;
      safety.degradedEscape=this.degradedStall?.active&&strategy.navigation?.waypoint?{goal:strategy.navigation.waypoint,
        reverseHold:this.degradedStall.reverseAt!=null&&now-this.degradedStall.reverseAt<ESCAPE_REVERSE_HOLD_S}:null;
      const checked=ordinary?this.closeQuarters.select(this.platformDynamics,safety,order,now,safeSpeed,strategy.navigation.waypoint):
        selectPlatformControl(this.platformDynamics,safety,order,
          !evasion?.order&&strategy.openWater?this.lastDirectorDecision.salvoPreview:null);
      if(process.env.WOWS_COMPARE_SAFETY){
        // Diagnostic only: the reference stage's selector on the identical context.
        const reference=require(process.env.WOWS_COMPARE_SAFETY).selectPlatformControl(this.platformDynamics,safety,order);
        const mine=ordinary?selectPlatformControl(this.platformDynamics,safety,order):checked;
        proposal.execution.safetyComparison={reference:{state:reference.state,selected:reference.selected||null},
          candidate:{state:mine.state,selected:mine.selected||null}};
      }
      this.degradedIntent=checked.state==='buffer_degraded'?checked.selected:null;
      // C1-stall: >=10 s stationary in buffer_degraded arms the escape; it stays armed
      // while the selection remains degraded and ends on any other state.
      // A reverse that the full guard accepts while the escape is armed (only possible
      // then, see platform_safety) continues the same escape episode.
      const escapeReverse=!!this.degradedStall?.active&&checked.selected?.telegraph<0&&
        (checked.state==='alternative_checked'||checked.selectionReason==='degraded_stall_escape');
      // The armed escape survives its own escape orders.
      const escapeKeep=!!this.degradedStall?.active&&checked.selectionReason==='degraded_stall_escape';
      // No-progress watchdog: an executed stop (degraded hold, or a strategic stop the
      // guard passes through) also runs the stationary clock.
      const executedStop=order.telegraph===0&&checked.selected?.telegraph===0;
      if(checked.state==='buffer_degraded'||escapeReverse||escapeKeep||executedStop){
        this.degradedStall??={since:null,active:false};
        if(Math.abs(safeSpeed)<STALL_KN)this.degradedStall.since??=now;
        else if(!this.degradedStall.active)this.degradedStall.since=null;
        if(this.degradedStall.since!==null&&now-this.degradedStall.since>=STALL_S)this.degradedStall.active=true;
        // Reverse hold clock: starts with the first reverse escape order, ends on a forward one.
        if(escapeReverse)this.degradedStall.reverseAt??=now;
        else if(checked.selectionReason==='degraded_stall_escape')this.degradedStall.reverseAt=null;
      }else this.degradedStall=null;
      proposal.execution.platformSafety={...checked,requested:order,pending:safety.pending_navigation,sourceSequence:packet.sequence};
      if(checked.selected&&['alternative_checked','buffer_degraded','collision_predicted'].includes(checked.state)){
        const before=proposal.execution.steeringProposal;
        proposal.execution.steeringProposal={gear:checked.selected.telegraph,rudder:checked.selected.rudder};
        if(before.gear!==checked.selected.telegraph||before.rudder!==checked.selected.rudder){intentStage='platform_safety';intentReason=checked.state;}
      }
    }
    if(!proposal.execution.platformSafety){this.degradedIntent=null;this.degradedStall=null;}
    if(evasion?.order)proposal.strategy.torpedoEvasion={state:evasion.report.state,reason:evasion.report.reason,
      strategicOrderSuspended:true,until:'wave_passed'};
    const intent=this.lastDirectorDecision?.intent;
    if(intent&&intentRequested&&proposal.execution?.steeringProposal){
      const sp=proposal.execution.steeringProposal;
      const fb=intentApi.feedback(intent,{requested:intentRequested,executed:{telegraph:sp.gear,rudder:sp.rudder},
        stage:intentStage,reason:intentReason,now,ownHeading:packet.own?.h});
      fb.sequence=packet.sequence;
      proposal.execution.intentFeedback=fb;proposal.strategy.intent=intent;
      if(intentRequested.telegraph!==sp.gear||intentRequested.rudder!==sp.rudder)
        supersedeSecondaryForecast(proposal.strategy,proposal.tactical,intentStage||'execution_replaced_helm');
      this.lastIntentFeedback=fb;
    }else this.lastIntentFeedback=null;
    if (strategy.goal) proposal.strategy.goal = strategy.goal;
    proposal.strategy.destination = strategy.navigation?.destination || null;
    proposal.diagnostics.director = {
      used: true, publicMapOnly: true, hiddenEnvironmentRead: false,
      mapName: map.mapName, calibrationId: map.calibrationId, mapSource: map.source,
      planCount: this.director.planCount, observedTorpedoes: torpedoes.length,
      fittedBattery:packet.armament?{parameterId:this.model.ownParameterId,hull:this.model.installedHull,
        traverseDegPerS:this.model.mounts.map(m=>m.rotationSpeedDegS),mainPeriod:packet.armament.mainPeriod,
        torpedoSpeedKnots:packet.armament.torpedo?.speed??null}:null,
      unresolvedTorpedoes: packet.unresolvedTorpedoCount || 0,
      secondaryModel:{...this.secondaryProvenance,...this.secondaryAllocation.diagnostics(),
        ...(this.director.ballistic?.secondary?{horizontalOnly:false,occlusionSource:'secondary_projectile_arc'}:{})},
      motionModel:this.model.sharedMotion?{shared:true,identity:this.model.sharedMotion.identity}:{shared:false,role:'legacy_replay_only'},
    };
    if (packet.unresolvedTorpedoCount) proposal.integrationVetoes.push('observed_torpedo_motion_unresolved');
    proposal.execute = false;
    const predicted=headingForecast(this.director.planner,packet,proposal,this.lastDirectorDecision?.salvoPreview);
    if(predicted)proposal.diagnostics.headingForecast=predicted;
    proposal.weaponReleaseAuthorized = false;
    return proposal;
  }
}

const directorTypes=new Map([['secondary_surface',DirectorFoundation],['open_water_gunnery',DirectorFoundation]]);
function directorFor(model,catalog){
  const profile=fleet.combatProfile(model.ownParameterId);
  if(model.combatProfile!==profile)throw Error('own ship role differs from strategy model');
  const Director=directorTypes.get(profile.solver);
  if(!Director)throw Error('unsupported strategy and tactics solver');
  return new Director(model,catalog);
}

if (require.main === module) {
  const {model} = JSON.parse(fs.readFileSync('output/board-planner-input.json', 'utf8'));
  const catalog = loadSurfaceShipCatalog();
  let adapter=null,motionSignature=null;
  const requireShared=process.argv.includes('--require-shared-motion');
  readline.createInterface({input: process.stdin}).on('line', line => {
    try {
      const request = JSON.parse(line);
      if(Object.hasOwn(request.packet,'forcedTrainingRoute'))
        throw Error('forced route is reserved for the island training host');
      const bundle=request.packet.sharedMotion||null,signature=JSON.stringify(bundle);
      if(requireShared&&!bundle)throw Error('formal director requires shared motion bundle');
      // A variant keeps its own entity ID but uses the reviewed parent profile.
      // Check on every observation, including a new battle on an existing worker.
      if(bundle){
        const p=request.packet;
        const modelId=p.build===revision.build&&p.ownParameterId===fleet.VARIANT&&bundle.identity?.ship_parameter_id===fleet.REFERENCE ? fleet.REFERENCE:p.ownParameterId;
        if(bundle.schema!==1 || bundle.identity?.ship_parameter_id!==modelId || !revision.calibrated(p.build,bundle.identity?.build))
          throw Error('motion model/ship/build mismatch');
      }
      if(request.packet.retryProxySequence!==undefined)throw Error('proxy retry disabled');
      if(adapter?.context===request.packet.battleId&&adapter.ownParameterId!==request.packet.ownParameterId)
        throw Error('own ship identity changed within battle');
      if(!adapter||adapter.context!==request.packet.battleId){
        const configured=fleet.ownModel(model,bundle,request.packet.ownParameterId,request.packet.mainAmmoId);
        adapter=directorFor(configured,catalog);
        adapter.testTerrainField=process.argv.includes('--offline-terrain-field');
        motionSignature=signature;
      }else if(signature!==motionSignature){
        if(!fleet.sameInstallation(adapter.model.sharedMotion,bundle))
          throw Error('motion bundle changed inside worker lifetime');
        const updated=fleet.ownModel(model,bundle,request.packet.ownParameterId,adapter.model.mainAmmoId);
        adapter.model=updated;adapter.platformDynamics=null;
        if(adapter.director){
          adapter.director.model=updated;
          adapter.director.planner.updateDynamics(updated);
        }
        motionSignature=signature;
      }
      if(request.packet.mainAmmoId!=null&&adapter.model.mainAmmoId!==request.packet.mainAmmoId){
        const update=fleet.ownModel(model,bundle,request.packet.ownParameterId,request.packet.mainAmmoId);
        adapter.model.mainAmmoId=update.mainAmmoId;
        if(adapter.director)adapter.director.ballistic=undefined;
      }
      process.stdout.write(JSON.stringify(adapter.prepare(request.packet, request.now))+'\n');
    } catch (error) {
      process.stdout.write(JSON.stringify({status:'observation_rejected', error:error.message,
        execute:false, weaponReleaseAuthorized:false})+'\n');
    }
  });
}
module.exports = {DirectorFoundation,directorFor,loadSecondaryBundle,createSecondaryAllocation,proxyLineClear,headingForecast,secondaryRangeTime};
