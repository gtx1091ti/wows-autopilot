'use strict';
// Replay fixed live navigation packets and check the round trip of returned intent.
const fs=require('node:fs'),zlib=require('node:zlib'),assert=require('node:assert/strict');
const {DirectorFoundation}=require('./director_training_worker.cjs');
const {loadSurfaceShipCatalog}=require('../wows_autopilot/surface_ship_catalog.js');
const raw=require('../output/board-planner-input.json').model;
function read(file){
  return zlib.gunzipSync(fs.readFileSync(file)).toString().trim().split(/\r?\n/).map(JSON.parse);
}
function run(reference,fixed){
  const b=fixed[0].sharedMotion;
  const model={...raw,motion:{...b.parameters,turning_radius_km:b.kinematics.turning_radius_km,
    yaw_tau:b.kinematics.yaw_tau_s},sharedMotion:b};
  const catalog=loadSurfaceShipCatalog(),adapter=new DirectorFoundation(model,catalog);
  adapter.testTerrainField=true;
  const rows=[];
  for(const [index,packet] of fixed.entries()){
    const observed=reference[index];
    assert.equal(packet.sequence,observed.sequence);
    assert.deepEqual(packet.own,observed.own);
    assert.deepEqual(packet.visibleEnemies,observed.visibleEnemies);
    assert.deepEqual(packet.applied,observed.applied);
    const dropped=observed.commitment?.angle===0;
    if(dropped)assert.notEqual(packet.commitment?.angle,0);
    const reply=adapter.prepare(packet,packet.gameClock);
    assert.equal(reply.status,'planning_proposal');
    const next=reply.tactical;
    assert.ok(next.mode!=='track'||(next.angle>0&&next.angle<180));
    rows.push({frame:packet.sequence,dropped,mode:next.mode,angle:next.angle,gear:next.gear});
    // Carry only the new intent forward. Actual positions and inputs remain fixed.
    if(index+1<fixed.length)fixed[index+1].commitment={...next,battleId:packet.battleId};
  }
  return {received:rows.length,invalidOriginal:rows.filter(r=>r.dropped).length,rows,gameInputs:0};
}
const [before,after,out]=process.argv.slice(2);
const result=run(read(before),read(after));
fs.writeFileSync(out,JSON.stringify(result,null,2));
console.log(result.received,result.invalidOriginal,result.rows.slice(26,30));
