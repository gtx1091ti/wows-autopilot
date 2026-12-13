// Out-of-sample duration, enemy behavior and own-motion model mismatch checks.
const fs=require('node:fs');
const {scenarios,run,model}=require('./rehearse_sustained.cjs');
const scenes=scenarios(),cases=[];
for(const id of ['stable','turn-far','brawler','reinforcement','target-lost','hidden-rush'])for(const factor of [.8,1.2]){
  const scene=structuredClone(scenes.find(s=>s.id===id));scene.duration=300;
  const truthModel=structuredClone(model);truthModel.motion.turning_radius_km*=factor;
  const adaptive=run(scene,'adaptive',{truthModel}),baseline=run(scene,'fixed',{truthModel});
  cases.push({id,factor,duration:300,adaptive:adaptive.summary,baseline:baseline.summary,
    pressureRatio:adaptive.summary.pressureIntegral/baseline.summary.pressureIntegral,
    dominated:adaptive.summary.pressureIntegral>baseline.summary.pressureIntegral*1.05&&adaptive.summary.opportunity<baseline.summary.opportunity*.95});
}
const result={cases,unfavorableCases:cases.filter(c=>c.dominated).map(c=>({id:c.id,factor:c.factor})),
  note:'Truth turning radius differs from the radius known to the planner; pressure and opportunities remain synthetic indices.',gameInputs:0};
fs.writeFileSync('output/sustained-stress.json',JSON.stringify(result,null,2));console.log(JSON.stringify(result));
