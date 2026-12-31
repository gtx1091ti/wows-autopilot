'use strict';
// Shared time-based steering, independent of ship role, weapon and target.
// An order serialized in a strategic plan can never inject a raw rudder.
const pulseRudder=Symbol('local short manoeuvre rudder');
function pulseOrder(base,command,heading){
  if(!Number.isInteger(command.gear)||command.gear< -1||command.gear>4||
     !Number.isInteger(command.rudder)||Math.abs(command.rudder)>2||!Number.isFinite(heading))
    throw Error('invalid short manoeuvre');
  return {mode:'heading',heading,gear:command.gear,target:base.target,
          side:base.side,[pulseRudder]:command.rudder};
}
function directHelm(order){
  if(!Number.isInteger(order[pulseRudder]))return null;
  return {gear:order.gear,rudder:order[pulseRudder]};
}
// One observed wave can require more than one power and helm setting.
// All times are in the same game-clock domain as the measured projectiles.
const step=.5, snap=t=>Math.round(t/step)*step;
function roundKey(p){
  if(!Number.isInteger(p.shotId)||p.source==null&&p.sourceVehicle==null)return null;
  return [p.sourceVehicle??p.source,p.ammo,p.shotId].join('/');
}
function commandAt(program,t){
  if(!program||t>=program.duration)return null;
  return program.change&&t>=program.change.after?program.change:program;
}
function remember(program,obs,rounds){
  const arrivals=new Map();
  for(const p of rounds){
    const key=roundKey(p);
    if(key)arrivals.set(key,obs.now+p.eta);
  }
  return arrivals.size?{battle:obs.battleId,sample:obs.now,arrivals,program}:null;
}
function remainingResponse(previous,obs,rounds){
  if(!previous||previous.battle!==obs.battleId||!(obs.now>previous.sample&&
       obs.now-previous.sample<=1.5))return null;
  const elapsed=obs.now-previous.sample,prior=previous.program;
  const active=commandAt(prior,elapsed);
  if(!active)return null;
  let latest=0;
  for(const p of rounds){
    const key=roundKey(p);
    if(key&&Math.abs(previous.arrivals.get(key)-obs.now-p.eta)<=.75)latest=Math.max(latest,p.eta);
  }
  const duration=Math.min(prior.duration-elapsed,latest);
  if(!(duration>0))return null;
  const next={gear:active.gear,rudder:active.rudder,duration};
  if(active===prior&&prior.change&&prior.change.after-elapsed<duration)
    next.change={...prior.change,after:prior.change.after-elapsed};
  return next;
}
function effort(program,normal){
  const work=({gear,rudder},t)=>t*(.007*Math.abs(gear-normal.gear)+.011*Math.abs(rudder-normal.rudder));
  const b=program.change;
  return b?work(program,b.after)+work(b,program.duration-b.after):work(program,program.duration);
}

function combinations(obs,env,normal,first,last,visit){
  if(first<1.5||last<2)return;
  // Include the current motion as a prefix, even if holding it through
  // impact is fatal. Do not choose a first leg using its solo outcome.
  const until=Math.ceil(last/step)*step;
  const response=env.response;
  const changeTimes=new Set([Math.max(step,snap(first/3)),Math.max(step,snap(first-response))]);
  if(last-first>response)changeTimes.add(Math.max(step,snap(first)));
  const gears=new Set([-1,0,4]),rudders=[-2,0,2];
  const held=obs.applied;
  for(const after of changeTimes){
    if(after>=until-step/2)continue;
    // Equal control prefixes through the switch lead to one identical
    // state, even if their eventual requested detents were different.
    const prefix=new Map();
    const n=Math.round(after/step);
    function add(gear,rudder){
      const g=held.gear+Math.sign(gear-held.gear)*Math.min(n,Math.abs(gear-held.gear));
      const r=held.rudder+Math.sign(rudder-held.rudder)*Math.min(n,Math.abs(rudder-held.rudder));
      const key=5*g+r;
      if(!prefix.has(key))prefix.set(key,{gear,rudder});
    }
    add(normal.gear,normal.rudder);add(held.gear,held.rudder);
    for(const gear of gears)for(const rudder of rudders)add(gear,rudder);
    for(const a of prefix.values())for(const gear of gears)for(const rudder of rudders){
      if(gear===a.gear&&rudder===a.rudder)continue;
      visit({...a,duration:until,change:{after,gear,rudder}},false);
    }
  }
}
function searchPrograms(obs,env,normal,rounds,visit,{multi=true,maximum=Infinity}={}){
  const first=Math.min(...rounds.map(p=>p.eta));
  const last=Math.min(maximum,Math.max(...rounds.map(p=>p.eta)));
  if(!(last>0))return;
  const durations=new Set([1.,2.,3.5,5.,7.,10.,14.,Math.floor(first/step)*step,
    snap(first-env.response),Math.ceil(last/step)*step]);
  for(const duration of durations){
    if(duration<step||duration>last+step||duration>maximum)continue;
    for(const gear of [4,3,2,1,0,-1])for(const rudder of [0,-1,1,-2,2]){
      if(gear===normal.gear&&rudder===normal.rudder)continue;
      visit({gear,rudder,duration},false);
    }
  }
  if(multi)combinations(obs,env,normal,Math.min(first,last),last,visit);
}

// All candidate controls advance through the same latched actuator and
// fitted dynamics as the normal planner. A delayed forecast retains the
// currently applied order at the start, without restarting the clock.
function forecast(planner,obs,base,phase,seconds,memo,delay=0){
  const applied={...obs.applied,navigationWait:Math.max(delay,obs.applied.navigationWait||0)};
  const points=[obs.own];
  const first=phase&&pulseOrder(base,phase,obs.own.h);
  const next=phase?.change&&pulseOrder(base,phase.change,obs.own.h);
  const follow=base.next&&{mode:'heading',gear:base.next.gear,heading:base.next.heading};
  let ship=obs.own;
  for(let i=0;i<seconds;i+=step){
    const active=commandAt(phase,i);
    const nominal=follow&&i+1.e-6>=base.next.after?follow:base;
    const order=!active?nominal:active===phase?first:next;
    ship=planner.advance(ship,applied,obs.enemies,order,step,planner.motion,obs.now+i,memo);
    points.push(ship);
  }
  return points;
}
module.exports={commandAt,remember,remainingResponse,effort,searchPrograms,forecast,
                pulseOrder,directHelm};
