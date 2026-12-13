/* Extend the exact earlier spawn/heading/speed/HP fixture past the truncated
   240-second window. New public environment mechanics are explicitly applied. */
const fs=require('node:fs');
const {scenarios:oldScenarios}=require('./rehearse_spawn_engagements.cjs');
const {run}=require('./rehearse_full_battle.cjs');
const old=oldScenarios().find(s=>s.id==='dd-with-opposite-bb-32');
const scene={id:'original-failure-layout-32-complete',title:'原双威胁失败布局：延伸至完整终局',duration:1200,
  map:{id:'synthetic-original-failure-32',widthKm:32,heightKm:32,frame:'centered_east_north_km',
    calibration:'synthetic_layout_not_a_verified_WoWS_map',obstacles:[],
    searchWaypoints:[{x:-6,n:3},{x:-6,n:10},{x:6,n:10},{x:8,n:-7},{x:-8,n:-7}]},
  own:{...old.own,maxHealth:76100,parameterId:4074714928},
  enemies:old.enemies.map(e=>({...structuredClone(e),health:e.health,maxHealth:e.maxHealth,
    parameterId:e.kind==='Destroyer'?4282267344:4276041424,cruiseSpeed:e.speed,
    maxTurnDegS:3,maxAccelerationKnotsS:1.2,behavior:'patrol',
    route:[{x:e.x,n:-15.3},{x:Math.max(-13,Math.min(13,e.x+6)),n:-13},{x:e.x,n:11}],
    healthSource:'original explicit synthetic fixture; DD 20900 is a scenario HP override, not catalog base HP'})),
  assumptions:[...old.assumptions||[],
    'Initial ships, HP, headings and speeds match the earlier failure fixture; post-boundary routes are new continuation assumptions.',
    'Main-gun detection bloom, incoming expected damage, physical secondary allocation, ammunition and repairs use the new environment.',
    'This is not an isolated one-variable reproduction of the old simplified 240-second world.']};
const report=run(scene,{incomingEnabled:true,progress:true});
fs.writeFileSync('output/full-battle/original-failure-layout-incoming.json',JSON.stringify(report));
console.log(JSON.stringify({summary:report.summary}));
