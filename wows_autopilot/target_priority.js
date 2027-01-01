/* WP12 target-first strategy: rank every visible opponent before any posture or
   firing-side search. The target decides the salvo angle and the posture; the
   posture never decides the target.

   value = (threat + floor) * finish / max(minTtk, timeToKill) * access
     threat     - how much damage this ship can put on us now (firepower, its range, our distance;
                  torpedo destroyers close in are urgent)
     timeToKill - our potential main-battery time to remove it (remaining HP, our hit rate at this
                  range, its aspect). Low HP and close range both shorten it.
     finish     - a ship one salvo from death is a secured kill (removes its damage and denies repair)
     access     - out of range costs time; obstructed contacts are excluded
   Ordering by threat/time-to-kill is the Lanchester sequencing rule: remove the most incoming
   damage per second of our fire. Hysteresis keeps the current target unless the new one is
   clearly better, so the target is maintained, not dithered. */
'use strict';
const {damageEstimate,absoluteHealth}=require('./engagement_damage.js');
const {CRUISER_REVIEW_KM}=require('./incoming_fire.js');
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
const distance=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const kindOf=e=>e.kind||e.profile?.binding?.kind||'Cruiser';
// Fallback class health when the observation carries only a percentage and no base health.
const CLASS_HEALTH={Battleship:90000,Cruiser:45000,Destroyer:18000,AirCarrier:70000,Submarine:20000};
const DEFAULTS={threatFloor:.25,minTtkSeconds:12,switchRatio:1.35,overrideRatio:2,dwellSeconds:15,
  finishBonus:1.5,outOfRangePenaltyPerKm:.12,reloadSeconds:27,
  // User doctrine (12-09): among targets we can shoot, the nearest ones are the sustained candidates; ease of
  // kill and threat order ships of similar distance. A farther ship only wins as a one-salvo finish or at twice
  // the value. Live battle 9 (381 s): a 13.9 km cruiser (value 0.93) took the lock from cruisers at 8.1-8.3 km.
  nearBandRatio:1.3,nearBandKm:2.5,bandHysteresisKm:1};

function threatOf(own,e){
  const d=Math.max(.1,distance(own,e)-(e.uncertainty||0)),p=e.profile||{};
  const kind=kindOf(e);
  let threat=0;
  if(d<=(p.range||16)&&!e.incomingBlocked&&!(e.cruiserDefense&&d>CRUISER_REVIEW_KM))
    threat+=(p.main??1)*clamp((12/Math.max(2,d))**1.2,.2,4);
  // Destroyers inside torpedo reach threaten the hull directly regardless of guns.
  if(kind==='Destroyer'&&d<=8)threat+=1.2*clamp((8-d)/4,0,1)+.4;
  if(kind==='Submarine'&&d<=6)threat+=.8;
  return threat;
}
function healthOf(e){
  const absolute=absoluteHealth(e);if(absolute!==null)return {hp:absolute,known:true};
  const fraction=Number.isFinite(e.healthFraction)?e.healthFraction:Number.isFinite(e.hp)?e.hp/100:1;
  return {hp:(CLASS_HEALTH[kindOf(e)]||45000)*clamp(fraction,.01,1),known:false};
}
function rankingBattery(obs){
  if(obs.combatProfile?.role!=='secondary_cruiser'||obs.mainAmmo!=='HE')return {};
  const delay=obs.damageAssumptions?.mainReloadSeconds;
  return {mainAmmo:'HE',nominalScale:obs.damageAssumptions?.nominalScale,
    ...(Number.isFinite(delay)&&delay>0?{reloadSeconds:delay}:{})};
}
function rankTargets(own,enemies,options={}){
  const o={...DEFAULTS,...options},mainRange=options.mainRangeKm||16,blocked=options.blocked||(()=>false);
  const rows=[];
  for(const e of enemies){
    if(!e.active||e.visible===false)continue;
    if(blocked(e))continue;
    if(options.permitted&&!options.permitted(e.id))continue;
    const d=distance(own,e),health=healthOf(e);
    // Potential fire: assume the posture will be built for this target (all barrels, in arc, ready).
    const est=damageEstimate(own,{...e,visible:true,active:true},{mainInArc:true,mainBarrelFraction:1,mainFirstReadySeconds:0,
      projectileFlightSeconds:d*.7,mainAmmo:options.mainAmmo,
      assumptions:{mainRangeKm:Math.max(mainRange,d),nominalScale:options.nominalScale}});
    const salvo=Math.max(1,est.nominalMainSalvoDamage||0);
    const salvos=Math.ceil(health.hp/salvo);
    const ttk=salvos*o.reloadSeconds-o.reloadSeconds+d*.7+1;
    const threat=threatOf(own,e);
    const finish=salvos<=1?o.finishBonus:salvos<=2?1.15:1;
    const outOfRange=Math.max(0,d-mainRange);
    const access=1/(1+o.outOfRangePenaltyPerKm*outOfRange*4);
    // Pre-position the guns for an opening on the next salvo. Keep the
    // actual threat and the physical incoming mask intact for every route.
    const opening=e.incomingBlocked&&options.firingWindow?.get(e.id)?.opensOnReload;
    const opportunity=opening?threatOf(own,{...e,incomingBlocked:false}):threat;
    const value=(opportunity+o.threatFloor)*finish/Math.max(o.minTtkSeconds,ttk)*access*100;
    rows.push({id:e.id,kind:kindOf(e),rangeKm:+d.toFixed(2),hp:Math.round(health.hp),healthKnown:health.known,
      healthFraction:Number.isFinite(e.hp)?e.hp/100:e.healthFraction??null,
      salvosToKill:salvos,timeToKillSeconds:+ttk.toFixed(1),threat:+threat.toFixed(3),finish,
      shootable:outOfRange===0,blocked:false,value:+value.toFixed(4),...(opening?{opensOnReload:true}:{})});
  }
  // Tiers: 0 shootable in the nearest band (or a one-salvo finish, or twice the band's best value),
  // 1 shootable outside the band, 2 not shootable now (nearest first: the one we can bring to bear soonest).
  const shoot=rows.filter(r=>r.shootable);
  const r0=shoot.length?Math.min(...shoot.map(r=>r.rangeKm)):null;
  const limit=r0===null?null:Math.max(r0*o.nearBandRatio,r0+o.nearBandKm);
  const bestIn=r0===null?0:Math.max(...shoot.filter(r=>r.rangeKm<=limit).map(r=>r.value));
  for(const r of rows){
    r.bandLimitKm=limit===null?null:+limit.toFixed(2);
    r.tier=!r.shootable?2:r.rangeKm<=limit||r.salvosToKill<=1||r.value>=o.overrideRatio*bestIn?0:1;
  }
  return rows.sort((a,b)=>a.tier-b.tier||(a.tier===2?a.rangeKm-b.rangeKm:b.value-a.value)||a.rangeKm-b.rangeKm);
}
// All-source HP loss can make an opportunistic shot too late. It cannot
// clear a threat, award us a kill or justify committing to a new target.
// Ignore the largest hit and require continuing damage in the recent half
// of the observation. A heal or a break in visibility invalidates the trend.
function sustainedLossTime(samples,now){
  if(samples.length<3||samples.at(-1).at!==now)return null;
  const span=now-samples[0].at,hp=samples.at(-1).hp;
  if(!(span>=4&&hp>0))return null;
  let largest=0,recent=0;
  for(let i=1;i<samples.length;i++){
    const a=samples[i-1],b=samples[i],loss=a.hp-b.hp;
    if(!Number.isFinite(loss)||loss<0||b.at<=a.at||b.at-a.at>2)return null;
    largest=Math.max(largest,loss);
    if(b.at>now-span/2)recent+=loss;
  }
  const loss=Math.min(samples[0].hp-hp-largest,2*recent);
  return loss>0?span*hp/loss:null;
}

// A one-salvo estimate presumes immediate access to all turrets. Compare
// the actual arrival window before it can bypass the near-band preference.
// Keep every ship available to forced responses and physical threat checks.
function contestFinish(ranking,current,yields,secondaryRangeKm){
  const held=ranking.find(r=>r.id===current);
  if(!held?.shootable||!held.healthKnown||!(held.hp>0&&held.rangeKm<=secondaryRangeKm)||
     !(held.rangeKm<=held.bandLimitKm)||ranking[0]===held)return ranking;
  const local=yields.find(v=>v.id===current);
  if(!local||local.terrainBlocked||local.secondaryTerrainUncertain||
     !(local.secondary>0||local.main>0&&Number.isFinite(local.firstImpactSeconds)))return ranking;
  const keep=[],deferred=[];
  for(const r of ranking){
    if(r.shootable&&r.healthKnown&&r.salvosToKill===1&&r.hp>0&&
       r.rangeKm>r.bandLimitKm&&r.threat<held.threat&&r.kind!=='Destroyer'&&r.kind!=='Submarine'){
      const v=yields.find(y=>y.id===r.id);
      const arrival=v?.firstImpactSeconds,loss=v?.sustainedLossSeconds;
      if(v?.secondary===0&&!v.secondaryTerrainUncertain&&Number.isFinite(arrival)&&
         Number.isFinite(loss)&&loss<arrival&&local.score>v.score&&
         (local.secondary>0||local.firstImpactSeconds<=arrival)){
        deferred.push({...r,finishDeferred:{reason:'damage_trend_precedes_first_impact',
          firstImpactSeconds:arrival,sustainedLossSeconds:loss,held:current}});
        continue;
      }
    }
    keep.push(r);
  }
  if(!deferred.length)return ranking;
  keep.splice(keep.indexOf(held)+1,0,...deferred);
  return keep;
}

/* Decide whether the strategic focus should move to the top-ranked opponent.
   current: id of the present focus (may be missing/invisible). since: time the focus was taken. */
function chooseFocus(ranking,current,now,since,options={}){
  const o={...DEFAULTS,...options};
  const top=ranking[0];if(!top)return {focus:current??null,switch:false,reason:'no_ranked_opponent'};
  const cur=ranking.find(r=>r.id===current);
  if(!cur)return {focus:top.id,switch:current!==top.id,reason:current?'focus_not_visible_take_top_priority':'no_focus_take_top_priority',top,current:null};
  // Compare local alternatives in the same time window. A temporary loss of
  // access must not be interpreted as a zero contribution from an unknown ship.
  if(o.yields&&cur.shootable&&cur.healthKnown&&cur.hp>0&&cur.salvosToKill>1&&
      top.kind==='Battleship'&&top.salvosToKill>1&&top.healthKnown&&top.hp>0){
    const byId=new Map(o.yields.map(v=>[v.id,v]));
    const base=byId.get(top.id);
    if(base?.secondary===0&&!base.secondaryTerrainUncertain&&Number.isFinite(base.firstImpactSeconds)){
      const alternatives=ranking.filter(r=>{
        const v=byId.get(r.id);
        return r.kind==='Cruiser'&&r.shootable&&r.healthKnown&&r.hp>0&&r.hp<top.hp&&
          r.rangeKm<top.rangeKm&&r.rangeKm<=o.secondaryRangeKm&&v?.secondary>0&&
          !v.terrainBlocked&&!v.secondaryTerrainUncertain&&Number.isFinite(v.firstImpactSeconds)&&
          v.firstImpactSeconds<=base.firstImpactSeconds&&
          (v.main+v.secondary)/r.hp>=(r.id===current?1:1.2)*base.main/top.hp;
      });
      const local=alternatives.find(r=>r.id===current)||alternatives[0];
      if(local&&(cur.id===top.id||cur.id===local.id))
        return {focus:local.id,switch:local.id!==current,reason:'closer_combined_output_advantage',top,current:cur};
    }
  }
  if(top.id===cur.id)return {focus:cur.id,switch:false,reason:'focus_is_top_priority',top,current:cur};
  // Never walk away from a target we can finish with the next salvo.
  if(cur.shootable&&cur.salvosToKill<=1)return {focus:cur.id,switch:false,reason:'finish_current_target',top,current:cur};
  if(!cur.shootable&&top.shootable)return {focus:top.id,switch:true,reason:'focus_not_shootable',top,current:cur};
  // Live battle 12 (4763-4790 s): two blocked battleships at 5.0 km swapped 'nearest' every few hundred metres of
  // relative motion and the focus alternated. With nothing shootable, keep the current one unless another is
  // clearly (bandHysteresisKm) nearer.
  if(!cur.shootable&&!top.shootable&&!globalThis.__WP14_NO_UNSHOOTABLE_HOLD&&top.rangeKm>cur.rangeKm-o.bandHysteresisKm)  // switch: SIM A/B only
    return {focus:cur.id,switch:false,reason:'unshootable_keep_current',top,current:cur};
  // A held target keeps its band membership 1 km past the edge so two ships near the edge do not alternate.
  const curTier=cur.tier===1&&cur.bandLimitKm!=null&&cur.rangeKm<=cur.bandLimitKm+o.bandHysteresisKm?0:cur.tier??0;
  if(curTier>(top.tier??0))return {focus:top.id,switch:true,reason:'focus_outside_nearest_band',top,current:cur};
  const ratio=top.value/Math.max(1e-9,cur.value),dwelled=now-(since??-Infinity)>=o.dwellSeconds;
  // Compare executable progress as well as the all-barrels potential used
  // by the initial ranking. Keep urgent and decisive switches available.
  if(o.productive&&cur.shootable&&top.kind==='Battleship'&&ratio<o.overrideRatio&&
     cur.healthKnown&&top.healthKnown&&cur.hp<top.hp&&cur.rangeKm<=top.rangeKm&&
     (cur.timeToKillSeconds<top.timeToKillSeconds||
      cur.timeToKillSeconds<=top.timeToKillSeconds+o.reloadSeconds&&
      o.currentYield/cur.hp>=o.challengerYield/top.hp)){
    return {focus:cur.id,switch:false,reason:'retain_productive_faster_removal',ratio:+ratio.toFixed(2),top,current:cur};
  }
  if(ratio>=o.overrideRatio||dwelled&&ratio>=o.switchRatio)
    return {focus:top.id,switch:true,reason:top.salvosToKill<=1?'secure_kill_on_higher_priority':top.threat>cur.threat?'higher_threat_priority':'faster_removal_priority',
      ratio:+ratio.toFixed(2),top,current:cur};
  return {focus:cur.id,switch:false,reason:dwelled?'priority_gap_below_switch_ratio':'focus_dwell_hysteresis',ratio:+ratio.toFixed(2),top,current:cur};
}
module.exports={rankTargets,rankingBattery,chooseFocus,threatOf,sustainedLossTime,contestFinish,TARGET_PRIORITY_DEFAULTS:DEFAULTS};
