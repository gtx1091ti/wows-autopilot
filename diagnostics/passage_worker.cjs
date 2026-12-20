'use strict';
// Offline only. Evaluate transit orders, never call a client / input API.
const readline=require('node:readline'),path=require('node:path');
const {BattleDirector}=require('../wows_autopilot/battle_director');
const {bearing}=require('../wows_autopilot/sustained_tactics');
const {FieldRouter}=require('../wows_autopilot/field_router');
const {TerrainField}=require('../wows_autopilot/terrain_field');
const {createDynamics}=require('../wows_autopilot/shared_motion');
const {selectPlatformControl}=require('../wows_autopilot/platform_safety');
const {ownModel}=require('../wows_autopilot/fleet_weapons');
const base=require('../output/board-planner-input.json').model;
const list=require('../output/wp-reports/WP14-packed-fields.json');
const margins=require('../output/wp-reports/WP14-measured-margins.json');
let engine;
function init({bundle,space,hull,goal}){
  const dynamics=createDynamics(bundle);
  const model=ownModel(base,bundle,bundle.identity.ship_parameter_id);
  const field=new TerrainField(path.resolve(__dirname,'../output/map-distance-fields/packed'),list[space],hull);
  const router=new FieldRouter(field,{margin:margins.route_clearance_km,trackingKm:margins.envelope_tracking_km,
    manoeuvreKm:margins.manoeuvre_clearance_km,nearShoreSpeedRatio:margins.near_shore_speed_ratio});
  const director=new BattleDirector(model,{widthKm:field.width,heightKm:field.height,mapName:space,obstacles:[]});
  director.setFieldRouter(router);
  director.departureEstablished=true;
  director.planner.independentHelm=true;
  engine={director,dynamics,field,router,goal};
  return {fieldId:field.fieldId,trackingKm:router.trackingKm};
}
function decide(context){
  const {director,dynamics,field,router,goal}=engine;
  const s=context.initial;
  const own={x:s.x-field.width/2,n:s.north-field.height/2,h:s.heading_deg,speed:s.speed_knots,
    rudder:s.rudder_fraction,yaw:s.yaw_rate_deg_s,power:s.engine_power,gear:context.current.telegraph,
    enginePreviousGear:s.engine_previous_gear,down:s.engine_downshift,courseSlip:s.course_slip_deg,
    turnDrag:s.turn_drag_fraction,cruising:s.engine_cruising,rebuilding:s.engine_rebuilding,boostRemainingS:s.boost_remaining_s};
  const obs={own,applied:{gear:context.current.telegraph,rudder:context.current.rudder},
    now:context.t,enemies:[],allies:[],torpedoes:[],unresolvedTorpedoCount:0};
  const route=router.route(own,goal);
  if(!route.reachable)throw Error('unreachable water route');
  const point=route.points[0]||goal;
  const order={combo:{target:null,side:1,mode:'heading',heading:bearing(own,point),gear:4},strategy:{phase:'transit'}};
  director.protectNavigation(obs,order,point,{force:true,destination:goal});
  const wish=director.planner.command(own,[],order.combo,obs.now,obs.applied);
  const guard=selectPlatformControl(dynamics,{...context,terrainField:field,fieldBufferKm:router.trackingKm,
    forwardTransit:true,independent_helm:true,safeSpeed:Math.abs(own.speed)},{telegraph:wish.gear,rudder:wish.rudder});
  // No degraded certificate is accepted in this diagnostic.
  const usable=['clear','alternative_checked'].includes(guard.state);
  return {controls:usable?guard.selected:context.current,guard:guard.selectionReason||guard.state,
    wide:!!order.strategy.navigationGuard?.waterRoute,heading:order.combo.heading};
}
readline.createInterface({input:process.stdin}).on('line',line=>{
  const packet=JSON.parse(line);
  console.log(JSON.stringify(packet.bundle?init(packet):decide(packet)));
});
