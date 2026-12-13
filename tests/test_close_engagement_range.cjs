'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {pressure}=require('../wows_autopilot/sustained_tactics.js');
const own={x:0,n:0,h:0,speed:20};
function brawler(range,speed,heading){
  return {id:'B',kind:'Battleship',x:0,n:range,h:heading,speed,active:true,
    profile:{main:1,range:20,brawl:4,closeRange:12}};
}
test('brawler attributes alone cannot turn 9 km into the close manoeuvre zone',()=>{
  const t=pressure(own,[brawler(9,15,180)]).threats[0];
  assert.equal(t.closeDangerRange,5);assert(t.distance>t.closeDangerRange);
});
test('a separating capital ship at 4.8 km differs from an oncoming one',()=>{
  assert.equal(pressure(own,[brawler(4.8,30,0)]).threats[0].closeThreatEligible,false);
  assert.equal(pressure(own,[brawler(4.8,30,180)]).threats[0].closeThreatEligible,true);
});
