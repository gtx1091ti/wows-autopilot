/* One fixed twelve-contact/two-motion-branch worker allocation stress case. */
const fs=require('node:fs'),crypto=require('node:crypto');
const {SustainedPlanner,seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {createSecondaryAllocation,loadSecondaryBundle}=require('./director_training_worker.cjs');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const {bundle}=loadSecondaryBundle(),samples=[];
for(let repeat=0;repeat<4;repeat++){
  const allocator=createSecondaryAllocation(bundle);allocator.reset({secondaryRangeKm:12.5});
  const planner=new SustainedPlanner(model,{navigationIntervalSeconds:1,secondaryAllocator:allocator.allocation});
  const own=planner.motion.initial({x:0,n:0,h:0,speed:30});own.gear=4;
  const enemies=Array.from({length:12},(_,k)=>{
    const b=(20+k*29)*Math.PI/180,d=9+k*.4;
    return {id:'E'+k,kind:'Battleship',x:Math.sin(b)*d,n:Math.cos(b)*d,h:200,speed:25,yaw:k===0?.8:0,
      visible:true,active:true,hp:100,profile:{main:1,brawl:.5,closeRange:9,range:24,maxSpeed:35,maxTurn:2,
        maxAcceleration:1,opportunity:1,torpedoCapable:false,binding:{kind:'Battleship',baseHealth:97200}}};
  });
  const observation={now:100,own,enemies,bank:seedBank(model,38,127),applied:{gear:4,rudder:0,navigationWait:1},
    commitment:{target:'E0',side:1,mode:'track',angle:38,gear:4},healthFraction:1,duelStrength:1,bounds:24,mainRangeKm:16};
  const start=performance.now(),decision=planner.decide(observation);
  samples.push({repeat,milliseconds:performance.now()-start,alternatives:decision.alternativeCount,
    forecastHorizon:decision.strategy.predictionHorizon,branchCount:decision.forecast.branchCount,
    selected:decision.combo,cache:allocator.diagnostics()});
}
const values=samples.slice(1).map(r=>r.milliseconds),maximum=Math.max(...values),mean=values.reduce((a,b)=>a+b,0)/values.length;
const report={scenario:'twelve visible battleships, one turning, two motion hypotheses times three hull hypotheses',
  samples,warm_mean_ms:mean,warm_max_ms:maximum,first_call_ms:samples[0].milliseconds,
  proposal_lifetime_ms:1500,assumed_preexisting_frame_age_ms:500,
  warm_remaining_before_ipc_and_input_ms:1500-500-maximum,
  compute_target_below1000ms:maximum<1000,live_deadline_guaranteed:false,clientInputs:0,
  sourceHashes:Object.fromEntries(['tools/director_training_worker.cjs','wows_autopilot/sustained_tactics.js','wows_autopilot/secondary_battery.js']
    .map(p=>[p,crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex')]))};
fs.writeFileSync('output/director-secondary-allocator-benchmark.json',JSON.stringify(report,null,2));
console.log(JSON.stringify({mean_ms:mean,max_ms:maximum,cold_ms:samples[0].milliseconds,
  remaining_after500ms_frame_age_ms:report.warm_remaining_before_ipc_and_input_ms,below1000:report.compute_target_below1000ms}));
