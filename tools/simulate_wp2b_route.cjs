/* Offline prescribed transit through the same BattleDirector map routing, helm
   review and JS v8 integrator. All inputs are simulated. */
const fs=require('fs');
const {BattleDirector,routeTo,clearance}=require(process.env.WP2B_REFERENCE_DIRECTOR || '../wows_autopilot/battle_director.js');
const {bearing,seedBank}=require('../wows_autopilot/sustained_tactics.js');
const {create}=require('../wows_autopilot/board_planner.js');
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
const {model}=read('output/board-planner-input.json');
const bundle=read('output/wp-plans/WP2/motion-bundle.json');
const physics={...model,motion:{...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,yaw_tau:bundle.kinematics.yaw_tau_s},sharedMotion:bundle};
const trialFile=process.env.WP2B_TRIAL_DESIGN;
const trial=trialFile?read(trialFile):null;
const map=trial?trial.public_map:read('evidence/telemetry/trials/asymmetric-battle-20261206T110517292028Z/director-public-map.json');
const nominal=trial?trial.spawn:read('output/wp-reports/WP2b-map.json').reference_spawn;
const guarded=process.argv.includes('--guarded');
const estimated=process.argv.includes('--estimated');
const replies=guarded?require('readline').createInterface({input:process.stdin})[Symbol.asyncIterator]():null;
async function simulate(goal,shift,turn=null){
  const d=new BattleDirector(physics,{...map,searchWaypoints:[turn?.via||goal]},{navigationIntervalSeconds:1});
  let commitment=null;const bank=seedBank(physics,0);
  let own=create(physics).initial({id:'own',speed:0,x:nominal.x+shift.x,n:nominal.n+shift.n,h:nominal.h+shift.h});
  const applied={gear:0,rudder:0},events=[];let switchedAt=null,firstFast=null,firstEstimateFast=null,firstStart=null,minimum=Infinity,lastPulse=-Infinity,blocked=0;
  let combo={mode:'heading',heading:own.h,gear:0,target:null,side:1};
  for(let i=0;i<240;i++){
    const t=i*.5;
    let sensed=own;
    if(estimated){
      process.stdout.write(JSON.stringify({observe:true,t,own,applied})+'\n');
      const input=await replies.next();
      if(input.done)throw Error('observer closed');
      sensed={...own,...JSON.parse(input.value)};
    }
    if(firstEstimateFast===null && sensed.speed>17)firstEstimateFast=t;
    if(t>=3+shift.delay && (trial || i%2===0)){
      if(turn&&switchedAt===null&&Math.hypot(own.x-turn.via.x,own.n-turn.via.n)<=turn.switchDistance){d.map.searchWaypoints=[goal];switchedAt=t;}
      if(firstStart===null)firstStart=t;
      const obs={own:sensed,now:t,applied,enemies:[],torpedoes:[],bank,commitment,healthFraction:1,duelStrength:1,
        mainRangeKm:19.8,secondaryRangeKm:12.5,mainAmmo:'AP',battleStatus:'active'};
      let dec;
      if(trial){
        const target=d.map.searchWaypoints[0],route=routeTo(sensed,target,d.map);
        if(!route.reachable)throw Error('prescribed training route unreachable');
        const wp=route.points[0]||target;
        dec={combo:{target:null,side:1,mode:'heading',heading:bearing(sensed,wp),gear:4},
          strategy:{phase:'transit',goal:'prescribed_terrain_training'}};
        d.protectNavigation(obs,dec,wp,{force:true});
      } else dec=d.decide(obs);
      combo=dec.combo;commitment=combo;
      const guard=dec.strategy.navigationGuard;
      if(sensed.speed>17 && d.clearanceRecovery)events.push({t,speed:sensed.speed,hud:own.speed,gear:combo.gear,
        forward:guard?.eligibleForwardTurns??null,fallback:guard?.candidateCount!=null,min:guard?.projectedClearanceKm});
    }
    if(guarded){
      const wish=d.command(sensed,[],combo,t);
      const axis=wish.gear!==applied.gear?'gear':'rudder';
      const interval=axis==='gear'?.25:1;
      if(t<119.5&&applied[axis]!==wish[axis]&&t-lastPulse>=interval){
        process.stdout.write(JSON.stringify({validate:true,t,own,applied,wish})+'\n');
        const answer=await replies.next();
        if(answer.done)throw Error('guard input closed');
        if(JSON.parse(answer.value).allowed){
          applied[axis]+=Math.sign(wish[axis]-applied[axis]);lastPulse=t;
        } else blocked++;
      }
      own=d.planner.motion.step(own,applied.gear,applied.rudder,.5);
    } else own=d.planner.advance(own,applied,[],combo,.5,d.planner.motion,t);
    if(firstFast===null&&own.speed>17)firstFast=t+.5;
    minimum=Math.min(minimum,clearance(own,map));
  }
  return {shift,blocked,events,switchedAt,firstStart,firstEstimateFast,firstFast,actualMinimum:minimum,trigger:events[0]||null,forwardObserved:events.some(e=>e.forward>0),end:{x:own.x,n:own.n}};
}
const routes=[[11.9,4.6],[13.67,6],[10.0,3.8],[8,5],[17.8,5.5],[17,12],[20,13],[3,13],[7.1,17.5],[13.7,11.5],[19,9.4],[14.5,7.55]];
const turns=[];
for(const via of [{x:11.6,n:10.2},{x:13.9,n:10.6},{x:16.3,n:10.5},{x:10.7,n:10.5}]){
  for(const next of [[16.5,5.2],[10.4,6.7],[15,13],[10.8,5.8]]){
    const waypoint={x:next[0],n:next[1]};
    if(clearance(via,map)<.55||clearance(waypoint,map)<.55)continue;
    turns[routes.length]={via,switchDistance:.65};routes.push(next);
  }
}
for(const [x,n,r] of [[14.2,10.55,.65],[13.7,10.45,.45],[14.2,10.4,.5],
  [13.9,10.35,.45],[14.2,10.3,.8],[13.9,10.6,.35]]){
  turns[routes.length]={via:{x,n},switchDistance:r};routes.push([10.,6.9]);
}
for(const x of [13.2,13.5,13.8,14.1]){
  for(const n of [10.1,10.4,10.7]){
    for(const r of [.5,.8]){
      turns[routes.length]={via:{x,n},switchDistance:r};routes.push([10.4,6.7]);
    }
  }
}
if(trial){
  routes.length=0;turns.length=0;
  for(const route of trial.routes){
    turns[routes.length]={via:route.via,switchDistance:.8};routes.push([route.end.x,route.end.n]);
  }
}
const index=Number(process.argv[2]),count=Number(process.argv[3]||24);
const goal={x:routes[index][0],n:routes[index][1]};
async function main(){
const results=[];
for(let i=0;i<count;i++){
  const norm=j=>2*j/(count-1)-1;
  const shift=count===1?{x:0,n:0,h:0,delay:0}:{x:.2*norm(i),n:.2*norm((i*7+3)%count),h:10*norm((i*11+5)%count),delay:3*norm((i*5+1)%count)};
  if(process.argv.includes('--holdout')){
    const phase=2*Math.PI*i/count, radius=.2*(i%3===0?.5:1);
    Object.assign(shift,{x:radius*Math.cos(phase),n:radius*Math.sin(phase),
      h:10*norm((i*13+7)%count),delay:3*norm((i*9+3)%count)});
  }
  results.push(await simulate(goal,shift,turns[index]));
}
const hits=results.filter(r=>r.trigger);
const result={trainingCapture:trial?.capture_id??null,spawn:nominal,goal,turn:turns[index]||null,count,triggered:hits.length,forwardHits:hits.filter(r=>r.forwardObserved).length,results};
fs.writeFileSync((trial?trial.output_prefix:'output/wp-reports/WP2b-director-route-')+index+'-'+count+(guarded?'-guarded':'')+(estimated?'-estimated':'')+(process.argv.includes('--holdout')?'-holdout':'')+(process.env.WP2B_REFERENCE_DIRECTOR?'-before':'')+'.json',JSON.stringify(result,null,2));
console.log(JSON.stringify({goal,count,hits:hits.length,minimum:Math.min(...results.map(r=>r.actualMinimum))}));

if(guarded)process.stdin.destroy();
}
main().catch(e=>{console.error(e);process.exit(1);});
