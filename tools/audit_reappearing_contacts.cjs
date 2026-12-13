'use strict';
// Score each reappearance once. Only the previous location, age and current own
// position enter enemyForecast. The newly observed contact is used only for scoring.
const fs=require('node:fs');
const {bindProfile}=require('../wows_autopilot/decision_foundation.js');
const {enemyForecast,distance}=require('../wows_autopilot/sustained_tactics.js');
const catalog=require('../wows_autopilot/surface_ship_catalog.js').loadSurfaceShipCatalog();
const {scanned,events}=JSON.parse(fs.readFileSync('output/wp-reports/reappearing-contacts.json'));
const xy=([x,n,h])=>({x,n,h});
const rows=[];
for(const event of events){
  const {age,speed,pid}=event,ship=catalog.ships[pid];
  if(!ship)continue;
  const upper=Math.max(45,ship.base_speed_knots*1.2);
  if(Math.abs(speed)>1.2*upper)continue;
  const profile=bindProfile(catalog,pid,{source:'reappearance',version:1,effectiveRangeKm:20,advantageRangeKm:9,
    closePressure:.5,speedUpperKnots:upper,turnRateUpperDegS:3,accelerationUpperKnotsS:2,torpedoThreatBoundDeclared:true});
  const own=xy(event.own);
  const project=(profile,branch)=>enemyForecast([{...xy(event.previous),profile,visible:false,active:true,
    speed:0,yaw:0,lastSpeed:speed,lastSeenAge:age}],0,.5,branch,own)[0][0];
  const prior=project({...profile,baseSpeedKnots:null},'approach');
  const now=project(profile,'approach'),hold=project(profile,'hold');
  const actual=xy(event.actual);
  rows.push({...event,kind:ship.kind,oldKm:distance(prior,actual),newKm:distance(now,actual),
    holdKm:distance(hold,actual),oldGap:distance(prior,own),newGap:distance(now,own),
    holdGap:distance(hold,own),actualGap:distance(actual,own),stale:now.lastSeenRadiusKm>.65});
}
function describe(rows){
  if(!rows.length)return {n:0};
  function stats(field){
    const a=rows.map(e=>e[field]).sort((a,b)=>a-b);
    return [.5,.95].map(p=>Number(a[Math.ceil(p*a.length)-1].toFixed(3)));
  }
  const overlaps=r=>r.newGap<.65||r.holdGap<.65;
  return {n:rows.length,battles:new Set(rows.map(e=>e.capture)).size,models:new Set(rows.map(e=>e.pid)).size,
    old:stats('oldKm'),current:stats('newKm'),hold:stats('holdKm'),oldOverlap:rows.filter(e=>e.oldGap<.65).length,
    newOverlap:rows.filter(e=>e.newGap<.65).length,staleOverlap:rows.filter(e=>overlaps(e)&&e.stale).length,
    actualOverlap:rows.filter(e=>e.actualGap<.65).length,staleConfirmed:rows.filter(e=>e.stale&&overlaps(e)&&e.actualGap<.65).length};
}
const summary={scanned,all:describe(rows),under10:describe(rows.filter(e=>e.age<10)),
  tenTo30:describe(rows.filter(e=>e.age>=10&&e.age<30)),thirtyPlus:describe(rows.filter(e=>e.age>=30)),
  battleships:describe(rows.filter(e=>e.kind==='Battleship'))};
console.log(summary);
fs.writeFileSync('output/wp-reports/reappearing-scores.json',JSON.stringify({summary,rows},null,2));

