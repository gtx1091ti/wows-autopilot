'use strict';

// Game-clock observations of a visible ship. Use actual HP, including healing.
class ContactHealthHistory {
  constructor(){this.tracks=new Map();}

  update(now, enemies){
    const visible=new Set();
    for(const enemy of enemies){
      const hp=enemy.hpAbsolute;
      if(!enemy.active || enemy.visible===false || !Number.isFinite(hp) || hp<=0)continue;
      visible.add(enemy.id);
      let samples=this.tracks.get(enemy.id) || [];
      const last=samples.at(-1);
      if(last && (now<last.t || now-last.t>2 || hp>last.hp))samples=[];
      if(!samples.length || now>samples.at(-1).t)samples.push({t:now,hp});
      while(samples.length>1 && samples[1].t<=now-12)samples.shift();
      this.tracks.set(enemy.id,samples);
    }
    for(const id of this.tracks.keys())if(!visible.has(id))this.tracks.delete(id);
  }

  estimate(id){
    const samples=this.tracks.get(id);
    if(!samples?.length)return null;
    const end=samples.at(-1);
    const rates=[];
    let later=end;
    // Use three disjoint intervals. A single salvo cannot establish persistence.
    for(const age of [4,8,12]){
      const earlier=samples.findLast(p=>p.t<=end.t-age);
      if(!earlier || earlier.hp<=later.hp)return null;
      rates.push((earlier.hp-later.hp)/(later.t-earlier.t));
      later=earlier;
    }
    const rate=Math.min(...rates);
    return {spanSeconds:end.t-later.t,slowestLossPerSecond:rate,secondsAtRecentLoss:end.hp/rate};
  }
}
module.exports={ContactHealthHistory};
