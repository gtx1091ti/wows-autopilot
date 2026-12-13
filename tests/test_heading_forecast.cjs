const test=require('node:test'),assert=require('node:assert/strict');
const {headingForecast,secondaryRangeTime}=require('../tools/director_training_worker.cjs');
const {SustainedPlanner}=require('../wows_autopilot/sustained_tactics.js');
const {model}=require('../output/board-planner-input.json');
test('heading preview uses the planner to turn and release without changing the live helm',()=>{
  const planner=new SustainedPlanner(model,{navigationIntervalSeconds:.5});
  planner.independentHelm=true;
  const packet={own:planner.motion.initial({x:0,n:0,h:0,speed:30}),applied:{gear:4,rudder:0}};
  const proposal={tactical:{mode:'heading',heading:9,gear:4},issuedAt:50,sourceSequence:2,
    execution:{intentFeedback:{feasible:true}},integrationVetoes:['mount_identity_or_yaw_binding_unverified','trajectory_navigation_clearance_unknown']};
  const initial=structuredClone(packet);
  const points=headingForecast(planner,packet,proposal).points;
  assert.equal(points.length,31);
  assert.equal(points.at(-1).seconds,15);
  const turn=points.findIndex(p=>p.rudder>0);
  assert(turn>0&&points.slice(turn+1).some(p=>p.rudder===0));
  assert.deepEqual(packet,initial);
  proposal.execution.intentFeedback.feasible=false;
  assert.equal(headingForecast(planner,packet,proposal),null);
});

test('relative motion accounts for the fraction of a step inside secondary range',()=>{
  const packet={sequence:7,ownWeaponRanges:{secondaryKnown:true,sourceSequence:7,observation:{secondary_range_km:1}},
    visibleEnemies:[{id:'A',x:-2,n:0,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:1,northKmPerSecond:0}}]};
  const path=[{seconds:0,x:0,n:0},{seconds:4,x:0,n:0}];
  assert.equal(secondaryRangeTime(path,packet,'A').insideSeconds,2);
  assert.equal(secondaryRangeTime(path,packet,'B'),null);
  packet.visibleEnemies[0].n=1;
  assert.equal(secondaryRangeTime(path,packet,'A').insideSeconds,0);
  packet.visibleEnemies[0].x=1;packet.visibleEnemies[0].n=0;
  packet.visibleEnemies[0].motionEstimate.eastKmPerSecond=0;
  assert.equal(secondaryRangeTime(path,packet,'A').insideSeconds,4);
  packet.ownWeaponRanges.sourceSequence=6;
  assert.equal(secondaryRangeTime(path,packet,'A'),null);
});

test('terrain turn changes the preview at its scheduled time and disappears on navigation override',()=>{
  const planner=new SustainedPlanner(model,{navigationIntervalSeconds:.5});planner.independentHelm=true;
  const packet={own:planner.motion.initial({x:0,n:0,h:0,speed:28}),applied:{gear:3,rudder:0}};
  const proposal={tactical:{mode:'heading',heading:0,gear:3},issuedAt:50,sourceSequence:8,execution:{intentFeedback:{feasible:true}}};
  const ordinary=headingForecast(planner,packet,proposal);
  proposal.strategy={terrainBreak:{plannedAt:7,heading:90,due:false}};
  const turning=headingForecast(planner,packet,proposal);
  assert.equal(turning.terrainBreakAt,7);
  assert.deepEqual(turning.points.slice(0,15),ordinary.points.slice(0,15));
  assert.equal(turning.points[15].gear,4);
  assert(turning.points.at(-1).heading>ordinary.points.at(-1).heading+1);
  proposal.strategy.engagementBasis={previousTacticalForecastInvalidated:true};
  assert.deepEqual(headingForecast(planner,packet,proposal),ordinary);
});

test('track preview advances the observed opponent and clears on loss of its motion measurement',()=>{
  const planner=new SustainedPlanner(model,{navigationIntervalSeconds:.5});planner.independentHelm=true;
  const enemy={id:'B',x:3,n:8,h:90,speed:20,motionEstimate:{speedIsMeasured:true,eastKmPerSecond:.05,northKmPerSecond:0}};
  const packet={sequence:1,visibleEnemies:[enemy],own:planner.motion.initial({x:0,n:0,h:0,speed:28}),
    applied:{gear:4,rudder:0},ownWeaponRanges:{sourceSequence:1,secondaryKnown:true,observation:{secondary_range_km:12.5}}};
  const proposal={tactical:{mode:'track',target:'B',side:1,angle:40,gear:4},execution:{intentFeedback:{feasible:true}},issuedAt:8,sourceSequence:1};
  const f=headingForecast(planner,packet,proposal);
  assert.equal(f.mode,'track');assert.equal(f.points.length,31);assert.equal(f.secondaryRange.insideSeconds,15);
  assert.equal(enemy.x,3);
  enemy.motionEstimate.speedIsMeasured=false;
  assert.equal(headingForecast(planner,packet,proposal),null);
});
