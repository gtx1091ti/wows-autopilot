'use strict';
const {createDynamics}=require('../wows_autopilot/shared_motion.js');
const {create}=require('../wows_autopilot/board_planner.js');
let text='';process.stdin.on('data',chunk=>text+=chunk);process.stdin.on('end',()=>{
  const request=JSON.parse(text),model=createDynamics(request.bundle);
  const board=create({motion:request.bundle.parameters,sharedMotion:request.bundle,mounts:[]});
  const from=s=>({x:s.x,n:s.north,h:s.heading_deg,speed:s.speed_knots,rudder:s.rudder_fraction,yaw:s.yaw_rate_deg_s,
    power:s.engine_power,gear:s.engine_previous_gear,enginePreviousGear:s.engine_previous_gear,down:s.engine_downshift,
    courseSlip:s.course_slip_deg,turnDrag:s.turn_drag_fraction,cruising:s.engine_cruising,
    boostRemainingS:s.boost_remaining_s,rebuilding:s.engine_rebuilding});
  const to=s=>({x:s.x,north:s.n,heading_deg:s.h,speed_knots:s.speed,rudder_fraction:s.rudder,yaw_rate_deg_s:s.yaw,
    engine_power:s.power,engine_previous_gear:s.enginePreviousGear,engine_downshift:s.down,course_slip_deg:s.courseSlip,
    turn_drag_fraction:s.turnDrag,engine_cruising:s.cruising,
    boost_remaining_s:s.boostRemainingS,engine_rebuilding:s.rebuilding});
  const results=request.cases.map(c=>{let s=c.initial,b=board.initial(from(s));const trace=[],board_trace=[];
    for(const tick of c.ticks){s=model.advance(s,{telegraph:tick[0],rudder:tick[1]},tick[2]);b=board.step(b,tick[0],tick[1],tick[2]);trace.push(s);board_trace.push(to(b));}
    return {id:c.id,trace,board_trace};});
  process.stdout.write(JSON.stringify(results));
});
