'use strict';
// WP14: exact-field router with measured margins and near-shore weighting.
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.resolve(__dirname,'..');
const {TerrainField}=require(path.join(root,'wows_autopilot/terrain_field.js'));
const {FieldRouter}=require(path.join(root,'wows_autopilot/field_router.js'));
const packed=require(path.join(root,'output/wp-reports/WP14-packed-fields.json'));
const m=require(path.join(root,'output/wp-reports/WP14-measured-margins.json'));
const field=new TerrainField(path.join(root,'output/map-distance-fields/packed'),packed['IDS_SPACES/19_OC_PREY']);
const opts={margin:m.route_clearance_km,trackingKm:m.envelope_tracking_km,manoeuvreKm:m.manoeuvre_clearance_km,nearShoreSpeedRatio:m.near_shore_speed_ratio};
const pairs=[[{x:13.8,n:10.6},{x:10.3,n:-.65}],[{x:17.15,n:10.1},{x:14.76,n:-6.22}],[{x:16.79,n:10.95},{x:18.59,n:3.96}]];
test('weighting never changes reachability (live battle 2 Trap channel)',()=>{
  const weighted=new FieldRouter(field,opts),plain=new FieldRouter(field,{margin:opts.margin});
  assert.equal(weighted.gap.length,weighted.water.length);
  for(const [a,b] of pairs){
    assert.equal(weighted.route(a,b).reachable,plain.route(a,b).reachable);
    assert.ok(weighted.route(a,b).reachable);
    const c=weighted.costToGo(a,b);assert.ok(c&&Number.isFinite(c.km));
  }
});
test('Trap channel route is direct (~12 km), not the 64 km proxy detour',()=>{
  const r=new FieldRouter(field,opts).route(...pairs[0]);let L=0,p=pairs[0][0];
  for(const q of r.points){L+=Math.hypot(q.x-p.x,q.n-p.n);p=q;}
  assert.ok(L<13,String(L));
});
test('near-shore edges cost more, open water costs exactly its length',()=>{
  const r=new FieldRouter(field,opts);let open=-1,near=-1;
  for(let id=0;id<r.gap.length&&(open<0||near<0);id++){
    if(r.water[id]&&r.gap[id]>2*opts.manoeuvreKm&&open<0)open=id;
    if(r.water[id]&&r.gap[id]<opts.manoeuvreKm/2&&near<0)near=id;
  }
  assert.equal(r.weight(open),1);assert.ok(r.weight(near)>1.4&&r.weight(near)<=2);
});

test('a partial water search resumes to the exact full tree, including equal-cost routes',()=>{
  const field={width:6,height:5,dx:.01,dn:.01,
    at:(x,n)=>Math.max(Math.abs(x)-.32,Math.abs(n)-1.2)};
  const a=new FieldRouter(field,{margin:.15}),b=new FieldRouter(field,{margin:.15});
  const goal={x:1,n:0},id=a.anchor(goal,false);
  const full=b.tree(id);
  const stops=[{x:1,n:.1},{x:1.8,n:0},{x:-1.2,n:.4},{x:2,n:2}];
  for(const [i,p] of stops.entries()){
    const stop=a.anchor(p,false),t=a.tree(id,stop);
    assert.equal(t.costs[stop],full.costs[stop]);
    if(i===0)assert(a.expansions<b.expansions/10);
    const count=a.expansions;
    assert.equal(a.tree(id,stop),t);
    assert.equal(a.expansions,count);
    assert.deepEqual(a.costToGo(p,goal),b.costToGo(p,goal));
    assert.deepEqual(a.route(p,goal),b.route(p,goal));
  }
  assert.deepEqual(a.tree(id),full);
  assert.equal(a.expansions,b.expansions);
});
test('disconnected shores stay unreachable after a partial search and eviction',()=>{
  const field={width:6,height:5,dx:.01,dn:.01,at:x=>Math.abs(x)-.3};
  const router=new FieldRouter(field,{margin:.15});
  router.treeLimit=2;
  for(const n of [0,.5,1,0]){
    const goal={x:1,n},other={x:-1,n:0};
    router.tree(router.anchor(goal,false),router.anchor({x:1,n:n+.1},false));
    assert.equal(router.costToGo(other,goal),null);
    assert.equal(router.route(other,goal).reachable,false);
    assert(router.trees.size<=2);
  }
});

test('skipping proven water preserves exact land samples including shore tangencies',()=>{
  const {createLineOfFire}=require('../wows_autopilot/line_of_fire.js');
  let seed=359;
  const rand=()=>((seed=seed*16807%2147483647)/2147483647);
  const point=()=>({x:(rand()-.5)*field.width,n:(rand()-.5)*field.height});
  let reads=0,slowReads=0;
  const fast=createLineOfFire({gradientBound:field.gradientBound,at:(x,n)=>{reads++;return field.at(x,n);}});
  const full=createLineOfFire({at:(x,n)=>{slowReads++;return field.at(x,n);}});
  assert(Number.isFinite(field.gradientBound)&&field.gradientBound>0);
  for(let i=0;i<1200;i++){
    const a=point(),b=point();
    assert.deepEqual(fast.measure(a,b),full.measure(a,b));
  }
  assert(reads<slowReads/2);
});

test('changing the clearance creates its own directed edges without changing the weight of a water cell',()=>{
  const env={width:9,height:7,dx:.02,dn:.02,gradientBound:1,at:(x,n)=>Math.max(Math.abs(x)-.95,Math.abs(n)-2.85)};
  const router=new FieldRouter(env,{...opts,margin:.12}),wide=router.withClearance(.7);
  const a={x:-2,n:0},b={x:2,n:0};
  assert.ok(router.costToGo(a,b));assert.equal(wide.costToGo(a,b),null);
  const cold=router.route(a,b);
  for(const goal of [a,b])router.tree(router.anchor(goal,false));
  assert.deepEqual(router.route(a,b),cold);
  assert.equal(wide.costToGo(a,b),null);
  assert.notEqual(router.edges,wide.edges);
  for(let k=0;k<router.water.length;k++){
    assert.equal(router.weightKm[2*k],.10*router.weight(k));
    assert.equal(router.weightKm[2*k+1],Math.SQRT2*.10*router.weight(k));
  }
});

test('route segment acceleration is identical to full sampling including near tangencies',()=>{
  const fast=new FieldRouter(field,opts);
  const slow=Object.create(fast);
  slow.field={...field,at:(x,n)=>field.at(x,n),gradientBound:undefined};
  let seed=740;
  const rnd=()=>((seed=seed*16807%2147483647)/2147483647);
  const point=()=>({x:(rnd()-.5)*field.width,n:(rnd()-.5)*field.height});
  for(let i=0;i<1400;i++){
    const a=point(),b=point(),margin=i%3?opts.margin:opts.manoeuvreKm;
    assert.equal(fast.segment(a,b,margin),slow.segment(a,b,margin));
  }
});
