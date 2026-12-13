'use strict';
const fs=require('node:fs');
const {TerrainField}=require('../wows_autopilot/terrain_field.js');
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
const packet=JSON.parse(fs.readFileSync(0,'utf8'));
const field=new TerrainField('output/map-distance-fields/packed',packet.descriptor);
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const planner=new SustainedPlanner({...model,sharedMotion:packet.bundle},{navigationIntervalSeconds:1});
const margins=JSON.parse(fs.readFileSync('output/wp-reports/WP14-measured-margins.json'));
const {entry,exit}=packet;
const outHeading=Math.atan2(exit.x-entry.x,exit.n-entry.n)*180/Math.PI;
const {evaluateEntry}=require('../wows_autopilot/route_entry.js');
const cases=packet.cases.map(c=>{
  const v=c.state;
  const own={x:v.x,n:v.north,h:v.heading_deg,speed:v.speed_knots,rudder:v.rudder_fraction,yaw:v.yaw_rate_deg_s,
    power:v.engine_power,gear:v.engine_previous_gear,enginePreviousGear:v.engine_previous_gear,down:v.engine_downshift,
    courseSlip:v.course_slip_deg,turnDrag:v.turn_drag_fraction,cruising:v.engine_cruising};
  const applied={gear:c.current.telegraph,rudder:c.current.rudder};
  const evaluate=(a,b)=>evaluateEntry(planner,field,margins,a,b,own,applied,c.t);
  const trials=evaluate(entry,exit);
  const causal=c.archived_route.length>=2?evaluate(...c.archived_route.slice(0,2)):[];
  const admitted=causal.filter(q=>q.feasible);
  admitted.sort((a,b)=>a.crossing.time-b.crossing.time||b.minimum_km-a.minimum_km);
  const ok=trials.filter(x=>x.feasible);
  return {seq:c.seq,t:c.t,initial_speed:c.state.speed_knots,initial_heading:c.state.heading_deg,
    archived_first:c.archived_route[0],causal_entry_constraint:admitted.length?{
      gear:admitted[0].gear,begin_turn_within_km:admitted[0].lead,entry_speed_kn:admitted[0].crossing.knots,
      entry_heading_deg:admitted[0].crossing.heading,expected_hull_clearance_km:admitted[0].minimum_km}:
      {reason:causal.length?'no_sampled_entry_program':'direct_route'},admitted_gears:[...new Set(ok.map(x=>x.gear))],trials};
});
console.log(JSON.stringify({entry,exit,outHeading,cases,scope:'Fixed historical corner, retrospective navigation-only nominal v8 screen. Reaches the corner and sails one hull length downstream. No live authorization.'}));
