'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {chooseFocus,sustainedLossTime,contestFinish}=require('../wows_autopilot/target_priority.js');

// VM asymmetric 084216050382Z, sequence 639. Both lanes were open, but the
// nearest loaded barrels on Libertad were still 15 seconds from release.
function replay(){
  const ranking=[
    {id:'far',kind:'Cruiser',shootable:true,tier:0,hp:433,healthKnown:true,rangeKm:15.46,
      bandLimitKm:9.07,salvosToKill:1,threat:.555,value:10.0598},
    {id:'near',kind:'Battleship',shootable:true,tier:0,hp:15408,healthKnown:true,rangeKm:6.57,
      bandLimitKm:9.07,salvosToKill:4,threat:1.902,value:2.485}];
  const yields=[
    {id:'far',firstImpactSeconds:26.54,secondary:0,score:1330,sustainedLossSeconds:.841},
    {id:'near',firstImpactSeconds:19.37,secondary:6849,score:11324,main:4475}];
  return {ranking,yields,select:()=>contestFinish(ranking,'near',yields,12.5)};
}
test('falling distant hull cannot pull a productive battery off Kansas before our shot can arrive',()=>{
  const {ranking,select}=replay();
  assert.equal(chooseFocus(ranking,'near',325,300).focus,'far');
  const after=select();
  assert.equal(chooseFocus(after,'near',325,300).focus,'near');
  assert.equal(after[1].finishDeferred.held,'near');
  assert.equal(after[1].threat,ranking[0].threat);
  assert.equal(after[1].shootable,true);
  assert.equal(ranking[0].finishDeferred,undefined);
  // Changing the target class must not create a special case for cruiser hulls.
  ranking[0].kind='Battleship';
  assert.equal(select()[0].id,'near');
});
test('one large hit, healing, a stale contact or a gap are not sustained pressure',()=>{
  const time=values=>sustainedLossTime(values.map((hp,at)=>({hp,at})),values.length-1);
  assert.equal(time([9000,9000,9000,9000,400]),null);
  assert.equal(time([9000,8000,7000,7100,400]),null);
  assert.equal(time([9000,8000,7000,7000,7000]),null);
  assert.equal(sustainedLossTime([{at:0,hp:9000},{at:1,hp:8000},{at:5,hp:400}],5),null);
  assert.equal(time([9000,8000,8000,7000,400]),.8);
});
test('maintain quick finishes, near threats, urgent contacts, secondary access and sole opponents',()=>{
  for(const change of [
    (r,v)=>v[0].sustainedLossSeconds=null,(r,v)=>v[0].sustainedLossSeconds=27,
    (r,v)=>v[0].secondary=500,(r,v)=>v[0].secondaryTerrainUncertain=true,
    (r,v)=>v[1].terrainBlocked=true,(r,v)=>v[1].score=700,
    (r,v)=>Object.assign(v[1],{main:0,secondary:0}),(r,v)=>r[0].rangeKm=8,
    r=>r[0].kind='Destroyer',r=>r[0].threat=2.5,r=>r[0].healthKnown=false,
    r=>r.pop(),r=>r[1].shootable=false,r=>r[1].rangeKm=13]){
    const {ranking,yields,select}=replay();
    change(ranking,yields);assert.equal(select()[0].id,'far',String(change));
  }
});
