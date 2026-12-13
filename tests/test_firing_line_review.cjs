const test=require('node:test'),assert=require('node:assert/strict');
const {FiringLineReview,firingPosition}=require('../wows_autopilot/firing_position.js');
test('a clear current frame does not override a blocked future view',()=>{
  const review=new FiringLineReview(),target={id:'A',x:8,n:0,active:true,visible:true};
  const line={measure:(a,b)=>({pClear:a.n===2&&b.n>8?.1:.99})};
  const predict=e=>({positionAt:t=>({...e,n:t})});
  review.update(1,{x:0,n:0},[target],line,16,predict,
    ()=>({wait:4,origin:{x:0,n:2}}));
  assert.equal(review.current.get('A').pClear,.1);
  assert(review.blocked('A'));
  review.update(2,{x:0,n:0},[target],line,16,predict,
    ()=>({wait:1,origin:{x:0,n:1}}));
  assert(!review.blocked('A'));
});
test('current geometry is evaluated again with no retained outcome',()=>{
  const review=new FiringLineReview(),target={id:'A',x:8,n:0,active:true,visible:true};
  const own={x:0,n:0},line={mainClear:()=>false};
  review.update(0,own,[target],line);
  assert.equal(review.blocked('A'),true);
  review.update(.5,own,[target],{mainClear:()=>true});
  assert.equal(review.blocked('A'),false);
  review.update(1,own,[],line);
  assert.equal(review.current.size,0);
});
test('a firing position must open a reachable line inside secondary reach',()=>{
  const own={x:0,n:0},target={x:8,n:0},router={segment:(_a,b)=>b.n>0};
  const line={mainClear:(a,b)=>a.n>=1,secondaryClear:(a,b)=>a.n>=1};
  const p=firingPosition(own,target,router,line,12.5);
  assert(p&&p.rangeKm<=12.5&&p.rangeKm>=5&&p.point.n>=1);
  assert.equal(firingPosition(own,target,{segment:()=>false},line,12.5),null);
});
