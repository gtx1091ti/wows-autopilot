'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {join}=require('node:path');
const {loadBallisticLine,createBallisticLine,boxInterval}=require('../wows_autopilot/ballistic_line.js');
const {columnClearance}=require('../wows_autopilot/terrain_columns.js');
const {createLineOfFire}=require('../wows_autopilot/line_of_fire.js');
const {FiringLineReview}=require('../wows_autopilot/firing_position.js');
const {EngagementLine}=require('../wows_autopilot/engagement_line.js');
const root=join(__dirname,'..','assets');
test('Prey 600: an early camera view can be obstructed during a clear future window',()=>{
  const line=loadBallisticLine('19_OC_PREY',root),review=new FiringLineReview();
  const own={x:-9.18855,n:-9.01913},enemy={id:'43937',x:-1.86907,n:-4.90347,active:true};
  const forecast={wait:16.5,origin:{x:-8.45228,n:-8.13827}};
  // Approximate the compact replay between the two recorded endpoints.
  const predict=e=>({positionAt:t=>({x:e.x-.68449*t/19.80766,n:e.n+.68621*t/19.80766})});
  review.update(0,own,[enemy],line,19.8,predict,()=>forecast);
  const row=review.current.get(enemy.id);
  assert.equal(row.blocked,false);
  review.cameraPreview(0,own,enemy,line,19.8,predict);
  assert.equal(row.cameraNow.blocked,true);
  assert.deepEqual(row.cameraNow.origin,own);
  assert.notDeepEqual(row.cameraNow.point,row.point);
  assert.equal(line.arc(row.cameraNow.origin,row.cameraNow.point).clear,false);
  assert(row.cameraNow.seconds<row.seconds);
  assert.equal(row.readySeconds,16.5);
  assert.equal(review.blocked(enemy.id),false);
  review.update(1,own,[enemy],line,19.8,predict,()=>forecast);
  assert.equal(review.current.get(enemy.id).cameraNow,undefined);
  review.cameraPreview(1,own,undefined,line,19.8,predict);
});
const dims=require('../assets/maps/13699633/static-map-dimensions.json').maps;
const table=require('../assets/ballistics/13699633/main-ap-arcs.json');
test('all maps have build-bound columns and monotonic game time including short ranges',()=>{
  let checked=0;
  for(const [key,m] of Object.entries(dims)){
    const map={widthKm:m.width_km,heightKm:m.height_km};
    const line=loadBallisticLine(key.toUpperCase(),root,map);
    assert.ok(line,key);
    const result=line.arc({x:-1,n:0},{x:1,n:0});
    assert.equal(result.source,'shell_arc_terrain_boxes');
    if(key.includes('ocean'))assert(result.clear);
    assert(line.flightSeconds(1)<line.flightSeconds(1.25));
    assert(line.flightSeconds(10)>4.7&&line.flightSeconds(10)<4.9);
    checked++;
  }
  assert(checked>=31);
  assert.equal(loadBallisticLine('IDS_SPACES/38_CANADA',root,{widthKm:36,heightKm:36}),null);
  assert.equal(loadBallisticLine('unknown'),null);
});
test('coarse peaks are not applied to neighbouring water and reverse sweeps agree with exhaustive boxes',()=>{
  const cells=new Uint16Array(32*32),peaks=new Uint16Array(4),boxes=[];
  for(const [i,j,h] of [[0,1,12],[15,7,3],[16,7,200],[24,20,6],[31,31,45],[6,22,70]]){
    cells[j*32+i]=h;
    const k=(j>>4)*2+(i>>4);
    peaks[k]=Math.max(peaks[k],h);
    boxes.push({x:i+.5,n:j+.5,halfLengthKm:.5,halfWidthKm:.5,angleDeg:0,h});
  }
  const grid={size:32,cellKm:1,lowerKm:0,tile:16,side:2,rawPerUnit:1,cells,peaks};
  const height=t=>10+80*t*(1-t);
  let seed=71;
  const rand=()=>((seed=seed*16807%2147483647)/2147483647)*32;
  const runs=[[.1,7.2,31.5,7.2],[31.5,7.2,.1,7.2],[15.1,.5,15.1,31.5],[16,7.5,13,7.5]];
  for(let i=0;i<3000;i++)runs.push([rand(),rand(),rand(),rand()]);
  for(const [x,n,u,v] of runs){
    const a={x,n},b={x:u,n:v};
    const actual=columnClearance(grid,a,b,1,height,1).clearanceM;
    let expected=Infinity;
    for(const box of boxes){
      const span=boxInterval(a,b,box);
      if(span&&span[1]>span[0])expected=Math.min(expected,...span.map(t=>height(t)-box.h));
    }
    assert(actual===expected||Math.abs(actual-expected)<1e-7,[x,n,u,v,actual,expected].join(','));
  }
});
test('close edge cases retain sub-cell differences and check the last 100 metres',()=>{
  const arc=createBallisticLine({boxes:[{x:9.98,n:0,angleDeg:0,halfWidthKm:.005,halfLengthKm:.01,topRaw:10}]},table);
  assert(arc({x:0,n:.012},{x:10,n:.012}).clear);
  assert(!arc({x:0,n:0},{x:10,n:0}).clear);
});
test('a blocked crossfire owner cannot replace a clear alternative at the end of ranking',()=>{
  const own={x:0,n:0,h:0,speed:14},ship=(id,x)=>({id,x,n:5,visible:true,active:true,kind:'Battleship',
    h:180,speed:15,hpAbsolute:40000,hp:80,profile:{range:20,main:1,brawl:.5,closeRange:6,binding:{kind:'Battleship',baseHealth:50000}}});
  const enemies=[ship('A',4),ship('B',-4)];
  const arc=createBallisticLine({boxes:[{x:2,n:2.5,angleDeg:0,halfWidthKm:.25,halfLengthKm:.25,topRaw:20}]},table);
  const geometry=createLineOfFire({at:()=>1},[],{arc,flightSeconds:()=>3});
  const review=new FiringLineReview();
  review.update(0,own,enemies,geometry,16);
  assert(review.blocked('A'));assert(!review.blocked('B'));
  const line=new EngagementLine({spawn:own,teamOrigin:own,objectives:[],enemyRoster:['A','B']},{widthKm:42,heightKm:42});
  line.crossfireOwner='A';
  const result=line.review({now:2,own,enemies,lineReview:review.current,mainRangeKm:16,secondaryRangeKm:12,bank:[],
    commitment:{target:'A'},contactAssessments:[{id:'A',ownRelativeBearingDeg:40},{id:'B',ownRelativeBearingDeg:-40}]},new Set(),(_s,p)=>p);
  assert.equal(result.engagementSubject,'B');
  assert.deepEqual(result.fireCandidates,['B']);
});
