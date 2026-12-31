'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {execFileSync}=require('node:child_process');
const {resolve}=require('node:path');
const {commandAt,remember,remainingResponse,searchPrograms,forecast,pulseOrder,directHelm}=require('../wows_autopilot/short_maneuver');
const {retained,lifeWindow,fireWindow,routeAdvance,times}=require('../wows_autopilot/gunboat_continuity');
const {ContactHealthHistory}=require('../wows_autopilot/contact_health_history');
const {BattleDirector}=require('../wows_autopilot/battle_director');
const {ownModel,battery}=require('../wows_autopilot/fleet_weapons');
const {model:defaults}=require('../output/board-planner-input.json');
const {seedBank,RolloutMemo}=require('../wows_autopilot/sustained_tactics');
const {incomingResponse}=require('../wows_autopilot/engagement_maneuver');
const {projectileProfile}=require('../wows_autopilot/gunnery');
const [bb,ca,dd]=[4074714928,3539908432,4074649424];
const bundles=JSON.parse(execFileSync(process.env.PYTHON||'python',['-B','-c',
 'import json;from wows_autopilot.fleet_motion import fleet_model,resolve;'+
 'print(json.dumps({k:fleet_model(resolve(k))[1] for k in [4074714928,3539908432,4074649424]}))'],
 {cwd:resolve(__dirname,'..'),encoding:'utf8'}));
const map={mapName:'IDS_SPACES/00_CO_OCEAN',widthKm:36,heightKm:36,obstacles:[],searchWaypoints:[{x:0,n:7}]};
const base={mode:'heading',gear:4,heading:0,target:null,side:1};
function setup(id){
 const model=ownModel(defaults,bundles[id],id),director=new BattleDirector(model,map,{navigationIntervalSeconds:.5});
 const planner=director.planner;planner.independentHelm=true;
 const own={x:0,n:0,h:0,yaw:0,gear:4,speed:30,rudder:0,courseSlip:0,turnDrag:0,enginePreviousGear:4,power:1,down:false,cruising:false};
 const obs={battleId:'proof',now:22,enemies:[],own,bank:seedBank(model,90),applied:{gear:4,rudder:0},allies:[],torpedoes:[],healthFraction:1,
  mapBounds:{xmin:-18,xmax:18,nmin:-18,nmax:18},combatProfile:model.combatProfile,mainRangeKm:battery(id).main_range_m/1000};
 return {director,planner,obs,env:{response:1/model.motion.rudder_rate_per_second}};
}

test('same wave and two independent actuator stages retain one release clock',()=>{
 const program={gear:4,rudder:1,duration:4,change:{after:1.5,gear:-1,rudder:-2}};
 const rounds=[{sourceVehicle:17,source:'X',shotId:48,ammo:11,eta:5.8}];
 const o={battleId:'one',now:10};
 const carry=remember(program,o,rounds);
 assert.equal(commandAt(program,1.49).gear,4);
 assert.equal(commandAt(program,1.5).gear,-1);
 assert.equal(commandAt(program,4),null);
 assert.equal(remainingResponse(carry,{...o,now:10.2},[]),null);
 assert.equal(remainingResponse(carry,{...o,battleId:'new',now:10.2},rounds),null);
 for(const patch of [{sourceVehicle:18},{shotId:49},{ammo:12},{eta:8.2}])
  assert.equal(remainingResponse(carry,{...o,now:10.2},[{...rounds[0],...patch}]),null);
 o.now+=1;rounds[0].eta-=1;
 const a=remainingResponse(carry,o,rounds);
 assert.equal(a.change.after,.5);assert.equal(a.duration,3);
 const next=remember(a,o,rounds);
 o.now+=1;rounds[0].eta-=1;
 assert.deepEqual(remainingResponse(next,o,rounds),{gear:-1,rudder:-2,duration:2});
 assert.equal(remainingResponse(next,{...o,now:14},rounds),null);
 assert.equal(directHelm(JSON.parse(JSON.stringify(pulseOrder(base,program,0)))),null);
});

test('same detents use the active acceleration, rudder and hull for three roles',()=>{
 const displacement=[];
 for(const ship of [bb,ca,dd]){
  const {planner,obs,env}=setup(ship);
  const pulse={gear:4,rudder:-2,duration:8};
  const points=forecast(planner,obs,base,pulse,8,new RolloutMemo(.5));
  displacement.push(Math.abs(points.at(-1).x));
  const delayed=forecast(planner,obs,base,pulse,8,new RolloutMemo(.5),.5);
  assert.ok(Math.abs(delayed.at(-1).x)<displacement.at(-1));
  assert.equal(obs.applied.rudder,0);
  assert.deepEqual(planner.command(obs.own,[],pulseOrder(base,pulse,0),obs.now,obs.applied),
                   {gear:4,rudder:-2});
  const moves=[];
  obs.own={...obs.own,speed:0,gear:0,enginePreviousGear:0,power:0};
  obs.applied={gear:0,rudder:0};
  searchPrograms(obs,env,obs.applied,[{eta:8}],p=>moves.push(p));
  assert.ok(moves.some(p=>p.gear===4&&p.change?.gear===-1&&p.change.rudder===-2));
  assert.ok(moves.some(p=>p.gear===4&&p.change?.gear===-1&&p.change.rudder===2));
  const v=forecast(planner,obs,base,{gear:4,rudder:2,duration:4,change:{after:2,gear:-1,rudder:-2}},10);
  assert.ok(v[4].speed>0);
  assert.ok(v[8].gear<v[4].gear);
  assert.equal(v.at(-1).gear,4);
 }
 assert.ok(displacement[2]>displacement[1]&&displacement[1]>displacement[0]);
});

test('armor and exit checks accept physical impulse courses without mutating the strategic order',()=>{
 for(const [id,arc,eta,offset]of [[bb,180,3,0],[ca,120,14,-.08]]){
  const {director,planner,obs}=setup(id);
  const rollout=(order,resume,delay)=>director.navigationRollout(obs,order,{x:0,n:7},null,true,resume,null,{points:[],delay});
  const p=rollout(base,null,0).points[eta*2],r=arc*Math.PI/180;
  const ray={eta,x:p.x+offset*Math.cos(r),n:p.n+offset*Math.sin(r),
    ux:-Math.sin(r),un:-Math.cos(r),source:'A',sourceVehicle:1,shotId:1,group:2,ammo:4238328784,travelKm:10,
    descending:[[-.23,-.345,38],[-.17,-.255,27],[-.11,-.165,17],[-.05,-.075,8],[0,0,0]],slope:.11,horizontalKmS:1.5,
    profile:projectileProfile(4238328784)};
  obs.impacts=new Map([[2*eta,[ray]]]);
  const d=incomingResponse(planner,obs,base,rollout,.1,null,()=>false);
  assert.ok(d.note.poseCandidates>0&&d.note.selected&&d.note.input);
  assert.equal(d.note.originalTarget,base.target);
  assert.ok(d.note.before>d.note.after&&d.note.delayedBefore>d.note.delayedAfter);
  assert.ok(d.program.pulse);
  const order=director.command(obs.own,[],d.action,obs.now,obs.applied);
  assert.deepEqual(order,{gear:d.note.input.gear,rudder:d.note.input.rudder});
  assert.equal(directHelm(base),null);
  assert.equal(incomingResponse(planner,{...obs,evasionCommitted:true},base,rollout,.1,null,()=>false),null);
 }
});

test('position debt never rewards losing a viable lane; an observed handoff uses the next course',()=>{
 const h=new ContactHealthHistory();
 const ship={id:'B',active:true,visible:true,hpAbsolute:50000};
 for(let i=0;i<=4;i++)h.update(i,[{...ship,hpAbsolute:i===4?12000:50000}]);
 assert.equal(lifeWindow(h,'B'),null);
 for(let i=5;i<=12;i++)h.update(i,[{...ship,hpAbsolute:16000-i*1000}]);
 const life=lifeWindow(h,'B');
 assert.ok(life.seconds<10&&retained(life,40)===0);
 h.update(13,[{...ship,hpAbsolute:7000}]);assert.equal(lifeWindow(h,'B'),null);
 const seq=(id,margin,angle,life)=>({tr:{e:{id},large:true,life},future:0,
      timeline:times.map(t=>({margin,angle,reward:0,flight:5,open:0}))});
 const one=seq('A',1,40,life);
 const aligned=seq('B',-2,0,null);
 const leaving=seq('B',-4,130,null);
 const env={top:36,traverse:20,radius:.7};
 const reach=fireWindow(one,[one,aligned],env);
 const loss=fireWindow(one,[one,leaving],env);
 assert.ok(reach.debt<loss.debt&&reach.change.id==='B');
 assert.equal(fireWindow({...one,tr:{...one.tr,life:null}},[aligned],env).debt,0);
 const transit={waypoint:{x:0,n:1},following:{x:0,n:5}};
 const position={x:0,n:3,h:0};
 assert.equal(routeAdvance({x:0,n:0},position,transit,{straight:()=>true}).progress,3);
 assert.equal(routeAdvance({x:0,n:0},position,transit,{straight:()=>false}).progress,-1);
});
