/* Offline ship response to the normal director with one strategic destination. */
const fs=require('node:fs');
const {BattleDirector,clearance,routeTo}=require('../wows_autopilot/battle_director.js');
const {selectPlatformControl,steeringSafety}=require('../wows_autopilot/platform_safety.js');
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const {brakeOrder,selectStop,nextControls}=require('./shards_terminal_experiment.cjs');
const terminalExperiment=process.argv.includes('--terminal-experiment');
const delayedAck=process.argv.includes('--late-terminal-ack');
const timingGrid=process.argv.includes('--timing-grid');
const {rankNeutralStops,approachGear}=require('../wows_autopilot/terminal_braking.js');
const bundle=JSON.parse(fs.readFileSync(0,'utf8'));
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json'));
model.sharedMotion=bundle;
model.motion={...bundle.parameters,turning_radius_km:bundle.kinematics.turning_radius_km,yaw_tau:bundle.kinematics.yaw_tau_s};
const {arena,start}=JSON.parse(fs.readFileSync('output/wp-reports/WP3-Shards-search-binding.json'));
const goal={x:-3,n:-5}, map={...arena,searchWaypoints:[goal]}, dynamics=createDynamics(bundle);
const director=new BattleDirector(model,map,{navigationIntervalSeconds:1});
director.traceTerrainRanking=true;
const obstacles=map.obstacles.map(c=>({x:c.x+map.widthKm/2,n:c.n+map.heightKm/2,radius:c.radiusKm}));
let s={x:start[0],north:start[1],heading_deg:135,speed_knots:0,rudder_fraction:0,yaw_rate_deg_s:0,
    engine_power:0,engine_previous_gear:0,engine_downshift:false,course_slip_deg:0,turn_drag_fraction:0,engine_cruising:false};
let controls={telegraph:0,rudder:0},commitment=null, closest=Infinity, minGap=Infinity;
if(timingGrid){
  const [dx,dn,dh]=JSON.parse(process.argv[process.argv.indexOf('--timing-grid')+1]);
  s.x+=dx;s.north+=dn;s.heading_deg+=dh;
}
const rows=[];
const planned=timingGrid?routeTo({x:s.x,n:s.north},goal,map).points:[];
const approachFrom=planned.at(-2)||{x:s.x,n:s.north};
let program=null;
for(let now=0;now<=720;now++){
  const own={x:s.x,n:s.north,h:s.heading_deg,speed:s.speed_knots,rudder:s.rudder_fraction,yaw:s.yaw_rate_deg_s,
    power:s.engine_power,enginePreviousGear:s.engine_previous_gear,down:s.engine_downshift,courseSlip:s.course_slip_deg,
    turnDrag:s.turn_drag_fraction,cruising:s.engine_cruising,gear:controls.telegraph};
  const applied={gear:controls.telegraph,rudder:controls.rudder};
  const decision=director.decide({now,own,applied,bank:[],enemies:[],commitment,healthFraction:1,duelStrength:1,
    mainRangeKm:16,torpedoes:[],battleStatus:'active'});
  commitment=decision.combo;
  const order=director.command(own,[],commitment,now);
  const ctx={width:map.widthKm,height:map.heightKm,age:0,current:controls,initial:{...s,x:s.x+map.widthKm/2,north:s.north+map.heightKm/2},
    obstacles,contacts:[],tracks:[],existingHazards:[],jammed_axes:[]};
  const distance=Math.hypot(s.x-goal.x,s.north-goal.n),gap=clearance(own,map);
  if(timingGrid&&decision.strategy.navigation.route.length===1&&decision.strategy.navigationGuard.reason==='follow_clear_public_route')
    order.gear=approachGear(dynamics,s,controls,order.gear,distance);
  if(timingGrid&&decision.strategy.navigation.route.length>1&&decision.strategy.navigationGuard.reason==='follow_clear_public_route'){
    const waypoint=decision.strategy.navigation.waypoint;
    if(Math.hypot(s.x-waypoint.x,s.north-waypoint.n)<=.075&&order.gear<=0)order.gear=1;
  }
  if(terminalExperiment&&!program&&distance<2&&s.speed_knots>1&&decision.strategy.navigation.route.length===1){
    const candidate=selectStop(dynamics,s,controls,goal,.075);
    if(candidate)program={...candidate,at:now,reverseReleased:false};
  }
  if(program&&s.speed_knots<=1)program.reverseReleased=true;
  const desired=program?brakeOrder(s,now-program.at,program):{telegraph:order.gear,rudder:order.rudder};
  const choice=selectPlatformControl(dynamics,ctx,desired);
  const check=steeringSafety(dynamics,ctx,choice.selected);
  const guard=decision.strategy.navigationGuard;
  rows.push({now,x:s.x,n:s.north,h:own.h,speed:own.speed,distance,gap,applied,desired,selected:choice.selected,state:choice.state,allowed:check.allowed,
    motion:s,destination:decision.strategy.navigation,guard:guard.reason,ranking:guard.rankedFallback});
  closest=Math.min(closest,distance);minGap=Math.min(minGap,gap);
  if(gap<0||distance<=.075&&Math.abs(own.speed)<.05&&controls.telegraph===0&&controls.rudder===0&&Math.abs(s.rudder_fraction)<.025&&Math.abs(s.yaw_rate_deg_s)<.12)break;
  if(check.allowed&&!(delayedAck&&program&&(now-program.at)%2===0)){
    controls=nextControls(controls,choice.selected);
  }
  for(let k=0;k<4;k++){
    if(timingGrid&&(k===0||k===2)&&!program&&distance<2&&decision.strategy.navigation.route.length===1&&s.speed_knots>1){
      const current=k===0?{telegraph:applied.gear,rudder:applied.rudder}:controls;
      const stop=rankNeutralStops(dynamics,s,current,goal,approachFrom);
      if(stop.worst<=.075&&stop.cost<=.032&&stop.farthestAlong<=0){
        program={...stop,at:now+k*.25,motion:s,current,goal,approachFrom};
        break;
      }
    }
    s=dynamics.advance(s,controls,.25);
  }
  if(timingGrid&&(program||now>550))break;
}
if(timingGrid){
  const row=rows.at(-1);
  console.log(JSON.stringify({program,minGap,closest,last:row.now,final:{x:row.x,n:row.n,h:row.h,
    distance:row.distance,speed:row.speed,applied:row.applied,desired:row.desired,guard:row.guard,allowed:row.allowed,
    navigation:row.destination}}));
  process.exit(0);
}
const report={scope:'Director + JS steering safety; simulated acknowledged single-axis order per second; no Python execution gate or IO',program,closest,minGap,rows};
const name=delayedAck?'terminal-delayed-ack':terminalExperiment?'terminal-experiment':'dynamic-screen';
fs.writeFileSync('output/wp-reports/WP3-Shards-'+name+'.json',JSON.stringify(report));
console.log(JSON.stringify({closest,minGap,last:rows.at(-1),vetoes:rows.filter(r=>!r.allowed).length}));
