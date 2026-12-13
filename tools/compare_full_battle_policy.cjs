/* Controlled comparison: identical environment, visibility, repairs, ammunition
   policy and physical executor; only the tactical planner implementation differs. */
const fs=require('node:fs'),crypto=require('node:crypto');
const {run}=require('./rehearse_full_battle.cjs');
const {scenarios}=require('../wows_autopilot/full_battle_environment.js');
const {SustainedPlanner:Frozen}=require('../output/failure-baseline/sustained_tactics.js');
const selected=process.argv.slice(2),reports=[];
for(const scene of scenarios().filter(s=>(!selected.length?['open-32-complete','islands-36-complete']:selected).includes(s.id))){
  const base=run(scene,{incomingEnabled:true,progress:true,plannerFactory:(m,o)=>new Frozen(m,o),policyName:'frozen_pre_fix_tactics'});
  const current=run(scene,{incomingEnabled:true,progress:true});
  fs.writeFileSync('output/full-battle/'+scene.id+'-policy-baseline.json',JSON.stringify(base));
  fs.writeFileSync('output/full-battle/'+scene.id+'-incoming.json',JSON.stringify(current));
  const row={id:scene.id,baseline:base.summary,current:current.summary,
    invariants:{sameScene:JSON.stringify(base.scene)===JSON.stringify(current.scene),sameEnvironment:JSON.stringify(base.environment.assumptions)===JSON.stringify(current.environment.assumptions),
      sameImplementationExceptPlanner:JSON.stringify(base.implementationHashes)===JSON.stringify(current.implementationHashes)},
    frozenPolicyHashes:Object.fromEntries(['sustained_tactics.js','board_planner.js','engagement_damage.js'].map(name=>
      [name,crypto.createHash('sha256').update(fs.readFileSync('output/failure-baseline/'+name)).digest('hex')]))};
  reports.push(row);console.log(JSON.stringify({comparison:row}));
}
fs.writeFileSync('output/full-battle/policy-comparison.json',JSON.stringify({clientInputs:0,reports,
  scope:'controlled synthetic policy comparison, not measured live win-rate or proof of a global optimum'},null,2));
