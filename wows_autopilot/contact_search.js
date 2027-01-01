'use strict';
// Navigation hypotheses only. This module cannot write enemy observations,
// aim references, reload clocks, or the list of eligible weapon targets.
const K=.0026854,RAD=Math.PI/180;
const finite=Number.isFinite,clamp=(x,a=0,b=1)=>Math.max(a,Math.min(b,x));
const distance=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const bearing=(a,b)=>Math.atan2(b.x-a.x,b.n-a.n)/RAD;
const delta=n=>((n%360)+540)%360-180;
const position=q=>q&&finite(q.x)&&finite(q.n);
const water=(p,field)=>position(p)&&Math.abs(p.x)<field.width/2&&Math.abs(p.n)<field.height/2&&
  field.at(p.x,p.n)>.02;
const nearest=(p,all)=>all.reduce((a,b)=>distance(p,a)<=distance(p,b)?a:b);
const shipClass=e=>e.kind||e.profile?.binding?.kind;
// The observed interval and coast-out horizon covered by the re-spotting study.
const maxGap=1.6,maxAge=160;
function seed(e,all,field){
  const m=e.motionEstimate,turn=e.profile?.maxTurn,top=e.profile?.maxSpeed;
  if(!['Battleship','Cruiser','Destroyer'].includes(shipClass(e))||!m?.speedIsMeasured||
     m.stationaryConfirmed||![e.h,e.seenAt,turn,top,m.eastKmPerSecond,m.northKmPerSecond].every(finite)||
     !(turn>0&&top>0)||!water(e,field))return null;
  const speed=Math.hypot(m.eastKmPerSecond,m.northKmPerSecond);
  if(!(speed>0&&speed<=K*top))return null;
  const course=Math.atan2(m.eastKmPerSecond,m.northKmPerSecond)/RAD;
  const anchor=nearest(e,all),away=delta(bearing(e,anchor)-course);
  const arc=Math.max(speed,K*(e.profile.baseSpeedKnots||top)*.5)/(turn*RAD);
  const room=clamp(distance(e,anchor)/(4*arc));
  const forward=Math.cos((course-e.h)*RAD)>0;
  // Do not manufacture a turn direction for a ship moving astern, or
  // make it spin in place when the approaching hull is directly behind.
  // Blend by approach geometry. The inertial branch dominates at close
  // range and while the ship is already closing on its nearest opponent.
  const tendency=forward?room*clamp(-4*Math.cos(away*RAD))*clamp(2*Math.abs(Math.sin(away*RAD))):0;
  const rate=m.localDrift?.turn??m.turnRateDegS;
  return {seen:e.seenAt,parameter:e.parameterId,at:e.seenAt,x:e.x,n:e.n,course,speed,
    yaw:finite(rate)?clamp(rate,-turn,turn):0,turn,tendency};
}
function advance(row,until,all,field){
  if(!row||row.blocked||!(until>=row.at))return row;
  let p={...row};
  while(p.at<until-1e-6){
    const step=Math.min(.5,until-p.at),age=p.at-p.seen;
    const a=nearest(p,all);
    const error=delta(bearing(p,a)-p.course);
    const w=p.tendency*(1-Math.exp(-Math.max(0,age-4)/8));
    const turn=(1-w)*p.yaw*Math.exp(-age/6)+w*clamp(error/6,-.65*p.turn,.65*p.turn);
    const course=p.course+turn*step,h=(p.course+course)*.5*RAD;
    const q={...p,x:p.x+step*p.speed*Math.sin(h),n:p.n+step*p.speed*Math.cos(h),at:p.at+step,course};
    if(!water(q,field)||!water({x:(p.x+q.x)/2,n:(p.n+q.n)/2},field)){
      p.blocked=true;break;
    }
    p=q;
  }
  return p;
}
// The last position may have been inspected by an ally long after
// contact was lost. A subsequently witnessed change of objective can
// still be useful even when it no longer identifies any ship.
function witnessedCapture(history,zones,allies,now,field){
  const next=[];
  if(!Array.isArray(zones)||zones.length!==3||!zones.every(position)||
     zones.some((z,i)=>zones.some((p,j)=>i!==j&&distance(p,z)<.01)))return next;
  for(const z of zones){
    if(!finite(z.radius)||!(z.radius>0&&z.radius<field.width/3)||!water(z,field))continue;
    const old=history.find(p=>distance(p,z)<.01&&Math.abs(p.radius-z.radius)<.01);
    const p={x:z.x,n:z.n,radius:z.radius};
    if(z.enemy===true&&z.owner!=='enemy'){
      if(old?.attacking)p.confirmed=now;
      p.attacking=true;
    }else if(old&&z.owner==='enemy'&&z.contested!==true&&
       !allies.some(a=>distance(a,z)<=z.radius)){
      if(finite(old.confirmed)&&now-old.confirmed<=2*maxGap)p.at=now;
      else if(finite(old.at)){p.at=old.at;p.held=true;}
    }else if(old&&finite(old.confirmed)&&now-old.confirmed<=2*maxGap&&z.owner!=='ally'){
      p.confirmed=old.confirmed;
    }
    if(z.owner==='unknown'&&finite(old?.at))p.at=old.at;
    next.push(p);
  }
  return next;
}

class ContactSearch{
  constructor(){this.clear();}
  clear(){
    this.battle=null;this.clock=null;this.estimates=new Map();this.rows=new Map();this.friends=null;this.areas=[];this.previous=[];this.zones=[];
  }
  update(obs,field){
    const estimates=new Map();
    if(!obs.battleId||!finite(obs.now)||!field?.at||!position(obs.own)){
      this.clear();return estimates;
    }
    const span=obs.now-this.clock;
    if(this.battle!==obs.battleId||span<0)this.clear();
    else if(span>maxGap){
      // A motion discontinuity invalidates all tracks and provisional
      // sightings. A previously confirmed objective still has to match
      // the fresh ownership observation on this very frame.
      const held=this.zones.filter(z=>z.held);
      this.clear();
      this.zones=held;
    }
    if(this.clock===obs.now)return this.estimates;
    const allies=[obs.own,...(obs.allies||[]).filter(e=>e.active!==false&&position(e))];
    // A change in the live capture HUD identifies an area, never a ship.
    // Two consecutive observations avoid reusing old or transient HUD data.
    const zones=obs.executionFeedback?.searchAreas;
    const seen=Array.isArray(zones)&&zones.length===3&&zones.every(position)?
      zones.filter(z=>(z.enemy===true||z.contested===true)&&water(z,field)):[];
    this.areas=seen.filter(z=>this.previous.some(v=>distance(v,z)<.01))
      .map(p=>({x:p.x,n:p.n,reason:'occupied_sector',weaponReleaseAuthorized:false}));
    this.previous=seen.map(p=>({x:p.x,n:p.n}));
    this.zones=witnessedCapture(this.zones,zones,allies,obs.now,field);
    if(!this.areas.length){
      const remaining=(obs.enemies||[]).filter(e=>e.active);
      for(const z of this.zones){
        if(!z.held||!remaining.length||!remaining.every(e=>e.visible===false&&position(e)&&
           finite(e.seenAt)&&e.seenAt<z.at&&e.lastSeenAge>maxAge))continue;
        this.areas.push({x:z.x,n:z.n,reason:'later_enemy_capture',at:z.at,radius:z.radius,
          weaponReleaseAuthorized:false});
      }
    }
    const next=new Map();
    for(const e of obs.enemies||[]){
      if(!e.active||e.visible!==false||!position(e)||!finite(e.seenAt)||!Number.isInteger(e.parameterId)||
         !(e.lastSeenAge>0&&e.lastSeenAge<=maxAge)||!finite(e.uncertainty)||
         Math.abs(obs.now-e.seenAt-e.lastSeenAge)>.01)continue;
      let row=this.rows.get(e.id);
      if(!row||row.seen!==e.seenAt||row.parameter!==e.parameterId){
        if(e.lastSeenAge>maxGap)continue;
        row=seed(e,this.friends||allies,field);
      }
      if(!row)continue;
      const p=advance(row,obs.now,this.friends||allies,field);
      if(!p||!(distance(e,p)<=e.uncertainty))continue;
      next.set(e.id,p);
      estimates.set(e.id,{x:p.x,n:p.n,at:e.seenAt,age:e.lastSeenAge,
        reason:p.blocked?'coast_limit':p.tendency>0?'possible_intercept':'last_motion',
        inferred:true,weaponReleaseAuthorized:false});
    }
    this.battle=obs.battleId;this.clock=obs.now;this.rows=next;this.estimates=estimates;
    this.friends=allies.map(p=>({x:p.x,n:p.n}));
    return estimates;
  }
}
module.exports={ContactSearch};
