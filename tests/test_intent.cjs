const test=require('node:test'),assert=require('node:assert/strict');
const I=require('../wows_autopilot/intent.js');

test('transit rudder correction preserves gear without clearing a separate veto',()=>{
  const m=new I.IntentFeedbackMemory(5);
  const fb={intentKey:'2|abs:52',feasible:false,stage:'platform_safety',reason:'alternative_checked',
    requested:{telegraph:2,rudder:2},executed:{telegraph:2,rudder:1}};
  m.observe(fb,1,true);
  assert.equal(m.blocked(fb.intentKey,2),false);
  m.observe({...fb,stage:'python_validation',reason:'visible_ship_path'},2,true);
  m.observe(fb,3,true);
  assert.equal(m.blocked(fb.intentKey,4),true);
  assert.equal(m.blocked(fb.intentKey,7.1),false);
  m.observe(fb,8,false);
  assert.equal(m.blocked(fb.intentKey,9),true);
  m.observe({...fb,executed:{telegraph:1,rudder:1}},14,true);
  assert.equal(m.blocked(fb.intentKey,15),true);
});

test('legacy adapter round-trips heading and track combos exactly',()=>{
  for(const combo of [{target:'A',side:1,mode:'heading',heading:93.4,gear:4},
    {target:null,side:-1,mode:'heading',heading:359.9,gear:0,releaseRudder:-2},
    {target:'B',side:-1,mode:'track',angle:60,gear:3}]){
    const intent=I.fromCombo(combo,{now:12});
    assert.deepEqual(I.validate(intent),[]);
    assert.deepEqual(I.toCombo(intent),combo);
  }
});

test('narrow band key: same gear within one band shares a key, other gear does not',()=>{
  const k=h=>I.comboKey({target:null,side:1,mode:'heading',heading:h,gear:4});
  assert.equal(k(92.5),k(93.9));
  assert.notEqual(k(92.5),k(100));
  assert.notEqual(I.comboKey({target:null,side:1,mode:'heading',heading:92.5,gear:3}),k(92.5));
});

test('constraint sources come from the strategy record',()=>{
  const i=I.fromCombo({target:null,side:1,mode:'heading',heading:10,gear:2},{now:0,
    strategy:{phase:'transit',navigationGuard:{reason:'observed_torpedo_path'}}});
  assert.equal(i.constraints[0].kind,'torpedo_path');
  assert.equal(i.constraints[0].hard,true);
  assert.equal(i.constraints[0].source,'battle_director.protectNavigation');
  assert.equal(i.preferences[0].kind,'route_progress');
});

test('feedback: unchanged order is feasible; substituted order carries stage, reason and alternative',()=>{
  const i=I.fromCombo({target:null,side:1,mode:'heading',heading:10,gear:4},{now:0});
  const ok=I.feedback(i,{requested:{telegraph:4,rudder:0},executed:{telegraph:4,rudder:0},stage:null,now:1,ownHeading:12});
  assert.equal(ok.feasible,true);assert.equal(ok.alternative,null);
  const bad=I.feedback(i,{requested:{telegraph:4,rudder:0},executed:{telegraph:2,rudder:-2},stage:'platform_safety',reason:'alternative_checked',now:1,ownHeading:12});
  assert.equal(bad.feasible,false);assert.equal(bad.stage,'platform_safety');assert.equal(bad.reason,'alternative_checked');
  assert.equal(bad.alternative.speed.gear,2);assert.equal(bad.alternative.rudder,-2);
});

test('memory blocks an infeasible key for the window, clears on a feasible verdict',()=>{
  const m=new I.IntentFeedbackMemory(5);
  m.observe({intentKey:'4|abs:3',feasible:false,stage:'platform_safety'},10);
  assert.equal(m.blocked('4|abs:3',14),true);
  assert.equal(m.blocked('4|abs:3',15.1),false);
  m.observe({intentKey:'4|abs:3',feasible:false},20);
  m.observe({intentKey:'4|abs:3',feasible:true},21);
  assert.equal(m.blocked('4|abs:3',21),false);
});

test('director skips a candidate the local layer declared infeasible, unless nothing else remains',()=>{
  const {BattleDirector}=require('../wows_autopilot/battle_director.js');
  const d=Object.create(BattleDirector.prototype);
  d.intentMemory=new I.IntentFeedbackMemory();
  const combos=[{target:null,side:1,mode:'heading',heading:90,gear:4},{target:null,side:1,mode:'heading',heading:90,gear:3}];
  d.intentMemory.observe({intentKey:I.comboKey(combos[0]),feasible:false,stage:'platform_safety'},0);
  const usable=combos.filter(c=>!d.intentMemory.blocked(I.comboKey(c),1));
  assert.deepEqual(usable,[combos[1]]);
  d.intentMemory.observe({intentKey:I.comboKey(combos[1]),feasible:false,stage:'python_validation'},0);
  const none=combos.filter(c=>!d.intentMemory.blocked(I.comboKey(c),1));
  assert.equal(none.length,0);
});
