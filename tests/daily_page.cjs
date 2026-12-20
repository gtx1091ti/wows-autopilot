'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const src=fs.readFileSync('sandbox/AutoTask/daily_containers.js','utf8');
const noop=()=>new Promise(r=>setImmediate(r));
function page(type=2, width=1920,height=1080,scale=1){
  let clock=1000;
  const timers=[],actions=[],events={},list=Array.from({length:49},(_,i)=>i+1001);
  const cmd={dailyVisit:'0123456789abcdef01234567',dailyKind:type,dailyTarget:3,dailyExpected:0,
     dailyIssued:999,dailyUntil:1001,dailyOp:'enter',dailyReset:5000};
  const stock={lootExp:40000,dropAt:5000,boughtToday:0,inStorage:50};
  const anim={activeAnimation:false,lootboxOpened:false};
  const app={isStartedOpening:false,isFetching:false,lootboxStorageComponent:stock,lootboxAnimationState:anim};
  const state={app,modals:{modals:[]}};
  const data={window:{addEventListener:(name,fn)=>events[name]=fn,innerWidth:width,innerHeight:height,devicePixelRatio:scale},
    document:{hidden:false},engine:{whenReady:Promise.resolve()},store:{getState:()=>state},
    context:{lootboxStorageComponent:stock,dailyLootboxesConfig:{maxBought:3,prices:[2000,12500,37000]},lootboxAnimationState:anim},
    COMPONENT_NAME_TO_ID:{mods_DataComponent:656},
    dh:{getCollection:async(_,o)=>list.slice(o.start,o.start+o.limit),
        getComponent:async id=>({id:id===1047?'autotask.selection':'other',data:cmd})},
    buyDailyLootbox:k=>actions.push(k),goToPort:()=>actions.push('port'),
    setTimeout:(fn,ms)=>timers.push({fn,at:clock+ms/1000}),Date:{now:()=>clock*1000}};
  vm.runInNewContext(src,data);
  const tick=async(n=1,renew=true)=>{
    for(let i=0;i<n;i++){
      await noop();
      clock+=.2;
      if(renew)cmd.dailyUntil=clock+1.6;
      if(timers.length && timers[0].at<=clock+.000001)await timers.shift().fn();
    }
  };
  return {stock,anim,app,state,cmd,actions,tick,events,data,set(op,count){
    cmd.dailyIssued=clock;cmd.dailyOp=op;cmd.dailyExpected=count;
  }};
}
test('all four types, both animation settings and irregular viewport sizes',async()=>{
  assert.doesNotMatch(src,/openLootboxes|writeUserPref|querySelector|screenWidth|click\(|innerWidth|devicePixelRatio/);
  for(const [w,h,s] of [[640,480,1],[1024,768,.9],[1600,900,1],[1920,1083,1.25],[2560,1600,1.5],
                         [3440,1440,1.25],[3840,2160,2],[7680,4320,3]]){
    for(const type of [1,2,3,4])for(const animation of [false,true]){
      const a=page(type,w,h,s);
      await a.tick(3);
      for(let i=0;i<3;i++){
        a.set('claim',i);a.anim.activeAnimation=animation;
        if(animation){await a.tick(15);assert.equal(a.actions.length,i)}
        a.anim.activeAnimation=false;
        await a.tick(1);assert.equal(a.actions.length,i);
        await a.tick(24);assert.equal(a.actions.length,i+1);
        a.stock.boughtToday+=1;
        await a.tick(3);assert.equal(a.actions.length,i+1);
      }
      a.set('back',3);a.anim.activeAnimation=true;
      await a.tick(6);assert.equal(a.actions.length,3);
      a.anim.activeAnimation=false;
      await a.tick(8);
      assert.deepEqual(a.actions,[type,type,type,'port']);
    }
  }
});
test('never reissue a claim on an ambiguous receipt, stale command, remount, or user event',async()=>{
  for(const key of ['mouse','stop','hidden','dialog','reset','kind','invalid','earlier','late','missing','wrongcounter','limit','busy','opening','unsupported']){
    const a=page();await a.tick(2);a.set('claim',0);await a.tick(1);
    if(key==='mouse')a.events.mousedown();
    if(key==='stop')a.events.keydown();
    if(key==='hidden')a.data.document.hidden=true;
    if(key==='dialog')a.state.modals.modals.push({});
    if(key==='reset')a.stock.dropAt++;
    if(key==='kind')a.cmd.dailyKind=1;
    if(key==='invalid')a.cmd.dailyKind=5;
    if(key==='earlier')a.cmd.dailyIssued=999;
    if(key==='late')a.cmd.dailyIssued=996;
    if(key==='missing')a.cmd.dailyOp='';
    if(key==='wrongcounter')a.stock.boughtToday=1;
    if(key==='limit')a.cmd.dailyTarget=4;
    if(key==='busy')a.app.isFetching=true;
    if(key==='opening')a.app.isStartedOpening=true;
    if(key==='unsupported')a.data.context.dailyLootboxesConfig.maxBought=4;
    await a.tick(10);
    assert.deepEqual(a.actions,[],key);
  }
  const a=page();await a.tick(2);a.set('claim',0);await a.tick(9);
  assert.deepEqual(a.actions,[2]);
  a.set('claim',0);await a.tick(60);
  assert.deepEqual(a.actions,[2]);
  a.set('claim',2);a.stock.boughtToday=2;await a.tick(4);
  assert.deepEqual(a.actions,[2]);
});
test('one authorized test box only, with arbitrary startup delays',async()=>{
  const a=page();
  a.cmd.dailyTarget=1;a.stock.lootExp=26936;await a.tick(17);
  a.set('claim',0);a.anim.activeAnimation=true;
  await a.tick(50);assert.deepEqual(a.actions,[]);
  a.anim.activeAnimation=false;await a.tick(8);
  assert.deepEqual(a.actions,[2]);
  a.stock.boughtToday=1;a.set('back',1);await a.tick(8);
  assert.deepEqual(a.actions,[2,'port']);
});
test('an empty first DataHub page or a long arrival animation only delays discovery',async()=>{
  for(const empty of [false,true])for(const ticks of [8,80,165]){
    const a=page(),lookup=a.data.dh.getCollection;
    a.anim.activeAnimation=true;
    a.cmd.dailyTarget=1;
    a.cmd.dailyOp='';
    if(empty)a.data.dh.getCollection=async()=>[];
    await a.tick(3);a.data.dh.getCollection=lookup;
    await a.tick(ticks-3);
    assert.deepEqual(a.actions,[]);
    a.anim.activeAnimation=false;
    a.set('enter',0);await a.tick(3);
    a.set('claim',0);await a.tick(12);
    assert.deepEqual(a.actions,[2]);
    a.stock.boughtToday=1;a.set('back',1);await a.tick(5);
    assert.deepEqual(a.actions,[2,'port']);
  }
  for(const cancel of ['expired','operator']){
    const a=page();a.cmd.dailyOp='';await a.tick(3);
    if(cancel==='operator')a.events.keydown();
    await a.tick(cancel==='expired'?200:40);
    a.set('claim',0);await a.tick(8);
    assert.deepEqual(a.actions,[]);
  }
});
