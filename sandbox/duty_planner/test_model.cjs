const test=require('node:test');
const assert=require('node:assert/strict');
const M=require('./model.js');
const a='4074714928', b='3319740208';
const pools=M.makePools({supported:[{id:a,name:'施里芬'},{id:b,name:'冯·祖克霍夫'}],owned:[a],modes:['asymmetric','cooperative']});
const {port,pair,extended,empty}=pools;
function sample(){return M.example(pair)}

test('recorded ships are filtered and wildcard is always mode-bound',()=>{
  assert.deepEqual(port.options.asymmetric.choices,['any',a]);
  assert.deepEqual(port.options.cooperative.choices,['any',a]);
  assert.deepEqual(port.options.operations.choices,[]);
  assert.deepEqual(empty.options.cooperative.choices,[]);
  assert.ok(extended.options.cooperative.choices.includes('demo-akasta'));
  assert.ok(!extended.options.asymmetric.choices.includes('demo-akasta'));
  assert.throws(()=>M.normalizedGroup(empty,{mode:'cooperative',ships:[{ship:'any',count:1}]}));
  assert.throws(()=>M.normalize(port,sample()));
});
test('zero, booleans, strings, fractions and non-finite counts are never plans',()=>{
  for(const invalid of [0,-3,Infinity,-Infinity,0.5,1.3,999.001,1000,NaN,true,false,null,undefined,'1','0']){
    const p=sample();p.groups[0].ships[0].count=invalid;
    assert.throws(()=>M.encode(pair,p));
  }
  assert.throws(()=>M.encode(pair,M.initial()));
  assert.equal(M.validCount(1),true);assert.equal(M.validCount(999),true);
});
test('adding and editing units preserves ordering, no draft UI fields leak into the plan',()=>{
  const p=sample(),g=M.copy(p.groups[0]);
  g.ships[0].count=12;g.focus=a;g.search='123';g.slot=1;
  const copy=M.withGroup(p,g);
  assert.equal(M.total(p),10);assert.equal(M.total(copy),19);
  assert.equal(copy.groups[1].mode,'asymmetric');
  assert.deepEqual(Object.keys(copy.groups[1]),['mode','ships']);
  g.ships.length=0;
  assert.equal(M.total(M.withGroup(copy,g)),3);
  assert.equal(M.total(copy),19);
});
test('ordering operates at two levels and regenerates contiguous match numbers',()=>{
  const p=sample();
  p.groups[0].ships=M.move(p.groups[0].ships,0,1);
  p.groups=M.move(p.groups,1,0);
  assert.deepEqual(M.itinerary(p).flatMap(g=>g.items).map(s=>[s.ship,s.from,s.to]),
                   [['any',1,3],[b,4,7],[a,8,10]]);
  assert.equal(M.total(p),10);
  assert.throws(()=>M.move(p.groups,-1,0));
  assert.throws(()=>M.move(p.groups,1,3));
});
test('same ship in two modes has independent counts; no duplicate unit or group',()=>{
  const p=sample();
  p.groups[1].ships.push({ship:a,count:4});
  assert.equal(M.total(M.normalize(pair,p)),14);
  p.groups[1].ships.push({ship:a,count:1});assert.throws(()=>M.normalize(pair,p));
  const dup=sample();dup.groups.push(dup.groups[0]);
  assert.throws(()=>M.normalize(pair,dup));
});
test('corrupt import and stale drafts cannot trigger mode or ship fallback',()=>{
  const record=M.encode(pair,sample());
  assert.equal(record.previewOnly,true);
  for(const key of ['pool','schema','previewOnly']){
    assert.throws(()=>M.decode(pair,{...record,[key]:null}));
  }
  for(const bad of ['constructor','__proto__','<img src=x>','asymmetric:1',[],null]){
    const invalid=sample();invalid.groups[1].mode=bad;
    assert.throws(()=>M.normalize(pair,invalid));
    invalid.groups[1].mode='cooperative';invalid.groups[1].ships[0].ship=bad;
    assert.throws(()=>M.normalize(pair,invalid));
  }
  const benign=M.copy(record);
  benign.plan.groups[0].ships[0].arbitrary='hidden payload';
  assert.deepEqual(M.decode(pair,benign),sample());
  assert.throws(()=>M.decode(port,record));
});
test('large counts are ranges, never materialized as one object per battle',()=>{
  const p=M.initial();
  for(const [mode,opt] of Object.entries(extended.options)){
    p.groups.push({mode,ships:opt.choices.map(ship=>({ship,count:999}))});
  }
  const units=M.itinerary(M.normalize(extended,p)).flatMap(g=>g.items);
  assert.ok(units.length<100);
  assert.equal(units.at(-1).to,999*units.length);
  assert.equal(M.total(p),units.at(-1).to);
});
