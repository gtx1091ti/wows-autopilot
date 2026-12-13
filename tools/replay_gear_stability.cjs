/* Fixed real observations, separately carried policy intents. No client IO.
   These are counterfactual decision previews, NOT counterfactual trajectories. */
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),Module=require('node:module');
const {DirectorFoundation}=require('./director_training_worker.cjs');
const {BattleDirector}=require('../wows_autopilot/battle_director.js');
const current=require('../wows_autopilot/sustained_tactics.js');
const root=path.resolve(__dirname,'..'),folder=path.join(root,'output/gear-stability');
const hash=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const packets=fs.readFileSync(path.join(folder,'122843-packets.jsonl'),'utf8').trim().split(/\r?\n/).map(JSON.parse);
const {model}=JSON.parse(fs.readFileSync(path.join(root,'output/board-planner-input.json'),'utf8'));
const catalog=JSON.parse(fs.readFileSync(path.join(root,'output/tactical-ship-catalog.json'),'utf8'));
function baselinePlanner(){
  const virtual=path.join(root,'wows_autopilot/__gear_stability_baseline__.js');
  const mod=new Module(virtual,module);mod.filename=virtual;mod.paths=Module._nodeModulePaths(path.dirname(virtual));
  mod._compile(fs.readFileSync(path.join(folder,'baseline-sustained_tactics.js'),'utf8'),virtual);
  return mod.exports.SustainedPlanner;
}
function run(Planner,options={}){
  const adapter=new DirectorFoundation(model,catalog),rows=[];let commitment=null;
  const original=BattleDirector.prototype.decide;
  BattleDirector.prototype.decide=function(obs){
    if(!this._gearReplaySeeded){this.planner=new Planner(this.model,options);this._gearReplaySeeded=true;}
    return original.call(this,obs);
  };
  try{
    for(const request of packets){
      const packet=structuredClone(request.packet);
      if(commitment)packet.commitment={...commitment,battleId:packet.battleId};
      const proposal=adapter.prepare(packet,request.now),d=adapter.lastDirectorDecision;
      const chosen=d.forecast,previous=d.currentForecast;
      rows.push({sequence:packet.sequence,gameClock:packet.gameClock,tactical:proposal.tactical,
        reason:d.reason,strategyMode:proposal.strategy.mode,score:chosen?.score??null,currentScore:previous?.score??null,
        gain:chosen&&previous?chosen.score-previous.score:null,
        currentForecast:previous?Object.fromEntries(['collision','geometryCost','risk','peak','firstDanger','firstIntervention','firstUseful','opportunity','terminalTargetDistance'].map(k=>[k,previous[k]])):null,
        chosenForecast:chosen?Object.fromEntries(['collision','geometryCost','risk','peak','firstDanger','firstIntervention','firstUseful','opportunity','terminalTargetDistance'].map(k=>[k,chosen[k]])):null,
        speedStability:proposal.strategy.stabilityPolicy?.speed||null,
        observedApplied:packet.applied,observedSpeed:packet.own.speed,execute:false});
      commitment=structuredClone(proposal.tactical);
    }
  }finally{BattleDirector.prototype.decide=original;}
  const changes=[];let previous=null;
  for(const row of rows){
    if(row.tactical.target===null){previous=null;continue;}
    if(previous&&row.tactical.gear!==previous.tactical.gear){
      changes.push({sequence:row.sequence,gameClock:row.gameClock,from:previous.tactical.gear,to:row.tactical.gear,
        sameCombination:current.comboKey(previous.tactical)===current.comboKey(row.tactical),gain:row.gain,
        reason:row.reason,currentForecast:row.currentForecast,chosenForecast:row.chosenForecast});
    }
    previous=row;
  }
  return {frames:rows.length,gearChanges:changes.length,forwardReverseTargetFlips:changes.filter(c=>c.from*c.to<0).length,
    targetChanges:rows.filter((r,i)=>i&&r.tactical.target&&rows[i-1].tactical.target&&r.tactical.target!==rows[i-1].tactical.target).length,
    sideChanges:rows.filter((r,i)=>i&&r.tactical.target&&rows[i-1].tactical.target&&r.tactical.side!==rows[i-1].tactical.side).length,
    changes,rows};
}
const baseline=run(baselinePlanner()),baselineOnly=process.argv.includes('--baseline-only');
const candidate=baselineOnly?null:run(current.SustainedPlanner);
const report={inputManifest:JSON.parse(fs.readFileSync(path.join(folder,'input-manifest.json'),'utf8')),
  sourceHashes:{baseline:hash(path.join(folder,'baseline-sustained_tactics.js')),current:hash(path.join(root,'wows_autopilot/sustained_tactics.js')),
    packets:hash(path.join(folder,'122843-packets.jsonl'))},baseline,candidate,clientInputs:0,
  physicalStatePolicy:'All own/enemy poses, health, gun and applied-control observations remain recorded. Each branch carries its own requested commitment only.',
  cannotEstablish:['Counterfactual movement or kill time','Actual safety improvement','Observed acknowledgment of any previewed key']};
const file=path.join(folder,baselineOnly?'baseline-review.json':'replay-comparison.json');
fs.writeFileSync(file,JSON.stringify(report,null,2));
console.log(JSON.stringify({file,baseline:{gearChanges:baseline.gearChanges,flips:baseline.forwardReverseTargetFlips},
  candidate:candidate?{gearChanges:candidate.gearChanges,flips:candidate.forwardReverseTargetFlips,targetChanges:candidate.targetChanges,sideChanges:candidate.sideChanges}:null}));
