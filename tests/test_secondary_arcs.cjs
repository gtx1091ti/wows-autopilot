'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {bindSecondary,profile,seconds}=require('../wows_autopilot/secondary_arcs');
const {createLineOfFire}=require('../wows_autopilot/line_of_fire');
const {loadBallisticLine,createBallisticLine}=require('../wows_autopilot/ballistic_line');
const {createSecondaryAllocation,loadSecondaryBundle}=require('../tools/director_training_worker.cjs');
const {allocateSecondary}=require('../wows_autopilot/secondary_battery');
const weapons=require('../assets/fleet/weapons.json');

function ridge(metres){
  const size=128,tile=16,side=8,rawPerUnit=.01;
  const cells=new Uint16Array(size*size),peaks=new Uint16Array(side*side);
  for(let j=0;j<size;j++)for(let i=60;i<68;i++){
    cells[size*j+i]=peaks[side*(j>>4)+(i>>4)]=Math.round(metres/(rawPerUnit*30));
  }
  return {size,tile,side,rawPerUnit,cells,peaks,cellKm:.1,lowerKm:-6.4};
}
const own={x:-5,n:0,h:0},target={x:5,n:0,id:1,visible:true,active:true};
test('every supported hull and variant binds each secondary projectile to its own curve',()=>{
  assert.equal(Object.keys(weapons.ships).length,24);
  assert.deepEqual(Object.values(weapons.ships).filter(ship=>!ship.secondary.mounts.length)
    .map(ship=>ship.parameter_id).sort((a,b)=>a-b),
    [3435018064,3445503824,3550361328,3864933840,4074649424,4179506640,4179507024]);
  for(const ship of Object.values(weapons.ships).filter(s=>!s.secondary.mounts.length))
    assert.equal(bindSecondary(ridge(0),30,ship.parameter_id),null);
  for(const ship of Object.values(weapons.ships).filter(s=>s.secondary.mounts.length))for(const hull of Object.keys(ship.hulls??{A_Hull:{}})){
    const id=ship.parameter_id,clear=bindSecondary(ridge(0),30,id,hull)();
    for(const m of loadSecondaryBundle(undefined,id,hull).bundle.mounts){
      const c=profile(m.ammoName);
      const base=ship.hulls?.[hull]?.secondary_m;      // and every range bonus there is
      assert.ok(c.maximum>=(base?base*1.58e-3:12.5)&&seconds(c,10)>seconds(c,5));
      assert.ok(clear(own,target,m)&&clear.bitFor(m)>0);
      assert.equal(clear.mask(own,target)&clear.bitFor(m),clear.bitFor(m));
    }
    assert.equal(clear(own,target,{ammoName:'unbound'}),false);
  }
  assert.throws(()=>bindSecondary(ridge(0),30,123456));
});
test('identical horizontal extent on a low and a high ridge gives different access',()=>{
  const q=3539908432;
  // The 10 km curve passes the crest at about 275 scene metres.
  for(const [height,expected] of [[0,true],[130,true],[250,true],[300,false],[485,false],[1600,false]]){
    const clear=bindSecondary(ridge(height),30,q)();
    assert.equal(clear(own,target),expected);
    assert.equal(clear(target,own),expected);
  }
});
test('Napoli may use the higher 90 mm trajectory alone and the allocation cache may not invent the other mounts',()=>{
  const id=3760109296,bundle=loadSecondaryBundle(undefined,id).bundle,worker=createSecondaryAllocation(bundle);
  const wide=bindSecondary(ridge(10),30,id)(),partial=bindSecondary(ridge(400),30,id)();
  const high=bindSecondary(ridge(1450),30,id)();
  worker.reset({secondaryRangeKm:12.5});
  const count=[];
  for(const clear of [wide,partial,high,wide,partial]){
    const actual=worker.allocation(own,[target],1,[],clear);
    const raw=allocateSecondary(bundle,own,[target],{rangeKm:12.5,canEngage:clear});
    const ids=actual.allocations.flatMap(v=>v.mountIds);
    assert.deepEqual(ids,raw.assignments.map(v=>v.mountId));
    if(clear===partial){
      assert.ok(ids.length&&bundle.mounts.filter(m=>ids.includes(m.id)).every(m=>m.ammoName.includes('90MM')));
      assert.equal(actual.occlusionSource,'secondary_projectile_arc');
    }
    count.push(ids.length);
  }
  assert.ok(count[0]>count[1]&&count[1]>0&&count[2]===0);
  assert.deepEqual(count.slice(3),count.slice(0,2));
  assert.ok(worker.diagnostics().cacheHits>=2);
});
test('Faroe f472 can reach Bismarck and Zieten but not Mogami, a crossing target needs movement during flight',()=>{
  const q=3539908432,ammo=weapons.ships[q].shells.HE.id;
  const b=loadBallisticLine('IDS_SPACES/54_FAROE',undefined,{widthKm:48,heightKm:48},ammo,q);
  const clear=createLineOfFire(null,[],b).secondaryClear;
  const contact=(x,n,eastKmPerSecond,northKmPerSecond)=>({x,n,motionEstimate:{eastKmPerSecond,northKmPerSecond,speedIsMeasured:true}});
  const f472={x:5.59916644,n:-5.44693282};
  assert.equal(clear(f472,contact(14.19666,-11.22841,.026056,-.020978)),true);
  assert.equal(clear(f472,contact(15.11658,-5.2381,-.040555,-.048832)),true);
  assert.equal(clear(f472,contact(.00678,-.52905,.032242,-.080359)),false);
  const f914=contact(-6.25776,9.17337,.021865,-.025601),f960=contact(-5.33127,8.37457,.062127,-.051036);
  // At the recorded positions the mountain screens the target already.
  for(const [s,e] of [[{x:-2.305119,n:-1.4048844},f914],[{x:-1.253927,n:-3.3522},f960]]){
    assert.equal(clear(s,e),false);
    assert.equal(clear(s,{x:e.x,n:e.n}),false);
  }
  for(const [s,e] of [[{x:-2.51,n:-1.6},f914],[{x:-2.95,n:-2.65},f960]]){
    const stationary={x:e.x,n:e.n};
    assert.equal(clear(s,stationary),true);
    assert.equal(clear(s,e),false);
    assert.equal(clear(s,stationary),true);
  }
});
test('Ipiranga battle: the boost key waits until the secondary shells really pass the crest',()=>{
  // 2027-01-02 on 28_naval_mission. The key was pressed at 906.6 s. The first
  // secondary round left at 925.5 s. Positions come from the recorded frames.
  const id=4276041040,W=42,at=(x,y)=>({x:(x-.5)*W,n:(.5-y)*W});
  const clear=loadBallisticLine('IDS_SPACES/28_naval_mission',undefined,{widthKm:W,heightKm:W},
    weapons.ships[id].shells.HE.id,id,'A_Hull').secondary();
  const mounts=weapons.ships[id].hulls?.A_Hull?.secondary?.mounts??weapons.ships[id].secondary.mounts;
  const small=mounts.find(m=>m.ammoName.includes('127MM')),large=mounts.find(m=>m.ammoName.includes('152MM'));
  const behind=[at(.35751512,.37670475),at(.2572996,.67560691)];
  const passed=[at(.33577737,.38625487),at(.26346013,.66333038)];
  assert.equal(clear(...behind),false);
  assert.equal(clear(...behind,small),false);assert.equal(clear(...behind,large),false);
  assert.equal(clear(...passed,small),true);
});
test('binary clearance agrees with full interpolated surface on off-axis and boundary shots',()=>{
  const aux=weapons.ships[3539908432].secondary.mounts[0],c=profile(aux.ammoName);
  const grid=ridge(250),clear=bindSecondary(grid,30,3539908432)();
  const table={rangesKm:c.flight.map((_,i)=>.5+i*.25),
    heightsM:c.flight.map((_,i)=>Array.from(c.heights.subarray(i*c.cols,(i+1)*c.cols),v=>v*.1))};
  const reference=createBallisticLine({schema:2},table,undefined,grid);
  let hits=0,misses=0;
  for(let i=0;i<500;i++){
    const a={x:-1-i%54*.1,n:Math.sin(i)*6.2},b={x:.62+i%87*.063,n:Math.cos(i/7)*6.1};
    const ok=clear(a,b);
    assert.equal(ok,reference(a,b)?.clear===true);
    if(ok)hits++;else misses++;
  }
  assert.ok(hits>100&&misses>100);
});

test('all duty hulls preserve the exact per-mount receivers under priority, two-sided fire and changing range',()=>{
  for(const ship of Object.values(weapons.ships).filter(s=>s.secondary.mounts.length))for(const hull of Object.keys(ship.hulls??{A_Hull:{}})){
    const id=ship.parameter_id,bundle=loadSecondaryBundle(undefined,id,hull).bundle;
    const layer=loadBallisticLine('IDS_SPACES/54_FAROE',undefined,{widthKm:48,heightKm:48},ship.shells.HE.id,id,hull);
    const clear=layer.secondary(),worker=createSecondaryAllocation(bundle);
    worker.reset({secondaryRangeKm:12.5});
    const used=new Set();
    for(let j=0;j<240;j++){
      const a={x:9*Math.cos(j*.25),n:6*Math.sin(j*.25),h:j*11%360};
      const enemies=[];
      for(let k=0;k<6;k++){
        const angle=a.h+60*k+j%30,d=(3*j+5*k)%12+1;
        enemies.push({...target,id:k%2?String(k):k,x:a.x+Math.sin(angle*Math.PI/180)*d,
          n:a.n+Math.cos(angle*Math.PI/180)*d,visible:k!==5||j%7>0,
          motionEstimate:{speedIsMeasured:true,eastKmPerSecond:.07*Math.cos(k),northKmPerSecond:.05*Math.sin(j)}});
      }
      for(const priority of [j%6,(j+3)%6]){
        const result=worker.allocation(a,enemies,priority,[],clear);
        const reference=allocateSecondary(bundle,a,enemies,{rangeKm:12.5,priorityTargetId:priority,canEngage:clear});
        const sorted=allocation=>allocation.allocations.map(z=>[z.targetId,z.mountIds,z.fraction])
          .sort((x,y)=>Number(x[0])-Number(y[0]));
        assert.deepEqual(sorted(result),sorted(reference),'parameter '+id+', sample '+j+', priority '+priority);
        for(const q of result.allocations)for(const mount of q.mountIds)used.add(mount);
      }
    }
    assert.equal(used.size,bundle.mounts.length);
  }
});
test('partial projectile cache never promotes a lower trajectory to an already verified higher arc',()=>{
  const t=3760109296,clear=bindSecondary(ridge(400),30,t)(),m=loadSecondaryBundle(undefined,t).bundle.mounts;
  const high=clear.bitFor(m.find(x=>x.ammoName.includes('90MM')));
  const flat=clear.bitFor(m.find(x=>x.ammoName.includes('152MM')));
  assert.equal(clear.mask(own,target,flat),0);
  assert.equal(clear.mask(own,target,high),high);
  assert.equal(clear.mask(own,target),high);
  assert.equal(clear.mask(own,target,flat),0);
});
