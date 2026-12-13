/* One nominal translation per observed formation. Individual maneuver branches
   are reserved for a principal contact, a close threat or a confirmed turn. */
const K=.0026854,rad=a=>a*Math.PI/180;
const angle=a=>((a+180)%360+360)%360-180;
const bearing=(a,b)=>Math.atan2(b.x-a.x,b.n-a.n)*180/Math.PI;
function relation(own,e){
  const radial=e.speed*Math.cos(rad(bearing(e,own)-e.h));
  return radial>=4?'approaching':radial<=-4?'withdrawing':'crossing';
}
class FlowObserver{
  constructor(){this.history=new Map();}
  review(obs,preferred){
    const groups=[],singles=[],changes=[],active=new Set();
    for(const e of obs.enemies){
      if(!e.active)continue;
      active.add(e.id);
      const r=Math.hypot(e.x-obs.own.x,e.n-obs.own.n),axis=bearing(obs.own,e);
      if(e.visible===false){singles.push(e);continue;}
      const trend=relation(obs.own,e);let prior=this.history.get(e.id);
      if(!prior){prior={heading:e.h,trend,changedAt:-Infinity};this.history.set(e.id,prior);}
      const turned=Math.abs(angle(e.h-prior.heading));
      if(Math.abs(e.speed)>=2&&turned>=25&&trend!==prior.trend){
        changes.push({id:e.id,from:prior.trend,to:trend,turnDegrees:turned,rangeKm:r});
        prior.heading=e.h;prior.trend=trend;prior.changedAt=obs.now;
      }
      const closeThreat=e.profile.torpedoCapable&&r<=7.75&&trend==='approaching';
      const closeBB=(e.kind||e.profile.binding?.kind)==='Battleship'&&r<=10;
      if(e.id===preferred||closeThreat||closeBB||obs.now-prior.changedAt<=15){singles.push(e);continue;}
      const group=groups.find(g=>g.trend===trend&&Math.abs(angle(g.course-e.h))<=35&&
        Math.abs(angle(g.bearing-axis))<=35&&Math.hypot(g.first.x-e.x,g.first.n-e.n)<=Math.min(obs.mapBounds.xmax-obs.mapBounds.xmin,obs.mapBounds.nmax-obs.mapBounds.nmin)*.2);
      const g=group||{trend,first:e,course:e.h,bearing:axis,members:[],vx:0,vn:0};
      if(!group)groups.push(g);
      g.members.push(e);g.vx+=Math.sin(rad(e.h))*e.speed;g.vn+=Math.cos(rad(e.h))*e.speed;
    }
    for(const id of this.history.keys())if(!active.has(id))this.history.delete(id);
    for(const g of groups){g.vx/=g.members.length;g.vn/=g.members.length;g.speed=Math.hypot(g.vx,g.vn);g.course=bearing({x:0,n:0},{x:g.vx,n:g.vn});}
    return {groups,singles,changes,report:{groups:groups.map(g=>({members:g.members.map(e=>e.id),trend:g.trend,course:g.course,speed:g.speed})),
      individuallyTracked:singles.map(e=>e.id),changes}};
  }
}
function flowForecast(flow,obs,horizon,dt,branch,individualForecast){
  const individual=individualForecast(flow.singles,horizon,dt,branch,obs.own);
  return individual.map((singleRow,i)=>{
    const t=i*dt,row=singleRow.slice();
    for(const g of flow.groups){
      const dx=t*K*g.vx,dn=t*K*g.vn;
      for(const e of g.members)row.push(i?{...e,x:e.x+dx,n:e.n+dn,h:g.course,speed:g.speed,yaw:0}:e);
    }
    return row;
  });
}
module.exports={FlowObserver,flowForecast};
