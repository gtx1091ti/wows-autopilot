/* Post-hoc only: replay the real observation stream in separate JS directors. */
const fs=require('fs'),path=require('path');
const {bearing}=require('../wows_autopilot/sustained_tactics.js');
const read=p=>JSON.parse(fs.readFileSync(p,'utf8'));
const [dataFile,baselineDir,output]=process.argv.slice(2),data=read(dataFile);
const canonical=read('output/board-planner-input.json').model,b=read('output/wp-plans/WP2/motion-bundle.json');
const model={...canonical,motion:{...b.parameters,turning_radius_km:b.kinematics.turning_radius_km,yaw_tau:b.kinematics.yaw_tau_s},sharedMotion:b};
const libs=[require(path.join(baselineDir,'battle_director.js')),require('../wows_autopilot/battle_director.js')];
const gearCap=process.argv.includes('--gear-cap');
if(gearCap)libs[0]=libs[1];
const ds=libs.map((m,i)=>{
  const config=structuredClone(model);
  if(gearCap&&i===1)config.sharedMotion.kinematics.turn_drag_gear_cap=true;
  return new m.BattleDirector(config,data.map,{navigationIntervalSeconds:1});
});
if(gearCap)for(const d of ds)d.traceTerrainRanking=true;
const index=[0,0];
const result=[];
for(const r of data.rows){
  const comparison=ds.map((d,k)=>{
    const own=r.pose,applied={gear:r.observed.telegraph,rudder:r.observed.rudder};
    if(index[k]===0&&Math.hypot(own.x-data.via.x,own.n-data.via.n)<=.8)index[k]=1;
    const target=index[k]?data.end:data.via;
    const route=libs[k].routeTo(own,target,data.map);
    if(!route.reachable)throw Error('recorded route now unreachable');
    const wp=route.points[0]||target;
    const obs={own,applied,enemies:r.enemies,torpedoes:[],now:r.clock};
    const dec={combo:{target:null,side:1,mode:'heading',heading:bearing(own,wp),gear:4},strategy:{phase:'transit',goal:'forced_open_water_training'}};
    d.protectNavigation(obs,dec,wp,{force:true});
    const command=d.command(own,obs.enemies,dec.combo,obs.now);
    const pathcheck=d.navigationRollout(obs,dec.combo,wp);
    if(k===(gearCap?0:1) && (command.gear!==r.desired.telegraph||command.rudder!==r.desired.rudder||
      Math.abs(pathcheck.minClear-r.minimum)>1e-8))throw Error('candidate reproduction diverges at '+r.sequence);
    let s={...own},a={...applied};
    const points=[];
    for(let step=0;step<=32;step++){
      points.push([s.x,s.n]);
      if(step<32)s=d.planner.advance(s,a,obs.enemies,dec.combo,.5,d.planner.motion,obs.now+step*.5);
    }
    return {command,points,minimum:pathcheck.minClear,reason:dec.strategy.navigationGuard?.reason||null,guard:dec.strategy.navigationGuard};
  });
  const [old,now]=comparison;
  const separation=old.points.map(([x,y],i)=>Math.hypot(x-now.points[i][0],y-now.points[i][1])*1000);
  result.push({sequence:r.sequence,clock:r.clock,old_command:old.command,new_command:now.command,
    same_path_within_roundoff:Math.max(...separation)<1e-6,max_separation_m:Math.max(...separation),
    old_minimum:old.minimum,new_minimum:now.minimum,
    ...(gearCap&&JSON.stringify(old.command)!==JSON.stringify(now.command)?{before_guard:old.guard,after_guard:now.guard}: {})});
}
fs.writeFileSync(output,JSON.stringify(result,null,2));
