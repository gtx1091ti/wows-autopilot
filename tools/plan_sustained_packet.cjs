// Read JSON lines; return passive proposals only. Never starts a game or input module.
const fs=require('node:fs'),readline=require('node:readline');
const {DecisionFoundation}=require('../wows_autopilot/decision_foundation.js');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const {model}=JSON.parse(fs.readFileSync('output/board-planner-input.json','utf8'));
const catalog=loadSurfaceShipCatalog();
const adapter=new DecisionFoundation(model,catalog);
const lines=readline.createInterface({input:process.stdin});
lines.on('line',line=>{
  try{const request=JSON.parse(line);process.stdout.write(JSON.stringify(adapter.prepare(request.packet,request.now))+'\n');}
  catch(error){process.stdout.write(JSON.stringify({status:'observation_rejected',error:error.message,execute:false,weaponReleaseAuthorized:false})+'\n');}
});
