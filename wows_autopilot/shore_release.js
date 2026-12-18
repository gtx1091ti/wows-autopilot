'use strict';

function tipGap(ship, circle, halfLength=.28205) {
  const angle=ship.h*Math.PI/180;
  return Math.min(...[-halfLength,halfLength].map(d=>
    Math.hypot(ship.x+d*Math.sin(angle)-circle.x,ship.n+d*Math.cos(angle)-circle.n)-circle.radiusKm));
}

class ShoreRelease {
  constructor(hull) {
    this.halfLength=hull?hull.axis+hull.beam:.28205;
    this.active=[];
    this.lastExit=null;
    this.relapses=new Map();
    this.blocked=false;
    this.fieldSince=null;this.lastFieldObservation=null;
  }
  observeField(obs,field){
    const {x,n,h}=obs.own;
    const gap=field.capsule([[x,n,h]])[0],previous=this.lastFieldObservation;
    if(this.active.length&&previous&&obs.now>previous.t){
      const outward=obs.now-previous.t<=1.5&&gap>previous.gap;
      if(!obs.own.obstructed&&gap>=.1&&outward){
        this.fieldSince??=obs.now;
        if(obs.now-this.fieldSince>=2){
          this.lastExit={at:obs.now,ids:this.active};this.active=[];this.blocked=false;this.fieldSince=null;
          this.lastFieldObservation={t:obs.now,gap};return null;
        }
      }else this.fieldSince=null;
    }
    this.lastFieldObservation={t:obs.now,gap};
    let relapse=false;
    if(!this.active.length){
      if(!obs.own.obstructed&&!obs.own.confirmedShoreContact)return null;
      this.active=[...field.nearby(x,n,h,.3+(field.hull?.axis??(.28205-.0336))/16+Math.hypot(field.dx,field.dn)/2)].sort((a,b)=>a-b);
      if(!this.active.length)return {reason:'escape_blocked',relapse_stop:true,inheritedShoreEdges:[],relapses:{}};
      const recent=this.lastExit&&obs.now>=this.lastExit.at&&obs.now-this.lastExit.at<=10;
      const counts=new Map();
      for(const id of this.active){
        const repeated=recent&&this.lastExit.ids.includes(id),count=repeated?(this.relapses.get(id)||0)+1:0;
        counts.set(id,count);relapse||=!!repeated;this.blocked||=count>=3;
      }
      this.relapses=counts;
    }
    return {reason:this.blocked?'escape_blocked':'reverse_before_steering_out_of_inherited_shore_field',
      inheritedShoreEdges:[...this.active],relapses:Object.fromEntries(this.relapses),fieldId:field.fieldId,
      escape_relapse:relapse,relapse_stop:this.blocked,fieldHullGapKm:gap,fieldExitSince:this.fieldSince};
  }
  observe(obs,islands) {
    if(this.active.length&&!obs.own.obstructed&&this.active.every(i=>tipGap(obs.own,islands[i],this.halfLength)>=0)) {
      this.lastExit={at:obs.now,ids:this.active};
      this.active=[];this.blocked=false;
      return null;
    }
    let relapse=false;
    if(!this.active.length) {
      if(!obs.own.obstructed&&obs.own.confirmedShoreContact!==true)return null;
      this.active=islands.map((c,i)=>Math.min(tipGap(obs.own,c,this.halfLength),Math.hypot(obs.own.x-c.x,obs.own.n-c.n)-c.radiusKm)<.5?i:-1)
        .filter(i=>i>=0);
      if(!this.active.length)return null;
      const recent=this.lastExit&&obs.now>=this.lastExit.at&&obs.now-this.lastExit.at<=10;
      const counts=new Map();
      for(const id of this.active) {
        const repeated=recent&&this.lastExit.ids.includes(id);
        const n=repeated?(this.relapses.get(id)||0)+1:0;
        counts.set(id,n);
        if(repeated)relapse=true;
        if(n>=3)this.blocked=true;
      }
      this.relapses=counts;
    }
    return {reason:this.blocked?'escape_blocked':'reverse_before_steering_out_of_inherited_shore_proxy',
      inheritedObstacleIndices:[...this.active],relapses:Object.fromEntries(this.relapses),
      escape_relapse:relapse,relapse_stop:this.blocked,pendingExecutionValidation:true};
  }
}
module.exports={ShoreRelease,tipGap};
