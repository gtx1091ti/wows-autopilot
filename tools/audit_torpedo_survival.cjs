'use strict';
// Retrospective labels use later frames. Only past observations enter the estimator.
const fs=require('node:fs'),path=require('node:path'),readline=require('node:readline');
const {ContactHealthHistory}=require('../wows_autopilot/contact_health_history.js');
const root=path.resolve(__dirname,'..');
function label(track,deadline){
  for(const p of track){
    if(p.t<=deadline && p.alive===false)return 'sunk';
    if(p.t>=deadline)return p.alive===true?'survived':'unknown';
  }
  return 'unknown';
}
function count(rows){
  const out={windows:rows.length,flagged:0,sunk:0,survived:0,unknown:0};
  for(const r of rows)if(r.flagged){out.flagged++;out[r.outcome]++;}
  return out;
}
async function inspect(folder){
  const source=path.join(folder,'director-frames.jsonl');
  if(!fs.existsSync(source))return null;
  const history=new ContactHealthHistory(),tracks=new Map(),windows=[];
  let prior=-Infinity,context;
  for await(const line of readline.createInterface({input:fs.createReadStream(source),crlfDelay:Infinity})){
    if(!line.trim())continue;
    const f=JSON.parse(line),t=f.game_clock,o=f.own_ship,visible=[];
    if(!f.battle_started || !o || !Number.isFinite(t) || t<=prior)continue;
    const id=f.session+'/'+f.battle_serial;
    if(context && context!==id)throw Error('multiple battles in '+folder);
    context=id;prior=t;
    for(const e of f.visible_ships||[]){
      if(e.teamId===o.teamId || e.subtype!=='Battleship')continue;
      const state=f.components?.visible_entities?.[e.uiId]||{};
      const hp=state.health?.value??e.health?.health, range=state.distance?.distanceToShip;
      const alive=[0,1,false,true].includes(e.alive)?Boolean(e.alive):null;
      if(alive===null)continue;
      if(!tracks.has(e.uiId))tracks.set(e.uiId,[]);
      tracks.get(e.uiId).push({t,alive});
      if(alive&&Number.isFinite(hp)&&hp>0)visible.push({id:e.uiId,active:true,hpAbsolute:hp,range});
    }
    history.update(t,visible);
    if(!o.alive)continue;
    for(const e of visible){
      if(!(e.range>0 && e.range<=4))continue;
      const trend=history.estimate(e.id),travel=e.range/.13427;
      windows.push({capture:path.basename(folder),id:e.id,t,seq:f.sequence,hp:e.hpAbsolute,range:e.range,travel,
        trend:trend?.secondsAtRecentLoss??null,flagged:!!trend&&trend.secondsAtRecentLoss<travel});
    }
  }
  for(const r of windows)r.outcome=label(tracks.get(r.id).filter(p=>p.t>=r.t),r.t+r.travel);
  return {context,windows};
}
(async()=>{
  const runs=path.join(root,'evidence/telemetry/trials'),contexts=new Set(),all=[];
  for(const folder of fs.readdirSync(runs).filter(n=>n.startsWith('asymmetric-battle-')).sort()){
    const data=await inspect(path.join(runs,folder));if(!data?.context)continue;
    if(contexts.has(data.context))throw Error('duplicate battle context: '+folder);
    contexts.add(data.context);all.push(...data.windows);
  }
  const first=(rows)=>Array.from(rows.reduce((m,r)=>{const k=r.capture+'/'+r.id;if(!m.has(k))m.set(k,r);return m;},new Map()).values());
  const flags=first(all.filter(r=>r.flagged));
  const outcomes=rows=>Object.fromEntries(['sunk','survived','unknown'].map(k=>[k,rows.filter(r=>r.outcome===k).length]));
  const initial=first(all);
  const summary={archives:contexts.size,closeBattles:new Set(all.map(r=>r.capture)).size,
    closeTargets:initial.length,firstContact:count(initial),firstContactOutcomes:outcomes(initial),
    outcomeWithoutWarning:outcomes(all.filter(r=>!r.flagged)),withUsableTrend:all.filter(r=>r.trend!==null).length,firstWarning:count(flags),allFrames:count(all),
    horizon:'observed current range divided by measured game speed; no movement or loadout assumption used for the label other than this time horizon'};
  fs.writeFileSync(path.join(root,'output/wp-reports/asymmetric-torpedo-survival-audit.json'),JSON.stringify({summary,firstWarnings:flags},null,2));
  console.log(JSON.stringify(summary));
})().catch(e=>{console.error(e);process.exitCode=1});
