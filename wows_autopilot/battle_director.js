const {bindTorpedoCourse,interruptsManeuver,unresolvedNearby,courseSegmentBlocked}=require('./torpedo_course.js');
const {ContactHealthHistory}=require('./contact_health_history.js');
const sequence=require('./engagement_sequence.js');
const {ContactSearch}=require('./contact_search.js');
const {fireOnCourse}=require('./engagement_maneuver.js');
const {exchangeProgram,guardedPass,waveComparison,shortFire}=require('./exchange_program.js');
const {broadside,protectedThrough}=require('./exchange_clock.js');
const {bindSalvos,timeFactor,impactExposure,batterySchedule,overlappingFire}=require('./salvo_cycle.js');
const {reviewIncoming,incomingLine,cruiser,threatWeight,CRUISER_REVIEW_KM}=require('./incoming_fire.js');
const {FiringLineReview,firingPosition,fireForecast,opensOnReload,ACQUIRE_SECONDS}=require('./firing_position.js');
const {evaluateEntry}=require('./route_entry.js');
const {crossingRoute,passageGuide,choosePassage,searchTurn}=require('./passage.js');
const {coastalTurn,reviewCourse,approachInnerLane,outerPass,pacedApproach,arrivalArc,batteryWindow,retainsWindow,coveredContinuation}=require('./engagement_course.js');
/* Public-map navigation and sustained engagement lifecycle. No game IO and no
   access to hidden environment positions, command schedules or damage truth. */
const {coverAngle,opensFiringLine,beamWeight,trackConfidence,SustainedPlanner,torpedoCrossings,CLOSE_MANOEUVRE_KM,escapeFrom,bearing,distance,signed,wrap,clone,axis,K,inCommittedSector,canBear}=require('./sustained_tactics.js');
const {EngagementLine, SUBJECT_LOSS_GRACE_SECONDS,openingOpportunity}=require('./engagement_line.js');
const {createLineOfFire,torpedoWaterPath,torpedoSpreadTerrain}=require('./line_of_fire.js');
const {loadBallisticLine}=require('./ballistic_line.js');
const {isolatedForecast,observeBatteries,stationOrder,contactResponse,continuationReview,passageValue}=require('./engagement_space.js');
const {planApproach,nextApproach,openingOutlet}=require('./formation_approach.js');
const {waterTracks,possibleBeam,searchBatteryThreat,dischargeMemory}=require('./last_seen_battleships.js');
const {hullPairGap,hullBoundaryGap}=require('./platform_safety.js');
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const fieldRoutes=new WeakMap();

// The advance axis through the cap is a destination, not permission to
// cut across a neighbouring spawn. Compare short entries in the same
// lane before either helm has committed. Retain all live collision checks.
function formationEntry(own,obs,line,ref,router,planner){
  if(!ref?.outward||ref.kind||obs?.combatProfile?.solver!=='secondary_surface'||
     !router?.field?.capsule||!router.segment||!obs.allies?.length||
     obs.enemies?.some(e=>e.active)||obs.terminalDestination||obs.terminalThreat||
     interruptsManeuver(obs)||own.obstructed||Math.abs(own.speed)>9.5)return ref;
  const d=Math.PI/180,original=signed(ref.heading-own.h),toward=Math.sign(original);
  if(Math.abs(original)<10||Math.abs(original)>85)return ref;
  const radius=planner.model.motion.turning_radius_km,top=planner.model.motion.propulsion.max_forward;
  const pairs=obs.allies.filter(e=>{
    if(!Number.isFinite(e.x+e.n+e.h)||Math.abs(signed(e.h-own.h))>25)return false;
    const x=e.x-own.x,n=e.n-own.n,a=own.h*d;
    return Math.abs(x*Math.sin(a)+n*Math.cos(a))<=radius&&
      toward*(x*Math.cos(a)-n*Math.sin(a))>0&&Math.hypot(x,n)<=Math.max(2,2.4*radius);
  });
  if(!pairs.length||!(radius>0&&top>0))return ref;
  const run=Math.min(distance(own,ref.point),line.scale*.135);
  const project=(p,h,k)=>({x:p.x+Math.sin(h*d)*k,n:p.n+Math.cos(h*d)*k});
  const span=clamp(4*radius/(top*K)+1/planner.model.motion.rudder_rate_per_second,30,52);
  const trial=heading=>{
    const order={mode:'heading',heading,gear:4},applied={...obs.applied};
    const poses=[[own.x,own.n,own.h]];
    let ship=own,least=Infinity;
    // Assume neither an empty corridor nor that a teammate will yield.
    // Compare parallel motion and a turn towards us on a slower hull.
    const tracks=pairs.flatMap(e=>[0,-toward*22].flatMap(yaw=>[.65,1].map(scale=>
      ({p:e,initial:e.h,yaw,scale}))));
    for(let j=1;j<=span*2;j++){
      ship=planner.advance(ship,applied,[],order,.5,planner.motion,obs.now+(j-1)*.5,null,false);
      poses.push([ship.x,ship.n,ship.h]);
      for(const t of tracks){
        const h=t.initial+t.yaw*clamp(j/40,0,1);
        t.p=project(t.p,h,.5*top*K*t.scale*clamp(j/50,0,1));
        least=Math.min(least,hullPairGap(ship.x,ship.n,ship.h,t.p.x,t.p.n,h));
      }
    }
    return {least,gap:Math.min(...router.field.capsule(poses)),ship};
  };
  const start=trial(ref.heading);
  if(start.least>router.manoeuvreKm)return ref;
  const anchor=line.lanes[ref.lane];
  let best=null,score=Infinity;
  for(const shift of [0,-12,-22,9]){
    const heading=wrap(own.h+toward*shift),point=project(own,heading,run);
    if(line.index(point)!==ref.lane||distance(point,anchor)>=distance(own,anchor)||
       !router.segment(own,point,router.margin))continue;
    const q=trial(heading);
    if(!(q.gap>=router.manoeuvreKm&&q.least>start.least&&q.least>=router.trackingKm))continue;
    // The avoidance leg is temporary. Keep the outward course after
    // separation; do not default to taking the inside of the next island.
    const join=project(own,heading,Math.max(0,run-1.5));
    const end=project(join,ref.heading,Math.max(radius*4,distance(own,ref.point)-run+1.5));
    if(line.index(end)!==ref.lane||distance(end,anchor)>=distance(join,anchor)||
       !router.segment(join,end,Math.max(router.margin,router.manoeuvreKm)))continue;
    const cost=distance(q.ship,anchor)+Math.abs(shift)*radius/30-
      Math.min(2*router.manoeuvreKm,q.least);
    if(cost>=score)continue;
    best={...ref,kind:'formation_entry',point,heading,departureShift:shift,
      resume:{...ref,point:end,kind:'formation_exit'},
      initialGap:start.least,forecastGap:q.least,clearanceKm:q.gap};
    score=cost;
  }
  return best||ref;
}

// A ready range extension is valuable when the contact will stay inside
// long enough for a reload. Do not spend it on the departing edge alone.
// No forecast is required inside ordinary range or for a newly spotted ship.
function secondaryOpportunity(obs,enemy){
  const own=obs.own,info=obs.secondaryInstruction,track=enemy.motionEstimate;
  const range=distance(own,enemy),until=info.fastestReloadSeconds;
  const row={id:String(enemy.id),rangeKm:range,useful:true};
  if(!info.ready||range<=obs.secondaryRangeKm||!track?.speedIsMeasured||
      ![until,track.eastKmPerSecond,track.northKmPerSecond].every(Number.isFinite))return row;
  const course=(own.h-(own.courseSlip||0))*Math.PI/180;
  const vx=track.eastKmPerSecond-own.speed*K*Math.sin(course);
  const vn=track.northKmPerSecond-own.speed*K*Math.cos(course);
  const x=enemy.x-own.x,n=enemy.n-own.n;
  const projected=Math.hypot(x+vx*until,n+vn*until);
  const outgoing=x*vx+n*vn>0;
  return {...row,rangeAfterReloadKm:projected,useful:!outgoing||projected<=info.prospectiveRangeKm};
}

// Execution only. Keep the strategic target, side, telegraph and nominal
// angle intact; never feed a reduced angle back as next tick's baseline.
function engagementTrim(obs,combo,model){
  if(combo?.mode!=='track'||combo.gear<0||![-1,1].includes(combo.side)||!Number.isFinite(combo.angle))return null;
  const own=obs.own,target=obs.enemies.find(e=>e.active&&e.visible!==false&&e.id===combo.target);
  if(!target||own.obstructed||own.speed<-.5||!Number.isFinite(own.speed))return null;
  const rel=signed(bearing(own,target)-own.h),angle=Math.abs(rel);
  if(Math.sign(rel)!==combo.side||Math.abs(angle-combo.angle)>9)return null;
  const threats=obs.enemies.filter(e=>e.active&&e.visible!==false&&(e.kind||e.profile?.binding?.kind)==='Battleship')
    .map(e=>({id:e.id,rel:signed(bearing(own,e)-own.h),km:distance(own,e),reach:e.profile?.range??Infinity}))
    .filter(e=>e.km<=e.reach&&(cruiser(obs)?threatWeight(e.km)>0&&
      incomingLine(obs,obs.enemies.find(v=>v.id===e.id),own):beamWeight(e.km)>0));
  if(!threats.length)return null;
  const mounts=a=>model.mounts.filter((m,i)=>obs.bank?.[i]?.available!==false&&canBear(m,combo.side*a)).length;
  const slow=combo.gear<=2||own.speed<model.motion.propulsion.max_forward*.6;
  const intended=axis(combo.angle),current=axis(angle);
  const exposure=turn=>Math.max(0,...threats.map(e=>(cruiser(obs)?threatWeight(e.km):beamWeight(e.km))*
    Math.max(0,axis(e.rel-turn)-coverAngle(obs,e.km,32))));
  const initial=exposure(0);
  let turn=0,reason;
  if(slow){
    // Do not pin a single-group stern shot behind the forward mount
    // limit merely because matching the pursuer calls for lower speed.
    if(combo.angle>90&&mounts(angle)<mounts(combo.angle)&&threats.length===1&&
       threats[0].id===target.id&&axis(combo.angle)<=45)return null;
    // A coast is itself a candidate. Improve the worst nearby aspect while
    // retaining the current side and at least the available partial battery.
    const minimum=Math.min(2,mounts(angle));
    let best=initial;
    for(const d of [-2,2,-4,4]){
      if(Math.sign(rel-d)!==combo.side||Math.abs(rel-d)>=180||mounts(Math.abs(rel-d))<minimum)continue;
      const cost=exposure(d)+Math.abs(d)*.2;
      if(cost<best){best=cost;turn=d;}
    }
    // Do not interrupt a substantial course change or oscillate while
    // already in a safe interval. No demand to reopen for ready mounts.
    if(!turn&&current>intended+4)return null;
    reason=turn?'slow_reduce_peak':'slow_hold';
  }else{
    if(combo.gear<3||combo.reloadHull||combo.angle>=90||intended<32||intended>45)return null;
    const active=(obs.bank||[]).filter(b=>b.available!==false);
    if(!active.length||active.some(b=>!Number.isFinite(b.readyAt)))return null;
    const left=Math.min(...active.map(b=>b.readyAt))-obs.now;
    const trim=Math.min(4,intended-30);
    const maxYaw=own.speed*K/model.motion.turning_radius_km*180/Math.PI;
    const settle=2*Math.sqrt(trim/(Math.max(.1,maxYaw)*model.motion.rudder_rate_per_second))+2*model.motion.yaw_tau;
    if(!Number.isFinite(settle))return null;
    let desired=intended-trim;
    if(left<=settle){
      // Keep the smaller pursuit angle if all previously usable mounts
      // can bear. Otherwise return only as far as needed for the window.
      while(desired<intended&&mounts(desired-1)<mounts(intended))desired=Math.min(intended,desired+1);
    }
    turn=combo.side*(angle-desired);
    if(Math.abs(turn)>7||exposure(turn)>Math.max(initial,exposure(combo.side*(angle-intended)))+.01)return null;
    reason=left>settle?'pursuit_tuck':'pursuit_ready';
  }
  const heading=wrap(own.h+turn);
  return {reason,heading,activeAngle:Math.abs(rel-turn),baseAngle:combo.angle,side:combo.side,
    target:combo.target,gear:combo.gear,threats:threats.map(e=>e.id),initialExposure:initial,projectedExposure:exposure(turn)};
}
function supersedeSecondaryForecast(strategy,combo,reason){
  if(strategy.stanceRecovery)strategy.stanceRecovery={...strategy.stanceRecovery,superseded:reason};
  if(!strategy.secondaryOpportunity)return;
  strategy.supersededSecondaryOpportunity={combo:clone(combo),reason,estimate:strategy.secondaryOpportunity};
  strategy.secondaryOpportunity=null;
}
// Approach posture (user rule 12-09). Exposure units are navigationRollout broadside-seconds; the progress
// cost is 16 s x (1-cos(delta)) x weight. Margins are policy assumptions, to be validated by SIM/live.
// Close terrain-blocked contact distance that keeps the tactical program (policy assumption, live battle 8).
const MOBILITY_BAND_SECONDS=10;  // policy assumption: time-to-destination tolerance bought for keeping full way
const CLOSE_BLOCKED_KM=10;
// Live battle 15 (1459-1485 s): the guard's best course flipped 268/130/33/84 deg every 1-2 s between
// candidates whose scores differed by 0.05 (0.5 s of travel), below the 0.10 km grid of the cost-to-go (one
// cell is ~6.5 s at full speed). A course chosen within the last GUARD_KEEP_SECONDS is kept unless another
// is better by more than one grid cell of travel and no worse on contact or torpedo risk.
const GUARD_GRID_KM=.10,GUARD_KEEP_SECONDS=3;
const APPROACH_DELTAS=[0,15,-15,30,-30,45,-45],APPROACH_PROGRESS_WEIGHT=1,APPROACH_SWITCH_MARGIN=.5,APPROACH_WATCH_MARGIN_KM=2;
function hullClearance(field,p){
  return field.poseGap?.(p.x,p.n,p.h)??field.capsule([[p.x,p.n,p.h]])[0];
}
function clearance(point,map){
  const router=fieldRoutes.get(map);
  if(router)return Number.isFinite(point.h)?hullClearance(router.field,point):router.clearance(point);
  let value=Math.min(map.widthKm/2-Math.abs(point.x),map.heightKm/2-Math.abs(point.n));
  for(const c of map.obstacles||[])value=Math.min(value,distance(point,c)-c.radiusKm);
  return value;
}
function segmentClear(a,b,map,margin=.55){
  const router=fieldRoutes.get(map);
  if(router&&margin>0)return router.segment(a,b,margin===1.2?router.margin:margin);
  // Zero-margin callers use the original ballistic line proxy.
  if(router&&margin===0){
    const dx=b.x-a.x,dn=b.n-a.n,l=dx*dx+dn*dn;
    for(const c of map.obstacles||[]){
      const u=l?clamp(((c.x-a.x)*dx+(c.n-a.n)*dn)/l,0,1):0;
      if(Math.hypot(c.x-a.x-u*dx,c.n-a.n-u*dn)<c.radiusKm-1e-8)return false;
    }
    return true;
  }
  if(clearance(a,map)<margin-1e-8||clearance(b,map)<margin-1e-8)return false;
  const dx=b.x-a.x,dn=b.n-a.n,l=dx*dx+dn*dn;
  for(const c of map.obstacles||[]){
    const u=l?clamp(((c.x-a.x)*dx+(c.n-a.n)*dn)/l,0,1):0;
    if(Math.hypot(c.x-a.x-u*dx,c.n-a.n-u*dn)<c.radiusKm+margin-1e-8)return false;
  }
  return true;
}
function routeTo(own,destination,map,margin=1.2){
  if(fieldRoutes.has(map))return fieldRoutes.get(map).route(own,destination);
  const target={x:clamp(destination.x,-map.widthKm/2+margin,map.widthKm/2-margin),
    n:clamp(destination.n,-map.heightKm/2+margin,map.heightKm/2-margin)};
  const projectDestination=clearance(target,map)<margin;
  if(clearance(own,map)<margin){
    const exits=[];
    for(let i=0;i<32;i++){
      const a=i*Math.PI/16,p={x:own.x+Math.sin(a)*2.5,n:own.n+Math.cos(a)*2.5};
      if(clearance(p,map)>=margin&&segmentClear(own,p,map,Math.max(0,Math.min(.3,clearance(own,map)-.01))))exits.push(p);
    }
    exits.sort((a,b)=>distance(a,target)-distance(b,target));
    return exits.length?{points:[exits[0]],reachable:true,clearanceRecovery:true}:{points:[],reachable:false};
  }
  if(segmentClear(own,target,map,margin))return {points:[target],reachable:true};
  const nodes=[own,target];
  for(const c of map.obstacles||[])for(let i=0;i<16;i++){
    // The chord between adjacent nodes stays outside the inflated circle.
    const r=(c.radiusKm+margin)/Math.cos(Math.PI/16)+.1,a=i*Math.PI/8;
    const p={x:c.x+Math.sin(a)*r,n:c.n+Math.cos(a)*r};
    if(clearance(p,map)>=margin)nodes.push(p);
  }
  const costs=nodes.map(()=>Infinity),previous=nodes.map(()=>-1),done=new Set();costs[0]=0;
  for(let iteration=0;iteration<nodes.length;iteration++){
    let u=-1;for(let j=0;j<nodes.length;j++)if(!done.has(j)&&(u<0||costs[j]<costs[u]))u=j;
    if(u<0||!Number.isFinite(costs[u])||u===1)break;done.add(u);
    for(let v=1;v<nodes.length;v++)if(!done.has(v)&&segmentClear(nodes[u],nodes[v],map,margin)){
      const candidate=costs[u]+distance(nodes[u],nodes[v]);if(candidate<costs[v]){costs[v]=candidate;previous[v]=u;}
    }
  }
  let endpoint=1;
  if(!Number.isFinite(costs[endpoint])){
    if(!projectDestination)return {points:[],reachable:false};
    const reachable=[...done].filter(i=>i>1&&Number.isFinite(costs[i])&&
      distance(nodes[i],target)<distance(own,target)-.25);
    reachable.sort((a,b)=>distance(nodes[a],target)-distance(nodes[b],target)||costs[a]-costs[b]);
    if(!reachable.length)return {points:[],reachable:false};
    endpoint=reachable[0];
  }
  const points=[];for(let j=endpoint;j>0;j=previous[j])points.unshift(nodes[j]);
  return {points,reachable:true,projectedDestination:projectDestination};
}
const {ShoreRelease}=require('./shore_release.js');
const intentApi=require('./intent.js');
// A recently lost destroyer warrants manoeuvring room, not a fictitious track.
function destroyerScreen(obs){
  const nearby=[];
  for(const e of obs.enemies){
    if(!e.active||(e.kind||e.profile?.binding?.kind)!=='Destroyer'||!e.profile?.torpedoCapable)continue;
    const age=e.visible===false?e.lastSeenAge:0;
    if(!(age>=0&&age<=45))continue;
    const km=distance(obs.own,e),limit=e.profile.torpedoRangeKm||7;
    if(km>limit)continue;
    const b=bearing(obs.own,e),a=Math.abs(signed(b-obs.own.h));
    const opening=-(obs.own.speed||0)*Math.cos((obs.own.h-(obs.own.courseSlip||0)-b)*Math.PI/180);
    const track=e.motionEstimate;
    const measured=e.visible!==false&&track?.speedIsMeasured===true&&
      Number.isFinite(track.eastKmPerSecond)&&Number.isFinite(track.northKmPerSecond);
    const radial=measured?(track.eastKmPerSecond*Math.sin(b*Math.PI/180)+
      track.northKmPerSecond*Math.cos(b*Math.PI/180))/K:null;
    // A contact remains in the screen through loss of sight. Only a
    // measured departure can release the preventive speed request; the
    // observed wave and collision checks are independent of this flag.
    const openingStern=obs.combatProfile?.solver==='secondary_surface'&&
      a>110&&opening>0&&km>CLOSE_MANOEUVRE_KM;
    const departing=openingStern&&measured&&radial>=0;
    nearby.push({id:e.id,rangeKm:km,limitKm:limit,assumed:!e.profile.torpedoRangeKm,ageSeconds:age,
      openingStern,departing});
  }
  return nearby;
}

// The bow can be driving through a screen into a second engagement.
// This only admits a powered, slower course to comparison. An actual
// torpedo track or a missing close contact retains its normal authority.
function followingBattery(obs,model){
  const screen=obs.destroyerScreen;
  if(obs.combatProfile?.solver!=='secondary_surface'||!obs.secondaryRangeKnown||
     screen?.length!==1||screen[0].ageSeconds>0||interruptsManeuver(obs)||unresolvedNearby(obs)||
     obs.terminalDestination||obs.terminalThreat||obs.grounded||obs.own.obstructed)return null;
  const own=obs.own,r=model.motion.turning_radius_km,top=model.motion.propulsion.max_forward;
  if(!(r>0&&top>0&&own.speed>=top*.42&&obs.applied.gear>=2))return null;
  const travel=1/model.motion.rudder_rate_per_second+r/(K*top);
  const reload=Math.max(0,...(obs.bank||[]).map(g=>g.reloadSeconds||0));
  const horizon=Math.min(45,Math.max(2*travel,travel+reload));
  const vx=K*own.speed*Math.sin((own.h-(own.courseSlip||0))*Math.PI/180);
  const vn=K*own.speed*Math.cos((own.h-(own.courseSlip||0))*Math.PI/180);
  const screened=obs.enemies.find(e=>e.active&&e.visible!==false&&e.id===screen[0].id);
  const velocity=screened?.motionEstimate;
  if(screen[0].departing||screen[0].rangeKm<=2*r+.65||!velocity?.speedIsMeasured||
     Math.abs(signed(bearing(own,screened)-own.h))>=55)return null;
  const sx=screened.x-own.x,sn=screened.n-own.n;
  // Range can still collapse as the destroyer turns across our bow.
  // A sustained departure that we happen to overtake is a chase.
  const radial=v=>sx*v.eastKmPerSecond+sn*v.northKmPerSecond;
  const crossing=v=>Math.abs(sx*v.northKmPerSecond-sn*v.eastKmPerSecond);
  if(!(radial(velocity)<sx*vx+sn*vn))return null;
  if(radial(velocity)>crossing(velocity)){
    const history=velocity.course;
    if(!history||!(Math.abs(velocity.turnRateDegS)*velocity.turnRateSpanSeconds>15&&
        Math.abs(radial(history))<crossing(history)))return null;
  }
  for(const b of obs.enemies){
    if(!b.active||b.visible===false||(b.kind||b.profile?.binding?.kind)!=='Battleship'||
       !b.motionEstimate?.speedIsMeasured||!(b.speed>0)||!incomingLine(obs,b,own)||
       distance(own,b)>Math.min(b.profile?.range||0,obs.secondaryRangeKm+2*r))continue;
    const h=bearing(own,b);
    if(screen[0].rangeKm>=distance(own,b)||Math.abs(signed(h-bearing(own,screened)))>=40||
       Math.abs(signed(h-own.h))>=50)continue;
    const dx=b.motionEstimate.eastKmPerSecond-vx,dn=b.motionEstimate.northKmPerSecond-vn;
    const x=b.x-own.x,n=b.n-own.n;
    if(!(x*b.motionEstimate.eastKmPerSecond+n*b.motionEstimate.northKmPerSecond<0))continue;
    const at=clamp(-(x*dx+n*dn)/(dx*dx+dn*dn),0,horizon);
    const separation=Math.hypot(x+dx*at,n+dn*at);
    if(separation<.65+3*r+travel*Math.hypot(dx,dn))
      return {screen:screened.id,battery:b.id,seconds:at,projectedKm:separation};
  }
  return null;
}
// Evaluate only the helm programmes already cleared by the wave planner.
// Its positions use a corner origin, whereas observed ships and the
// incoming shell tables use the centre of the battlefield.
function evasionFireReview(obs,map,model){
  if(obs.combatProfile?.solver!=='secondary_surface'||(!obs.torpedoes?.length&&!obs.evasionCommitted)||
     !obs.incomingForecast||obs.impacts?.size||obs.unresolvedTorpedoCount||
     !(map.widthKm>0&&map.heightKm>0))return null;
  const batteries=obs.enemies.filter(e=>e.active&&e.visible!==false&&
    (e.kind||e.profile?.binding?.kind)==='Battleship'&&e.profile?.binding?.mainBatteryAvailable!==false);
  if(!batteries.length)return null;
  const radius=model.motion.turning_radius_km;
  return (points,dt,age)=>{
    let peak=0,beam=0,nearest=Infinity,pressure=0;
    for(let i=1;i<points.length;i+=2){
      const p=points[i],t=age+i*dt;
      const own={x:p.x-map.widthKm/2,n:p.north-map.heightKm/2,h:p.heading_deg,
        courseSlip:p.course_slip_deg||0,speed:p.speed_knots};
      if(!Number.isFinite(own.x+own.n+own.h+own.speed))return null;
      for(const e of batteries){
        const v=e.motionEstimate;
        const measured=v?.speedIsMeasured&&Number.isFinite(v.eastKmPerSecond+v.northKmPerSecond);
        if(!measured&&distance(e,own)<12+K*50*t)return null;
        if(!measured)continue;
        const source={x:e.x+v.eastKmPerSecond*t,n:e.n+v.northKmPerSecond*t};
        const d=distance(source,own);
        nearest=Math.min(nearest,d);
        if(d>Math.min(12,e.profile?.range??12)||(e.fireCycle?.guardIn??0)>t+.5||
           !incomingLine(obs,e,own,source))continue;
        const angle=axis(bearing(own,source)-own.h);
        if(protectedThrough(e.exchangeClock,d)<=t+.5)
          pressure+=broadside(angle)*(e.exchangeClock?.power??1)*Math.min(2,10/d)*2*dt;
        peak=Math.max(peak,angle);
        if(angle>=60)beam+=2*dt;
      }
    }
    return {peak,beam,nearest,radius,pressure,helmSeconds:1/model.motion.rudder_rate_per_second};
  };
}
// Base game card for G7 T1 Ausf.C (Ship:Torpedo_Data). Record a nominal
// all-hit ceiling only. Loadout modifiers, protection, aim and flooding are separate.
// Base hull card, keyed by GameParams id. Additional ships require a reviewed
// hull value. The active loadout and which section will be hit remain unknown.
const torpedoBeltCards=new Map([
  [4276041424,{percent:55,source:'https://battleintel.net/Ships/4276041424'}],
]);
// Ammo alone identifies a projectile, not its fan or the deck installation.
// Keep the legacy ammo-only API only for unambiguous historical loadouts.
const torpedoSpecs=new Map(),rackSpecs=new WeakMap();
function launcherSpec(racks){
  if(!racks?.length)return null;
  if(rackSpecs.has(racks))return rackSpecs.get(racks);
  const first=racks[0],p=first.projectile;
  const measured=p.id===4251337520;
  const spec={measured,range:p.maxDist*.03,speed:p.speed*.0026854,
    perHit:Math.floor(p.alphaDamage/3+p.damage),barrels:first.barrels,angle:first.angles[0],
    arcs:measured?null:racks.map(r=>r.arc)};
  rackSpecs.set(racks,spec);
  return spec;
}
for(const record of Object.values(require('../assets/fleet/weapons.json').ships)){
  for(const racks of [record.torpedo,...Object.values(record.hulls??{}).map(h=>h.torpedo)]){
    if(!racks?.length)continue;
    const id=racks[0].projectile.id,spec=launcherSpec(racks);
    if(!torpedoSpecs.has(id))torpedoSpecs.set(id,spec);
    else if(JSON.stringify(torpedoSpecs.get(id))!==JSON.stringify(spec))torpedoSpecs.set(id,null);
  }
}
function fittedTorpedoes(ammoId,fit,racks){
  if(racks && (!racks.length || racks.some(r=>r.projectile.id!==ammoId)))return null;
  const base=racks?launcherSpec(racks):torpedoSpecs.get(ammoId);
  if(!fit)return base;
  if(!base||fit.id!==ammoId||![fit.speed,fit.rangeKm,fit.damage].every(v=>Number.isFinite(v)&&v>0))
    return null;
  return {...base,range:fit.rangeKm,speed:fit.speed*K,perHit:Math.floor(fit.damage+1e-6)};
}
function baseTorpedoDamageReview(ammoId, health, targetParameterId, spec=torpedoSpecs.get(ammoId)){
  if(!spec || !Number.isFinite(health) || health<=0)return null;
  const perHit=spec.perHit, tubesPerLauncher=spec.barrels, hitsNeeded=Math.ceil(health/perHit);
  const belt=torpedoBeltCards.get(targetParameterId);
  let allBeltHits=null;
  if(belt){
    // Keep full precision until presentation; this is a nominal damage scenario.
    const perHitAtBelt=perHit*(100-belt.percent)/100;
    allBeltHits={baseReductionPercent:belt.percent,perHit:perHitAtBelt,
      perLauncher:perHitAtBelt*tubesPerLauncher,hitsNeeded:Math.ceil(health/perHitAtBelt),
      source:belt.source};
  }
  return {basePerHit:perHit,basePerLauncher:perHit*tubesPerLauncher,
    baseHitsNeeded:hitsNeeded,oneLauncherWithinBaseDamage:hitsNeeded<=tubesPerLauncher,allBeltHits};
}
// Schlieffen G7 T1 Ausf.C observations, in the director's map and game-clock units.
const schlieffenTorpedoKmPerGameSecond=.13427;
// Future target track from sampled motion: chord speed, measured turn rate (Training Q: a steady
// 0.55 deg/s turn put a straight-line lead 5 deg short) and along-track acceleration, each used only
// when its regression window and residual qualify, and bounded by the hull's speed/acceleration
// envelope. Integrated numerically so the torpedo intercept and the hull-posture rollout share it.
function targetPredictor(enemy,horizon=120){
  const motion=enemy.motionEstimate;
  if(!motion?.speedIsMeasured||!Number.isFinite(motion.eastKmPerSecond)||!Number.isFinite(motion.northKmPerSecond))return null;
  const turn=motion.turnRateDegS,turnSpan=motion.turnRateSpanSeconds,turnResidual=motion.turnRateResidualDeg;
  const shortTurn=Number.isFinite(turn)&&Number.isFinite(turnSpan)&&turnSpan>=4&&Number.isFinite(turnResidual)&&turnResidual<=4;
  // Training T (2026-12-13), weaving low-AI Yamato, 26 hindsight checks of the 35-70 s lead:
  // 10 s turn rate: median 2.0 deg, plan-to-plan jumps up to 23 deg; 20 s turn rate: median 2.5 deg,
  // p80 3.6 deg (best), jumps p80 1.4 / max 10.5 deg. Mean course or capped turns were 4-5 deg off
  // (a held turn is real); dropping acceleration doubled the error. The 20 s rate is used once available.
  const longRate=Number.isFinite(motion.course?.turnRateDegS)?motion.course.turnRateDegS:null;
  const drift=motion.localDrift;
  const local=drift&&[drift.east,drift.north,drift.turn,drift.medium,motion.headingDeg].every(Number.isFinite);
  const legacyRate=longRate!==null?longRate:shortTurn?turn:null;
  // Close launch: a 20 s average can still be turning to port after the
  // observed hull starts a starboard turn. Keep a steady turn, damp the
  // lag of a changing one. The old estimator remains for sparse tracks.
  const rate=local?clamp(drift.turn+.25*clamp(drift.turn-drift.medium,-1.5,1.5),-4,4):legacyRate;
  const turning=rate!==null&&Math.abs(rate)>=.05&&Math.abs(rate)<=6&&Number.isFinite(motion.headingDeg);
  const v0=local?Math.hypot(drift.east,drift.north):Math.hypot(motion.eastKmPerSecond,motion.northKmPerSecond);
  const policy=enemy.policy||{};
  const vMax=Math.min(Number.isFinite(policy.speedUpperKnots)?policy.speedUpperKnots:45,
    local&&enemy.profile?.baseSpeedKnots?enemy.profile.baseSpeedKnots*1.15:Infinity)*K;
  const aMax=Math.min(local ? .003 : Infinity,(Number.isFinite(policy.accelerationUpperKnotsS)?policy.accelerationUpperKnotsS:2)*K);
  const rawAccel=motion.accelerationKmS2;
  const accelerating=Number.isFinite(rawAccel)&&(motion.accelerationSpanSeconds||0)>=3&&Math.abs(rawAccel)>=.05*K;
  const accel=accelerating?Math.max(-aMax,Math.min(aMax,rawAccel)):0;
  // Training S (2026-12-13): a stopped hull has no velocity direction (atan2(0,0) gave 0 deg).
  const observedHeading=Number.isFinite(motion.headingDeg)?motion.headingDeg:enemy.h;
  const course=local?Math.atan2(drift.east,drift.north)*180/Math.PI:observedHeading;
  const reverse=local&&v0>.001&&Math.abs(signed(course-observedHeading))>90;
  const body=observedHeading+(reverse?180:0);
  const h0=local?body+.5*clamp(signed(course-body),-10,10):turning?motion.headingDeg:
    (v0>1e-5?Math.atan2(motion.eastKmPerSecond,motion.northKmPerSecond)*180/Math.PI:observedHeading);
  const omega=turning?rate:0,maxTurn=180,dt=.25,steps=Math.ceil(horizon/dt);
  const xs=[enemy.x],ns=[enemy.n],hs=[local?observedHeading:h0];
  let x=enemy.x,n=enemy.n,v=Math.min(v0,vMax);
  for(let i=1;i<=steps;i++){
    const t=i*dt,h=h0+Math.max(-maxTurn,Math.min(maxTurn,omega*t)),r=h*Math.PI/180;
    const vNext=Math.max(0,Math.min(vMax,v+accel*dt*(local?Math.exp(-(t-.125)/2):1))),vm=(v+vNext)/2;
    x+=vm*dt*Math.sin(r);n+=vm*dt*Math.cos(r);v=vNext;xs.push(x);ns.push(n);hs.push(local?observedHeading+(h-h0):h);
  }
  const at=(arr,t)=>{const f=Math.max(0,Math.min(steps,t/dt)),i=Math.min(steps-1,Math.floor(f)),u=f-i;return arr[i]+(arr[i+1]-arr[i])*u;};
  return {turning,accelerating,turnWindowSeconds:turning?(local?2.2:longRate!==null?motion.course.spanSeconds:turnSpan):null,turnRateDegS:turning?rate:0,accelerationKmS2:accel,
    positionAt:t=>({x:at(xs,t),n:at(ns,t)}),headingAt:t=>((at(hs,t)%360)+360)%360};
}
// Launch from `origin` `delay` seconds from now: intercept against the predicted track.
function interceptFrom(origin,predictor,delay=0,rangeKm=13.5,speed=schlieffenTorpedoKmPerGameSecond){
  let previous=null;
  for(let tick=1;tick<=Math.ceil(rangeKm/speed*2);tick++){
    const t=tick*.5,gap=distance(origin,predictor.positionAt(delay+t))-t*speed;
    if(gap<=0){const seconds=previous===null?t:t-.5+.5*previous/(previous-gap);
      const point=predictor.positionAt(delay+seconds);return {seconds,point,mapBearingDeg:bearing(origin,point)};}
    previous=gap;
  }
  return null;
}
function torpedoContactForecast(own, enemy, field, ammoId, origin='own_centre',spec=torpedoSpecs.get(ammoId)){
  const motion=enemy.motionEstimate;
  if(!spec || !motion?.speedIsMeasured ||
     !Number.isFinite(motion.eastKmPerSecond) || !Number.isFinite(motion.northKmPerSecond))return null;
  const speed=spec.speed,rangeKm=spec.range;
  const start=distance(own,enemy);
  if(!(start>0 && start<=(origin==='own_centre'?4:rangeKm)))return null;
  const predictor=targetPredictor(enemy);
  if(!predictor)return null;
  const {positionAt,headingAt,turning,accelerating}=predictor,turn=predictor.turnRateDegS;
  let previousGap=start;
  // Use the same half-second clock as the game planner; include the range limit.
  for(let tick=1;tick<=Math.ceil(rangeKm/speed*2);tick++){
    const t=Math.min(tick*.5,rangeKm/speed);
    const gap=distance(own,positionAt(t))-t*speed;
    if(gap<=0){
      const prior=(tick-1)*.5;
      const seconds=prior+(t-prior)*previousGap/(previousGap-gap);
      const point=positionAt(seconds);
      return {seconds,point,projectileSpeedKmS:speed,projectileRangeKm:rangeKm,ammoId,rangeKm:seconds*speed,mapBearingDeg:bearing(own,point),
        waterPath:torpedoWaterPath(field,own,point),origin,
        motion:(turning?'observed_constant_turn':'observed_map_velocity')+(accelerating?'_with_acceleration':''),
        accelerationKmS2:predictor.accelerationKmS2,
        targetHeadingDeg:headingAt(seconds),turnRateDegS:turning?turn:0,
        // Predicted target path [t,x,n] at 1 s steps from the observation: execution re-solves the
        // intercept each frame for the actual launch time and the current launcher centre.
        path:Array.from({length:Math.min(90,Math.ceil(seconds)+8)},(_,i)=>{const q=positionAt(i);return [i,+q.x.toFixed(4),+q.n.toFixed(4)]}),
        observedAt:enemy.observedAt??null};
    }
    previousGap=gap;
  }
  return null;
}
// Median directions and transverse offsets from 20 in-game Schlieffen tracks.
const measuredGameFan=[[1.685,.011442],[.5716,.003820],[-.5335,-.003808],[-1.7847,-.011447]];
const fanSpanDeg=measuredGameFan[0][0]-measuredGameFan[measuredGameFan.length-1][0];
// A rapidly changing turn is ambiguous when the long-window extrapolation
// sweeps much farther than the visible game fan. Compare with a continuation
// along the most recent course at the same game clock, without changing the
// predictor shared by navigation and other view owners.
function unstableTurn(enemy,track){
  const m=enemy.motionEstimate, rate=track?.turnRateDegS;
  if(!Number.isFinite(rate)||Math.abs(rate)<1.5||Math.abs(rate*track.seconds)<30)return false;
  const recent=m.turnRateDegS, long=m.course?.turnRateDegS;
  if(!Number.isFinite(recent)||!Number.isFinite(long)||!(m.turnRateSpanSeconds>=4))return false;
  // Compare the accumulated difference, not a per-second cutoff that
  // flickers when the same replay is sampled at different cadences.
  if(m.localDrift&&Math.abs(m.localDrift.medium-m.localDrift.turn)<.35)return false;
  const changing=Math.abs(long-recent)*track.seconds>fanSpanDeg &&
    (long*recent<=0 || Math.abs(recent)<Math.abs(long));
  if(!changing)return false;
  const chord={x:enemy.x+m.eastKmPerSecond*track.seconds,n:enemy.n+m.northKmPerSecond*track.seconds};
  const r=track.mapBearingDeg*Math.PI/180;
  const across=Math.abs((chord.x-track.point.x)*Math.cos(r)-(chord.n-track.point.n)*Math.sin(r));
  return across>Math.max(.12,track.rangeKm*Math.sin(fanSpanDeg*Math.PI/180));
}
function schlieffenFanReview(field, origin, track, spec=torpedoSpecs.get(track.ammoId??4251337520)){
  if(!spec)return {clearCount:0,model:'unbound_launcher',baseDamageIfAllClearLanesHit:0};
  const fan=spec.measured?measuredGameFan:Array.from({length:spec.barrels},(_,i)=>{
    const rank=(spec.barrels-1)/2-i;
    return [rank*spec.angle/spec.barrels,0];
  });
  const lanes=fan.map(([offsetDeg,rightKm],index)=>{
    const angle=(track.mapBearingDeg+offsetDeg)*Math.PI/180;
    const east=Math.sin(angle),north=Math.cos(angle);
    const start={x:origin.x+rightKm*north,n:origin.n-rightKm*east};
    const end={x:start.x+track.rangeKm*east,n:start.n+track.rangeKm*north};
    return {id:index+1,origin:start,end};
  });
  const terrain=torpedoSpreadTerrain(field,lanes);
  return {...terrain,model:spec.measured?'observed_training_fan_median':'nominal_narrow_fan',baseDamageIfAllClearLanesHit:terrain.clearCount*spec.perHit};
}
// User rule 2026-12-13: no second salvo at a target while one of our running torpedoes can still hit it.
// "Cannot hit" is a reachability bound, not a prediction: even manoeuvring at 1.2x its base speed in any
// direction the hull cannot come within half a hull length (+margin) of the torpedo before its run ends.
// A torpedo whose velocity is not yet known counts as able to hit.
const OWN_TORPEDO_REACH_KM=.2,OWN_TORPEDO_RUN_S=13.5/schlieffenTorpedoKmPerGameSecond;
function ownTorpedoMayHit(torpedo,enemy,ammoId,type=torpedoSpecs.get(ammoId)){
  const runTime=type?type.range/type.speed:OWN_TORPEDO_RUN_S;
  if(!Number.isFinite(torpedo?.vx)||!Number.isFinite(torpedo?.vn))return true;
  const base=Number.isFinite(enemy.baseSpeedKnots)?enemy.baseSpeedKnots*1.2:enemy.policy?.speedUpperKnots;
  const vMax=(Number.isFinite(base)?base:45)*K;
  for(let t=0;t<=runTime;t+=.5){
    const dx=enemy.x-(torpedo.x+torpedo.vx*t),dn=enemy.n-(torpedo.n+torpedo.vn*t);
    if(Math.hypot(dx,dn)-vMax*t<=OWN_TORPEDO_REACH_KM)return true;
  }
  return false;
}
function torpedoAttackCandidates(own, enemies, field, readyLaunchers=[], ammoId, moduleOrigins={}, ownTorpedoes=[],fit,racks){
  const candidates=[], reviewed=[], salvoInFlight=[];
  const spec=fittedTorpedoes(ammoId,fit,racks);
  if((racks||fit||torpedoSpecs.get(ammoId)===null)&&!spec)return {candidates,reviewed,salvoInFlight};
  for(const enemy of enemies){
    if(!enemy.active || enemy.visible===false || (enemy.kind||enemy.profile?.binding?.kind)!=='Battleship')continue;
    const running=ownTorpedoes.filter(t=>ownTorpedoMayHit(t,enemy,ammoId,spec)).length;
    // Training U (2026-12-13): dropping the review stopped the second launcher of the same salvo.
    // The review stays (the running salvo still needs it); only a new entry is barred.
    if(running)salvoInFlight.push({id:enemy.id,runningTorpedoes:running});
    const rangeKm=distance(own,enemy);
    if(!Number.isFinite(rangeKm) || rangeKm<=0 || rangeKm>4)continue;
    // Live packets carry an independent client distance. Missing live data
    // blocks admission; historical map-only fixtures omit the field entirely.
    if(Object.hasOwn(enemy,'observedRangeKm') &&
       !(Number.isFinite(enemy.observedRangeKm) && enemy.observedRangeKm>0 && enemy.observedRangeKm<=4))continue;
    // The HUD range, not a separately rounded map distance, decides the HP exemption.
    const hpRange=enemy.observedRangeKm??rangeKm;
    if(Number.isFinite(enemy.hpAbsolute) && (enemy.hpAbsolute<=0 ||
       (enemy.hpAbsolute<TORPEDO_MIN_TARGET_HP && hpRange>TORPEDO_HP_EXEMPT_KM)))continue;
    const currentCentreLine=torpedoWaterPath(field,own,enemy);
    const relative=signed(bearing(own,enemy)-own.h);
    const hasSide=rangeKm>0 && Number.isFinite(relative) && Math.abs(relative)>1e-8 && Math.abs(relative)<180-1e-8;
    const readyOn=s=>readyLaunchers.filter(i=>[0,2].includes(i) ? s==='port' : [1,3].includes(i) && s==='starboard');
    const facing=hasSide ? (relative>0?'starboard':'port') : null;
    // User rule 2026-12-13 (Training U3): the facing side is reloading (about 160 s) while the other
    // side is ready. Once no running torpedo can still hit, the hull turns to bring the ready side to bear.
    const opposite=facing==='starboard'?'port':facing==='port'?'starboard':null;
    const crossSide=hasSide&&!running&&!readyOn(facing).length&&readyOn(opposite).length>0;
    const side=crossSide?opposite:facing;
    const sideLaunchers=hasSide ? readyOn(side) : [];
    // Median over 20 Schlieffen torpedo tracks from five training launches.
    // This clock is for the current range; future target motion is evaluated separately.
    const fixedRangeTravelSeconds=spec ? rangeKm/spec.speed : null;
    const forecast=torpedoContactForecast(own,enemy,field,ammoId,'own_centre',spec);
    const launcherPaths=sideLaunchers.map(index=>{
      const origin=moduleOrigins?.[index];
      const track=origin && Number.isFinite(origin.x) && Number.isFinite(origin.n) ?
        torpedoContactForecast(origin,enemy,field,ammoId,'observed_launcher_centre',spec) : null;
      const spread=track?.waterPath==='water' ? schlieffenFanReview(field,origin,track,spec) : null;
      return {index,origin:track?origin:null,track,spread,...(spec?.arcs?{arc:spec.arcs[index]}:{})};
    });
    const turnUncertain=unstableTurn(enemy,forecast)||launcherPaths.some(p=>unstableTurn(enemy,p.track));
    reviewed.push({id:enemy.id,rangeKm,fixedRangeTravelSeconds,forecast,launcherPaths,currentCentreLine,side,crossSide,sideLaunchers,baseDamage:baseTorpedoDamageReview(ammoId,enemy.hpAbsolute,enemy.parameterId,spec),source:'current_centres',releaseAuthorized:false,turnUncertain,
      runningTorpedoes:running});
    if(!running && !turnUncertain && currentCentreLine==='water' && launcherPaths.some(p=>p.spread?.clearCount>0))candidates.push(enemy.id);
  }
  return {candidates,reviewed,salvoInFlight};
}

function oceanTrainingTorpedoField(map){
  if(map?.mapName!=='IDS_SPACES/00_CO_OCEAN' || map.widthKm!==36 || map.heightKm!==36 ||
     map.calibrationId!=='13699633/Ocean/36km/static-grid-and-recorded-scale')return null;
  // This exact client image has alpha=0 in every pixel. Its homogeneous mask
  // can be represented by one cell while retaining the calibrated map edges.
  const file=require('node:path').join(__dirname,'../assets/maps/13699633/00_CO_ocean/minimap.png');
  const fs=require('node:fs');
  if(!fs.existsSync(file))return null;
  const digest=require('node:crypto').createHash('sha256').update(fs.readFileSync(file)).digest('hex');
  if(digest!=='004fa519e5343e86a03b63df123d12692c6f1ac2d8e2aea693cdbc2549c87454')return null;
  return {width:36,height:36,alpha:{mask:[0],grid:{x0:-18,n0:18,dx:36,dn:36,width:1,height:1}}};
}
// User rule 2026-12-12: the two launchers on the engaged side each need their own bearing (own
// position, own intercept). Their shared bearing must lie inside both training arcs, so the hull is
// turned by the smallest amount that makes that physically possible; the camera then aligns once.
const TORPEDO_JOINT_ARC={near:27,far:148},TORPEDO_POSTURE_MARGIN=5,TORPEDO_MIN_TARGET_HP=10000,TORPEDO_STANCE_HOLD_S=4;
const TORPEDO_HP_EXEMPT_KM=2.5;
const TORPEDO_ARCS={0:[21,151],1:[21,151],2:[27,148],3:[27,148]};
function torpedoPosture(own,review,preferSign=0){
  const paths=review.launcherPaths.filter(p=>p.track&&p.spread?.clearCount>0&&Number.isFinite(p.track.mapBearingDeg));
  if(!paths.length||!review.side)return null;
  const sign=review.side==='starboard'?1:-1;
  const centre=paths[0].track.mapBearingDeg;
  const shared=wrap(centre+paths.reduce((a,p)=>a+signed(p.track.mapBearingDeg-centre),0)/paths.length);
  const spread=Math.max(...paths.map(p=>Math.abs(signed(p.track.mapBearingDeg-shared))));
  const near=Math.max(...paths.map(p=>p.arc?.[0]??TORPEDO_JOINT_ARC.near));
  const far=Math.min(...paths.map(p=>p.arc?.[1]??TORPEDO_JOINT_ARC.far));
  const lo=near+TORPEDO_POSTURE_MARGIN+spread,hi=far-TORPEDO_POSTURE_MARGIN-spread;
  const relative=signed(shared-own.h)*sign;   // positive = on the engaged side
  // A heading change d moves the relative bearing by -d*sign; the arc needs d*sign in
  // [relative-hi, relative-lo] (mod 360). Smallest |d| over both directions: on the engaged side this
  // is the old near-bow / near-stern correction; across the hull (ready side opposite) it chooses
  // between swinging the bow or the stern through the line.
  const options=[-360,0,360].map(k=>{const a=relative-hi+k,b=relative-lo+k;
    return (a<=0&&b>=0?0:Math.abs(a)<Math.abs(b)?a:b)*sign;});
  let turn=options.reduce((u,v)=>Math.abs(v)<Math.abs(u)?v:u);
  // Replay U3: near the bow/stern tie the shortest turn flipped from +111 to -123 deg between plans.
  // A turn already under way keeps its direction unless the other way is more than 45 deg shorter.
  if(preferSign&&Math.sign(turn)===-preferSign){
    const kept=options.filter(v=>Math.sign(v)===preferSign).reduce((u,v)=>u===null||Math.abs(v)<Math.abs(u)?v:u,null);
    if(kept!==null&&Math.abs(kept)<=Math.abs(turn)+45)turn=kept;
  }
  return {target:review.id,side:review.side,launchers:paths.map(p=>p.index),sharedBearingDeg:shared,
    launcherSpreadDeg:spread,relativeDeg:relative,arc:[lo,hi],hullTurnDeg:turn,desiredHeadingDeg:wrap(own.h+turn)};
}
class BattleDirector{
  constructor(model,map,options={}){
    this.oceanTorpedoField=oceanTrainingTorpedoField(map);
    this.firingLineReview=new FiringLineReview();this.openingFirePosition=null;
    this.model=model;this.map=clone(map);this.planner=options.planner||new SustainedPlanner(model,options);
    this.searchIndex=0;this.lastDestination=null;this.completedVisits=[];this.planCount=0;
    this.searchedContacts=new Map();
    this.contactSearchDestinations=new Map();
    this.clearanceRecovery=false;
    this.shoreRelease=new ShoreRelease(this.planner.torpedoHull);
    this.clearanceRecoveryIntent=null;this.lastClearPosition=null;
    this.sectorObservedAt=new Map();
    this.openingLineComplete=false;
    this.departureEstablished=null;
    this.hasMadeWay=false;this.lastContactSector=null;
    this.battleshipTracks=new Map();
    this.contactHealth=new ContactHealthHistory();
    this.openingFlank=null;
    this.attackLeg=null;
    this.exchangeMemory=null;
    this.engagementPlan=null;
    this.around=null;
    this.intentMemory=new intentApi.IntentFeedbackMemory();
  }
  intentBlocked(combo,now){return this.intentMemory.blocked(intentApi.comboKey(combo),now);}
  gearKnots(gear){
    const engine=this.model.motion?.propulsion;
    if(!engine)return null;
    return gear<0?-Math.abs(engine.max_reverse):engine.max_forward*gear/4;
  }
  flankApproach(own,anchor,index,obs){
    const line=this.line,last=line.lanes.length-1;
    if(this.openingFlank||this.openingLineComplete||!last)return null;
    if(index!==0&&index!==last){
      const router=fieldRoutes.get(this.map);
      const entry=approachInnerLane(own,anchor,index,line,router,this.model,obs);
      this.openingFlank=planApproach(obs,this,router,entry);
      return this.openingFlank?.point;
    }
    const outward=index===0?-1:1;
    const candidates=[];
    // Compare forward firing positions on both sides of this lane. A position
    // can be useful without a ship-width passage all the way through the cap.
    for(const direction of [outward,-outward])for(const advance of [.23,.18,.13])
      for(const offset of [.12,.085,.055]){
        const point={x:own.x+line.scale*(line.forward.x*advance+line.across.x*direction*offset),
          n:own.n+line.scale*(line.forward.n*advance+line.across.n*direction*offset)};
        if(line.index(point)!==index||clearance(point,this.map)<1.2||!segmentClear(own,point,this.map,1.2))continue;
        const heading=bearing(own,point),angle=signed(bearing(own,anchor)-heading);
        if(Math.abs(angle)<10||Math.abs(angle)>85||distance(point,anchor)>=distance(own,anchor))continue;
        const inward=direction!==outward;
        const score=(inward?1:0)+Math.abs(Math.abs(angle)-35)/90+(.23-advance);
        candidates.push({point,side:Math.sign(angle),heading:wrap(heading),score,outward:!inward,lane:index});
      }
    candidates.sort((a,b)=>a.score-b.score);
    const best=candidates[0];
    this.openingFlank=best?.outward?formationEntry(own,obs,line,best,fieldRoutes.get(this.map),this.planner):
      outerPass(own,anchor,index,line,fieldRoutes.get(this.map),this.model,obs)||best||null;
    return this.openingFlank?.point;
  }
  setFieldRouter(router){
    if(router)fieldRoutes.set(this.map,router);else fieldRoutes.delete(this.map);
    this.clearanceRecovery=false;this.clearanceRecoveryIntent=null;this.shoreRelease=new ShoreRelease(this.planner.torpedoHull);
  }
  reviewBattleshipTrend(obs){
    const projected=s=>({x:s.x+16*K*(s.speed||0)*Math.sin(s.h*Math.PI/180),
      n:s.n+16*K*(s.speed||0)*Math.cos(s.h*Math.PI/180)});
    const nextOwn=projected(obs.own),review=[];
    for(const e of obs.enemies){
      if(!e.active||e.visible===false||(e.kind||e.profile?.binding?.kind)!=='Battleship'||
         e.incomingBlocked||cruiser(obs)&&distance(obs.own,e)>CRUISER_REVIEW_KM){
        this.battleshipTracks.delete(e.id);continue;
      }
      const range=distance(obs.own,e),next=projected(e),nextRange=distance(nextOwn,next);
      const exposure=(a,b)=>Math.max(0,axis(bearing(a,b)-obs.own.h)-coverAngle(obs,distance(a,b)))/50;
      const risk=(d,angle)=>(.2+angle)*Math.min(2,(12/Math.max(1,d))**1.6);
      const current=risk(range,exposure(obs.own,e)),future=risk(nextRange,exposure(nextOwn,next));
      let history=this.battleshipTracks.get(e.id)||[];
      history=history.filter(p=>obs.now-p.at<=12);
      const previous=history[0],confirmed=previous&&obs.now-previous.at>=4;
      const margin=Math.max(.005,current*.025);
      const trend=confirmed&&future<current-margin&&current<previous.risk&&nextRange>range&&range>previous.range?'declining':
        confirmed&&future>current+margin&&current>previous.risk?'rising':'steady';
      history.push({at:obs.now,risk:current,range});this.battleshipTracks.set(e.id,history);
      review.push({id:e.id,trend,rangeKm:range,projectedRangeKm:nextRange,riskNow:current,riskIn16s:future});
    }
    return review;
  }
  turnSeconds(ship,controls,combo,course,obs,offset=0,cap=240){
    // Holding this order (same gear, heading set to `course`), how long until the hull is within 3 deg?
    let own=clone(ship),t=0;const applied={...controls},hold={...combo,mode:'heading',heading:course};
    delete hold.angle;delete hold.reloadHull;
    while(t<cap&&Math.abs(signed(course-own.h))>3){
      own=this.planner.advance(own,applied,obs.enemies,hold,.5,this.planner.motion,obs.now+16+offset+t);t+=.5;
    }
    return t;
  }
  navigationRollout(obs,combo,waypoint,passPoint=null,measureCover=false,resume=null,arrival=null,trial=null){
    let own=clone(obs.own),applied=clone(obs.applied),minClear=clearance(own,this.map),collision=0,torpedoRisk=0,bbExposure=0,rangedExposure=0,dualRun=0,maxDualRun=0;
    if(trial?.delay>0)applied.navigationWait=Math.max(applied.navigationWait||0,trial.delay);
    let newTerrainCollision=0,shipCollision=0,clearanceRestoredAt=null,bufferSoft=0,legacyBufferSeconds=0,freedom=null;
    const inherited=new Set((this.map.obstacles||[]).map((c,i)=>distance(own,c)-c.radiusKm<.5?i:null).filter(i=>i!==null));
    const field=fieldRoutes.get(this.map)?.field,poses=[];
    const hits=new Set();let nearTorpedo=0,peakCloseAngle=0,exposedSeconds=0;
    let marginConflict=false,firstShip=null;
    let closestArmedPass=Infinity,armedOverlap=0;
    let previous=own,flightExposure=0,overlapLoad=0;
    const follow=combo.mode==='track'?combo:resume?.combo;
    const track=follow?.mode==='track'&&obs.enemies.find(e=>e.active&&e.id===follow.target);
    const steerContacts=track?[{...track}]:obs.enemies;
    let passedAt=null;
    for(let t=0;t<=16;t+=.5){
      if(trial?.states)trial.states.push(own);
      if(trial)trial.points.push({x:own.x,n:own.n,h:own.h,speed:own.speed,courseSlip:own.courseSlip||0,
        gear:applied.gear,rudder:applied.rudder});
      if(passPoint&&passedAt===null&&distance(own,passPoint)<=.25)passedAt=t;
      const clear=field?Infinity:clearance(own,this.map);
      if(field)poses.push([own.x,own.n,own.h]);
      if(clearanceRestoredAt===null&&clear>1.3)clearanceRestoredAt=t;
      minClear=Math.min(minClear,clear);if(clear<.3)collision+=.5;
      const tracking=fieldRoutes.get(this.map)?.trackingKm;
      const boundaryHit=field&&Number.isFinite(tracking)?
        hullBoundaryGap(own.x+this.map.widthKm/2,own.n+this.map.heightKm/2,own.h,this.map.widthKm,this.map.heightKm,this.planner.torpedoHull)<tracking:
        Math.min(this.map.widthKm/2-Math.abs(own.x),this.map.heightKm/2-Math.abs(own.n))<.5;
      // WP14: allies are physical obstacles too (live 2026-12-09: the course crossed a spawn ally).
      for(const ally of obs.allies||[]){
        const gap=hullPairGap(own.x,own.n,own.h,ally.x+ally.vx*t,ally.n+ally.vn*t,ally.h,this.planner.torpedoHull,ally.hull)-.01*t;
        if(gap<(Number.isFinite(tracking)?tracking:.45)){
          collision+=.5;shipCollision+=.5;
          firstShip??={id:ally.id,ally:true,at:t};
        }
      }
      if(boundaryHit||
          (!field&&(this.map.obstacles||[]).some((c,i)=>!inherited.has(i)&&distance(own,c)-c.radiusKm<.5)))newTerrainCollision+=.5;
      if(t>0&&obs.torpedoes?.length)
        torpedoRisk+=torpedoCrossings(previous,own,obs.torpedoes,t-.5,.5,hits,this.planner.torpedoHull);
      if(t>0&&obs.torpedoGuard&&!marginConflict)
        marginConflict=courseSegmentBlocked(obs.torpedoGuard,previous,own,t-.5,.5);
      for(const tp of obs.torpedoes||[]){
        const a=tp.h*Math.PI/180;
        nearTorpedo+=Math.max(0,.3-Math.hypot(tp.x+Math.sin(a)*tp.speed*K*t-own.x,tp.n+Math.cos(a)*tp.speed*K*t-own.n))*.5;
      }
      previous=own;
      if(!trial?.plateReview&&obs.impacts?.size)flightExposure+=impactExposure(obs.impacts.get(t*2),own,this.planner.torpedoHull);
      let closeBeamShips=0,exposure=0,armedPasses=0;
      const volley=trial?.schedule&&t>0&&t%2===0?[]:null;
      for(const enemy of obs.enemies.filter(e=>e.active)){
        const a=enemy.h*Math.PI/180,p={x:enemy.x+Math.sin(a)*(enemy.speed||0)*K*t,n:enemy.n+Math.cos(a)*(enemy.speed||0)*K*t};
        const range=distance(own,p);
        if(range<.65){collision+=.5;shipCollision+=.5;firstShip??={id:enemy.id,ally:false,at:t};}
        if((enemy.kind||enemy.profile?.binding?.kind)!=='Battleship')continue;
        if(cruiser(obs)&&range>Math.min(CRUISER_REVIEW_KM,enemy.profile.range))continue;
        const aspect=axis(bearing(own,p)-own.h);
        // Only a visible close beam can add to maxDualRun below. For
        // plate trials all other pressure is evaluated by source and time
        // on the completed path. Hull, shore and torpedo checks still run.
        if(trial?.plateReview&&(range>12||aspect<=60||enemy.visible===false))continue;
        if(enemy.visible===false&&field&&aspect>=60&&
           (this.line?.progress?.searchId!=null||obs.combatProfile?.solver==='secondary_surface'&&
             obs.lastSeenBattleships?.some(q=>q.id===enemy.id&&q.parameterId===enemy.parameterId))&&
           !searchBatteryThreat(enemy,own,range,obs.lastSeenBattleships,t,this.ballistic))continue;
        if((volley||enemy.incomingBlocked||aspect>30)&&enemy.incomingReviewed&&!incomingLine(obs,enemy,own,p))continue;
        if(enemy.incomingBlocked&&!enemy.incomingReviewed)continue;

        if(volley&&range<=Math.min(enemy.profile.range,cruiser(obs)?CRUISER_REVIEW_KM:16))
          volley.push({id:enemy.id,distance:range,fireWeight:timeFactor(enemy.fireCycle,t)});
        const weight=cruiser(obs)?threatWeight(range):beamWeight(range);
        if(range<=10&&enemy.visible!==false)peakCloseAngle=Math.max(peakCloseAngle,aspect);
        // Compare exposure over the whole manoeuvre. The initial angle is
        // common to every path and by itself cannot measure recovery.
        const limit=coverAngle(obs,range);
        if(measureCover&&t>0&&aspect>limit&&weight>0&&range<=enemy.profile.range&&enemy.visible!==false&&
           (enemy.incomingReviewed|| (cruiser(obs)?incomingLine(obs,enemy,own,p):obs.lineOfFire?obs.lineOfFire.mainClear(p,own):segmentClear(p,own,this.map,0))))
          exposure=Math.max(exposure,weight*clamp((aspect-limit)/20,0,1));
        if(measureCover&&t>0&&enemy.visible!==false&&aspect>45&&range<=enemy.profile.range&&
           (enemy.fireCycle?.guardIn??0)<=t+.5){
          closestArmedPass=Math.min(closestArmedPass,range);
          armedPasses++;
        }
        const broadside=Math.max(0,aspect-60)/30*.5*timeFactor(enemy.fireCycle,t);
        if(range<=12&&broadside>0&&enemy.visible!==false&&
           (enemy.incomingReviewed|| (cruiser(obs)?incomingLine(obs,enemy,own,p):obs.lineOfFire?obs.lineOfFire.mainClear(p,own):segmentClear(p,own,this.map,0))))closeBeamShips++;
        if(range<14)bbExposure+=broadside;
        const reach=enemy.profile?.range;
        if(reach>0&&range<reach)rangedExposure+=broadside*(1-range/reach)*weight*trackConfidence(enemy);
      }
      if(closeBeamShips<2&&obs.lastSeenBattleships?.length>=2-closeBeamShips&&
         possibleBeam(own,obs.lastSeenBattleships,t,obs.lineOfFire,2-closeBeamShips))closeBeamShips=2;
      exposedSeconds+=.5*exposure;
      if(volley)overlapLoad+=overlappingFire(trial.schedule,own,volley,t)*2;
      if(armedPasses>1)armedOverlap+=.5;
      dualRun=closeBeamShips>=2?dualRun+.5:0;maxDualRun=Math.max(maxDualRun,dualRun);
      if(track){
        const a=track.h*Math.PI/180,run=(track.speed||0)*K*t;
        steerContacts[0].x=track.x+run*Math.sin(a);steerContacts[0].n=track.n+run*Math.cos(a);
      }
      // The short turn and the power change need not end together.
      // A forecasted power transition is rechecked before each order.
      const order=resume&&(t>=resume.after||t<resume.begin)?resume.combo:
        resume?.shift&&t>=resume.shift.at?resume.shift.combo:combo;
      if(t<16)own=this.planner.advance(own,applied,steerContacts,order,.5,this.planner.motion,obs.now+t);
    }
    if(field){
      const gaps=field.capsule(poses);
      // WP14: soft manoeuvring room beyond the exact capsule (lateral room for a 45 deg course change at
      // full speed + tracking). Hard safety stays with the platform guard (measured tracking buffer).
      const buffer=fieldRoutes.get(this.map).manoeuvreKm||fieldRoutes.get(this.map).trackingKm;
      minClear=Math.min(...gaps);const restored=gaps.findIndex(g=>g>=buffer);
      clearanceRestoredAt=restored<0?null:restored*.5;
      // WP8: inside the 0.3 km buffer only real capsule contact (gap < 0) is a hard collision;
      // the buffer itself is a graded soft cost by depth. The platform-safety certificate stays the
      // safety authority. The former binary count is kept as legacyBufferSeconds for comparison.
      const contact=gaps.filter(g=>g<0).length*.5;
      bufferSoft=gaps.reduce((a,g)=>a+(g<buffer?Math.min(1,(buffer-Math.max(0,g))/buffer)*.5:0),0);
      legacyBufferSeconds=gaps.filter(g=>g<buffer).length*.5;
      collision+=contact;newTerrainCollision+=contact;
      // User rule 12-09, same coupling as the tactical layer: the transit / repositioning course must end in a
      // state that can still turn out forward. A pinned end (only backing out) or a dead end counts as contact.
      if(!globalThis.__WP14_NO_FIELD_TACTICS&&!globalThis.__WP14_NO_ESCAPE){  // switch: SIM A/B only
        const router=fieldRoutes.get(this.map);
        if(this.freedomContext?.now!==obs.now)this.freedomContext={now:obs.now,manoeuvreKm:router.manoeuvreKm||.34,
          trackingKm:router.trackingKm,pixelSweep:router.field.pixelSweep?.bind(router.field),
          terrainGap:p=>hullClearance(router.field,p)};
        const goal=this.escapeGoal||waypoint;
        const route=goal&&Number.isFinite(goal.x)?{key:'g'+goal.x.toFixed(2)+','+goal.n.toFixed(2),heading:p=>{
          const k=Math.round(p.x*10)+','+Math.round(p.n*10),m=this.freedomContext.routeMemo||(this.freedomContext.routeMemo=new Map());
          if(!m.has(k)){const r=router.costToGo(p,goal);m.set(k,r?.toward?bearing(p,r.toward):null);}return m.get(k);}}:null;
        const end=trial?.outlet;
        const escape=escapeFrom(end?.state||own,this.freedomContext,this.planner.motion,
          end?null:route,this.planner.exitControls(end?.controls||applied));
        const penalty=!escape.viable?6:escape.pinned?3:0;
        collision+=penalty;newTerrainCollision+=penalty;freedom=!escape.viable?'dead_end':escape.pinned?'pinned':'free';
      }
    }
    // A safe reference course is not a clearance for this steering choice.
    // Keep a near pass distinct from a predicted physical hit.
    return {combo,minClear,clearanceRestoredAt,collision,freedom,flightExposure,bufferSoft,legacyBufferSeconds,newTerrainCollision,shipCollision,firstShip,
      ...(trial?{points:trial.points,states:trial.states,overlapLoad}:{}),
      arrival:arrival?.(poses)??0,arrivalPath:arrival?poses:null,
      torpedoRisk:torpedoRisk||(marginConflict ? .5 : 0),marginConflict,nearTorpedo,bbExposure,rangedExposure,maxDualRun,terminalClear:clearance(own,this.map),
      peakCloseAngle,exposedSeconds,closestArmedPass,armedOverlap,passedAt,terminalShip:own,terminalControls:applied,remaining:distance(own,waypoint),terminalSpeed:own.speed,terminalHeading:own.h,terminalPosition:{x:own.x,n:own.n}};
  }
  // User rule 12-09: the public route is only one way of advancing toward the opponents, not an override
  // of tactics. While visible enemy battleships can reach us, the advance is chosen among the route
  // heading and angled headings (same motion rollout): no terrain/ship contact, then least broadside
  // exposure plus a progress cost. The previous angle is kept unless another is clearly better.
  chooseApproachPosture(obs,decision,visible,desired,waypoint,route){
    if(!route.reachable||globalThis.__WP14_ROUTE_DIRECT_TRANSIT===true){this.approachDelta=null;return;}  // switch: SIM A/B only
    const watchers=visible.filter(e=>(e.kind||e.profile?.binding?.kind)==='Battleship'&&e.profile?.range>0&&
      distance(obs.own,e)<e.profile.range+APPROACH_WATCH_MARGIN_KM);
    if(!watchers.length){this.approachDelta=null;return;}
    const options=APPROACH_DELTAS.map(delta=>{
      const combo={...decision.combo,heading:wrap(desired+delta)},path=this.navigationRollout(obs,combo,waypoint);
      const progress=(1-Math.cos(delta*Math.PI/180))*16*APPROACH_PROGRESS_WEIGHT;
      return {delta,combo,path,cost:path.rangedExposure+.5*path.bbExposure+.5*path.bufferSoft+progress};
    }).filter(o=>o.path.collision===0&&o.path.newTerrainCollision===0);
    if(!options.length){this.approachDelta=null;return;}
    options.sort((a,b)=>a.cost-b.cost||Math.abs(a.delta)-Math.abs(b.delta));
    const previous=options.find(o=>o.delta===this.approachDelta);
    const best=previous&&previous.cost-options[0].cost<APPROACH_SWITCH_MARGIN?previous:options[0];
    this.approachDelta=best.delta;decision.combo=best.combo;
    decision.strategy.approachPosture={routeHeading:desired,delta:best.delta,heading:best.combo.heading,
      watchers:watchers.map(e=>e.id),cost:best.cost,routeCost:options.find(o=>o.delta===0)?.cost??null,
      weightsArePolicyAssumptions:true};
  }
  reviewEvasionExit(obs,decision,waypoint){
    const {strategy,combo}=decision;
    const target=obs.enemies.find(e=>e.id===combo.target&&e.active&&e.visible!==false);
    const relative=target?signed(bearing(obs.own,target)-obs.own.h):0;
    const prior=obs.commitment;
    if(!target||!strategy.engagementLine||strategy.phase==='transit'||combo.gear<=0||
       (target.kind||target.profile?.binding?.kind)!=='Battleship'||distance(obs.own,target)>12||
       Math.abs(relative)>=90||!Number.isFinite(obs.now)){
      this.approachBeforeEvasion=null;
      return;
    }
    // An active evasion is evidence that an approach was interrupted,
    // never evidence it is safe to resume. In particular the small craft
    // can already be a threat before its first visible torpedo.
    const avoiding=strategy.mode==='emergency_evade'||strategy.mode==='evade_torpedo_approach'||
      strategy.mode==='emergency_small_craft'||strategy.mode==='contain_torpedo_approach'||
      interruptsManeuver(obs);
    let saved=this.approachBeforeEvasion;
    if(saved&&(saved.target!==target.id||obs.now-saved.at>24||obs.now<saved.at))
      saved=this.approachBeforeEvasion=null;
    if(avoiding){
      if(!saved&&prior?.target===target.id&&prior.mode==='track'&&prior.angle<=45&&prior.gear>0&&
         Math.sign(relative)===prior.side&&Math.abs(relative)<=50)
        this.approachBeforeEvasion={target:target.id,side:prior.side,at:obs.now};
      return;
    }
    if(!saved||Math.sign(relative)!==saved.side||Math.abs(relative)<32)return;
    const base=this.navigationRollout(obs,combo,waypoint);
    if(base.bbExposure<.5)return;
    const alternatives=[...new Set([combo.gear,4,2])].map(gear=>
      this.navigationRollout(obs,{mode:'track',side:saved.side,target:target.id,angle:35,gear},waypoint));
    const best=alternatives.filter(p=>p.collision===0&&p.newTerrainCollision===0&&p.minClear>=.6&&
        p.torpedoRisk===0&&p.nearTorpedo<=base.nearTorpedo&&p.maxDualRun<=base.maxDualRun&&
        p.rangedExposure<=base.rangedExposure&&p.bbExposure+.5<=base.bbExposure)
      .sort((a,b)=>a.bbExposure-b.bbExposure||b.combo.gear-a.combo.gear)[0];
    strategy.evasionExit={target:target.id,priorExposure:base.bbExposure,
      restored:!!best,alternatives:alternatives.map(p=>({gear:p.combo.gear,collision:p.collision,
        hits:p.torpedoRisk,near:p.nearTorpedo,exposure:p.bbExposure,minClear:p.minClear}))};
    if(best){
      decision.combo=best.combo;
      this.approachBeforeEvasion=null;
      decision.reason='resume_approach_after_evasion';
      strategy.mobileFireReview=null;
    }
  }
  // Compare a moving alternative against the field and a delayed command.
  // The platform check still owns the actual input and independent axes.
  checkedCoastalLeg(obs,path,waypoint,passPoint=null,clock=null){
    const router=fieldRoutes.get(this.map);
    const clear=p=>p.freedom==='free'&&p.minClear>=router.trackingKm&&
      !p.collision&&!p.newTerrainCollision&&!p.shipCollision&&!p.marginConflict&&
      !p.torpedoRisk&&!p.nearTorpedo&&p.maxDualRun<2;
    if(!router||!(router.trackingKm>0)||path.combo.gear<=0||!clear(path)||
       this.clearanceRecovery||interruptsManeuver(obs))return null;
    const delayed=this.navigationRollout({...obs,applied:{...obs.applied,
      navigationWait:Math.max(.5,obs.applied.navigationWait||0)}},path.combo,waypoint,passPoint,!!clock,null,clock);
    if(!clear(delayed)||delayed.flightExposure>path.flightExposure+.001)return null;
    return delayed;
  }
  balanceForwardCourse(obs,decision,waypoint){
    const {combo,strategy}=decision;
    const inFlight=!!obs.impacts?.size,cycle=strategy.engagementWindow;
    if(!combo.target||!strategy.engagementLine||strategy.urgentContact||strategy.terrainBreak?.due||
       (cycle?.control&&!inFlight)||cycle?.reserved||
       obs.grounded||obs.own.obstructed||this.clearanceRecovery||this.shoreRelease.active.length||
       Number.isInteger(combo.releaseRudder)||unresolvedNearby(obs)||obs.own.speed<10)return;
    const target=obs.enemies.find(e=>e.active&&e.visible!==false&&e.id===combo.target);
    if(!target||Math.abs(signed(bearing(obs.own,target)-obs.own.h))>80)return;
    const threats=obs.enemies.filter(e=>e.active&&e.visible!==false&&
      (e.kind||e.profile?.binding?.kind)==='Battleship'&&distance(obs.own,e)<=(cruiser(obs)?CRUISER_REVIEW_KM:10)&&
      incomingLine(obs,e,obs.own));
    // A single pursued target has already been compared at its actual
    // salvo angle. A +/-12 degree heading nudge aimed at shaving two
    // degrees off the 30-degree guard used to mask the entire rear group.
    const pursuing=threats.length===1&&threats[0].id===combo.target&&combo.mode==='track'&&
      combo.angle<=this.planner.salvoPostures?.bow&&combo.gear>=2;
    if(pursuing&&!inFlight)return;
    const clock=arrivalArc(obs,threats,this.ballistic,this.planner.torpedoHull,cycle?.restore);
    const present=threats.some(e=>(obs.combatProfile?.role==='secondary_cruiser'||e.id!==target.id)&&
      axis(bearing(obs.own,e)-obs.own.h)>=coverAngle(obs,distance(obs.own,e),35));
    if(!clock&&!present)return;
    const base=this.navigationRollout(obs,combo,waypoint,null,true,null,clock);
    // Reserve the last few degrees before a broadside. A confirmed incoming
    // pattern warrants earlier action than a hypothetical future launch.
    const crossing=clock&&base.arrival>=(inFlight?45:55);
    if(!crossing&&(pursuing||!present||cycle?.control||!base.exposedSeconds))return;
    if(base.collision||base.torpedoRisk||combo.gear<=0)return;
    const firing=crossing&&inFlight?batteryWindow(obs,this.model,target,base.arrivalPath):null;
    const candidates=[];
    const neutral=crossing&&this.planner.releaseSwing?.(obs.own,combo.gear,obs.applied.rudder,0,0,new Map(),obs.applied.gear);
    const offsets=crossing?[neutral?.turned,0,-3,3,-6,6,-9,9,-12,12]:[0,-6,6,-12,12];
    for(const offset of new Set(offsets.filter(Number.isFinite))){
      const heading=wrap(obs.own.h+offset);
      const side=Math.sign(signed(bearing(obs.own,target)-heading))||combo.side;
      const course={target:combo.target,side,mode:'heading',heading,gear:combo.gear};
      if(this.intentMemory.blocked(intentApi.comboKey(course),obs.now))continue;
      const path=this.navigationRollout(obs,course,waypoint,null,true,null,clock);
      if(path.collision||path.newTerrainCollision||path.torpedoRisk||path.nearTorpedo>base.nearTorpedo||
         path.maxDualRun>base.maxDualRun||path.bbExposure>base.bbExposure||
         path.rangedExposure>base.rangedExposure||path.remaining>base.remaining+.35)continue;
      if(crossing){
        if(path.arrival>Math.min(45,base.arrival-2)||path.peakCloseAngle>45)continue;
        if(firing&&!retainsWindow(firing,batteryWindow(obs,this.model,target,path.arrivalPath)))continue;
      }else if(path.peakCloseAngle>base.peakCloseAngle||path.exposedSeconds>base.exposedSeconds-.5)continue;
      if(path.minClear<.6){
        if(!crossing||!inFlight)continue;
        const late=this.checkedCoastalLeg(obs,path,waypoint,null,clock);
        if(!late||late.arrival>Math.min(45,base.arrival-2)||late.peakCloseAngle>45||
           late.bbExposure>base.bbExposure||late.maxDualRun>base.maxDualRun||
           !retainsWindow(firing,batteryWindow(obs,this.model,target,late.arrivalPath)))continue;
      }
      const projectedTarget={x:target.x+(target.speed||0)*K*16*Math.sin(target.h*Math.PI/180),
        n:target.n+(target.speed||0)*K*16*Math.cos(target.h*Math.PI/180)};
      const end=signed(bearing(path.terminalPosition,projectedTarget)-path.terminalHeading);
      if(!inCommittedSector(end,side)||Math.abs(end)>75)continue;
      const live=this.model.mounts.filter((m,i)=>obs.bank?.[i]?.available!==false);
      const nominal=signed(bearing(base.terminalPosition,projectedTarget)-base.terminalHeading);
      const retained=live.filter(m=>canBear(m,end)).length;
      if(retained<Math.min(2,live.length)||path.flightExposure>base.flightExposure+.1)continue;
      if(!crossing&&retained<live.filter(m=>canBear(m,nominal)).length&&base.peakCloseAngle<50&&
         !base.maxDualRun&&base.exposedSeconds-path.exposedSeconds<3)continue;
      candidates.push(path);
    }
    const peak=p=>crossing?Math.max(p.arrival,p.peakCloseAngle):0;
    candidates.sort((a,b)=>peak(a)-peak(b)||a.exposedSeconds-b.exposedSeconds||
      a.peakCloseAngle-b.peakCloseAngle||b.terminalSpeed-a.terminalSpeed);
    const best=candidates[0];
    strategy.forwardCourseReview={priorExposure:base.exposedSeconds,selectedExposure:best?.exposedSeconds??base.exposedSeconds,
      ...(clock?{arrivalRisk:base.arrival,selectedArrivalRisk:best?.arrival??base.arrival,inFlight,firing}:{}),
      priorPeak:base.peakCloseAngle,selectedPeak:best?.peakCloseAngle??base.peakCloseAngle,
      alternatives:candidates.length,threats:threats.map(e=>e.id)};
    if(best){
      decision.combo=best.combo;
      decision.reason=crossing?'cover_arriving_salvo':'balance_forward_course';
      strategy.mobileFireReview=null;
    }
  }
  preserveMobileFire(obs,decision,waypoint){
    const strategy=decision.strategy,line=strategy.engagementLine,c=decision.combo;
    if((this.shoreRelease.active.length&&Number.isInteger(c.releaseRudder))||strategy.phase==='transit'||line?.progress?.recovery)return;
    const prior=obs.commitment;
    if(line&&!line.exception&&!strategy.urgentContact&&strategy.mode==='control_uncertain_contact'&&
        !line.principalTargetId&&c.gear<=0&&prior?.gear>0){
      const missing=obs.enemies.find(e=>e.id===prior.target&&e.active&&e.visible===false);
      if(missing&&Number.isFinite(missing.lastSeenAge)&&missing.lastSeenAge<=2*this.planner.navigationIntervalSeconds&&
          distance(obs.own,missing)-(missing.uncertainty||0)>Math.max(7,missing.profile?.closeRange||0)){
        const coast={...c,mode:'heading',heading:obs.own.h,gear:prior.gear};
        delete coast.angle;delete coast.reloadHull;
        const keep=this.navigationRollout(obs,coast,waypoint),hold=this.navigationRollout(obs,c,waypoint);
        if(keep.minClear>=.6&&keep.collision===0&&keep.torpedoRisk===0&&keep.bbExposure<=hold.bbExposure+.15&&
            keep.rangedExposure<=hold.rangedExposure+.15){
          decision.combo=coast;
          strategy.mobileFireReview={reason:'brief_loss_of_contact_preserves_clear_motion',originalGear:c.gear};
        }
      }
      return;
    }
    if(!line||line.phase!=='battle'||line.exception||strategy.urgentContact||strategy.withholdMainForEmergency||
        ['emergency_evade','emergency_small_craft','control_uncertain_contact'].includes(strategy.mode))return;
    const trends=strategy.battleshipTrends||[];
    const present=trends.filter(t=>t.rangeKm<=Math.max(obs.mainRangeKm||16,obs.secondaryRangeKm||0));
    const close=present.filter(t=>t.rangeKm<=Math.min(14,obs.secondaryRangeKm||14)).sort((a,b)=>a.rangeKm-b.rangeKm)[0];
    const pressureEasing=trends.some(t=>t.trend==='declining')&&trends.every(t=>t.trend==='declining'||t.rangeKm>(obs.mainRangeKm||16)&&t.trend!=='rising');
    const low=obs.healthFraction<.4&&close;
    const closeEnemy=low&&obs.enemies.find(e=>e.id===close.id);
    const target=obs.enemies.find(e=>e.active&&e.visible!==false&&e.id===c.target&&e.id===line.principalTargetId)||closeEnemy;
    if(!target||distance(obs.own,target)>(obs.mainRangeKm||16))return;
    const targetDistance=distance(obs.own,target),secondaryRange=obs.secondaryRangeKm;
    // Use the own battery's bound range and forecast separation. Retain useful
    // pursuit inside the circle if the opponent is opening the distance.
    const targetBearing=bearing(obs.own,target);
    const opening=(target.speed||0)*Math.cos((target.h-targetBearing)*Math.PI/180)-
      (obs.own.speed||0)*Math.cos((obs.own.h-targetBearing)*Math.PI/180);
    // The existing speed/heading forecast already compared restoring
    // secondary contact. Do not translate 'press' into full speed away.
    const retreating=Math.abs(signed(targetBearing-obs.own.h))>90;
    const pursued=(target.speed||0)*Math.cos((target.h-targetBearing)*Math.PI/180)<0;
    // Preserve a deliberate sector transition's simulated gear and rudder.
    // The mobile-fire nudge may not force a full-speed turn through the bow.
    if(c.gear>0&&c.side&&!inCommittedSector(signed(targetBearing-obs.own.h),c.side))return;
    if(retreating&&c.gear>0&&!strategy.crossfireCourse?.controlled&&
        (line.sternContact?.id===target.id||pursued&&c.mode==='track'&&c.angle>90))return;
    const tempo=strategy.engagementWindow;
    if(tempo?.control||tempo?.converging||tempo?.target===target.id&&c.gear>0&&(tempo.tightening||tempo.phase!=='guard'||tempo.opening&&!tempo.front))return;
    const press=line.engagementSubject===target.id&&targetDistance>CLOSE_MANOEUVRE_KM&&
      (targetDistance>8||(Number.isFinite(secondaryRange)&&secondaryRange>0&&
        (targetDistance>=secondaryRange||opening>0)));
    if(strategy.mode==='control_distance'&&!press)return;
    const relative=signed(bearing(obs.own,target)-obs.own.h),actualSide=Math.sign(relative);
    if(!press&&!low&&!pressureEasing&&(!actualSide||inCommittedSector(relative,-actualSide)||c.gear>0&&actualSide===c.side))return;
    const shot=obs.executionFeedback?.mainShot;
    const newlySelected=target.id===line.engagementSubject&&target.id!==obs.commitment?.target;
    if(!press&&!newlySelected&&!low&&!pressureEasing&&obs.trainedTarget!==target.id&&!(shot?.target===target.id&&obs.now-shot.at>=0&&
        obs.now-shot.at<=(line.progress?.evaluationWindowSeconds||0)))return;
    // Compare immediately executable forward courses with the ordered hold.
    // A pressing torpedo contact or a closing brawler retains the tactical plan.
    if(obs.enemies.some(e=>{
      if(!e.active)return false;
      const d=distance(obs.own,e),g=e.profile;
      const closing=(e.speed||0)*Math.cos((e.h-bearing(e,obs.own))*Math.PI/180)+
        obs.own.speed*Math.cos((obs.own.h-bearing(obs.own,e))*Math.PI/180);
      const facingOwn=Math.abs(signed(e.h-bearing(e,obs.own)))<=60;
      return closing>0&&((g?.torpedoCapable&&facingOwn&&d-Math.max(0,closing)*K*16<7)||
        (g?.brawl>=2&&d-Math.max(0,closing)*K*16<Math.min(CLOSE_MANOEUVRE_KM,g.closeRange)));
    }))return;
    const review=cruiser(obs)&&strategy.incomingReview?.checks.some(b=>b.reachable&&!b.blocked);
    const base=this.navigationRollout(obs,c,waypoint,null,!!review);
    const pace=press&&!low&&!pressureEasing&&pacedApproach(obs,tempo,target,base);
    if(pace){strategy.mobileFireReview=pace;return;}
    // The joint planner may deliberately move the same target to the other
    // side. This mobility adjustment must not undo that decision by restoring
    // whichever side the target happens to occupy before the turn completes.
    const side=c.side||actualSide;
    const ref=closeEnemy||target,refBearing=bearing(obs.own,ref);
    const refRelative=signed(refBearing-obs.own.h),refSide=Math.sign(refRelative)||side;
    const openingAngle=this.planner.salvoPostures?.bow??38;
    const attack=review?[side*openingAngle,side*30]:[side*openingAngle,side*40];
    const angles=press?attack:low?[refSide*35,refSide*145]:pressureEasing?attack:[relative,side*(Math.abs(relative)<=90?this.planner.salvoPostures?.bow??38:this.planner.salvoPostures?.stern??140)];
    const candidates=[];
    for(const angle of angles)for(const gear of press||low||pressureEasing?[4,3]:[4,2]){
      const heading=wrap((press?bearing(obs.own,target):refBearing)-angle);
      const combo=press?{target:c.target,side,mode:'track',angle:Math.abs(angle),gear}:
        {target:c.target,side,mode:'heading',heading,gear};
      const path=this.navigationRollout(obs,combo,waypoint,null,!!review);
      if(path.minClear<.6||path.collision>0||path.torpedoRisk>0||path.bbExposure>base.bbExposure+.15||
          review&&path.exposedSeconds>base.exposedSeconds+.05||
          path.rangedExposure>base.rangedExposure+.15||
          !inCommittedSector(signed(bearing(path.terminalPosition,target)-path.terminalHeading),side))continue;
      // A 35/40-degree midpoint crossing is not a reason to reverse the
      // rudder. For equivalent fire access, keep the committed posture.
      path.angleError=Math.abs(signed(heading-obs.own.h));
      path.continues=press&&prior?.target===target.id&&prior.side===side&&prior.mode==='track'&&
        prior.angle===combo.angle&&path.peakCloseAngle<=base.peakCloseAngle+.5;
      candidates.push(path);
    }
    candidates.sort((a,b)=>a.bbExposure-b.bbExposure||b.combo.gear-a.combo.gear||
      (review?a.exposedSeconds-b.exposedSeconds:0)||Number(!!b.continues)-Number(!!a.continues)||
      a.angleError-b.angleError||b.terminalClear-a.terminalClear);
    if(candidates.length){
      decision.combo=candidates[0].combo;
      strategy.mobileFireReview={reason:press?'close_to_effective_brawling_range':low?'maintain_speed_angle_to_close_battleship':pressureEasing?'return_to_attack_as_pressure_declines':'forward_course_retains_current_battery_and_clearance',
        originalGear:c.gear,originalSide:c.side,minClearanceKm:candidates[0].minClear,
        broadsideExposure:candidates[0].bbExposure,priorExposure:base.bbExposure};
    }
  }
  protectNavigation(obs,decision,waypoint,{force=false,destination=null,entryProgram=null,passPoint=null}={}){
    this.escapeGoal=destination||waypoint||null;
    const field=fieldRoutes.get(this.map)?.field;
    const shore=field?this.shoreRelease.observeField(obs,field):this.shoreRelease.observe(obs,this.map.obstacles||[]);
    if(shore){
      decision.combo={...decision.combo,mode:'heading',heading:obs.own.h,gear:shore.relapse_stop?0:-1,releaseRudder:obs.applied.rudder};
      delete decision.combo.reloadHull;
      decision.strategy.navigationGuard=shore;
      return;
    }
    const startClear=clearance(obs.own,this.map);
    // Live battle 4 (2026-12-13, 594-652 s): the former unmeasured 0.3 km entry held a hull that was 0.26 km
    // off the shore (safe, not aground) in recovery; every slow candidate kept the same 16 s clearance, the stop
    // scored best and the ship lay still for 22 s. Recovery now starts below the measured route-connectivity
    // margin (WP14-measured-margins.json route_clearance_km) and ends above it plus the measured tracking error.
    const routes=fieldRoutes.get(this.map);
    const recoveryEnter=field?routes.margin:.5,recoveryExit=field?routes.margin+routes.trackingKm:1.3;
    if(startClear<recoveryEnter)this.clearanceRecovery=true;
    if(startClear>recoveryExit){
      this.clearanceRecovery=false;this.clearanceRecoveryIntent=null;
      this.lastClearPosition={x:obs.own.x,n:obs.own.n};
    }
    const freeTransit=force&&routes&&destination&&!entryProgram&&!passPoint&&!this.clearanceRecovery&&
      !interruptsManeuver(obs)&&!obs.impacts?.size&&
      !decision.strategy.urgentContact&&!decision.strategy.openingDeparture?.active&&
      !obs.torpedoViewTarget&&!obs.own.obstructed;
    const alternate=freeTransit&&crossingRoute(routes,this.model,obs.own,destination);
    if(alternate){
      waypoint=alternate.points[0];
      if(decision.combo.mode==='heading'&&!decision.combo.target)
        decision.combo={...decision.combo,heading:bearing(obs.own,waypoint)};
    }
    // A moving search waypoint has been served once crossed. Exact terminal
    // arrival remains with the independent stopping controller.
    if(freeTransit&&distance(obs.own,destination)<this.model.motion.turning_radius_km+
        this.model.motion.propulsion.max_forward*K*16&&distance(waypoint,destination)<.1&&
        !obs.terminalDestination&&!decision.strategy.terminalArrival)passPoint=destination;
    const proof=this.pocketProof;
    this.pocketProof=null;
    const paired=proof?.battle===obs.battleId&&proof?.now===obs.now&&proof?.first===decision.combo&&
      !force&&routes&&!this.clearanceRecovery&&decision.strategy.engagementCourse?.continuationChecked;
    const original=paired?this.navigationRollout(obs,decision.combo,waypoint,passPoint,true,proof.next,null,
      {points:[],outlet:proof.outlet}):this.navigationRollout(obs,decision.combo,waypoint,passPoint);
    const highSpeed=Math.max(Math.abs(obs.own.speed),Math.abs(obs.own.hudSpeed ?? 0))>17;
    // WP8 (user rule): reverse recovery only at low speed (<= 9.5 kn, the first-gear speed); faster ships recover forward.
    const forwardOnly=Math.max(Math.abs(obs.own.speed),Math.abs(obs.own.hudSpeed ?? 0))>9.5;
    if(this.clearanceRecovery){
      const eligible=path=>path.newTerrainCollision===0&&path.shipCollision===0&&path.torpedoRisk===0&&
        path.minClear>=startClear-.01&&path.terminalClear>=startClear+.02&&
        path.bbExposure<=original.bbExposure+.15;
      const candidate=intent=>{
        const heading=wrap(bearing(obs.own,intent.point)+(intent.gear<0?180:0));
        const combo={target:decision.combo.target,side:decision.combo.side,mode:'heading',heading,gear:intent.gear};
        return this.navigationRollout(obs,combo,intent.point);
      };
      let intent=this.clearanceRecoveryIntent,path=intent&&candidate(intent);
      let forwardCount=null, rankedForward;
      // The speed gate prevents initiating reverse at speed. Once the hull is
      // already backing clear, crossing -9.5 kn is not a new hazard. Retain
      // the existing manoeuvre only while its latest rollout remains eligible.
      const backingClear=intent?.gear===-1&&obs.applied.gear===-1&&obs.own.speed<0&&
        (obs.own.hudSpeed??0)<=0&&!highSpeed;
      if(!path||!eligible(path)||(forwardOnly&&intent.gear<=0&&!backingClear)){
        const points=this.lastClearPosition?[this.lastClearPosition]:[];
        for(const radius of [2.5,4])for(let i=0;i<16;i++){
          const a=i*Math.PI/8;points.push({x:obs.own.x+radius*Math.sin(a),n:obs.own.n+radius*Math.cos(a)});
        }
        const choices=[];
        for(const point of points){
          if(clearance(point,this.map)<1.3)continue;
          const relative=signed(bearing(obs.own,point)-obs.own.h),gear=Math.abs(relative)>90?-1:2;
          const option={point,gear},trial=candidate(option);
          if(eligible(trial))choices.push({intent:option,path:trial,
            turn:Math.abs(signed(trial.combo.heading-obs.own.h))});
        }
        const forward=choices.filter(c=>c.intent.gear>0&&c.turn>0);
        forwardCount=forward.length;
        const ranked=forwardOnly&&forward.length?forward:choices;
        ranked.sort((a,b)=>(highSpeed?
          (a.path.clearanceRestoredAt??Infinity)-(b.path.clearanceRestoredAt??Infinity):0)||
          a.turn-b.turn||b.path.terminalClear-a.path.terminalClear||
          Number(b.intent.gear>0)-Number(a.intent.gear>0));
        if(this.traceTerrainRanking)rankedForward=ranked.slice(0,3).map(c=>({point:c.intent.point,gear:c.intent.gear,
          heading:c.path.combo.heading,turn:c.turn,minClear:c.path.minClear,terminalClear:c.path.terminalClear,
          clearanceRestoredAt:c.path.clearanceRestoredAt}));
        intent=ranked[0]?.intent;path=ranked[0]?.path;
      }
      if(intent&&path&&eligible(path)){
        this.clearanceRecoveryIntent=intent;
        decision.combo=clone(path.combo);decision.strategy.phase='transit';
        decision.strategy.navigationGuard={reason:'restore_maneuvering_clearance',recoveryWaypoint:intent.point,
          sustainedRecovery:true,...(rankedForward?{rankedForward}:{}),estimatedSpeedKnots:obs.own.speed,eligibleForwardTurns:forwardCount,clearanceRestoredAt:path.clearanceRestoredAt,gear:intent.gear,initialClearanceKm:startClear,
          projectedClearanceKm:path.minClear,projectedEndClearanceKm:path.terminalClear,
          newTerrainCollisionSeconds:path.newTerrainCollision,shipCollisionSeconds:path.shipCollision,
          observedTorpedoRisk:path.torpedoRisk,forecastSeconds:16,physicalExecutionRequired:true};
        if(decision.strategy.engagementLine)decision.strategy.engagementLine.task='restore_maneuvering_clearance';
        return;
      }
    }
    const originalBlocked=this.intentMemory.blocked(intentApi.comboKey(decision.combo),obs.now);
    // A checked continuation can leave a narrow mouth after the local
    // forecast ends. Never compare the intermediate pinch with a stationary
    // hull as if stopping indefinitely were the safer completed transit.
    const exit=decision.strategy.engagementCourse;
    if(!force&&routes&&exit?.active&&exit.goal==='regain_sea_room'&&exit.continuationChecked&&
       !originalBlocked&&!this.clearanceRecovery&&!original.collision&&!original.newTerrainCollision&&
       !original.shipCollision&&!original.maxDualRun&&!original.torpedoRisk&&!original.nearTorpedo&&
       original.minClear>=routes.trackingKm&&(original.combo.gear>0||paired&&!original.marginConflict)&&
       original.combo.heading===exit.selected.heading&&original.combo.gear===exit.selected.gear)return;
    const checkedExchange=exit?.active&&!exit.superseded&&
      (exit.arrivalChecked||exit.arrivalReturn?.lateAdvantage>0)&&
      original.combo.heading===exit.selected?.heading&&original.combo.gear===exit.selected?.gear&&
      !original.shipCollision&&!original.newTerrainCollision&&!original.marginConflict;
    if(!force&&!this.clearanceRecovery&&!originalBlocked&&(original.maxDualRun<2||checkedExchange)&&original.collision===0&&
       original.torpedoRisk===0&&!original.nearTorpedo){
      if(original.minClear>=(field?routes.manoeuvreKm:.45))return;
      // The extra width for a 45 degree turn is not a grounding line.
      // A valid combat course through a narrow opening need not compete
      // with stopping nearer a waypoint behind the ship. Check both the
      // normal order and one late helm sample, including a forward exit.
      const delayed=this.checkedCoastalLeg(obs,original,waypoint,passPoint);
      if(delayed){
        // This is evidence for the unchanged order. A navigation override
        // would incorrectly suppress an eligible weapon or cover review.
        decision.strategy.coastalReview={reason:'verified_coastal_course',forecastSeconds:16,
          projectedClearanceKm:original.minClear,delayedClearanceKm:delayed.minClear,
          trackingKm:routes.trackingKm,gear:original.combo.gear,physicalExecutionRequired:true};
        return;
      }
    }
    // WP14: in transit on the exact field the long-term objective is the geodesic cost-to-go to the
    // strategic destination, evaluated at each envelope trajectory's terminal state. The ideal route
    // is only its estimate (display); its first waypoint no longer dictates the heading.
    const router=alternate?.router||(field&&force&&destination?routes:null);
    const guidance=p=>router.transitGuide?router.transitGuide(p,destination):router.costToGo(p,destination);
    const ownToGo=router?guidance(obs.own):null;
    const kept=this.guardChoice&&obs.now-this.guardChoice.at<=GUARD_KEEP_SECONDS&&!globalThis.__WP14_NO_GUARD_KEEP?this.guardChoice:null;  // switch: SIM A/B only
    if(entryProgram&&!this.clearanceRecovery){
      const combo={...decision.combo,mode:'heading',heading:entryProgram.firstHeading,gear:entryProgram.gear};
      const entryPath=this.navigationRollout(obs,combo,waypoint);
      if(!this.intentMemory.blocked(intentApi.comboKey(combo),obs.now)&&entryPath.collision===0&&entryPath.torpedoRisk===0&&
         entryPath.bbExposure===0&&entryPath.minClear>=fieldRoutes.get(this.map).trackingKm){
        decision.combo=combo;
        decision.strategy.navigationGuard={reason:'follow_clear_public_route',entryProgram:true,forecastSeconds:16,
          projectedClearanceKm:entryPath.minClear,physicalExecutionRequired:true};
        return;
      }
    }
    const wanted=ownToGo?bearing(obs.own,ownToGo.toward):bearing(obs.own,waypoint),headings=[...new Set([decision.combo.heading,wanted,obs.own.h,kept?.heading,
      ...[-120,-60,-25,25,60,120].map(d=>wrap(obs.own.h+d))].filter(Number.isFinite))];
    const forwardTransit=force;
    const guide=freeTransit&&!passPoint?passageGuide(router,this.model,obs.own,destination):null;
    const candidates=forwardTransit&&original.combo.gear<0?[]:[original];
    const gears=forwardTransit||forwardOnly?[0,1,2,3,4]:[-1,0,1,2,3,4];
    for(const heading of headings)for(const gear of gears){
      const combo={...decision.combo,mode:'heading',heading,gear};delete combo.angle;delete combo.reloadHull;
      candidates.push(this.navigationRollout(obs,combo,waypoint,passPoint));
    }
    if(guide)for(const heading of guide.headings){
      if(headings.some(h=>Math.abs(signed(h-heading))<2))continue;
      for(const gear of [4,3,2]){
        const combo={...decision.combo,mode:'heading',heading,gear};
        delete combo.angle;delete combo.reloadHull;
        candidates.push(this.navigationRollout(obs,combo,waypoint));
      }
    }
    const travelCost=v=>{
      // An intermediate point has served its purpose once crossed. Charging
      // a return turn at the horizon favours crawling just short of it.
      if(passPoint&&Number.isFinite(v.passedAt)&&v.combo.gear>0&&v.collision===0&&
         !v.newTerrainCollision&&!v.torpedoRisk&&v.freedom!=='pinned')
        return v.passedAt-16;
      const engine=this.model.motion.propulsion;
      const cruise=v.combo.gear<0?engine.max_reverse:engine.max_forward*v.combo.gear/4;
      let ship=v.terminalShip,elapsed=0;
      const expectedDirection=Math.sign(v.combo.gear);
      if(expectedDirection&&ship.speed*expectedDirection<0){
        const applied={...v.terminalControls};
        while(elapsed<60&&ship.speed*expectedDirection<0){
          ship=this.planner.advance(ship,applied,obs.enemies,v.combo,.5,this.planner.motion,obs.now+16+elapsed);
          elapsed+=.5;
        }
      }
      const desiredCourse=wrap(ship.h+(v.combo.gear<0?180:0));
      if(ownToGo){
        const toGo=guidance(ship);
        // Unreachable terminal states are infeasible for the objective, not merely far.
        if(!toGo)return 1e4;
        const full=engine.max_forward*K;
        // WP14 (measured, not 2 deg/s): time for this order to bring the hull onto the geodesic, from the
        // terminal state with the same motion model and controller as the rollout. First gear turns 90 deg
        // in ~96 s; the former fixed rate made a slow crawl look as agile as full speed.
        const turnSeconds=this.turnSeconds(ship,v.terminalControls,v.combo,wrap(bearing(ship,toGo.toward)-(v.combo.gear<0?180:0)),obs,elapsed);
        // Time lost accelerating from the terminal speed to full: dv/(2a), a = 30 kn in 29.8 s (model envelope).
        const accelLoss=Math.max(0,engine.max_forward-Math.max(0,ship.speed))/(2*30/29.8);
        v.costToGoKm=toGo.km;
        return elapsed+toGo.km/Math.max(.005,full)+turnSeconds+accelLoss;
      }
      const turnSeconds=Math.abs(signed(bearing(ship,waypoint)-desiredCourse))/2;
      return elapsed+distance(ship,waypoint)/Math.max(.005,cruise*K)+turnSeconds;
    };
    // Island SIM 12-09 (live7 bay): forward transit has no reverse candidate, so once every forward course was
    // pinned the guard stopped (gear 0) at 0.41 km for 160 s. When no forward course ends free and the hull is
    // slow, backing out is admitted as a candidate (the target and route are unchanged).
    const pinnedRegime=field&&forwardTransit&&Math.abs(obs.own.speed||0)<9&&!globalThis.__WP14_NO_FIELD_TACTICS&&
       candidates.length&&candidates.every(v=>v.freedom&&v.freedom!=='free');
    if(pinnedRegime)
      for(const heading of [obs.own.h,wrap(obs.own.h-25),wrap(obs.own.h+25)]){
        const combo={...decision.combo,mode:'heading',heading,gear:-1};delete combo.angle;delete combo.reloadHull;
        candidates.push(this.navigationRollout(obs,combo,waypoint));
      }
    const safeAngle=candidates.filter(c=>c.maxDualRun<2);
    for(let i=candidates.length-1;i>=0;i--){
      const c=candidates[i];
      if(c.maxDualRun>=2&&safeAngle.some(a=>a.collision<=c.collision&&a.torpedoRisk<=c.torpedoRisk&&a.bbExposure<=c.bbExposure))
        candidates.splice(i,1);
    }
    const scores=new Map();
    const computeScore=v=>v.collision*1000+v.torpedoRisk*1000+(v.nearTorpedo||0)*5+v.bbExposure*.4+(v.flightExposure||0)*2+(v.bufferSoft||0)*4+
      // Pinned: back out toward the state that regains a forward way out (largest terminal clearance).
      (this.clearanceRecovery||pinnedRegime?-Math.min(2.5,v.terminalClear)*8:force?travelCost(v)*.1:v.remaining)+
      Math.max(0,(field?fieldRoutes.get(this.map).manoeuvreKm:.6)-v.minClear)*5;
    const score=v=>{if(!scores.has(v))scores.set(v,computeScore(v));return scores.get(v);};
    candidates.sort((a,b)=>score(a)-score(b)||Number(b.combo.gear>0)-Number(a.combo.gear>0));
    if(process.env.WP14_DEBUG_GUARD&&obs.now<=Number(process.env.WP14_DEBUG_GUARD))  // diagnostics only
      for(const v of candidates.slice(0,60)){const f=(x,d=2)=>Number.isFinite(x)?x.toFixed(d):'-';
        console.log('GUARD',obs.now.toFixed(1),v.combo.gear,f(v.combo.heading,1),'score',f(score(v)),
        'col',v.collision,'buf',f(v.bufferSoft||0),'min',f(v.minClear),'term',f(v.terminalClear),'free',v.freedom,
        'travel',force?f(travelCost(v),1):'-','toGo',f(v.costToGoKm),'bb',f(v.bbExposure));}
    // User rule 12-09 / live battle 10 (3765-3800 s): approaching an island tip on the route, full speed straight
    // was a dead end at the 16 s horizon and 'slow to 3/4 and turn later' looked 5.5 s faster than 'turn early at
    // full'. Re-planned every second, 'a bit slower, turn later' repeated until the hull crept bow-on at 10 kn
    // 0.3 km off. Mobility first: a collision-free full-speed course within MOBILITY_BAND_SECONDS of the best
    // estimated time to the destination is preferred, so the turn is taken early and the way is kept.
    if(field&&forwardTransit&&force&&!globalThis.__WP14_NO_MOBILITY_BAND&&candidates[0]&&candidates[0].combo.gear<4){  // switch: SIM A/B only
      const best=score(candidates[0]);
      const full=candidates.find(v=>v.combo.gear===4&&v.collision===0&&v.torpedoRisk===0&&v.freedom!=='pinned'&&
        score(v)<=best+MOBILITY_BAND_SECONDS*.1);
      if(full){candidates.splice(candidates.indexOf(full),1);candidates.unshift(full);}
    }
    if(field&&(forwardTransit||this.clearanceRecovery)&&candidates[0]?.combo.gear===0){
      // WP8: in forward transit a stop is chosen only when every moving candidate makes contact.
      // Live battle 4: the same holds in clearance recovery - a stopped hull never regains clearance;
      // backing out is a mover there (forwardTransit has no reverse candidate unless pinned).
      const mover=candidates.find(v=>(forwardTransit?v.combo.gear>0:v.combo.gear!==0)&&v.collision===0&&v.torpedoRisk===0);
      if(mover){candidates.splice(candidates.indexOf(mover),1);candidates.unshift(mover);}
    }
    // WP7: skip candidates whose intent the local layer declared infeasible within the memory window,
    // unless nothing else remains.
    const usable=candidates.filter(v=>!this.intentMemory.blocked(intentApi.comboKey(v.combo),obs.now));
    const ranked=usable.length?usable:candidates;
    let chosen=ranked[0];
    if(kept&&chosen){
      const margin=GUARD_GRID_KM/Math.max(.005,this.model.motion.propulsion.max_forward*K)*.1;
      const same=ranked.find(v=>v.combo.gear===kept.gear&&v.combo.heading===kept.heading);
      if(same&&same!==chosen&&same.collision<=chosen.collision&&same.torpedoRisk<=chosen.torpedoRisk&&score(same)<=score(chosen)+margin)
        chosen=same;
    }
    if(!force&&routes&&!this.clearanceRecovery&&chosen?.combo.gear===0&&
       !originalBlocked&&obs.impacts?.size&&obs.combatProfile?.solver==='secondary_surface'&&
       !decision.strategy.torpedoPostureHull&&!decision.strategy.withholdMainForEmergency){
      const course=guardedPass(this.planner,obs,original,chosen,usable,routes.trackingKm,
        (combo,delay)=>this.navigationRollout(obs,combo,waypoint,passPoint,true,null,null,{points:[],delay}));
      if(course){
        chosen=course.candidate;
        decision.strategy.guardedPass=course.note;
      }
    }
    // When a helm was vetoed, try to restore its forward leg. A stopped
    // hull can win a distance-to-waypoint tie simply by not moving away
    // from an opponent which we are deliberately keeping astern.
    if(!force&&routes&&!this.clearanceRecovery&&chosen?.combo.gear===0&&
       original.combo.gear>0&&!original.collision&&!original.torpedoRisk&&
       !interruptsManeuver(obs)&&!decision.strategy.crossfireCourse?.controlled){
      const forward=ranked.filter(p=>p.combo.gear>0&&!p.collision&&!p.shipCollision&&
        !p.newTerrainCollision&&p.freedom==='free'&&p.minClear>=routes.trackingKm&&
        !p.torpedoRisk&&!p.marginConflict&&!p.nearTorpedo&&
        p.maxDualRun<=chosen.maxDualRun&&p.bbExposure<=chosen.bbExposure&&
        p.flightExposure<=chosen.flightExposure+.001&&p.rangedExposure<=chosen.rangedExposure+.01&&
        p.peakCloseAngle<=Math.max(40,chosen.peakCloseAngle));
      const response=1/this.model.motion.rudder_rate_per_second;
      const drift=p=>{
        const a=(p.terminalHeading-(p.terminalShip?.courseSlip||0))*Math.PI/180,d=p.terminalSpeed*K*response;
        return {x:p.terminalPosition.x+d*Math.sin(a),n:p.terminalPosition.n+d*Math.cos(a)};
      };
      const reference=drift(original);
      const delta=p=>distance(p.terminalPosition,original.terminalPosition)+distance(drift(p),reference);
      forward.sort((a,b)=>delta(a)-delta(b)||score(a)-score(b));
      for(const option of forward){
        const late=this.checkedCoastalLeg(obs,option,waypoint,passPoint);
        if(!late||late.bbExposure>chosen.bbExposure||late.maxDualRun>chosen.maxDualRun||
           late.peakCloseAngle>Math.max(40,chosen.peakCloseAngle))continue;
        chosen=option;
        decision.strategy.coastalReview={reason:'restore_powered_exit',forecastSeconds:16,
          projectedClearanceKm:option.minClear,delayedClearanceKm:late.minClear,
          trackingKm:routes.trackingKm,gear:option.combo.gear,physicalExecutionRequired:true};
        break;
      }
    }
    if(!force&&routes&&!this.clearanceRecovery&&chosen?.combo.gear<=0&&original.firstShip?.ally&&
       !chosen.collision&&!chosen.torpedoRisk&&!interruptsManeuver(obs)&&!obs.torpedoViewTarget&&
       obs.combatProfile?.solver==='secondary_surface'&&!decision.strategy.crossfireCourse?.controlled){
      const pass=this.trafficPass(obs,waypoint,passPoint,chosen,usable,routes.trackingKm);
      if(pass){
        decision.strategy.trafficPass={contact:original.firstShip.id,from:chosen.combo.gear,to:pass.combo.gear,
          ...(pass.passage?{arrival:pass.passage}:{})};
        chosen=pass;
      }
    }
    const search=freeTransit&&!passPoint&&this.line?.progress?.searchId!=null&&!decision.combo.target&&
      searchTurn(this.planner,router,obs,usable,chosen,destination,this.model);
    if(search)this.line.observeSearchTurn(obs.own,destination,search.review,obs.now);
    const continuation=search||guide&&choosePassage(this.planner,router,obs,usable,chosen,guide);
    if(continuation)chosen=continuation.choice;
    this.guardChoice={heading:chosen.combo.heading,gear:chosen.combo.gear,at:obs.now};
    decision.combo=clone(chosen.combo);
    const intentAvoided=usable.length&&usable[0]!==candidates[0]?{skipped:candidates.indexOf(usable[0]),key:intentApi.comboKey(candidates[0].combo)}:null;
    decision.strategy.navigationGuard={reason:this.clearanceRecovery?'restore_maneuvering_clearance':original.torpedoRisk>0?'observed_torpedo_path':'follow_clear_public_route',
      admission:{forwardTransit:force,blockedIntent:originalBlocked,dualSeconds:original.maxDualRun,
        collision:original.collision,terrain:original.newTerrainCollision,ship:original.shipCollision,
        ...(original.firstShip?{firstShip:original.firstShip}:{}),
        ...(decision.strategy.trafficPass?{trafficPass:decision.strategy.trafficPass}:{}),
        torpedo:original.torpedoRisk,nearTorpedo:original.nearTorpedo,clearanceKm:original.minClear,
        requestedGear:original.combo.gear,selectedGear:chosen.combo.gear},
      forwardTransit,...(decision.strategy.guardedPass?{guardedPass:decision.strategy.guardedPass}:{}),
      ...(continuation?{passage:continuation.review}:{}),
      ...(alternate?{waterRoute:{points:alternate.points,short:alternate.short,alternative:alternate.alternative}}:{}),
      candidateCount:candidates.length,...(intentAvoided?{intentAvoided}:{}),...(this.traceTerrainRanking?{rankedFallback:candidates.slice(0,3).map(v=>({
        gear:v.combo.gear,heading:v.combo.heading,score:score(v),minClear:v.minClear,terminalClear:v.terminalClear,remainingKm:v.remaining,terminalSpeedKn:v.terminalSpeed,terminalHeading:v.terminalHeading})),
        tied:candidates.length>1&&score(candidates[0])===score(candidates[1])}:{}),projectedClearanceKm:chosen.minClear,
      projectedDualBroadsideSeconds:chosen.maxDualRun,projectedCollisionSeconds:chosen.collision,observedTorpedoRisk:chosen.torpedoRisk,forecastSeconds:16,
      physicalExecutionRequired:true};
  }
  // A stopped course can win solely by pointing nearer a waypoint while
  // another hull crosses ahead. Compare an actual pass plus the following
  // gun window, without removing a useful protected astern alternative.
  trafficPass(obs,waypoint,passPoint,hold,paths,margin){
    const foe=obs.enemies.find(q=>q.id===hold.combo.target&&q.visible!==false&&q.active);
    if(!foe||!obs.bank?.length||!obs.lineOfFire?.secondaryClear||!this.planner.secondaryAllocator||
       !obs.secondaryRangeKnown||distance(obs.own,foe)>obs.secondaryRangeKm)return null;
    const evaluate=passageValue(obs,this,fieldRoutes.get(this.map));
    const compare=(v,b)=>!v.collision&&!v.newTerrainCollision&&!v.shipCollision&&!v.torpedoRisk&&
      !v.marginConflict&&!v.nearTorpedo&&v.minClear>=margin&&v.freedom==='free'&&
      v.flightExposure<=b.flightExposure&&
      (evaluate||v.maxDualRun<=b.maxDualRun&&v.armedOverlap<=b.armedOverlap&&v.bbExposure<=b.bbExposure&&
        v.rangedExposure<=b.rangedExposure&&v.peakCloseAngle<=Math.max(cruiser(obs)?30:40,b.peakCloseAngle))&&
      v.terminalSpeed>Math.abs(b.terminalSpeed)&&v.terminalSpeed>0;
    const moving=paths.filter(p=>p.combo.gear>0&&compare(p,hold));
    if(!moving.length)return null;
    const sample=(v,delay)=>{
      const x=this.navigationRollout(obs,v.combo,waypoint,passPoint,true,null,null,{points:[],delay});
      const gun=batteryWindow(obs,this.model,foe,x.points.map(p=>[p.x,p.n,p.h]));
      if(!gun)return null;
      let secondary=0;
      for(let i=8;i<x.points.length;i+=8){
        const p=x.points[i],h=foe.h*Math.PI/180,run=(foe.speed||0)*K*i*.5;
        const e={...foe,x:foe.x+run*Math.sin(h),n:foe.n+run*Math.cos(h)};
        if(distance(p,e)>obs.secondaryRangeKm)continue;
        const w=this.planner.secondaryAllocator(p,[e],e.id,[],obs.lineOfFire.secondaryClear);
        for(const a of w.allocations)secondary+=a.fraction;
      }
      return {x,gun,secondary,passage:evaluate?.(x)};
    };
    const base=sample(hold,0),lag=Math.max(obs.controlLag||0,.5);
    if(!base)return null;
    const improves=(a,b)=>{
      if(!a||!b||!compare(a.x,b.x)||!retainsWindow(b.gun,a.gun))return false;
      if(!evaluate)return a.secondary>=b.secondary&&a.secondary>0&&a.x.exposedSeconds<=b.x.exposedSeconds;
      const p=a.passage,q=b.passage;
      return p&&q&&p.fire>0&&p.fire>=q.fire&&p.value>q.value&&p.risk<=q.risk&&p.peak<=q.peak&&
        p.reserve<=q.reserve&&p.light<=q.light;
    };
    let late,best=null;
    for(const v of moving.slice(0,evaluate?10:3)){
      const trial=sample(v,0);
      if(!improves(trial,base))continue;
      late??=sample(hold,lag);
      const delayed=sample(v,lag);
      if(!improves(delayed,late))continue;
      if(!evaluate)return v;
      const gain=Math.min(trial.passage.value-base.passage.value,delayed.passage.value-late.passage.value);
      if(!best||gain>best.passage.gain)best={...v,passage:{gain,
        before:base.passage.risk,after:trial.passage.risk,late:delayed.passage.risk}};
    }
    return best;
  }
  selectDestination(obs){
    const sectors=this.map.searchWaypoints||[];
    for(let i=0;i<sectors.length;i++)if(distance(obs.own,sectors[i])<=5.5&&segmentClear(obs.own,sectors[i],this.map,0))
      this.sectorObservedAt.set(i,obs.now);
    const visible=obs.enemies.filter(e=>e.active&&e.visible!==false);
    const local=visible.filter(e=>distance(obs.own,e)<=(obs.mainRangeKm||16));
    const previousOpponentRemoved=obs.enemies.some(e=>e.id===obs.commitment?.target&&!e.active);
    if(local.length||previousOpponentRemoved)this.openingLineComplete=true;
    for(const e of visible){this.searchedContacts.delete(e.id);this.contactSearchDestinations.delete(e.id);}
    for(const e of obs.enemies.filter(e=>e.active&&e.visible===false)){
      const age=Math.min(30,e.lastSeenAge||0),a=e.h*Math.PI/180,travel=(e.lastSpeed||0)*.0026854*age;
      const projected={x:e.x+Math.sin(a)*travel,n:e.n+Math.cos(a)*travel};
      const searchedPoint=this.contactSearchDestinations.get(e.id)||obs.searchFixes?.get(e.id)||projected;
      if((e.lastSeenAge||0)>10&&distance(obs.own,searchedPoint)<1.5)this.searchedContacts.set(e.id,obs.now);
    }
    const known=obs.enemies.filter(e=>e.active&&(e.visible!==false||!this.searchedContacts.has(e.id)));
    // A distant spot on another flank is still a threat observation. Keep
    // the unvisited departure line until a local engagement becomes possible.
    if(!this.openingLineComplete&&visible.length&&!local.length&&sectors.length&&!this.sectorObservedAt.has(0))
      return {point:clone(sectors[0]),goal:'approach_opening_contact_line',sourceTarget:null};
    const candidates=local.length?local:known;
    const focus=candidates.find(e=>e.id===obs.commitment?.target)||
      (local.length?local:visible).sort((a,b)=>distance(obs.own,a)-distance(obs.own,b))[0]||known[0];
    if(focus){
      const age=focus.visible===false?Math.min(30,focus.lastSeenAge||0):0;
      const travel=(focus.lastSpeed||0)*.0026854*age,a=focus.h*Math.PI/180;
      const fix=focus.visible===false&&obs.searchFixes?.get(focus.id);
      return {point:fix?{x:fix.x,n:fix.n}:{x:focus.x+Math.sin(a)*travel,n:focus.n+Math.cos(a)*travel},
        goal:focus.visible===false?'search_last_observed_area':'approach_observed_engagement',sourceTarget:focus.id};
    }
    const points=this.map.searchWaypoints||[];
    if(!points.length)return {point:{x:0,n:0},goal:'search_map_center',sourceTarget:null};
    // The map supplies an opening contact line. Nearest-unsearched-sector
    // selection is for later transfers, not a reason to sail into the rear at
    // spawn merely because a rear search point is physically closer.
    if(!this.openingLineComplete){
      if(!this.sectorObservedAt.has(0))return {point:clone(points[0]),goal:'approach_opening_contact_line',sourceTarget:null};
      this.openingLineComplete=true;
    }
    if(distance(obs.own,points[this.searchIndex%points.length])<1.4&&
      this.completedVisits.at(-1)?.index!==this.searchIndex%points.length){
      this.completedVisits.push({index:this.searchIndex%points.length,at:obs.now});
    }
    const ranked=points.map((point,index)=>({point,index,lastSeen:this.sectorObservedAt.get(index)}));
    ranked.sort((a,b)=>Number(a.lastSeen!==undefined)-Number(b.lastSeen!==undefined)||
      (a.lastSeen===undefined?a.index-b.index:a.lastSeen-b.lastSeen)||a.index-b.index);
    this.searchIndex=ranked[0].index;
    return {point:clone(points[this.searchIndex%points.length]),goal:'search_next_public_sector',sourceTarget:null};
  }
  retainMobility(obs,decision,waypoint){
    const contacts=obs.destroyerScreen;
    if(!contacts?.length){this.screenLeg=null;return;}
    const c=decision.combo,report=decision.strategy.torpedoMobility={contacts,originalGear:c.gear};
    if(interruptsManeuver(obs)){
      report.reason='observed_tracks_take_precedence';return;
    }
    if(obs.grounded||obs.own.obstructed||obs.executionFeedback?.collision||obs.executionFeedback?.ownConstraint?.collision||
       this.clearanceRecovery||this.shoreRelease.active.length||Number.isInteger(c.releaseRudder)){
      report.reason='contact_or_clearance_recovery';return;
    }
    const base=this.navigationRollout(obs,c,waypoint);
    const turning=Math.abs(signed(base.terminalHeading-obs.own.h))>=7;
    if(obs.followingBattery&&c.gear>=2&&!base.collision&&!base.torpedoRisk&&!base.nearTorpedo&&
       !base.maxDualRun&&!base.marginConflict&&base.terminalSpeed>=this.model.motion.propulsion.max_forward*.4){
      report.reason='powered_approach_to_following_battery';
      report.following=obs.followingBattery;
      return;
    }
    // Keep way rather than accelerate blindly out of a productive stern
    // chase. An unseen destroyer still requires the normal mobile gear.
    if(c.gear>=2&&!base.collision&&!base.torpedoRisk&&!base.nearTorpedo&&
       base.terminalSpeed>=this.model.motion.propulsion.max_forward*.43&&
       contacts.every(r=>r.openingStern&&(r.departing||r.ageSeconds>0&&c.gear>=3)&&
         obs.enemies.some(e=>e.id===r.id&&distance(base.terminalPosition,e)>=r.rangeKm))){
      report.reason='opening_on_a_powered_stern_course';return;
    }
    // Do not replace an effective turn, or a multi-leg route with an arbitrary straight course.
    if(c.gear>=3&&(turning||c.mode==='route'||c.mode==='escape')){
      report.reason='already_manoeuvring';return;
    }
    const last=this.screenLeg;
    if(!last||obs.now>=last.until){
      const sign=last?-last.sign:(c.side||1);
      // Deterministic, replayable legs. Avoid a new heading on every planning tick.
      const span=12+Math.floor(obs.now)%7;
      this.screenLeg={sign,heading:wrap(obs.own.h+sign*(9+span%5)),until:obs.now+span};
    }
    const candidates=[];
    const check=combo=>{
      if(this.intentMemory.blocked(intentApi.comboKey(combo),obs.now))return;
      const p=this.navigationRollout(obs,combo,waypoint);
      if(p.collision||p.newTerrainCollision||p.torpedoRisk||p.freedom==='pinned'||
          p.minClear<(fieldRoutes.get(this.map)?.manoeuvreKm??.6)||
          p.maxDualRun>base.maxDualRun||p.bbExposure>base.bbExposure+.15||
          p.remaining>base.remaining+.35)return;
      candidates.push(p);
    };
    for(const gear of [4,3]){
      if(!turning&&!c.reloadHull&&['track','heading'].includes(c.mode)){
        const heading=this.screenLeg.heading;
        if(Math.abs(signed(heading-obs.own.h))<=15)check({target:c.target,side:c.side,mode:'heading',heading,gear});
      }
      if(c.gear<3)check({...c,gear});
    }
    if(!candidates.length){report.reason='no_safe_improvement';return;}
    const chosen=candidates[0];
    decision.combo=chosen.combo;
    Object.assign(report,{reason:'keep_way_near_destroyer',selectedGear:chosen.combo.gear,
      heading:chosen.combo.heading??null,legUntil:this.screenLeg.until,minClearanceKm:chosen.minClear});
  }
  watchSector(obs,decision,destination,waypoint){
    const remembered=obs.enemies.find(e=>e.active&&e.id===destination.sourceTarget&&e.visible===false&&
      !this.searchedContacts.has(e.id)&&distance(obs.own,e)>.25);
    // Faroe: a few seconds of lost spotting pointed the camera at a rear
    // detour and back again. A waypoint belongs to navigation. Keep the last
    // useful sector through a brief gap, without retaining a lock or a ship.
    const last=this.lastContactSector;
    if(!remembered&&last&&obs.now>=last.at&&obs.now-last.at<=12){
      this.transitView=null;
      decision.strategy.watchBearing={heading:last.heading,source:'recent_sector',
        contactId:null,uncertaintyKm:null,ageSeconds:obs.now-last.at};
      return;
    }
    const opening=this.openingFirePosition;
    if(!remembered&&!decision.combo.target&&destination.goal==='move_to_clear_firing_position'&&
       opening?.target===destination.sourceTarget&&opening?.projectedClear&&Number.isFinite(opening.openingBearing)&&
       !decision.strategy.urgentContact&&!interruptsManeuver(obs)&&
       obs.enemies.some(e=>e.visible!==false&&e.active&&e.id===opening.target)){
      // Orient to the future opening, never to a map waypoint behind the
      // ship. No contact, target lock or release is granted by a bearing.
      const previous=this.transitView;
      const elapsed=obs.now-previous?.at;
      const heading=previous?.opening===opening.target&&elapsed>=0&&elapsed<=1.5?
        wrap(previous.heading+clamp(signed(opening.openingBearing-previous.heading),-10*elapsed,10*elapsed)):
        opening.openingBearing;
      this.transitView={at:obs.now,heading,opening:opening.target};
      decision.strategy.watchBearing={heading,source:'opening_sector',contactId:null,
        uncertaintyKm:null,ageSeconds:0,arrivalSeconds:opening.arrivalSeconds};
      return;
    }
    const point=remembered||destination.point||waypoint;
    if(!point||!(distance(obs.own,point)>.05))return;
    let heading=bearing(obs.own,point);
    const transit=!remembered&&this.hasMadeWay;
    const flank=decision.combo.side;
    // A navigation detour can put the destination across the bow. Keep
    // the selected flank in view while the hull turns through the detour.
    if(transit&&[-1,1].includes(flank)&&Number.isFinite(decision.combo.heading)){
      const relative=flank*signed(heading-obs.own.h);
      const previous=this.transitView;
      const elapsed=obs.now-previous?.at;
      const continuous=previous?.flank===flank&&elapsed>=0&&elapsed<=1.5;
      // A point behind the ship has no reliable forward-side preference.
      // Rate-limit only the relative offset. Hull yaw is applied in full.
      const desired=Math.abs(relative)>90?(continuous?previous.angle:35):clamp(relative,35,75);
      const maxChange=10*elapsed;
      const angle=continuous?previous.angle+clamp(desired-previous.angle,-maxChange,maxChange):desired;
      this.transitView={at:obs.now,flank,angle};
      heading=wrap(obs.own.h+flank*angle);
    }else{
      this.transitView=null;
      if(transit&&Math.abs(signed(heading-obs.own.h))>90)heading=wrap(obs.own.h);
    }
    const rel=signed(heading-obs.own.h);
    const uncertainty=remembered?.uncertainty||0;
    // Memory uncertainty grows without bound. Widen the deadband near bow/stern,
    // but never freeze the side for the rest of the search.
    const deadband=3+9*Math.min(1,uncertainty/distance(obs.own,point));
    if(remembered&&axis(rel)>deadband)
      decision.combo.side=rel<0?-1:1;
    if(remembered)this.lastContactSector={heading,at:obs.now};
    decision.strategy.watchBearing={heading,source:remembered?'last_seen':transit?'approach_sector':'route',
      contactId:remembered?.id??null,uncertaintyKm:uncertainty,ageSeconds:remembered?.lastSeenAge??null};
  }
  decide(obs){
    this.planCount++;
    this.contactHealth.update(obs.now,obs.enemies);
    // WP7: consume the local layer's verdict on the previous intent.
    if(obs.intentFeedback&&Number.isFinite(obs.now))
      this.intentMemory.observe(obs.intentFeedback,obs.now,this.lastStrategyMode==='strategic_transit');
    if(this.ballistic===undefined)this.ballistic=loadBallisticLine(this.map?.mapName,undefined,this.map,this.model.mainAmmoId,this.model.ownParameterId,this.model.installedHull);
    obs=bindTorpedoCourse(obs,this.planner);
    obs=bindSalvos(reviewIncoming(obs,this.ballistic,this.planner));
    this.dischargeMemory=dischargeMemory(obs,this.dischargeMemory);
    if(this.dischargeMemory?.rows.size)obs={...obs,dischargeMemory:this.dischargeMemory};
    this.evasionFireReview=evasionFireReview(obs,this.map,this.model);
    this.waveComparison=null;
    const trends=this.reviewBattleshipTrend(obs);
    const byId=new Map(trends.map(t=>[t.id,t]));
    obs={...obs,enemies:obs.enemies.map(e=>byId.has(e.id)?{...e,battleshipTrend:byId.get(e.id)}:e)};
    const steeringSpeed=this.model.motion.propulsion.max_forward*.25;
    if(this.departureEstablished===null)this.departureEstablished=Math.abs(obs.own.speed)>=steeringSpeed;
    this.hasMadeWay ||= obs.applied.gear!==0 || Math.abs(obs.own.speed)>=.5 || Math.abs(obs.own.hudSpeed??0)>=.5;
    // An unanswered opening order is an execution problem. A different route
    // cannot cause a neutral telegraph to acknowledge the first forward step.
    obs={...obs,awaitingDeparture:!this.hasMadeWay&&!obs.own.obstructed&&!obs.grounded&&
      !obs.executionFeedback?.collision&&!obs.executionFeedback?.ownConstraint?.collision};
    if(!this.departureEstablished&&obs.applied.gear===4&&obs.own.speed>=steeringSpeed&&obs.commitment){
      const c=obs.commitment,target=obs.enemies.find(e=>e.id===c.target&&e.active&&e.visible!==false);
      const desired=c.mode==='track'&&target?wrap(bearing(obs.own,target)-c.side*c.angle):c.heading;
      if(Number.isFinite(desired)&&Math.abs(signed(desired-obs.own.h))<=10)this.departureEstablished=true;
    }
    if(obs.battleStatus==='victory'||obs.battleStatus==='defeat'){const done={
      combo:{target:null,side:obs.commitment?.side||1,mode:'heading',heading:obs.own.h,gear:0},
      strategy:{mode:'battle_complete',phase:'complete',goal:obs.battleStatus,terminalEvidence:obs.battleStatus},
      execute:false,weaponReleaseAuthorized:false};this.attachIntent(obs,done);return done;}
    if(this.model.combatProfile?.solver==='open_water_gunnery'){
      const {OpenWaterGunnery}=require('./open_water_gunnery');
      this.gunboat??=new OpenWaterGunnery();
      const router=fieldRoutes.get(this.map),field=router?.field;
      const line=createLineOfFire(field,this.map.obstacles||[],this.ballistic);
      const fallback=obs.offlineTransitGoal?{goal:'approach_test_destination',point:obs.offlineTransitGoal}:
        this.selectDestination(obs);
      return this.gunboat.decide(this,{...obs,lineOfFire:line},{
        field,line,fallback,predict:targetPredictor,
        waterLine:(a,b)=>torpedoWaterPath(field??this.oceanTorpedoField,a,b)==='water',
        buffer:router?.trackingKm??.22,
        straight:(a,b)=>segmentClear(a,b,this.map,router?.margin??.55),
        clearance:p=>clearance(p,this.map),
        route:q=>routeTo(obs.own,q,this.map),
      });
    }
    const missingOwner=obs.enemies.find(e=>e.id===obs.commitment?.target&&e.visible===false);
    if(missingOwner&&(missingOwner.lastSeenAge||0)>15&&obs.enemies.some(e=>e.active&&e.visible!==false))
      obs={...obs,commitment:{...obs.commitment,target:null}};
    const parking=obs.terminalDestination?.arrival==='stop' && !obs.terminalThreat;
    if(obs.combatProfile?.solver==='secondary_surface'){
      const search=this.contactSearch??=new ContactSearch();
      const searchFixes=search.update(obs,fieldRoutes.get(this.map)?.field);
      obs={...obs,searchFixes,searchAreas:search.areas};
    }
    const fallback=parking?{point:obs.terminalDestination,goal:'park_at_strategic_destination',sourceTarget:null}:
      obs.offlineTransitGoal?{point:obs.offlineTransitGoal,goal:'approach_test_destination',sourceTarget:null}:this.selectDestination(obs);
    if(!this.line&&obs.lineLayout)this.line=new EngagementLine(obs.lineLayout,this.map);
    if(this.line)this.line.waterKm=globalThis.__WP14_NO_WATER_PROGRESS||!fieldRoutes.has(this.map)?null:  // switch: SIM A/B only
      (a,b)=>fieldRoutes.get(this.map)?.costToGo(a,b)?.km;
    const lineField=fieldRoutes.get(this.map)?.field||null;
    const lineOfFire=globalThis.__WP14_CIRCLE_LINE_OF_FIRE||(!lineField&&!this.ballistic)?null:  // switch: SIM A/B only
      createLineOfFire(lineField,this.map.obstacles||[],this.ballistic);
    const routeSamples=[obs.own],routeControls={...obs.applied};
    // Continue the committed manoeuvre, not the instantaneous rudder pulse.
    const plan=obs.commitment;
    const routePlan=plan&&['track','heading','escape'].includes(plan.mode)&&
      (plan.mode==='track'?obs.enemies.some(e=>e.id===plan.target&&e.visible!==false&&e.active):Number.isFinite(plan.heading))?
      plan:{mode:'heading',heading:obs.own.h,gear:obs.applied?.gear??0};
    const projected=this.firingLineReview.motionInputs(obs.now,obs.enemies);
    const predict=e=>fireForecast(projected.get(e.id)||e);
    const fullAtReload=new Set();
    const readiness=e=>{
      if(!lineOfFire||!this.planner.mainAccess||!obs.bank?.length)return null;
      const access=this.planner.mainAccess(obs,e),eta=access.mainFirstReadySeconds;
      if(access.mainBarrelFraction===1)fullAtReload.add(e.id);
      if(!Number.isFinite(eta)||eta>60)return null;
      const wait=Math.max(eta,obs.trainedTarget===e.id?0:ACQUIRE_SECONDS);
      const ticks=Math.ceil(wait*2);
      while(routeSamples.length<=ticks){
        const last=routeSamples.at(-1);
        routeSamples.push(last.obstructed?last:this.planner.advance(last,routeControls,obs.enemies,routePlan,
          .5,this.planner.motion,obs.now+(routeSamples.length-1)*.5));
      }
      return {wait:ticks/2,origin:routeSamples[ticks]};
    };
    if(lineOfFire?.mountArc)obs={...obs,mainMounts:this.model.mounts};
    this.firingLineReview.update(obs.now,obs.own,obs.enemies,lineOfFire,obs.mainRangeKm,predict,readiness,obs);
    const lineReview=this.firingLineReview.current;
    // Do not use the current engine order to reject a different route.
    // Only reconsider predicted occlusions during a close split approach.
    const nearbyBB=obs.enemies.filter(e=>e.active&&e.visible!==false&&distance(obs.own,e)<=10&&
      (e.kind||e.profile?.binding?.kind)==='Battleship');
    for(const enemy of nearbyBB){
      const row=lineReview.get(enemy.id);
      if(!row?.blocked||!(row.readySeconds>0)||
         !nearbyBB.some(other=>signed(bearing(obs.own,enemy)-obs.own.h)*signed(bearing(obs.own,other)-obs.own.h)<0&&
           axis(bearing(obs.own,enemy)-bearing(obs.own,other))>=45))continue;
      const side=Math.sign(signed(bearing(obs.own,enemy)-obs.own.h))||1;
      const combo={target:enemy.id,side,mode:'track',angle:this.planner.salvoPostures?.bow??38,gear:0};
      let stopped=clone(obs.own);
      const applied=clone(obs.applied);
      for(let t=0;t<row.readySeconds;t+=.5)
        stopped=this.planner.advance(stopped,applied,obs.enemies,combo,.5,this.planner.motion,obs.now+t);
      const alternative=new FiringLineReview();
      alternative.update(obs.now,obs.own,[enemy],lineOfFire,obs.mainRangeKm,predict,
        ()=>({wait:row.readySeconds,origin:stopped}),obs);
      const candidate=alternative.current.get(enemy.id);
      if(candidate?.pClear>=.8&&!candidate.blocked){
        lineReview.set(enemy.id,{...candidate,requiredCourse:combo,originalClear:row.pClear});
      }
    }
    // While still far from the next decision point a full rudder pulse is
    // not a durable course. Compare against a neutralised continuation.
    // Keep the evidence local to this frame: no remembered blocked status.
    if(lineOfFire?.arc){
      const neutral=[obs.own],controls={...obs.applied};
      const coast={mode:'heading',heading:obs.own.h,gear:obs.applied.gear};
      for(const row of lineReview.values()){
        if(row.blocked||row.requiredCourse||!(row.readySeconds>=6))continue;
        const ticks=Math.ceil(row.readySeconds*2);
        while(neutral.length<=ticks){
          const last=neutral.at(-1);
          neutral.push(last.obstructed?last:this.planner.advance(last,controls,obs.enemies,coast,
            .5,this.planner.motion,obs.now+(neutral.length-1)*.5));
        }
        const alt=lineOfFire.arc(neutral[ticks],row.point,row.endM);
        row.courseUncertain=alt?.clear===false;
      }
    }
    if(obs.combatProfile?.solver==='secondary_surface'&&this.ballistic?.incoming){
      for(const e of nearbyBB){
        if(!e.incomingBlocked)continue;
        const row=lineReview.get(e.id);
        if(row?.blocked!==false)continue;
        const held=this.line?.lastSubject===e.id&&this.line?.lastFiringSubject===e.id;
        if(opensOnReload(row,e,routeSamples[row.readySeconds*2],predict(e),this.ballistic.incoming,held))
          row.opensOnReload=true;
      }
    }
    const blockedFireIds=new Set([...lineReview.values()].filter(row=>row.blocked).map(row=>row.target));
    obs={...obs,lineOfFire,lineReview,blockedFireIds,fullAtReload,destroyerScreen:destroyerScreen(obs),lastSeenBattleships:waterTracks(obs,fieldRoutes.get(this.map)?.field)};
    if((obs.evasionCommitted||obs.torpedoCourse?.blocking)&&obs.combatProfile?.solver==='secondary_surface'){
      // A 16-second exchange can include a battery outside the near-beam
      // search. Cover precisely its envelope without turning a distant
      // hypothetical track into a general interruption of navigation.
      const tracks=waterTracks(obs,fieldRoutes.get(this.map)?.field,cruiser(obs)?CRUISER_REVIEW_KM:16);
      const lastSeenBattleships=[...obs.lastSeenBattleships,...tracks.filter(q=>
        !obs.lastSeenBattleships.some(e=>e.id===q.id))];
      this.waveComparison=waveComparison({...obs,lastSeenBattleships},this.map,this.model,this.planner.torpedoHull);
    }
    obs.followingBattery=followingBattery(obs,this.model);
    if(this.line)obs={...obs,contactAssessments:this.planner.assessContacts({...obs,obstacles:this.map.obstacles||[]})};
    if(this.openingFlank&&!this.openingFlank.completed&&distance(obs.own,this.openingFlank.point)<1.5){
      const stage=this.openingFlank;
      const next=nextApproach(obs,this,fieldRoutes.get(this.map),stage)||
        coveredContinuation(obs,this,fieldRoutes.get(this.map),stage)||
        (stage.kind==='formation_entry'&&!this.line.seen.size&&!obs.enemies.some(e=>e.active)&&
         !interruptsManeuver(obs)&&!obs.terminalDestination&&!obs.terminalThreat&&
         fieldRoutes.get(this.map)?.segment(obs.own,stage.resume.point,fieldRoutes.get(this.map).margin)?
          stage.resume:null)||
        (stage.kind==='covered_passage'&&!this.line.seen.size&&!obs.enemies.some(e=>e.active)&&
         !interruptsManeuver(obs)&&!obs.terminalDestination&&!obs.terminalThreat?
          {...stage,point:stage.end,kind:'covered_exit'}:null);
      if(next){
        this.openingFlank=next;
        this.line.approaches.set(next.lane,next.point);
      }else{
        stage.completed=true;
        this.line.approaches.delete(stage.lane);
      }
    }
    const line=parking?null:this.line?.review({...obs,previousStrategyMode:this.lastStrategyMode,previousWaypoint:this.lastWaypoint},this.searchedContacts,(own,anchor,index)=>{
      const firingPosition=this.flankApproach(own,anchor,index,obs);
      if(firingPosition)return firingPosition;
      const candidates=[anchor,...(this.map.searchWaypoints||[]).filter(p=>this.line.index(p)===index)
        .sort((a,b)=>Number(this.line.reachedFront(b,anchor))-Number(this.line.reachedFront(a,anchor))||distance(a,anchor)-distance(b,anchor))];
      for(const point of candidates){
        if(clearance(point,this.map)<1.2)continue;
        const route=routeTo(own,point,this.map);
        if(route.reachable&&!route.clearanceRecovery)return route.points.at(-1)||point;
      }
      return anchor;
    },(own,goal,index,previous,searching)=>{
      const options=(this.map.searchWaypoints||[]).filter(p=>this.line.index(p)===index&&distance(own,p)>1.5&&
        distance(goal,p)>1.&&(!previous||distance(previous,p)>1.));
      if(searching){
        const router=fieldRoutes.get(this.map);
        return router.searchDetour(own,goal,options,this.model.motion.turning_radius_km);
      }
      options.sort((a,b)=>distance(a,goal)+distance(a,own)-distance(b,goal)-distance(b,own));
      return options.find(p=>segmentClear(own,p,this.map,1.2))||options.find(p=>routeTo(own,p,this.map).reachable)||null;
    });
    let destination=line?.destination||fallback;
    const subject=obs.enemies.find(e=>e.id===line?.blockedApproach&&e.active&&e.visible!==false);
    if(subject&&lineOfFire&&!line.courseSubject&&!line.homeDefense?.returning){
      const router=fieldRoutes.get(this.map),last=this.openingFirePosition;
      const usable=last?.target===subject.id&&distance(obs.own,last.point)>.20&&router&&
        (last.path==='water_route'?router.route(obs.own,last.point).reachable:router.segment(obs.own,last.point))&&
        distance(last.point,subject)>=5&&distance(last.point,subject)<=obs.secondaryRangeKm&&lineOfFire?.mainClear(last.point,subject);
      const candidate=firingPosition(obs.own,subject,router,lineOfFire,obs.secondaryRangeKm,
        {model:this.model,previous:usable?last:null,forecast:predict(subject)});
      this.openingFirePosition=candidate?{...candidate,target:subject.id}:null;
      if(candidate)destination={point:candidate.point,goal:'move_to_clear_firing_position',sourceTarget:subject.id};
    }else this.openingFirePosition=null;
    const route=routeTo(obs.own,destination.point,this.map);
    if((destination.goal==='search_last_observed_area'||destination.goal==='search_current_line')&&route.reachable&&!route.clearanceRecovery&&route.points.length)
      this.contactSearchDestinations.set(destination.sourceTarget,clone(route.points.at(-1)));
    // When a complete route cannot be found, rank checked short maneuvers
    // toward the objective. The current position is not a travel destination.
    const waypoint=route.points[0]||destination.point;
    // One calibrated line-of-fire model for this observation, shared with the tactical rollouts (§36).
    // Without a bound field the circle proxy stays exactly as it was (no calibrated evidence to add).
    const water=fieldRoutes.get(this.map);
    const enriched={...obs,engagementLine:line,lineOfFire,navigationObjective:waypoint,navigationHeading:route.reachable?bearing(obs.own,waypoint):obs.own.h,
      mapBounds:{xmin:-this.map.widthKm/2,xmax:this.map.widthKm/2,nmin:-this.map.heightKm/2,nmax:this.map.heightKm/2},
      obstacles:this.map.obstacles||[],bounds:Math.min(this.map.widthKm,this.map.heightKm)/2,
      // Water-route distance (km) on the terrain field; the planner uses it as an approach score, not a route.
      // Same exact terrain field and manoeuvre clearance as protectNavigation (user rule 12-09: freedom of motion
      // first; the tactical choice must already satisfy the terrain so the guard no longer has to override it).
      waterGap:lineField?(e=>lineField.at(e.x,e.n)):null,
      sweptExit:!!water,
      trackingKm:water?.trackingKm,
      pixelSweep:water?.field?.pixelSweep?.bind(water.field),
      terrainGap:water?(p=>hullClearance(water.field,p)):null,
      manoeuvreKm:fieldRoutes.get(this.map)?.manoeuvreKm||.34,
      approachCostToGo:fieldRoutes.has(this.map)?(p,goal)=>fieldRoutes.get(this.map).costToGo(p,goal):null,
      openingDeparture:{active:!this.departureEstablished,steeringSpeedKnots:steeringSpeed,
        basis:'initial maneuver authority, completed once full gear and moving engagement posture are observed'},
      departurePathCheck:combo=>{
        const path=this.navigationRollout(obs,combo,waypoint);
        return {allowed:route.reachable&&path.minClear>=(fieldRoutes.get(this.map)?.manoeuvreKm??.45)&&path.collision===0&&path.torpedoRisk===0&&path.bbExposure===0,
          routeReachable:route.reachable,minClearanceKm:path.minClear,collisionSeconds:path.collision,
          observedTorpedoRisk:path.torpedoRisk,battleshipBroadsideExposure:path.bbExposure,
          forecastSeconds:16,expectedTravelKm:distance(obs.own,path.terminalPosition),
          expectedSpeedKnots:path.terminalSpeed,expectedHeadingDegrees:path.terminalHeading};
      }};
    enriched.previousLeg=sequence.remaining(this.engagementPlan,enriched);
    enriched.screenedApproach=openingOutlet(enriched,this,this.openingFlank);
    if(!enriched.screenedApproach&&this.openingFlank?.kind==='firing_approach'&&!this.openingFlank.completed&&
       this.line?.current===this.openingFlank.lane)enriched.screenedApproach=this.openingFlank;
    const decision=this.planner.decide(enriched);
    decision.strategy.currentLineReview=[...lineReview.values()];
    if(lineOfFire?.secondaryClear?.mask){
      decision.strategy.secondaryAccess={source:'secondary_projectile_arc',
        ship:this.model.ownParameterId,clear:obs.enemies.filter(e=>e.visible!==false&&e.active&&
          distance(obs.own,e)<=obs.secondaryRangeKm&&lineOfFire.secondaryClear(obs.own,e)).map(e=>e.id)};
    }
    if(obs.secondaryInstruction){
      // Use the same terrain model as current secondary allocation. The
      // possible bonus range is only for a pre-activation contact check.
      const info=obs.secondaryInstruction;
      decision.strategy.combatInstruction=info;
      const opportunities=obs.secondaryRangeKnown&&lineOfFire?.secondaryClear?
        obs.enemies.filter(e=>e.active&&e.visible===true&&distance(obs.own,e)<=info.prospectiveRangeKm&&
          lineOfFire.secondaryClear(obs.own,e)).map(e=>secondaryOpportunity(obs,e)):[];
      decision.strategy.secondaryClearIds=opportunities.map(r=>r.id);
      decision.strategy.secondaryBoostContacts=opportunities;
    }
    decision.strategy.visibilityModel=this.ballistic&&lineOfFire?.arc?
      {source:'shell_arc_terrain_boxes',space:this.ballistic.space}:
      {source:lineField&&lineOfFire?'terrain_field':'circle_proxy',degraded:true};
    decision.strategy.battleshipTrends=trends;
    if(obs.incomingReview)decision.strategy.incomingReview=obs.incomingReview;
    if(obs.salvoObservation)decision.strategy.salvoObservation=obs.salvoReview?
      {state:'observed',...obs.salvoReview}:{state:obs.salvoObservation.state,reason:obs.salvoObservation.reason};
    const originalCombo=clone(decision.combo);
    const visible=obs.enemies.filter(e=>e.active&&e.visible!==false);
    const permitted=decision.strategy.engagementLine?.allowedTargetIds||line?.fireCandidates;
    const shot=obs.executionFeedback?.mainShot;
    const reload=Math.max(0,...obs.bank.filter(b=>b.available!==false).map(b=>b.reloadSeconds||27));
    const shotTarget=visible.find(e=>!blockedFireIds.has(e.id)&&e.id===shot?.target&&e.id===decision.combo.target&&
      (!permitted||permitted.includes(e.id))&&distance(obs.own,e)<=(obs.mainRangeKm||16));
    const recentlyEngaging=!!shotTarget&&Number.isFinite(shot.at)&&obs.now>=shot.at&&obs.now-shot.at<=reload+this.planner.dt;
    const openContact=recentlyEngaging||visible.some(e=>(!permitted||permitted.includes(e.id))&&distance(obs.own,e)<=(obs.mainRangeKm||16)&&
      (lineOfFire?!blockedFireIds.has(e.id):segmentClear(obs.own,e,this.map,0)));
    // Live battle 8 (22005-22033 s): two battleships at 6-7 km behind an island handed the hull to the route,
    // which pointed the bow at them; once in sight the tactical layer turned straight back. A visible permitted
    // contact this close keeps the tactical program, which now carries terrain freedom and water-route progress.
    // Island SIM 12-09 (39 scenes): handing a blocked close contact to the tactical layer cut clear-line time
    // 3982->3249 s; it turned away from the channel the route threads (ICE_ISLANDS-2: 142.5->2.5 s). The route
    // keeps transit, which now carries the same terminal-freedom coupling. Kept as an opt-in A/B only.
    const closeBlocked=!!globalThis.__WP14_CLOSE_BLOCKED_TACTICS&&fieldRoutes.has(this.map)&&  // switch: SIM A/B only
      visible.some(e=>(!permitted||permitted.includes(e.id))&&distance(obs.own,e)<=CLOSE_BLOCKED_KM);
    const unresolvedNear=obs.enemies.some(e=>e.active&&e.visible===false&&!this.searchedContacts.has(e.id)&&
      (e.lastSeenAge||0)<45&&distance(obs.own,e)<14);
    const freshTacticalEvidence=visible.length>0||unresolvedNear||interruptsManeuver(obs);
    const protectedTactical=freshTacticalEvidence&&['survival_first','control_uncertain_contact','emergency_evade','emergency_small_craft'].includes(decision.strategy.mode);
    const noForecastFire=decision.forecast&&decision.forecast.firstUseful===null&&
      !(decision.forecast.secondaryRawSeconds>0);
    // A long-horizon trajectory may lose its firing opportunity later. It
    // cannot by itself cancel an existing clear engagement or a recent salvo.
    // Explicit current terrain blockage and the progress monitor still replan.
    const clearDetour=destination.goal==='move_to_clear_firing_position'&&!protectedTactical&&
      !unresolvedNearby(obs)&&!decision.combo.target&&!decision.strategy.crossfireCourse?.controlled&&
      !decision.strategy.urgentContact&&route.reachable&&enriched.departurePathCheck({
        mode:'heading',heading:enriched.navigationHeading,gear:4,side:decision.combo.side,target:null
      }).allowed;
    const routeReposition=!!line&&route.reachable&&(noForecastFire||clearDetour)&&!openContact&&
      !closeBlocked&&!decision.strategy.urgentContact;
    const reposition=(!!line?.progress?.recovery||routeReposition)&&!decision.strategy.urgentContact;
    // Live 2026-12-09: with a permitted target 14 km inside main range and a clear line, the planner's
    // transit phase (no salvo yet) still handed the hull to the route, which turned the target onto the
    // stern. The target decides posture: a shootable, clear, in-range opponent keeps the tactical
    // program; only progress recovery (stall) may still reposition.
    const returningHome=line?.homeDefense?.returning===true;
    const closePressure=visible.some(e=>distance(obs.own,e)<6||
      (e.kind||e.profile?.binding?.kind)==='Battleship'&&
      (cruiser(obs)?distance(obs.own,e)<=Math.min(CRUISER_REVIEW_KM,e.profile.range)&&incomingLine(obs,e,obs.own):
       distance(obs.own,e)<12&&(e.incomingReviewed?incomingLine(obs,e,obs.own):lineOfFire?lineOfFire.mainClear(e,obs.own):segmentClear(e,obs.own,this.map,0))));
    const returnNow=returningHome&&route.reachable&&!protectedTactical&&!decision.strategy.urgentContact&&
      !closePressure&&!line.finishingTarget;
    const transit=returnNow||routeReposition||
      (reposition||!openContact&&!closeBlocked||line?.fireWhileTransiting&&route.reachable&&
        !decision.strategy.urgentContact&&!closePressure&&!interruptsManeuver(obs))&&
        !protectedTactical&&!unresolvedNear;
    // Okinawa 203: contact flickered for three frames and the transit
    // bearing demanded the opposite helm. Let the actual rudder centre
    // through the existing spotting grace. No stale target is fireable.
    if(openContact&&decision.combo.target)this.lastEngaged=decision.combo.target;
    const lost=obs.enemies.find(e=>e.active&&e.visible===false&&e.id===this.lastEngaged&&
      e.lastSeenAge>=0&&e.lastSeenAge<=SUBJECT_LOSS_GRACE_SECONDS);
    decision.strategy.transitGate={openContact,recentlyEngaging,reposition,plannerPhase:decision.strategy.phase||null,plannerReason:decision.strategy.reason??null};
    if(transit){
      const desired=enriched.navigationHeading;
      decision.combo={target:visible.find(e=>e.id===decision.combo.target)?.id||null,side:decision.combo.side||1,
        mode:'heading',heading:desired,gear:route.reachable?4:obs.applied.gear};
      decision.strategy={...decision.strategy,mode:route.reachable?'strategic_transit':'navigation_route_unresolved',
        phase:'transit',goal:destination.goal,reason:'approach_next_engagement_without_sector_lock',lockSide:false,lockTarget:false};
      if(routeReposition)decision.strategy.repositionReason=clearDetour?'advance_to_clear_waypoint':'no_fire_opportunity_on_current_projected_course';
      this.chooseApproachPosture(obs,decision,visible,desired,waypoint,route);
      if(lost&&!openContact&&!returnNow&&!line?.progress?.recovery&&!clearDetour&&!closePressure&&route.reachable&&
         !obs.grounded&&!obs.own.obstructed&&!interruptsManeuver(obs)&&
         obs.applied.gear>0&&this.planner.releaseSwing){
        const swing=this.planner.releaseSwing(obs.own,obs.applied.gear,obs.applied.rudder,0,0,new Map());
        const coast={...decision.combo,mode:'heading',target:null,gear:obs.applied.gear,
          heading:wrap(obs.own.h+swing.turned)};
        delete coast.angle;
        if(enriched.departurePathCheck(coast).allowed){
          decision.combo=coast;
          decision.strategy.transitGate.coast={id:lost.id,settled:coast.heading,age:lost.lastSeenAge};
        }
      }
    }else this.approachDelta=null;
    let entryProgram=null;
    const router=fieldRoutes.get(this.map);
    const canPlan=line&&router&&route.reachable&&!route.clearanceRecovery&&!parking&&!returningHome&&
      !decision.strategy.transitGate.coast&&!obs.terminalDestination&&!obs.terminalThreat&&
      (!transit||!!subject&&destination.goal==='move_to_clear_firing_position');
    if(!canPlan){this.attackLeg=null;this.around=null;}
    const canExit=line&&router&&route.reachable&&!route.clearanceRecovery&&!parking&&!returningHome&&
      !decision.strategy.transitGate.coast&&!obs.terminalDestination&&!obs.terminalThreat;
    if(!canExit)this.coastalTurn=null;
    const escape=canExit?coastalTurn(enriched,decision,this,router,waypoint):null;
    if(obs.combatProfile?.solver==='secondary_surface'){
      this.gunHistory=observeBatteries(obs,this.gunHistory);
      if(this.gunHistory.fresh.length&&decision.strategy.salvoObservation)
        decision.strategy.salvoObservation.aimedAtAllies=this.gunHistory.fresh;
    }
    // Defending in contact still needs a firing station. The base
    // remains the strategic destination. Never displace an actual
    // transit, emergency clearance, pursuit of an unseen contact or stop.
    if(returningHome&&closePressure&&!transit&&!returnNow&&router&&route.reachable&&
       !route.clearanceRecovery&&!parking&&!obs.terminalDestination&&!obs.terminalThreat&&
       obs.combatProfile?.solver==='secondary_surface'){
      enriched.homeApproach={point:waypoint,base:line.homeDefense.home,contacts:line.homeDefense.contacts||[]};
      enriched.previousLeg=sequence.remaining(this.engagementPlan,enriched);
    }
    const canStation=canPlan||!!enriched.homeApproach;
    if(!canStation||escape||transit)this.station=null;
    const station=canStation&&!escape&&!transit&&isolatedForecast(this.planner,
      ()=>stationOrder(enriched,decision,this,router,waypoint));
    if(station){this.attackLeg=null;this.approachLeg=null;}
    const course=escape||station||(canPlan?reviewCourse(enriched,decision,this,router,waypoint):null);
    if(course){
      decision.combo=course;
      decision.reason=decision.strategy.engagementCourse.reason;
    }
    if(process.env.WOWS_SIM_CHANNEL_ENTRY==='1'&&transit&&route.reachable&&!route.clearanceRecovery&&
       !route.projectedDestination&&router&&route.points.length>=2&&router.clearance(waypoint)<this.model.motion.turning_radius_km+router.trackingKm&&
       !protectedTactical&&!interruptsManeuver(obs)){
      const exit=route.points[1],margins={route_clearance_km:router.margin,envelope_tracking_km:router.trackingKm};
      const trials=evaluateEntry(this.planner,router.field,margins,waypoint,exit,obs.own,obs.applied,obs.now);
      entryProgram=trials.filter(p=>p.feasible).sort((a,b)=>a.crossing.time-b.crossing.time||b.minimum_km-a.minimum_km)[0];
      decision.strategy.channelEntry=entryProgram||{reason:'no_sampled_entry_program'};
      if(entryProgram){
        const heading=distance(obs.own,waypoint)<=entryProgram.lead?bearing(waypoint,exit):bearing(obs.own,waypoint);
        entryProgram.firstHeading=heading;
      }
    }
    const passPoint=transit&&destination.goal==='move_to_clear_firing_position'&&route.reachable&&
      !route.projectedDestination&&!entryProgram&&distance(waypoint,destination.point)<.1?destination.point:null;
    // A tactical target behind the stern is not a destination for
    // leaving a bay. Rank steering alternatives against the same exit
    // that was checked, including when the manoeuvre band is narrow.
    const seaRoom=course&&decision.strategy.engagementCourse.goal==='regain_sea_room'?
      decision.strategy.engagementCourse.destination:null;
    this.protectNavigation(obs,decision,seaRoom||waypoint,{force:transit&&!course&&!decision.strategy.transitGate.coast,
      destination:seaRoom||destination.point,entryProgram,passPoint});
    if(this.openingFlank&&!this.openingFlank.completed&&line?.phase==='transit'&&transit&&!reposition&&
        distance(destination.point,this.openingFlank.point)<.1&&!decision.combo.target){
      decision.combo.side=this.openingFlank.side;
      decision.strategy.openingFlank={...this.openingFlank};
    }
    const deliberateHold=!transit&&(decision.strategy.crossfireCourse?.controlled||
      (decision.strategy.engagementLine?.crossfireComparison||lineReview.get(originalCombo.target)?.requiredCourse)&&
      originalCombo.gear===0&&decision.combo.gear===0);
    if(!deliberateHold&&!course){
      this.preserveMobileFire(obs,decision,waypoint);
      if(!parking&&!returnNow)this.retainMobility(obs,decision,waypoint);
      if(!parking&&!transit)this.reviewEvasionExit(obs,decision,waypoint);
      if(!parking&&!transit&&!returnNow)this.balanceForwardCourse(enriched,decision,waypoint);
    }
    if(course&&(decision.combo.mode!==course.mode||decision.combo.heading!==course.heading||
       decision.combo.gear!==course.gear)){
      decision.strategy.engagementCourse.superseded=decision.strategy.navigationGuard?.reason||'navigation';
      if(station)this.station=null;
      if(escape)this.coastalTurn=null;
      if(decision.strategy.gearFloorReason==='measured_pursuer_with_checked_exit'){
        decision.strategy.gearFloor=2;
        decision.strategy.gearFloorReason=null;
      }
      this.attackLeg=null;
    }
    const denied=blockedFireIds.has(decision.combo.target)||!opensFiringLine(lineReview,decision.combo)?decision.combo.target:null;
    if(denied!=null)decision.combo.target=null;
    const viewed=visible.find(e=>e.id===decision.combo.target&&distance(obs.own,e)<=obs.mainRangeKm);
    const opening=viewed&&line?.engagementSubject===viewed.id&&!parking&&
      !decision.strategy.urgentContact&&!decision.strategy.engagementLine?.fireOnCourse&&
      route.reachable&&!route.clearanceRecovery&&destination.goal==='move_to_clear_firing_position'&&
      openingOpportunity(obs,line,this.openingFirePosition);
    if(opening){
      // Preserve the admitted hull manoeuvre and steering reference.
      // Only the optional shot would arrive too late to be worth training.
      decision.strategy.openingOpportunity=opening;
      decision.strategy.watchBearing={heading:opening.heading,source:'opening_sector',
        contactId:null,uncertaintyKm:null,ageSeconds:0,arrivalSeconds:opening.next};
    }else if(viewed){
      this.transitView=null;
      this.lastContactSector={heading:bearing(obs.own,viewed),at:obs.now};
    }
    else if(!parking)this.watchSector(obs,decision,destination,waypoint);
    if(JSON.stringify(decision.combo)!==JSON.stringify(originalCombo)){
      supersedeSecondaryForecast(decision.strategy,originalCombo,'navigation_replaced_tactical_program');
      this.planner.reloadHullPlan=null;
      decision.strategy.reloadHullCycle={enabled:this.planner.reloadHullCycles,phase:'navigation_override',
        reason:'public_map_navigation_replaced_tactical_program',activeAngle:null,baseAngle:null,weaponReleaseAuthorized:false};
      decision.originalTacticalProposal={combo:originalCombo,forecast:decision.forecast?{
        firstUseful:decision.forecast.firstUseful,geometryCost:decision.forecast.geometryCost,collision:decision.forecast.collision}:null};
      decision.forecast=null;
      decision.strategy.engagementBasis={target:decision.combo.target,side:decision.combo.side,
        posture:decision.combo.mode==='track'?(decision.combo.angle<90?'advance':'kite'):decision.combo.mode,
        heading:decision.combo.heading??null,angle:decision.combo.angle??null,source:'public_map_navigation_proposal',
        previousTacticalForecastInvalidated:true,allKnownThreatsRetained:true,exactSafetyProven:false};
    }
    const selectedRoute=decision.strategy.navigationGuard?.waterRoute?.points;
    decision.strategy.navigation={destination:destination.point,waypoint:decision.strategy.navigationGuard?.recoveryWaypoint||selectedRoute?.[0]||waypoint,route:selectedRoute||route.points,routeReachable:route.reachable,
      projectedDestination:route.projectedDestination===true,resolvedDestination:route.points.at(-1)||null,
      destinationSource:destination.goal,sourceTarget:destination.sourceTarget,
      searchVisits:this.completedVisits.length,publicMapOnly:true,hiddenEnvironmentRead:false};
    decision.strategy.navigation.publicSectorsObserved=this.sectorObservedAt.size;
    decision.strategy.navigation.motionPrediction=obs.own.obstructed?'obstructed':'free_motion';
    decision.strategy.openingDeparture={...enriched.openingDeparture,...decision.strategy.openingDeparture,
      established:this.departureEstablished,observedTelegraph:obs.applied.gear,observedSpeedKnots:obs.own.speed,
      completionCriteria:{telegraph:4,minimumForwardSpeedKnots:steeringSpeed,maximumHeadingErrorDegrees:10,
        reopensAfterLaterTacticalStop:false}};
    if(line){
      decision.strategy.engagementLine||={...line,allowedTargetIds:line.fireCandidates,principalTargetId:null};
      decision.strategy.goal=decision.strategy.engagementLine.goal;
      if(returningHome){
        decision.strategy.engagementLine.task=returnNow?'return_to_home_base':'defend_home_under_pressure';
        decision.strategy.engagementLine.homeDefense.routeActive=returnNow;
      }
    }
    this.lastStrategyMode=decision.strategy.mode;this.lastWaypoint=waypoint;
    this.lastDestination=destination;
    const held=denied??(decision.combo.target==null?subject?.id:null);
    if(held!=null){
      decision.strategy.fireLaneHold={target:held,reason:'current_line_obstructed',
        firingPosition:this.openingFirePosition?.point??null};
    }
    if(obs.lastSeenBattleships.length)decision.strategy.lastSeenBroadsideReview=obs.lastSeenBattleships.map(t=>({
      id:t.id,secondsSinceObservation:t.age,waterPaths:t.poses[0].length,forecastHorizonSeconds:16,
      ...(t.until>0?{guardIn:t.until}:{})}));
    const torpedoes=torpedoAttackCandidates(obs.own,obs.enemies,fieldRoutes.get(this.map)?.field??this.oceanTorpedoField,obs.readyTorpedoLaunchers,obs.torpedoAmmoId,obs.torpedoModuleOrigins,obs.ownTorpedoes,obs.torpedoFit,this.model.torpedoMounts);
    for(const review of torpedoes.reviewed){
      const health=this.contactHealth.estimate(review.id);
      if(!health)continue;
      const times=review.launcherPaths.filter(p=>p.spread?.clearCount>0).map(p=>p.track.seconds);
      const earliest=times.length ? Math.min(...times) : null;
      review.healthTrend={...health,earliestTravelSeconds:earliest,
        hpExhaustedBeforeArrival:earliest===null ? null : health.secondsAtRecentLoss<earliest};
    }
    const torpedoField=fieldRoutes.get(this.map)?.field??this.oceanTorpedoField;
    const predictors=new Map(obs.enemies.map(e=>[String(e.id),targetPredictor(e)]));
    const turning=this.torpedoTurn&&obs.now-this.torpedoTurn.at<=10?this.torpedoTurn:null;
    for(const review of torpedoes.reviewed)
      review.posture=torpedoPosture(obs.own,review,String(turning?.target)===String(review.id)?turning.sign:0);
    // User rule 2026-12-13: the torpedo target is the strategy's designated target (strategy.focus),
    // the same target the execution side enters torpedo mode for.
    const torpedoFocus=obs.torpedoViewTarget??decision.strategy?.focus;
    const postureReview=torpedoFocus==null?null:torpedoes.reviewed.find(r=>String(r.id)===String(torpedoFocus)&&r.posture&&
      (torpedoes.candidates.includes(r.id)||(obs.torpedoViewTarget===r.id&&!r.turnUncertain&&!r.crossSide&&r.currentCentreLine==='water')));
    // User rule 2026-12-13: torpedo and terrain avoidance keep authority over the hull. The torpedo
    // posture never replaces an evasive or clearance-recovery order; it only adjusts ordinary steering.
    const guardReason=decision.strategy.navigationGuard?.reason;
    const evasive=this.clearanceRecovery||this.shoreRelease.active.length>0||interruptsManeuver(obs)||guardReason==='observed_torpedo_path'||guardReason==='restore_maneuvering_clearance';
    if(postureReview)postureReview.posture.evasiveNavigation=!!evasive;
    if(!evasive&&!transit&&!parking&&!returnNow&&!decision.strategy.openingDeparture?.active&&
        !obs.own.obstructed&&(!guardReason||guardReason==='follow_clear_public_route')){
      if(postureReview&&obs.torpedoPostureAuthorized){
        this.adjustTorpedoStance(obs,decision,postureReview,predictors.get(String(postureReview.id)),torpedoField);
      }else if(!obs.torpedoViewTarget&&!decision.strategy.stanceRecovery&&!decision.strategy.engagementWindow?.control&&
          !sequence.isScheduled(decision.combo)&&
          !decision.strategy.navigationGuard&&!decision.strategy.withholdMainForEmergency){
        const trim=engagementTrim(obs,decision.combo,this.model);
        if(trim){
          const adjusted={mode:'heading',heading:trim.heading,gear:trim.gear,side:trim.side,target:trim.target};
          if(this.clearTrim(obs,adjusted,decision.combo)){
            decision.steeringCombo=adjusted;
            decision.strategy.postureTrim=trim;
            decision.strategy.engagementBasis={...decision.strategy.engagementBasis,
              activePurposeAngle:trim.activeAngle,baseSalvoAngle:trim.baseAngle};
          }
        }
      }
    }
    if(obs.combatProfile?.solver==='secondary_surface'){
      const s=decision.strategy;
      // A protected route remains the strategic program. Compare a short
      // deflection plus its rejoin, and re-evaluate on the next observation.
      const canCompare=!evasive&&!parking&&!s.torpedoPostureHull&&!s.terrainBreak?.due&&
        (!guardReason||guardReason==='follow_clear_public_route')&&!s.openingDeparture?.active;
      const schedule=canCompare&&obs.impacts?.size?batterySchedule(enriched,s.engagementWindow,this.planner.torpedoHull):null;
      // Every short action competes with continuing the same station.
      // A rejected action cannot discard the unspent part of the leg.
      const projected=canCompare&&continuationReview(enriched,this,water,decision);
      const result=canCompare&&exchangeProgram(this.planner,enriched,decision,
        (action,resume,delay,plateReview=false)=>this.navigationRollout(obs,action,waypoint,null,!plateReview,resume,null,
          {points:[],states:plateReview||obs.impacts?.size?null:[],delay:delay?Math.max(delay,obs.controlLag||0):0,
            schedule:plateReview?null:schedule,plateReview}),
        water?.trackingKm,predict,c=>this.intentMemory.blocked(intentApi.comboKey(c),obs.now),this.exchangeMemory,projected);
      this.exchangeMemory=result?.memory||null;
      s.tacticalProgram=result?.program||{phase:'navigation_priority',weaponReleaseAuthorized:false};
      const reserve=canCompare&&result?.program&&!result.reply?.action&&
        isolatedForecast(this.planner,()=>contactResponse(enriched,this,water,decision,
          decision.steeringCombo||decision.combo,waypoint,shortFire(enriched,this.planner.torpedoHull),this.stationResponse));
      this.stationResponse=reserve?.program;
      if(reserve)s.tacticalProgram.phase=reserve.note.reason;
      const response=reserve||result?.reply;
      if(response?.note||obs.impacts?.size)s.shortManeuver=response?.note||{selected:false,reason:'other_navigation_constraint'};
      if(response?.action){
        decision.steeringCombo=response.action;
        decision.salvoPreview=response.points;
        if(s.engagementWindow&&obs.impacts?.size)s.engagementWindow.salvoPass=response.note;
      }
      const prior=enriched.previousLeg;
      this.engagementPlan=sequence.capture(prior,enriched,decision,decision.combo,this.planner);
      const plan=this.engagementPlan;
      if(plan){
        const status=plan.suspended?'temporary':plan.since===prior?.since?
          prior.suspended?'resumed':'continued':prior?'changed':'started';
        s.tacticalProgram.leg={phase:plan.phase,reference:plan.reference,from:plan.since,until:plan.end,
          heading:Math.round(plan.heading*10)/10,gear:plan.gear,status,
          reason:s.sequenceChoice?.reason||s.engagementCourse?.reason||s.navigationGuard?.reason||decision.reason,
          ...(projected?.result?{outlet:projected.result}:{})};
      }
    }else{
      this.exchangeMemory=null;this.stationResponse=null;
      if(!evasive&&!transit&&!parking&&!returnNow&&!postureReview&&!obs.torpedoViewTarget&&
         !guardReason&&!decision.strategy.openingDeparture?.active&&obs.impacts?.size)
        this.reviewSalvoPass(obs,decision,waypoint);
    }
    // Under the final order (evasive or not), does the hull keep the shared bearing inside the joint
    // arc for the next seconds? If not, execution leaves torpedo mode instead of chasing the bearing.
    for(const review of torpedoes.reviewed)
      if(review.posture&&decision.combo)
        review.posture.forecast=this.torpedoFutureStance(obs,decision.steeringCombo||decision.combo,review,predictors.get(String(review.id)),torpedoField);
    decision.strategy.torpedoAttackCandidates=torpedoes.candidates;
    if(torpedoes.salvoInFlight.length)decision.strategy.torpedoSalvoInFlight=torpedoes.salvoInFlight;
    if(torpedoes.reviewed.length)decision.strategy.torpedoTerrainReview=torpedoes.reviewed;
    if(decision.strategy.stanceRecovery&&decision.steeringCombo)
      decision.strategy.stanceRecovery={...decision.strategy.stanceRecovery,superseded:'weapon_or_salvo_avoidance'};
    const movement=decision.steeringCombo||decision.combo;
    const liveTarget=visible.find(e=>e.id===decision.combo.target);
    if(course&&decision.steeringCombo&&!decision.strategy.shortManeuver?.selected){
      decision.strategy.engagementCourse.superseded='weapon_or_salvo_avoidance';
      this.attackLeg=null;
    }
    const routeCost=transit&&fieldRoutes.get(this.map)?.costToGo(obs.own,destination.point);
    const prior=this.previousTransit;
    const waterKm=routeCost?.km??null;
    const detour=transit||this.clearanceRecovery||!!decision.strategy.navigationGuard;
    const navGoal=destination.sourceTarget??destination.goal;
    const previousCost=prior&&prior.goal===navGoal&&Number.isFinite(waterKm)&&
      distance(prior.destination,destination.point)<.3&&obs.now>prior.at&&obs.now-prior.at<=2?prior.water:null;
    this.previousTransit=Number.isFinite(waterKm)?{goal:navGoal,water:waterKm,at:obs.now,destination:destination.point}:null;
    if(obs.torpedoCourse)decision.strategy.torpedoCourse={...obs.torpedoCourse,selectedGuard:guardReason==='observed_torpedo_path'};
    decision.strategy.courseReview={
      purpose:this.clearanceRecovery?'regain_clearance':(interruptsManeuver(obs)||guardReason==='observed_torpedo_path')?'torpedo_check':
        course&&!decision.strategy.engagementCourse.superseded?decision.strategy.engagementCourse.goal:
        detour?'water_route':decision.strategy.engagementWindow?.reserved?.reason==='reenter_before_secondary_exit'?'rejoin':
        decision.strategy.engagementWindow?.reserved?'preserve_exit':
        movement.mode==='track'&&movement.angle>90?'fighting_withdrawal':movement.mode==='track'?'pressing':'maintain_bearing',
      routeGoal:destination.goal,waterKm,progressKm:previousCost==null?null:previousCost-waterKm,
      ...(decision.strategy.coastalReview?{coastal:decision.strategy.coastalReview}:{}),
      ...(decision.strategy.coastalQuarter?{coastalQuarter:decision.strategy.coastalQuarter}:{}),
      ...(decision.strategy.firingStation?{station:decision.strategy.firingStation}:{}),
      ...(decision.strategy.coastalEnvelope?{reserveTurnRoom:decision.strategy.coastalEnvelope.reserveTurnRoom}:{}),
      ...(decision.strategy.continuity?{continuity:decision.strategy.continuity}:{}),
      ...(decision.strategy.approachReview?{approach:decision.strategy.approachReview}:{}),
      firingPosition:this.openingFirePosition?.path??null,liveTarget:liveTarget?.id??null,
      principalRange:liveTarget?distance(obs.own,liveTarget):null,
      fullArcSeconds:decision.forecast?.fullSeconds??null,secondarySeconds:decision.forecast?.targetSecondarySeconds??null,
      projectedRange:decision.forecast?.terminalTargetDistance??null,
      nextPressure:decision.strategy.engagementWindow?.window??null};
    // Only the pre-checked motion may drive helm and speed. In particular
    // this does not put a rejected track back in the maneuver pool.
    const firing=!evasive&&!parking&&!returnNow&&!transit&&
      (!postureReview||postureReview.id===decision.strategy.engagementLine?.targetPriority?.selected)&&
      fireOnCourse(this.planner,enriched,decision,predict);
    if(firing){
      const l=decision.strategy.engagementLine;
      l.fireOnCourse=firing;
      l.principalTargetId=l.engagementSubject=firing.target;
      decision.strategy.focus=firing.target;
      // An absolute heading would alter the next commitment even when
      // the current helm command matches. Keep the original moving track.
      decision.strategy.engagementBasis={...decision.strategy.engagementBasis,
        firingTarget:firing.target,steeringReference:firing.steeringReference};
      supersedeSecondaryForecast(decision.strategy,decision.combo,'fire_target_changed_on_same_course');
      decision.strategy.courseReview.fullArcSeconds=null;
      decision.strategy.courseReview.secondarySeconds=null;
      decision.strategy.courseReview.projectedRange=null;
      decision.strategy.courseReview.liveTarget=firing.target;
      decision.strategy.courseReview.principalRange=distance(obs.own,visible.find(e=>e.id===firing.target));
    }
    this.attachIntent(obs,decision);
    this.firingLineReview.cameraPreview(obs.now,obs.own,visible.find(e=>e.id===(firing?.target??decision.combo?.target)),
      lineOfFire,obs.mainRangeKm,predict,obs);
    return decision;
  }
  reviewSalvoPass(obs,decision,waypoint){
    const c=decision.steeringCombo||decision.combo,s=decision.strategy,w=s.engagementWindow;
    if(!w?.control||w.reserved||w.converging||s.urgentContact||s.terrainBreak?.due||
       !c?.target||c.target!==w.target||c.side!==w.side||c.gear<2||obs.own.obstructed||
       obs.own.speed<.45*w.cruise||interruptsManeuver(obs))return;
    const near=obs.enemies.find(e=>e.id===c.target&&e.visible!==false&&e.active);
    if(!near||distance(obs.own,near)>obs.secondaryRangeKm||c.mode!=='track')return;
    const rounds=obs.salvoReview.shells.filter(p=>p.eta>=1.5&&p.eta<=12);
    if(!rounds.length)return;
    const base=this.navigationRollout(obs,c,waypoint,null,true);
    const eta=Math.min(...rounds.map(p=>p.eta));
    const pass=w.salvoPass={eta,before:base.flightExposure,after:base.flightExposure,sourceCount:new Set(rounds.map(p=>p.source)).size};
    if(base.flightExposure<.15||base.collision||base.torpedoRisk)return;
    const after=Math.min(6,Math.max(1.5,Math.round(eta*1.4)/2));
    const resume={after,combo:c};
    const endRelative=v=>signed(bearing(v.terminalPosition,{x:near.x+K*(near.speed||0)*16*Math.sin(near.h*Math.PI/180),
      n:near.n+K*(near.speed||0)*16*Math.cos(near.h*Math.PI/180)})-v.terminalHeading);
    const score=v=>v.flightExposure+.015*Math.abs(signed(endRelative(v)-c.angle*c.side))+
      .045*Math.abs(v.combo.gear-c.gear)+.05*v.exposedSeconds;
    let best=base;
    for(const shift of [-9,0,9])for(const gear of [2,4]){
      const angle=clamp(c.angle+shift,w.front?22:128,w.front?46:158);
      const action={mode:'track',angle,target:c.target,side:c.side,gear};
      if(this.intentMemory.blocked(intentApi.comboKey(action),obs.now))continue;
      const path=this.navigationRollout(obs,action,waypoint,null,true,resume);
      if(path.collision||path.newTerrainCollision||path.shipCollision||path.torpedoRisk||
         path.minClear<(fieldRoutes.get(this.map)?.manoeuvreKm??.45)||path.maxDualRun>base.maxDualRun||
         path.peakCloseAngle>Math.max(46,base.peakCloseAngle)||path.terminalSpeed<w.cruise*.4||
         path.bbExposure>base.bbExposure+.1||path.rangedExposure>base.rangedExposure+.15||
         !inCommittedSector(endRelative(path),c.side)||Math.abs(signed(endRelative(path)-c.angle*c.side))>7||
         path.flightExposure>base.flightExposure-.12)continue;
      if(score(path)<score(best)-.05)best=path;
    }
    if(best!==base){
      // Only the current validated command crosses the execution boundary.
      // Every new packet re-evaluates the return leg and any new threat.
      decision.steeringCombo=best.combo;
      Object.assign(pass,{after:best.flightExposure,restoreAngle:c.angle,plannedReturnS:after,
        gear:best.combo.gear,angle:best.combo.angle});
    }
  }
  clearTrim(obs,adjusted,original){
    const goal=this.lastWaypoint||{x:obs.own.x,n:obs.own.n};
    const path=this.navigationRollout(obs,adjusted,goal,null,true);
    if(path.collision||path.newTerrainCollision||path.shipCollision||path.torpedoRisk||
        !(path.minClear>=(fieldRoutes.get(this.map)?.manoeuvreKm??.45)))return false;
    if(path.peakCloseAngle<=40&&!path.maxDualRun&&!path.bbExposure&&!path.exposedSeconds)return true;
    const base=this.navigationRollout(obs,original,goal,null,true);
    return path.maxDualRun<=base.maxDualRun&&path.bbExposure<=base.bbExposure&&path.exposedSeconds<=base.exposedSeconds+.1&&
      path.peakCloseAngle<=Math.max(40,base.peakCloseAngle);
  }
  adjustTorpedoStance(obs,decision,review,predictor,field){
    const p=review.posture,base=decision.combo,active=obs.torpedoViewTarget===review.id;
    if(!predictor||!base||!p||p.evasiveNavigation||review.turnUncertain)return;
    const current=this.torpedoFutureStance(obs,base,review,predictor,field,TORPEDO_STANCE_HOLD_S);
    if(!current)return;
    let turn=p.hullTurnDeg;
    if(Math.abs(turn)>.5&&!active){
      const future=this.torpedoStanceHeading(obs,review,predictor,field,base);
      if(future){turn=signed(future.heading-obs.own.h);p.stanceIterations=future.iterations;}
    }else{
      // Follow the moving shared arc, including the residual swing. Heading
      // remains an ordinary output of this same posture, never a second helm.
      const sign=review.side==='starboard'?1:-1;
      const loss=current.samples.find(s=>s.arcMargin!=null&&s.arcMargin<0);
      if(loss&&Math.abs(turn)<=.5)turn=sign*loss.restore;
    }
    if(active)turn=clamp(turn,-TORPEDO_POSTURE_MARGIN,TORPEDO_POSTURE_MARGIN);
    if(Math.abs(turn)<=.5&&!active)return;
    const heading=wrap(obs.own.h+turn),combo={...base,mode:'heading',heading};
    delete combo.angle;delete combo.reloadHull;
    const safe=this.clearTrim(obs,combo,base);
    p.applied=safe;
    if(!safe)return;
    p.desiredHeadingDeg=heading;
    p.replacedCombo=clone(base);
    decision.steeringCombo=combo;
    decision.strategy.torpedoPostureHull={target:review.id,heading,turnDeg:turn,
      crossSide:review.crossSide===true,tracking:active};
    if(Math.abs(turn)>.5)this.torpedoTurn={target:review.id,sign:Math.sign(turn),at:obs.now};
  }
  // User rule 2026-12-13: the target keeps moving (turning, accelerating) while the hull swings into
  // its stance, so the stance is judged on the future: the hull is rolled forward under `combo`; at
  // each moment both launchers' intercepts are re-solved from their moved positions against the
  // predicted target track, and a moment counts only if every launcher is inside its arc AND its
  // installed launcher's fan to that intercept is clear of terrain (as in the current review).
  torpedoFutureStance(obs,combo,review,predictor,field,horizon=8){
    const paths=review.launcherPaths.filter(p=>p.origin&&Number.isFinite(p.origin.x)&&Number.isFinite(p.origin.n));
    if(!paths.length||!review.side||!predictor)return null;
    const ammoId=obs.torpedoAmmoId??paths[0].track?.ammoId;
    const spec=fittedTorpedoes(ammoId,obs.torpedoFit,this.model?.torpedoMounts);
    const sign=review.side==='starboard'?1:-1,base=obs.own;
    let own=clone(obs.own),applied=clone(obs.applied);
    const samples=[];
    for(let t=0;t<=horizon+1e-9;t+=.5){
      const dh=(own.h-base.h)*Math.PI/180,c=Math.cos(dh),sn=Math.sin(dh);
      const launchers=paths.map(p=>{
        const dx=p.origin.x-base.x,dn=p.origin.n-base.n;
        const origin={x:own.x+dx*c+dn*sn,n:own.n-dx*sn+dn*c};
        const hit=interceptFrom(origin,predictor,t,p.track?.projectileRangeKm,p.track?.projectileSpeedKmS);
        if(!hit)return {index:p.index,ok:false};
        const relative=signed(hit.mapBearingDeg-own.h)*sign,arc=p.arc||TORPEDO_ARCS[p.index]||[27,148];
        const inArc=relative>arc[0]&&relative<arc[1];
        let clear=false;
        if(inArc||t===0){
          const track={mapBearingDeg:hit.mapBearingDeg,ammoId:p.track?.ammoId,rangeKm:hit.seconds*(p.track?.projectileSpeedKmS??schlieffenTorpedoKmPerGameSecond)};
          clear=torpedoWaterPath(field,origin,hit.point)==='water'&&(schlieffenFanReview(field,origin,track,spec).clearCount||0)>0;
        }
        const margin=Math.min(relative-arc[0],arc[1]-relative);
        const restore=relative-clamp(relative,arc[0]+TORPEDO_POSTURE_MARGIN,arc[1]-TORPEDO_POSTURE_MARGIN);
        return {index:p.index,bearing:hit.mapBearingDeg,relative,inArc,margin,restore,clear,ok:inArc&&clear};
      });
      const edge=launchers.reduce((a,b)=>a.margin<b.margin?a:b);
      samples.push({t,heading:own.h,ok:launchers.every(l=>l.ok),launchers,arcMargin:edge.margin??null,
        restore:edge.restore??null,arcOnly:launchers.every(l=>Number.isFinite(l.margin)&&l.clear)&&!edge.inArc});
      if(t<horizon)own=this.planner.advance(own,applied,obs.enemies,combo,.5,this.planner.motion,obs.now+t);
    }
    let hold=0;for(const v of samples){if(!v.ok)break;hold=v.t;}
    const first=samples.find(v=>v.ok);
    return {horizonSeconds:horizon,feasibleSeconds:samples[0].ok?hold:0,firstFeasibleSeconds:first?first.t:null,
      feasible:samples[0].ok&&hold>=TORPEDO_STANCE_HOLD_S,
      samples:samples.map(v=>({t:v.t,ok:v.ok,heading:+v.heading.toFixed(2),
        arcMargin:v.arcMargin,restore:v.restore,arcOnly:v.arcOnly,
        bearings:v.launchers.map(l=>l.bearing==null?null:+l.bearing.toFixed(2))}))};
  }
  // Smallest hull turn that makes both launchers physically possible when the hull gets there:
  // the shared bearing is re-solved at the time the candidate heading is reached (fixed point).
  torpedoStanceHeading(obs,review,predictor,field,baseCombo){
    const posture=review.posture;if(!posture)return null;
    let heading=posture.desiredHeadingDeg,iterations=0,stance=null;
    for(;iterations<3;iterations++){
      const combo={...baseCombo,mode:'heading',heading};delete combo.angle;delete combo.reloadHull;
      stance=this.torpedoFutureStance(obs,combo,review,predictor,field,10);
      if(!stance)return null;
      const reach=stance.samples.find(v=>Math.abs(signed(v.heading-heading))<3)||stance.samples.at(-1);
      const paths=review.launcherPaths.filter(p=>p.origin&&Number.isFinite(p.origin.x)&&Number.isFinite(p.origin.n));
      if(!reach.bearings.some(Number.isFinite))break;
      // Each launcher keeps its own future bearing; the turn is judged against the current heading.
      const next=torpedoPosture({...obs.own},{...review,launcherPaths:review.launcherPaths.map(p=>{
        const k=paths.indexOf(p),b=k>=0?reach.bearings[k]:null;
        return Number.isFinite(b)?{...p,track:{...p.track,mapBearingDeg:b}}:p;})},Math.sign(posture.hullTurnDeg));
      if(!next)break;
      const moved=Math.abs(signed(next.desiredHeadingDeg-heading));
      heading=next.desiredHeadingDeg;
      if(moved<1)break;
    }
    return {heading,iterations,stance};
  }
  attachIntent(obs,decision){
    if(!decision?.combo||!Number.isFinite(decision.combo.gear)||!Number.isFinite(obs.now))return;
    decision.intent=intentApi.fromCombo(decision.steeringCombo||decision.combo,{now:obs.now,strategy:decision.strategy,gearKnots:g=>this.gearKnots(g)});
    const memory=this.intentMemory.snapshot(obs.now);
    if(memory.length)decision.strategy.intentFeedback={infeasible:memory};
  }
  command(own,enemies,combo,now,applied){
    if(this.shoreRelease.active.length&&Number.isInteger(combo.releaseRudder))return {gear:combo.gear,rudder:combo.releaseRudder};
    return this.planner.command(own,enemies,combo,now,applied);
  }
}
module.exports={secondaryOpportunity,BattleDirector,engagementTrim,oceanTrainingTorpedoField,schlieffenFanReview,torpedoContactForecast,targetPredictor,ownTorpedoMayHit,interceptFrom,torpedoPosture,baseTorpedoDamageReview,torpedoAttackCandidates,destroyerScreen,followingBattery,evasionFireReview,routeTo,segmentClear,clearance,supersedeSecondaryForecast};
