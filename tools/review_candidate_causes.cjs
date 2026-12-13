/* Repeat complete observed input history; instrument only selected offline frames. */
const fs=require('node:fs'),zlib=require('node:zlib');
const {DirectorFoundation}=require('./director_training_worker.cjs');
const {SustainedPlanner,comboKey}=require('../wows_autopilot/sustained_tactics.js');
const {clearance}=require('../wows_autopilot/battle_director.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json'));
const catalog=JSON.parse(fs.readFileSync('output/live-expanded-ship-catalog.json'));
const adapter=new DirectorFoundation(model,catalog);
const wanted=new Set(process.argv.slice(3).map(Number));let currentPacket=null,captured=[];
const original=SustainedPlanner.prototype.simulate,report=[];
SustainedPlanner.prototype.simulate=function(obs,combo,forecast,options={}){
  const inspect=wanted.has(currentPacket?.sequence)&&Number.isFinite(options.horizonSeconds)&&options.horizonSeconds<=45;
  const value=original.call(this,obs,combo,forecast,inspect?{...options,details:true}:options);
  if(inspect)captured.push({obs,combo,forecast,options,value});
  return value;
};
for(const line of zlib.gunzipSync(fs.readFileSync(process.argv[2])).toString('utf8').trim().split('\n')){
  currentPacket=JSON.parse(line);captured=[];
  const proposal=adapter.prepare(currentPacket,currentPacket.gameClock);
  if(!wanted.has(currentPacket.sequence))continue;
  report.push({frame:currentPacket.sequence,chosen:proposal.tactical,strategy:proposal.strategy.mode,
    reason:proposal.diagnostics.decisionReason,basis:proposal.strategy.engagementBasis,
    own:currentPacket.own,enemies:currentPacket.visibleEnemies,
    variants:captured.map(({combo,options,value:v})=>({combo,key:comboKey(combo)+'/'+combo.gear,
      horizon:options.horizonSeconds,score:v.score,geometryCost:v.geometryCost,collision:v.collision,
      risk:v.risk,peak:v.peak,tailPressure:v.tailPressure,firstDanger:v.firstDanger,firstIntervention:v.firstIntervention,
      firstUseful:v.firstUseful,secondary:v.secondary,opportunity:v.opportunity,terminalPostureValue:v.terminalPostureValue,
      broadside:v.broadsideExposureSeconds,crossfire:v.crossfireSeconds,torpedo:v.closeTorpedoExposureSeconds,
      fromRange:v.initialTargetDistance,toRange:v.terminalTargetDistance,
      minimumClearance:Math.min(...v.rows.map(r=>clearance(r,currentPacket.publicMap))),
      firstLand:v.rows.find(r=>clearance(r,currentPacket.publicMap)<.4)?.t??null,
      ownPath:v.rows.map(({t,x,n,h,speed})=>({t,x,n,h,speed}))}))});
}
fs.writeFileSync('output/candidate-cause-review.json',JSON.stringify({gameInputs:0,frames:report},null,2));
for(const frame of report){
  const groups=new Map();for(const v of frame.variants){const prior=groups.get(v.key);if(!prior||v.score<prior.score)groups.set(v.key,v);}
  console.log(JSON.stringify({frame:frame.frame,chosen:frame.chosen,reason:frame.reason,
    variants:[...groups.values()].map(({ownPath,...r})=>r)}));
}
