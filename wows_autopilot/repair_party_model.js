/* Consumable accounting for offline battles. The environment owns health;
   this model returns bounded recoverable HP and never revives a dead ship. */
class RepairPartyModel{
  constructor({maxHealth,charges=3,durationSeconds=28,cooldownSeconds=80,healPerUsage=maxHealth*.14,
    recoverableNormalFraction=.5,source='declared standard repair approximation'}={}){
    if(!Number.isFinite(maxHealth)||maxHealth<=0||!Number.isInteger(charges)||charges<0||
      ![durationSeconds,cooldownSeconds,healPerUsage].every(x=>Number.isFinite(x)&&x>0)||
      !(recoverableNormalFraction>=0&&recoverableNormalFraction<=1))throw Error('invalid repair model parameters');
    Object.assign(this,{maxHealth,charges,durationSeconds,cooldownSeconds,healPerUsage,recoverableNormalFraction,source});
    this.recoverable=0;this.activeUntil=-Infinity;this.readyAt=0;this.remainingThisUse=0;this.totalHealed=0;this.activations=0;
    this.lastAdvanceEnd=0;
  }
  recordDamage(amount,fraction=this.recoverableNormalFraction){
    if(!Number.isFinite(amount)||amount<0||!Number.isFinite(fraction)||fraction<0||fraction>1)throw Error('invalid recoverable damage');
    this.recoverable=Math.min(this.maxHealth,this.recoverable+amount*fraction);
  }
  activate(now,health){
    if(!Number.isFinite(now)||now<0||!Number.isFinite(health)||health<0||health>this.maxHealth)throw Error('invalid repair observation');
    if(!(health>0)||health>=this.maxHealth||this.charges<=0||now<this.readyAt||now<this.activeUntil||this.recoverable<=0)return false;
    this.charges--;this.activations++;this.activeUntil=now+this.durationSeconds;this.readyAt=this.activeUntil+this.cooldownSeconds;
    this.remainingThisUse=this.healPerUsage;return true;
  }
  advance(now,dt,health){
    if(!Number.isFinite(now)||!Number.isFinite(dt)||dt<0||!Number.isFinite(health)||health<0||health>this.maxHealth)throw Error('invalid repair clock or health');
    if(now<this.lastAdvanceEnd-1e-8)throw Error('repair time cannot be counted twice');
    this.lastAdvanceEnd=now+dt;
    if(!(health>0)||now>=this.activeUntil)return 0;
    const active=Math.max(0,Math.min(dt,this.activeUntil-now));
    const amount=Math.min(this.healPerUsage/this.durationSeconds*active,this.recoverable,this.remainingThisUse,this.maxHealth-health);
    if(amount<=0)return 0;
    this.recoverable-=amount;this.remainingThisUse-=amount;this.totalHealed+=amount;return amount;
  }
  observe(now,health){return {num:this.charges,currentState:now<this.activeUntil?3:now<this.readyAt?1:0,
    activeUntil:Number.isFinite(this.activeUntil)?this.activeUntil:null,readyAt:this.readyAt,
    regenerationHealth:Math.min(this.recoverable,Math.max(0,this.maxHealth-health)),regenPerUsage:this.healPerUsage,
    regenWorkTime:this.durationSeconds,totalHealed:this.totalHealed,activations:this.activations,
    source:this.source,recoverabilityModel:'normal_damage_fraction_assumption_no_citadel_or_dot_decomposition'};}
}
function shouldUseRepair(observation,maxHealth){
  const r=observation.repair;
  return !!(observation.ownHealth>0&&r&&r.currentState===0&&r.num>0&&r.regenerationHealth>0&&
    (r.regenerationHealth>=Math.min(r.regenPerUsage,.14*maxHealth)||observation.ownHealth/maxHealth<.3));
}
module.exports={RepairPartyModel,shouldUseRepair};
