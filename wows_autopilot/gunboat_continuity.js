'use strict';
// Firing positions for open-water gunboats. This layer evaluates possible
// future shots; the current HUD and gun executor remain the only release gate.
const {distance,bearing,signed,wrap,K}=require('./sustained_tactics');
const {STAND_OFF_KM}=require('./gunboat_space');
const clamp=(x,lo,hi)=>Math.max(lo,Math.min(hi,x));
const times=[0,2,5,9,14,20,27,35,44];
const weights=[.04,.06,.09,.12,.15,.16,.16,.13,.09];

function lifeWindow(history,id){
  // A single large hit does not imply a continuing damage rate. History
  // resets on healing, observation loss or an identity change.
  const rows=history?.tracks?.get(id);
  if(!rows||rows.length<3)return null;
  const end=rows.at(-1),rates=[];
  let latest=end;
  for(const seconds of [4,8,12]){
    const before=rows.findLast(p=>p.t<=end.t-seconds);
    if(!before||!(latest.t>before.t))break;
    rates.push((before.hp-latest.hp)/(latest.t-before.t));
    latest=before;
  }
  if(!(rates[0]>0)||rates.filter(r=>r>0).length<2)return null;
  rates.sort((a,b)=>a-b);
  const rate=Math.min(rates[1],(latest.hp-end.hp)/(end.t-latest.t));
  if(!(rate>0))return null;
  return {seconds:end.hp/rate,span:end.t-latest.t,spread:Math.max(4,end.hp/rate*.45)};
}

function retained(life,at){
  return !life?1:clamp(.5+(life.seconds-at)/(2*life.spread),0,1);
}

// Score the space required by our *next* cycle. The two velocities
// are projected onto the same line of sight, including sternway.
// A following ship that already matches the target only needs the
// normal aiming / helm reserve. The extra distance matters when the
// formation starts to open up and we still have to spool or turn.
function rangeReserve(tr,ship,at,angle,margin,env){
  const v=env.top*K;
  const off=Math.abs(signed(angle-(ship.speed<0?180:0)))*Math.PI/180;
  const along=Math.abs(ship.speed)*K*Math.cos(off);
  const turn=env.radius*(1-Math.sin(Math.min(Math.PI/2,Math.PI-off)));
  const response=env.response+env.cycle;
  const coast=Math.max(0,-along)*response+turn;
  if(!tr.large)return coast>0?clamp(margin/coast,0,1):1;
  const room=Math.max(0,Math.min(env.reach-STAND_OFF_KM,v*(response+env.spool)+env.radius));
  if(margin>=Math.max(room,coast))return 1;
  const here=tr.at(at),then=tr.at(at+response);
  const away=(distance(ship,then)-distance(ship,here))/response;
  const opening=Math.max(0,away-along);
  const turnLag=env.radius*Math.abs(signed(angle))*Math.PI/180/v;
  const spool=env.spool*Math.max(0,1-ship.speed/env.top);
  // Spare one turn and the relative travel during the next reload.
  // No penalty for a broad firing lane or a safe closing approach.
  const slack=env.radius+v*env.response+opening*response;
  const reserve=Math.min(room,slack+Math.max(0,away)*(turnLag+spool));
  const needed=Math.max(coast,reserve);
  return needed>0?clamp(margin/needed,0,1):1;
}

function followUps(tracks,current,obs,env,history){
  const known=new Set(current.map(q=>q.tr));
  const choices=[];
  for(const tr of tracks){
    if(!tr.e.active||tr.e.visible===false)continue;
    tr.life=lifeWindow(history,tr.e.id);
    if(!tr.large||known.has(tr))continue;
    const closest=Math.min(distance(obs.own,tr.at(12)),distance(obs.own,tr.at(36)));
    if(closest>env.reach+times.at(-1)*env.top*K)continue;
    choices.push({tr,closest});
  }
  // In-range contacts already have full sampled paths. Limit the number
  // of additional ballistic reviews when several ships appear together.
  return choices.sort((a,b)=>a.closest-b.closest).slice(0,2).map(q=>q.tr);
}

function addFollowingCourses(orders,ship,tracks,arcs){
  // Besides aiming at the nearest point, offer a side which keeps the
  // mounts open against a receding ship. Each order is swept for terrain,
  // torpedoes, collision, and all threats by the normal planner.
  for(const tr of tracks){
    const ahead=bearing(ship,tr.at(24));
    for(const angle of [ahead,...arcs.spans.map(s=>ahead-s.side*s.chase)]){
      const heading=wrap(Math.round(2*angle)/2);
      if(orders.some(o=>o.gear===4&&!o.next&&Math.abs(signed(o.heading-heading))<2))continue;
      orders.push({mode:'heading',side:1,heading,target:null,gear:4});
    }
  }
}

function fireWindow(current,others,env){
  const a=current.timeline;
  const first=times.length-1;
  let score=current.future,change=null,closest=null;
  // Each interval can serve just one ship. Allow one handoff, with the
  // guns training *from* the previous solution, never two parallel DPMs.
  for(const other of others){
    if(other===current||!other.tr.large)continue;
    const b=other.timeline;
    let improvement=0;
    for(let i=first;i>=1;i--){
      const t=times[i],dt=t-times[i-1];
      const turn=Math.abs(signed(b[i].angle-a[i-1].angle))/env.traverse;
      const loss=clamp((turn+.25)/dt,0,1)*b[i].reward;
      improvement+=b[i].reward-a[i].reward;
      const result=current.future+improvement-loss;
      if(result>score){
        score=result;
        change={id:other.tr.e.id,after:times[i-1],train:turn,first:b[i].open?t:null};
      }
    }
    // When the next shot lies just outside the horizon, compare the
    // time to regain it and the return heading, not only the last pose.
    const final=b[first],horizon=times[first];
    const lost=1-retained(current.tr.life,horizon+a[first].flight);
    const nextAlive=retained(other.tr.life,horizon);
    if(lost>0&&nextAlive>0){
      const v=env.top*K;
      const turn=Math.abs(signed(final.angle))*Math.PI/180;
      // A turn through theta advances R sin(theta) towards the new lane.
      // Charge the extra arc length over a straight closing course.
      const curveLoss=env.radius*(turn-Math.sin(turn));
      const delay=Math.max(0,curveLoss-final.margin)/v;
      // Do not award fictitious shots outside the forecast. Charge the
      // outstanding return only when the current ship is likely to go.
      const loss=3.4*lost*clamp(1-nextAlive+delay/horizon,0,1);
      if(!closest||loss<closest.loss)closest={id:other.tr.e.id,returnDelay:delay,loss};
    }
  }
  return {score,change:change??closest,debt:closest?.loss??0};
}

// Pass a waypoint rather than braking to finish at the waypoint. Only
// count progress through a verified leg and a viable exit to the next one.
function routeAdvance(own,end,nav,api){
  const v=nav.waypoint;
  if(!v)return {progress:0,alignment:0};
  let remaining=distance(end,v),progress=distance(own,v)-remaining;
  let toward=v;
  if(nav.following&&api){
    const w=nav.following;
    const along=(end.x-v.x)*(v.x-own.x)+(end.n-v.n)*(v.n-own.n);
    if(along>=0&&api.straight(end,w)){
      const newDistance=distance(end,w);
      progress=distance(own,v)+distance(v,w)-newDistance;
      remaining=newDistance;toward=w;
    }
  }
  const alignment=remaining>.3?Math.cos(signed(bearing(end,toward)-end.h)*Math.PI/180):0;
  return {progress,alignment};
}

// Even a ship outside the ballistic rollout can be the next visible
// source of fire. Start the approach while still shooting. Do not
// synthesize a gun opportunity beyond the live range or chase a far DD.
function nextStation(tracks,targets,future,obs,env,api){
  if(!targets.length||!targets.every(q=>q.tr.life))return null;
  const horizon=times.at(-1);
  const gone=1-Math.max(...targets.map(q=>retained(q.tr.life,horizon+q.aim.flight)));
  if(!(gone>0)||future.some(q=>retained(q.life,horizon)>=gone))return null;
  const candidates=tracks.filter(q=>q.large&&q.e.visible!==false&&q.e.active&&
    !targets.some(t=>t.tr===q)&&!future.includes(q)&&retained(q.life,horizon)>0);
  if(!candidates.length)return null;
  const v=env.top*K;
  let best=null;
  for(const tr of candidates){
    const centre=tr.at(horizon);
    const d=distance(obs.own,centre);
    const gap=d-env.reach;
    if(gap<=0||best&&gap>=best.gap)continue;
    const weight=gone*retained(tr.life,horizon);
    best={tr,centre,gap,v,horizon,weight};
  }
  if(!best)return null;
  const leg=api.route(best.centre);
  if(!leg?.reachable||!leg.points?.length)return null;
  const [waypoint,following]=leg.points;
  return {...best,waypoint,following};
}

function stationCost(station,own,end,env,api){
  if(!station)return null;
  const {v,horizon,weight,tr}=station;
  const {progress}=routeAdvance(own,end,station,api);
  // Bounded *relative* time saved, without saturating on a long transit.
  // The remaining cost includes a change of direction and lost headway.
  const heading=bearing(end,station.waypoint);
  const angle=Math.abs(signed(end.h-heading))*Math.PI/180;
  const turn=env.radius*(angle-Math.sin(angle));
  const spool=env.spool*Math.max(0,1-end.speed/env.top);
  const missed=clamp(horizon-progress/v+turn/v+spool,0,2*horizon);
  return {id:tr.e.id,loss:3.4*weight*missed/horizon,progress,turn,spool};
}

// Estimate the time needed to bring any useful contact back into the
// working range after a dodge. Coasting away at 40 knots and sitting
// still at the same point are not equivalent. No aim permission comes
// from a hypothetical return.
function returnSeconds(lanes,p,t,env){
  const v=env.top*K;
  const latency=env.spool+env.response;
  let best=Infinity;
  for(const tr of lanes){
    const q=tr.at(t),next=tr.at(t+latency);
    const d=distance(p,next);
    const angle=Math.abs(signed(bearing(p,next)-p.h))*Math.PI/180;
    const along=p.speed*K*Math.cos(angle);
    const outward=Math.max(0,d-distance(p,q)-latency*along);
    const gap=distance(p,q)-env.reach;
    const debt=Math.max(0,gap+outward);
    const turning=env.radius*(angle-Math.sin(angle));
    const shift=latency*Math.max(0,1-along/v);
    const pressure=clamp(1+(gap+outward)/(v*(latency+env.cycle)),0,1);
    best=Math.min(best,debt/v+pressure*(turning/v+shift));
    if(best===0)break;
  }
  return Number.isFinite(best)?best:0;
}

module.exports={returnSeconds,nextStation,stationCost,times,weights,lifeWindow,retained,rangeReserve,followUps,addFollowingCourses,fireWindow,routeAdvance};
