const test=require('node:test'),assert=require('node:assert/strict');
const {CloseQuartersReverse}=require('../wows_autopilot/close_quarters_reverse.js');
const normal={state:'clear',selected:{telegraph:1,rudder:0}};
const option=(telegraph,margin,cost)=>({control:{telegraph,rudder:0},margin,cost});
const vetoes={public_obstacle:25};
test('reverse requires at most nine knots and all ahead and neutral orders rejected',()=>{
  const c=new CloseQuartersReverse(),rev=option(-1,.09,2);
  for(const gear of [0,1,4])assert.equal(c.choose(normal,[option(gear,.02,5),rev],{},1,8),normal);
  assert.equal(c.choose(normal,[rev],vetoes,1,9.01),normal);
  const got=c.choose(normal,[rev],vetoes,2,9);
  assert.equal(got.selectionReason,'close_quarters_reverse');
  assert.equal(got.reverseEpisode.entry.vetoes.public_obstacle,25);
});
test('hold ten seconds then require forward reserve and lower switching-adjusted time',()=>{
  const c=new CloseQuartersReverse(),rev=option(-1,.1,10),forward=option(2,.05,9);
  c.choose(normal,[rev],vetoes,0,8);
  for(const [t,f] of [[9.5,forward],[10,option(2,.04999,9)],[10.5,option(2,.051,10)]]){
    assert.equal(c.choose(normal,[rev,f],{},t,6).selectionReason,'close_quarters_reverse');
  }
  const exit=c.choose(normal,[rev,forward],{},11,6);
  assert.equal(exit.selected.telegraph,2);assert.equal(exit.reverseEpisode.exit,'forward_margin_and_time');
  assert.equal(c.since,null);
});
test('unsafe reverse relinquishes even during minimum hold',()=>{
  const c=new CloseQuartersReverse();
  c.choose(normal,[option(-1,.04,15)],vetoes,0,8);
  assert.equal(c.choose(normal,[option(1,.02,3)],{},2,6).reverseEpisode.exit,'all_reverse_vetoed');
});
