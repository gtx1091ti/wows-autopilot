// Dedicated training-only caller. This module loads the frozen director, not the WP2b candidate.
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const engine = process.argv[2];
const terrainTrial = process.argv[3]==='--wp2b';
const {BattleDirector,routeTo,clearance,segmentClear} = require(path.join(engine,'battle_director.js'));
const {bearing} = require(path.join(engine,'sustained_tactics.js'));
const canonical = JSON.parse(fs.readFileSync('output/board-planner-input.json')).model;
const offsets=[0,30,-30,60,-60,90,-90,135,-135,180];
function offset(p,heading,km) {
  const a=heading*Math.PI/180;
  return {x:p.x+km*Math.sin(a),n:p.n+km*Math.cos(a)};
}
class Route {
  constructor(points){this.points=points;this.index=0;}
  goal(own){
    if(this.index===0 && Math.hypot(own.x-this.points[0].x,own.n-this.points[0].n)<=.8)this.index=1;
    return this.points[this.index];
  }
}
function transit(d,obs,goal){
  const route=routeTo(obs.own,goal,d.map);
  if(!route.reachable)throw Error('training destination unreachable');
  const waypoint=route.points[0]||goal;
  const decision={combo:{target:null,side:1,mode:'heading',heading:bearing(obs.own,waypoint),gear:4},
    strategy:{phase:'transit',goal:'forced_open_water_training'}};
  d.protectNavigation(obs,decision,waypoint,{force:true});
  const forecast=d.navigationRollout(obs,decision.combo,waypoint);
  return {combo:decision.combo,minimum:forecast.minClear,guard:decision.strategy.navigationGuard,control:d.command(obs.own,obs.enemies,decision.combo,obs.now)};
}
function preflight(model,map,seed,points,seconds){
  if(!segmentClear(seed,points[0],map,1.5)||!segmentClear(points[0],points[1],map,1.5))return null;
  const d=new BattleDirector(model,map,{navigationIntervalSeconds:1}),route=new Route(points);
  let own={...seed},applied={gear:0,rudder:0};let combo,minimum=clearance(seed,map);
  for(let i=0;i<2*seconds;i++){
    const now=i*.5;
    if(i%2===0){
      const action=transit(d,{own,applied,enemies:[],torpedoes:[],now},route.goal(own));
      combo=action.combo;minimum=Math.min(minimum,action.minimum);
    }
    own=d.planner.advance(own,applied,[],combo,.5,d.planner.motion,now);
    minimum=Math.min(minimum,clearance(own,map));
    if(minimum<=1.5)return null;
  }
  if(route.index!==1)return null;
  // Forecast WP2c neutralization, then reserve the measured +4% time allowance.
  let stopped=null;
  for(let i=0;i<240;i++){
    if(i%2===0){
      if(applied.gear)applied.gear-=Math.sign(applied.gear);
      else if(applied.rudder)applied.rudder-=Math.sign(applied.rudder);
    }
    own=d.planner.motion.step(own,applied.gear,applied.rudder,.5);
    minimum=Math.min(minimum,clearance(own,map));
    if(minimum<=1.5)return null;
    if(!applied.gear&&!applied.rudder&&Math.abs(own.speed)<.05&&Math.abs(own.rudder)*Math.PI/6<=.01){
      stopped=(i+1)*.5;break;
    }
  }
  return stopped!==null && stopped*1.04+1<120?{minimum,stopSeconds:stopped,stopAllowance:stopped*1.04}:null;
}
let director,route,context,platformDynamics,last=-1;
function handle(p){
  if(p.forcedTrainingRoute!==true||p.battleType!=='TrainingBattle'||p.scenario!=='domination_3point'||p.mapName!=='IDS_SPACES/22_TIERRA_DEL_FUEGO')throw Error('training map or scenario mismatch');
  if(!Number.isInteger(p.sequence)||p.sequence<=last||!Number.isFinite(p.gameClock))throw Error('stale route observation');
  let binding=null;
  if(!director){
    const b=p.bundle,model={...canonical,motion:{...b.parameters,turning_radius_km:b.kinematics.turning_radius_km,yaw_tau:b.kinematics.yaw_tau_s},sharedMotion:b};
    if(p.steeringSafetyContext)platformDynamics=require(path.join(engine,'shared_motion.js')).createDynamics(b);
    if(p.map.mapName!==p.mapName || p.own.speed!==0 || p.applied.gear!==0 || p.applied.rudder!==0)throw Error('stopped smoke start required');
    if(terrainTrial){
      const cfg=p.terrainTrial;
      if(!cfg||cfg.geometry!==p.geometry||Math.hypot(p.own.x-cfg.spawn.x,p.own.n-cfg.spawn.n)>.2||
         Math.abs(((p.own.h-cfg.spawn.h+540)%360)-180)>10)throw Error('WP2b actual spawn or geometry differs from frozen design');
      const points=[cfg.via,cfg.end];
      if(!points.every(q=>q&&Number.isFinite(q.x)&&Number.isFinite(q.n)&&clearance(q,p.map)>.55))throw Error('invalid prescribed terrain waypoints');
      binding={points,geometry:p.geometry};
    } else for(const angle of offsets){
      const h=p.own.h+angle,via=offset(p.own,h,2.2),end=offset(via,h+10,5.0);
      const proof=preflight(model,p.map,p.own,[via,end],75);
      if(proof){binding={points:[via,end],offset:angle,proof};break;}
    }
    if(!binding)throw Error('no smoke route above 1.5 km clearance');
    route=new Route(binding.points);director=new BattleDirector(model,p.map,{navigationIntervalSeconds:1});context=p.battleId;director.traceTerrainRanking=terrainTrial;
  }
  if(p.battleId!==context)throw Error('route context changed');
  last=p.sequence;
  const goal=route.goal(p.own),result=transit(director,{own:p.own,applied:p.applied,enemies:p.enemies,torpedoes:[],now:p.gameClock},goal);
  let platformSafety=null;
  if(p.steeringSafetyContext&&platformDynamics&&!p.own.obstructed&&!result.guard?.inheritedObstacleIndices){
    if(p.steeringSafetyContext.source_sequence!==p.sequence)throw Error('stale steering safety context');
    const order={telegraph:result.control.gear,rudder:result.control.rudder};
    platformSafety={...require(path.join(engine,'platform_safety.js')).selectPlatformControl(platformDynamics,p.steeringSafetyContext,order),
                    requested:order,sourceSequence:p.sequence};
    if(platformSafety.selected)result.control={gear:platformSafety.selected.telegraph,rudder:platformSafety.selected.rudder};
  }
  return {binding,index:route.index,goal,minimum:result.minimum,...(terrainTrial?{terrainGuard:result.guard,terrainRecovery:director.clearanceRecovery}:{}),status:'planning_proposal',battleId:context,
    sourceSequence:last,issuedAt:p.gameClock,expiresAt:p.gameClock+1.5,tactical:result.combo,
    execution:{steeringProposal:result.control,platformSafety,fireTarget:null},integrationVetoes:[]};
}
readline.createInterface({input:process.stdin}).on('line',line=>{
  try{process.stdout.write(JSON.stringify(handle(JSON.parse(line).packet))+'\n');}
  catch(e){process.stdout.write(JSON.stringify({error:e.message})+'\n');}
});
