'use strict';
const fs=require('node:fs');
const path=require('node:path');
const {TerrainField}=require('../wows_autopilot/terrain_field.js');
const {torpedoWaterPath,createLineOfFire}=require('../wows_autopilot/line_of_fire.js');
const root=path.resolve(__dirname,'..');
const packed=require('../output/wp-reports/WP14-packed-fields.json');
const map='IDS_SPACES/23_SHARDS';
const field=new TerrainField(path.join(root,'output/map-distance-fields/packed'),packed[map]);
const shots=new Set(),counts={},firstPoints=new Map(),firstLegs=new Map();
let stationaryDelta=0,previousOwn=null;
for(const capture of ['starboard-B','port-C','port-D']){
  const file=path.join(root,'evidence/telemetry/trials/torpedo-training-'+capture,'observations.jsonl');
  const previous=new Map();
  for(const line of fs.readFileSync(file,'utf8').trim().split(/\r?\n/)){
    const frame=JSON.parse(line),ship=frame.own_ship,id=ship.status.vehicle_id;
    if(frame.components.global.battleInfo[0].data.mapName!==map)throw Error('map mismatch');
    const marker=frame.components.visible_entities[ship.uiId].mapPosition.position;
    const own={x:(marker.x-.5)*field.width,n:(.5-marker.y)*field.height};
    const scales=frame.minimap_length_conversion.samples.map(s=>s.minimap_length*field.width/s.world_length_native);
    if(scales.some(s=>Math.abs(s-.03)>1e-8))throw Error('unexpected native unit');
    if(previousOwn)stationaryDelta=Math.max(stationaryDelta,Math.hypot(own.x-previousOwn.x,own.n-previousOwn.n));
    previousOwn=own;
    for(const t of frame.visible_torpedoes){
      if(t.ownerId!==id||t.ownerTeamId!==ship.teamId)continue;
      const key=[frame.session,frame.battle_serial,id,t.uiId,t.shotId].join('/');
      const point={x:own.x+(t.position.x-ship.position.x)*scales[0],
                   n:own.n+(t.position.z-ship.position.z)*scales[0]};
      if(!firstPoints.has(key))firstPoints.set(key,point);
      const old=previous.get(key);
      if(old&&old.seq+1===frame.sequence){
        if(!firstLegs.has(key) && Math.hypot(point.x-old.point.x,point.n-old.point.n)>.001)
          firstLegs.set(key,{id:t.shotId,origin:firstPoints.get(key),end:point});
        const kind=torpedoWaterPath(field,old.point,point);
        counts[kind]=(counts[kind]||0)+1;
      }
      shots.add(key);previous.set(key,{seq:frame.sequence,point});
    }
  }
}
// Find a real short land crossing between water centres with both ends in water.
const grid=field.alpha.grid,mask=field.alpha.mask;
let shore=null;
const shell=createLineOfFire(field);
for(let row=1;row<grid.height-1&&!shore;row++){
  for(let col=1;col<grid.width-1&&!shore;col++){
    const i=row*grid.width+col;
    if(!mask[i]||mask[i-1])continue;
    let cells=1;
    while(col+cells<grid.width && mask[i+cells])cells++;
    if(cells*grid.dx>.30||col+cells>=grid.width)continue;
    const n=grid.n0-(row+.5)*grid.dn,x=grid.x0+(col+.5)*grid.dx;
    const a={x:x-grid.dx,n},b={x:x+cells*grid.dx,n};
    if(torpedoWaterPath(field,a,b)==='land'&&shell.mainClear(a,b))shore={a,b,row,col,landWidthKm:cells*grid.dx};
  }
}
// Test a segment that touches only a corner shared with one land pixel.
let corner=null;
for(let r=1;r<grid.height&&!corner;r++)for(let c=1;c<grid.width&&!corner;c++){
  const i=r*grid.width+c;
  if(!mask[i]||mask[i-1]||mask[i-grid.width]||mask[i-grid.width-1])continue;
  const x=grid.x0+c*grid.dx,n=grid.n0-r*grid.dn;
  const a={x:x-grid.dx/4,n:n-grid.dn/4},b={x:x+grid.dx/4,n:n+grid.dn/4};
  const raised={...a,n:a.n+.001};
  corner={r,c,touch:torpedoWaterPath(field,a,b),reverse:torpedoWaterPath(field,b,a),
          cleared:torpedoWaterPath(field,raised,{...b,n:b.n+.001})};
}
if(corner?.touch!=='land'||corner.reverse!=='land'||corner.cleared!=='water')process.exitCode=1;
// Translate the first recorded four-track fan to a shoreline. This is a
// counterfactual map test, not a recorded collision. Preserve individual offsets.
const fan=[...firstLegs.values()].filter(lane=>lane.id>=1&&lane.id<=4);
if(fan.length!==4 || !shore)throw Error('incomplete recorded fan or shoreline fixture');
const measured=fan.map(lane=>{
  const dx=lane.end.x-lane.origin.x,dn=lane.end.n-lane.origin.n;
  const length=Math.hypot(dx,dn);
  return {...lane,end:{x:lane.origin.x+dx/length*4,n:lane.origin.n+dn/length*4}};
});
const original=shell.torpedoSpread(measured);
const shift={x:22.15217354156769,n:9.071290667679257};
const translate=p=>({x:p.x+shift.x,n:p.n+shift.n});
const lanes=measured.map(l=>({id:l.id,origin:translate(l.origin),end:translate(l.end)}));
const mixed=shell.torpedoSpread(lanes);
const assert=require('node:assert/strict');
assert.equal(original.clearCount,4);
assert.ok(lanes.every(l=>torpedoWaterPath(field,l.origin,l.origin)==='water'));
assert.deepEqual(mixed.paths.map(p=>[p.id,p.status]),[[1,'water'],[2,'water'],[3,'water'],[4,'land']]);
assert.equal(mixed.clearCount,3);
assert.equal(createLineOfFire(null).torpedoSpread(lanes).clearCount,0);
assert.throws(()=>shell.torpedoSpread([lanes[0],lanes[0]]),/distinct/);
const {torpedoAttackCandidates}=require('../wows_autopilot/battle_director.js');
const contact=(id,point)=>({id,...point,h:0,speed:0,active:true,visible:true,kind:'Battleship'});
const contacts=[contact('behind_shore',shore.b),contact('clear',{x:shore.a.x-.01,n:shore.a.n}),
  {...contact('last_seen',shore.a),visible:false}, {...contact('cruiser',shore.a),kind:'Cruiser'},
  contact('out_of_range',{x:shore.a.x-5,n:shore.a.n})];
const bowNorth={...shore.a,h:0};
const still={speedIsMeasured:true,eastKmPerSecond:0,northKmPerSecond:0};
for(const e of contacts)e.motionEstimate=still;
const origins={0:shore.a,1:shore.a,2:shore.a,3:shore.a};
const selection=torpedoAttackCandidates(bowNorth,contacts,field,[0,1,2,3],4251337520,origins);
assert.deepEqual(torpedoAttackCandidates(bowNorth,contacts,field,[0,2],4251337520).candidates,[]);
const timed=torpedoAttackCandidates(bowNorth,contacts,field,[0,2],4251337520).reviewed[1];
assert.ok(Math.abs(timed.fixedRangeTravelSeconds*.13427-timed.rangeKm)<1e-12);
assert.deepEqual(selection.reviewed[1].sideLaunchers,[0,2]);
assert.deepEqual(torpedoAttackCandidates(bowNorth,contacts,field,[1,3]).candidates,[]);
const bowSouth={...shore.a,h:180};
assert.deepEqual(torpedoAttackCandidates(bowSouth,contacts,field,[3],4251337520,origins).candidates,['clear']);
assert.deepEqual(torpedoAttackCandidates(bowSouth,contacts,field,[2]).candidates,[]);
assert.deepEqual(torpedoAttackCandidates(bowNorth,contacts,field,[]).candidates,[]);
assert.deepEqual(torpedoAttackCandidates(shore.a,contacts,field).candidates,[]);
assert.deepEqual(selection.candidates,['clear']);
assert.deepEqual(selection.reviewed.map(r=>r.currentCentreLine),['land','water']);
assert.deepEqual(torpedoAttackCandidates(bowNorth,contacts,null,[0,1,2,3]).candidates,[]);
const cut=torpedoAttackCandidates(bowNorth,contacts,field,[0,2],4251337520,{0:shore.b,2:shore.a});
assert.deepEqual(cut.reviewed[1].launcherPaths.map(p=>p.track.waterPath),['land','water']);
assert.deepEqual(torpedoAttackCandidates(bowNorth,contacts,field,[0],4251337520,{0:shore.b}).candidates,[]);
// Current contact is due west on open water. Its observed northward drift
// takes the forecast path diagonally through a land pixel before contact.
const fixture={width:10,height:10,alpha:{grid:{x0:-5,n0:5,dx:.1,dn:.1,width:100,height:100},mask:new Uint8Array(10000)}};
fixture.alpha.mask[46*100+40]=1;
const crossing={...contact('moving',{x:-2,n:0}),motionEstimate:{...still,northKmPerSecond:.05}};
const crossingReview=torpedoAttackCandidates({x:0,n:0,h:0},[crossing],fixture,[0],4251337520,{0:{x:0,n:0}});
assert.equal(crossingReview.reviewed[0].currentCentreLine,'water');
assert.equal(crossingReview.reviewed[0].launcherPaths[0].track.waterPath,'land');
assert.deepEqual(crossingReview.candidates,[]);
// In this map fixture a single pixel covers the outer starboard lane near halfway.
const fineGrid={x0:-.2,n0:4.1,dx:.01,dn:.01,width:40,height:420};
const fine={width:10,height:10,alpha:{grid:fineGrid,mask:new Uint8Array(40*420)}};
const origin={x:0,n:0},straight={mapBearingDeg:0,rangeKm:4};
const {schlieffenFanReview}=require('../wows_autopilot/battle_director.js');
assert.equal(schlieffenFanReview(fine,origin,straight).clearCount,4);
fine.alpha.mask[210*40+27]=1;
const partial=schlieffenFanReview(fine,origin,straight);
assert.deepEqual(partial.paths.map(p=>p.status),['land','water','water','water']);
assert.equal(partial.baseDamageIfAllClearLanesHit,49599);
assert.equal(torpedoWaterPath(fine,origin,{x:0,n:4}),'water');
for(const col of [22,17,12])fine.alpha.mask[210*40+col]=1;
assert.equal(schlieffenFanReview(fine,origin,straight).clearCount,0);
console.log(JSON.stringify({map,shots:shots.size,segments:counts,maxOwnStepKm:stationaryDelta,shore,corner,original,mixed},null,2));
if(!shore||!shots.size||!counts.water||Object.keys(counts).some(k=>k!=='water'))process.exitCode=1;
