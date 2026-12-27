'use strict';
const {torpedoCrossings,wrap}=require('./sustained_tactics.js');
const {hullPairGap}=require('./platform_safety.js');
const {courseSegmentBlocked}=require('./torpedo_course.js');
// Terrain-only guidance for a free transit. All coordinates are map km.
// Control suggestions pass through the normal full-hull and input checks.
const rad=Math.PI/180;
const distance=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const heading=(a,b)=>(Math.atan2(b.x-a.x,b.n-a.n)/rad+360)%360;
const signed=d=>(d%360+540)%360-180;
const clamp=(v,lo,hi)=>Math.max(lo,Math.min(v,hi));
const between=(a,b,v)=>({x:a.x+(b.x-a.x)*v,n:a.n+(b.n-a.n)*v});

// Project onto the advancing part of a polyline. Do not jump to a later
// leg through a headland merely because that leg is closer in a straight line.
function closest(points,p,start=0){
  let best=Infinity,index=0,s=0;
  for(let j=1;j<points.length;j++){
    const a=points[j-1],b=points[j];
    if(b.s<start)continue;
    if(best<Infinity&&a.s>s+2.5)break;
    const dx=b.x-a.x,dn=b.n-a.n;
    const u=clamp(((p.x-a.x)*dx+(p.n-a.n)*dn)/(dx*dx+dn*dn||1),0,1);
    const gap=(p.x-a.x-u*dx)**2+(p.n-a.n-u*dn)**2;
    if(gap<best){index=j;s=a.s+u*(b.s-a.s);best=gap;}
  }
  return {s,index,gap:Math.sqrt(best)};
}
function onLine(points,s,index=1){
  while(index<points.length&&points[index].s<s)index++;
  if(index>=points.length)return points.at(-1);
  const a=points[index-1],b=points[index];
  return between(a,b,clamp((s-a.s)/(b.s-a.s||1),0,1));
}

// Distinguish a single bank (room to swing out) from a strait with no
// clear cross-section for an escape. Sample both sides within the same
// connected water; a neighbouring bay beyond a spit cannot widen it.
function constriction(router,points,turn,cruise){
  const hull=router.field.hull;
  const required=.2+hull.beam+hull.axis/16+cruise*.25;
  let length=0,penalty=0,limited=0,minimum=Infinity;
  for(let j=1;j<points.length;j++){
    const a=points[j-1],b=points[j],d=distance(a,b);
    if(d<.001)continue;
    const m=Math.ceil(d/.15),ux=(b.n-a.n)/d,un=(a.x-b.x)/d;
    for(let k=0;k<m;k++){
      const p=between(a,b,(k+.5)/m),start=router.clearance(p);
      if(start>required+.12)continue;
      let best=start;
      for(const sign of [-1,1]){
        for(let v=.06;v<=turn;v+=.06){
          const g=router.clearance({x:p.x+sign*ux*v,n:p.n+sign*un*v});
          if(g<router.margin)break;
          best=Math.max(best,g);
          if(best>=required+.12)break;
        }
      }
      minimum=Math.min(minimum,best);
      if(best<required)limited+=d/m;
      penalty+=d/m*3*clamp((required+.12-best)/.16,0,1);
    }
    length+=d;
  }
  // A throat too small for one hull length at the escape margin may
  // require reversing back to the previous basin or a full turn there.
  const culdesac=limited>=2*(hull.axis+hull.beam);
  if(culdesac)penalty+=Math.PI*turn;
  return {length,limited,minimum,penalty,culdesac};
}
function crossingRoute(router,model,own,goal){
  if(!router?.withClearance||!goal||!router.field?.hull||!(router.manoeuvreKm>router.margin))return null;
  const turn=model.motion.turning_radius_km,cruise=model.motion.propulsion.max_forward*KNOT;
  if(router.clearance(own)<router.manoeuvreKm||router.clearance(goal)<router.manoeuvreKm||
     distance(own,goal)<2.5*turn)return null;
  const short=router.route(own,goal);
  if(!short.reachable||short.clearanceRecovery||short.projectedDestination||short.points.length<2)return null;
  const cost=(r,a)=>{
    const row=constriction(r,[own,...a.points],turn,cruise);
    const angle=Math.abs(signed(heading(own,a.points[0])-own.h));
    const extra=turn*(angle*rad-Math.sin(angle*rad));
    return {...row,score:row.length+row.penalty+extra};
  };
  const direct=cost(router,short);
  if(direct.penalty<turn)return null;
  const wide=router.withClearance(router.manoeuvreKm);
  const outer=wide.route(own,goal);
  if(!outer.reachable||outer.projectedDestination||outer.clearanceRecovery||!outer.points.length)return null;
  const alternative=cost(wide,outer);
  if(alternative.score+turn*.35>=direct.score)return null;
  return {router:wide,points:outer.points,short:direct,alternative};
}

function passageGuide(router,model,own,destination){
  if(!router?.field?.hull||!router.route||!destination||!router.segment)return null;
  const motion=model.motion,cruise=motion.propulsion.max_forward*KNOT,turn=motion.turning_radius_km;
  if(!(turn>0&&cruise>0&&router.trackingKm>0&&router.manoeuvreKm>0))return null;
  const route=router.route(own,destination);
  if(!route.reachable||route.projectedDestination||route.clearanceRecovery||!route.points.length)return null;
  const clearance=p=>router.clearance(p);
  const width=router.manoeuvreKm+router.field.hull.beam+router.trackingKm;
  const look=cruise*48+turn*2;
  if(clearance(own)>look+width||distance(own,destination)<turn+cruise*16)return null;
  const nodes=[{x:own.x,n:own.n,s:0}];
  let at=own,travel=0,limited=null;
  for(const next of route.points){
    const d=distance(at,next);
    if(d<1e-5)continue;
    const count=Math.ceil(d/.18);
    for(let j=1;j<=count;j++){
      const p=between(at,next,j/count),s=travel+d*j/count;
      const gap=clearance(p);
      if(gap<width+turn*.4&&!limited)limited=s;
      nodes.push({...p,s,gap});
      if(s>=look)break;
    }
    at=next;travel+=d;
    if(travel>=look)break;
  }
  if(!limited||nodes.length<3)return null;
  // Measure both banks at the bends. A high-clearance chord along the
  // same water passage is preferable to chasing a tangent against land.
  const points=[nodes[0]];
  let pinch=null,offsetMax=0;
  for(let j=1;j<nodes.length;j++){
    const q=nodes[j],a=nodes[j-1],b=nodes[Math.min(j+1,nodes.length-1)];
    let best=q,bestGap=q.gap;
    const span=distance(a,b);
    if(q.gap<width+.12&&span>.01&&q!==nodes.at(-1)){
      const crossX=(b.n-a.n)/span,crossN=(a.x-b.x)/span;
      for(const sign of [-1,1]){
        for(let v=.08;v<=turn*.85;v+=.08){
          const p={x:q.x+sign*crossX*v,n:q.n+sign*crossN*v};
          const gap=clearance(p);
          if(gap<router.margin)break;
          if(gap>bestGap+.03&&router.segment(q,p)){
            best=p;bestGap=gap;
          }
          if(gap>=width+.04)break;
        }
      }
    }
    if(!pinch||bestGap<pinch.gap)pinch={...best,gap:bestGap,index:j};
    offsetMax=Math.max(offsetMax,distance(q,best));
    const prior=points.at(-1);
    points.push({x:best.x,n:best.n,s:prior.s+distance(prior,best)});
  }
  const helm=1/motion.rudder_rate_per_second;
  const lead=clamp(.78*turn+.5*cruise*helm,.7*turn,1.5*turn);
  const headings=[];
  const add=p=>{
    const h=heading(own,p);
    if(distance(own,p)>.2&&headings.every(v=>Math.abs(signed(h-v))>=3))headings.push(h);
  };
  add(onLine(points,lead));
  add(onLine(points,Math.min(limited+lead,lead*2.7)));
  if(pinch.index>2)add(pinch);
  return {points,cruise,turn,lead,headings,limited,offsetMax,pinch,goal:destination};
}
const KNOT=.0026854;

// Rehearse a second leg. The original 16 s terminal pose includes engine
// spool, course slip, yaw and the last acknowledged order. None of these
// are reset at the bend. A new order is still verified on every live frame.
function continuation(planner,router,obs,path,guide){
  let ship=path.terminalShip;
  const {points,turn,lead,cruise,goal}=guide;
  const applied={...path.terminalControls};
  const positions=[[ship.x,ship.n,ship.h]];
  let along=0,arrival=null,steps=0;
  for(let i=0;i<56;i++){
    if(distance(ship,goal)<.38){arrival=i*.5;break;}
    const proj=closest(points,ship,Math.max(0,along-.4));
    along=proj.s;
    const look=lead*clamp(.58+.42*ship.speed*KNOT/cruise,.6,1.1);
    const p=onLine(points,proj.s+look,proj.index);
    const course=heading(ship,p);
    const wish={mode:'heading',heading:course,gear:4};
    ship=planner.advance(ship,applied,[],wish,.5,planner.motion,obs.now+16+i*.5);
    positions.push([ship.x,ship.n,ship.h]);steps++;
  }
  const gaps=router.field.capsule(positions),low=Math.min(...gaps);
  const viable=low>=router.trackingKm;
  if(!viable)return {viable,low};
  const toGo=router.transitGuide(ship,goal);
  if(!toGo)return {viable:false,low};
  const dir=heading(ship,toGo.toward),change=Math.abs(signed(dir-ship.h));
  const correction=turn/cruise*(1-Math.cos(change*rad));
  const near=gaps.reduce((v,g)=>v+Math.max(0,1-g/router.manoeuvreKm)**2,0);
  const speedLoss=Math.max(0,cruise-ship.speed*KNOT)/cruise;
  const time=arrival??(steps*.5+toGo.km/cruise+correction+speedLoss*8);
  return {viable,low,time,approach:change,km:toGo.km,score:time+near*.6+path.bufferSoft*2};
}

function choosePassage(planner,router,obs,paths,current,guide){
  if(!guide||!current||current.torpedoRisk||current.shipCollision||current.maxDualRun>=2||
     current.newTerrainCollision>0)return null;
  const tested=[];
  const seen=new Set();
  for(const p of [current,...paths]){
    if(p.collision||p.torpedoRisk||p.nearTorpedo||p.flightExposure||p.freedom==='pinned'||p.newTerrainCollision||
       p.combo.mode!=='heading'||p.combo.gear<1||p.minClear<router.trackingKm||
       p.bbExposure>current.bbExposure+1e-8||p.rangedExposure>current.rangedExposure+.005||
       p.maxDualRun>current.maxDualRun||p.peakCloseAngle>current.peakCloseAngle+1)continue;
    const key=p.combo.gear+'/'+p.combo.heading;
    if(seen.has(key))continue;
    seen.add(key);
    const r=continuation(planner,router,obs,p,guide);
    tested.push({path:p,...r});
    if(tested.length>=7)break;
  }
  const approved=tested.filter(v=>v.viable);
  if(!approved.length)return null;
  const prior=approved.find(v=>v.path===current);
  const best=approved.sort((a,b)=>a.score-b.score)[0];
  const choice=prior&&prior.score-best.score<1.5?prior:best;
  return {choice:choice.path,review:{reason:'verified_water_continuation',trialCount:tested.length,
    feasible:approved.length,changed:choice.path!==current,lookaheadSeconds:44,
    nextClearanceKm:choice.low,priorCost:prior?.score??null,cost:choice.score,
    headingAtExitDeg:choice.approach,offsetKm:guide.offsetMax,firstRestrictionKm:guide.limited,
    remainingKm:choice.km}};
}

// Large turns during a search need space beyond the first control horizon.
// Only reuse already-admitted first legs. Evaluate both turn directions
// before the short-horizon leaders so a narrow opening cannot hide the exit.
function searchTurn(planner,router,obs,paths,current,goal,model){
  const {own}=obs,r=model.motion.turning_radius_km,v=model.motion.propulsion.max_forward*KNOT;
  if(!goal||!(r>0&&v>0&&router.trackingKm>0&&router.manoeuvreKm>0&&model.motion.rudder_rate_per_second>0)||!current||distance(own,goal)<r+v*16||
     obs.enemies.some(e=>e.active&&e.visible!==false&&distance(own,e)<=(obs.mainRangeKm||20)+r)||
     current.torpedoRisk||current.shipCollision||current.newTerrainCollision||current.flightExposure||
     current.maxDualRun||obs.torpedoGuard?.blocking)return null;
  // Do not replace the existing firing posture with a long search turn
  // during a brief loss of the opponent we are still reloading against.
  const fired=obs.executionFeedback?.mainShot;
  const cycle=Math.max(0,...(obs.bank||[]).map(b=>b.reloadSeconds||0));
  if(fired&&obs.now>=fired.at&&obs.now-fired.at<cycle&&
     obs.enemies.some(e=>e.active&&e.visible===false&&e.id===fired.target&&
       e.lastSeenAge<=cycle&&distance(own,e)<=obs.mainRangeKm))return null;
  const guide=router.transitGuide(own,goal);
  if(!guide||Math.abs(signed(heading(own,guide.toward)-own.h))<55)return null;
  const helm=1/model.motion.rudder_rate_per_second,halfCircle=Math.PI*r/v;
  // At low speed a short advance cannot establish an exit heading.
  // Blend over half to one turning radius in the first 16 s. Only the
  // ranking changes, never the swept-hull or manoeuvre margins.
  const underway=clamp(2*Math.abs(own.speed)*KNOT*16/r-1,0,1);
  const roomTime=helm+(halfCircle-helm)*underway;
  // Two rudder responses, a full reversal at turning speed and an exit leg.
  const horizon=clamp(Math.ceil(2*helm+halfCircle/.72+9),42,68);
  const options=[],seen=new Set();
  const add=p=>{
    if(!p||p.combo.mode!=='heading'||p.combo.gear<=0||p.collision||p.newTerrainCollision||p.torpedoRisk||
       p.nearTorpedo||p.maxDualRun||p.flightExposure||p.freedom==='pinned'||p.minClear<router.trackingKm||
       p.bbExposure>current.bbExposure+1e-8||p.rangedExposure>current.rangedExposure+.005||
       p.peakCloseAngle>current.peakCloseAngle+1)return;
    const key=p.combo.gear+'/'+Math.round(p.terminalHeading)+'/'+p.terminalControls.rudder;
    if(!seen.has(key)){seen.add(key);options.push(p);}
  };
  add(current);
  for(const d of [-1,1])for(const g of [4,2,3]){
    add(paths.find(p=>p.combo.gear===g&&signed(p.combo.heading-own.h)*d>=95));
  }
  for(const p of paths){if(options.length>=8)break;add(p);}
  // At most 8 first legs × 2 speeds × (follow the route or round its bank).
  // The latter is a heading probe, never permission to cut through land.
  const tested=[];
  for(const path of options)for(const gear of [4,2])for(const roundBank of [false,true]){
    const applied={...path.terminalControls},start=path.terminalShip;
    const dir=Math.sign(signed(start.h-own.h));
    let s=start,steer;
    const pts=[[s.x,s.n,s.h]],hits=new Set();
    let viable=true,t=16;
    for(;t<horizon;t+=.5){
      if(distance(s,goal)<.38)break;
      if(t===16||(!roundBank&&(t-16)%6===0)){
        const g=router.transitGuide(s,goal);
        if(!g){viable=false;break;}
        let h=roundBank?wrap(heading(s,goal)-dir*22):heading(s,g.toward);
        if(!roundBank&&dir&&Math.abs(signed(h-s.h))>=135)h=wrap(s.h+dir*120);
        steer={mode:'heading',gear,heading:h};
      }
      const q=planner.advance(s,applied,[],steer,.5,planner.motion,obs.now+t);
      if((obs.torpedoes?.length&&torpedoCrossings(s,q,obs.torpedoes,t,.5,hits,planner.torpedoHull))||
         (obs.torpedoGuard&&courseSegmentBlocked(obs.torpedoGuard,s,q,t,.5))||
         (obs.allies||[]).some(a=>hullPairGap(q.x,q.n,q.h,a.x+a.vx*(t+.5),a.n+a.vn*(t+.5),a.h)<router.trackingKm+.01*(t+.5))){
        viable=false;break;
      }
      pts.push([q.x,q.n,q.h]);s=q;
    }
    if(!viable)continue;
    const gaps=router.field.capsule(pts),low=Math.min(path.minClear,...gaps);
    if(low<router.trackingKm)continue;
    const end=router.transitGuide(s,goal);if(!end)continue;
    const angle=Math.abs(signed(heading(s,end.toward)-s.h));
    const delta=angle*rad;
    const settled=(delta-Math.sin(delta))*r/v;
    const entry=delta*r/(v*.72)+helm*Math.sin(Math.min(Math.PI/2,delta));
    const penalty=underway*settled+(1-underway)*entry;
    const near=gaps.reduce((a,g)=>a+Math.max(0,1-g/router.manoeuvreKm)**2,0);
    const reverse=(signed(path.combo.heading-own.h)*(own.rudder||0)<0)?2*Math.abs(own.rudder)*helm:0;
    // Use the same acceleration-loss estimate as the director's transit
    // ranking. Penalize a loss of helm authority before the next leg.
    const spool=Math.max(0,.75*model.motion.propulsion.max_forward-start.speed)/(2*30/29.8);
    const cost=reverse+spool+roomTime*Math.max(0,1-low/router.manoeuvreKm)+
      t+end.km/v+penalty+Math.max(0,1-s.speed*KNOT/v)*8+near*.6+(path.bufferSoft||0)*2;
    tested.push({cost,low,path,angle,km:end.km});
  }
  if(!tested.length)return null;
  tested.sort((a,b)=>a.cost-b.cost);
  const prior=tested.find(a=>a.path===current);
  const best=tested[0],carry=tested.find(a=>a.low>=router.manoeuvreKm&&
    Math.sign(signed(a.path.combo.heading-own.h))*own.rudder>0&&Math.abs(signed(a.path.combo.heading-own.h))>30);
  // Prefer a mobile exit only within the same response budget. A slower
  // turn with more room for the following leg remains eligible.
  const mobile=tested.find(a=>a.path.combo.gear>=3&&a.low>=router.manoeuvreKm&&a.cost-best.cost<roomTime&&
    (signed(a.path.combo.heading-own.h)*(own.rudder||0)>=0||!carry));
  const pick=mobile||((carry&&carry.cost-best.cost<Math.abs(own.rudder)*helm)?carry:
    prior&&prior.cost-best.cost<1.5?prior:best);
  return {choice:pick.path,review:{reason:'search_turn_exit',trialCount:4*options.length,feasible:tested.length,changed:pick.path!==current,
    lookaheadSeconds:horizon,nextClearanceKm:pick.low,priorCost:prior?.cost??null,cost:pick.cost,headingAtExitDeg:pick.angle,remainingKm:pick.km}};
}
module.exports={crossingRoute,constriction,passageGuide,choosePassage,closest,onLine,continuation,searchTurn};
