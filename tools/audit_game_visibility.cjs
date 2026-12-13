'use strict';
// Offline only: the earlier UI marker describes the cursor, never another target.
// The two archived inputs are analysis artifacts, excluded from runtime assets.
const fs=require('fs'),z=require('zlib'),{loadBallisticLine}=require('../wows_autopilot/ballistic_line');
const rows=name=>z.gunzipSync(fs.readFileSync('output/wp-reports/wp15-'+name+'.jsonl.gz')).toString().trim().split('\n').map(l=>JSON.parse(l));
const labels=new Map(rows('archive-labels').map(([trial,n,val])=>[trial+'#'+n,val]));
const groups=new Map(),count={};
for(const r of rows('directions')){
 const [x,y,n]=r.gun,[u,h,v]=r.hit,trial=r.trial.slice(-22);
 if(!r.scope||!r.ready||Math.abs(h)>=.02||Math.abs(.03*Math.hypot(x-u,n-v)-r.km)>.1||r.km>20||r.km<1||!r.time)continue;
 if(!groups.has(r.space))groups.set(r.space,[]);
 groups.get(r.space).push({r,a:{x:x*.03,n:n*.03},b:{x:u*.03,n:v*.03},flag:labels.get(trial+'#'+r.frame)});
}
function record(k,flag,blocked){
 const c=count[k]??={agreeClear:0,agreeBlocked:0,extraBlock:0,missedBlock:0};
 c[flag?(blocked?'agreeBlocked':'missedBlock'):(blocked?'extraBlock':'agreeClear')]++;
}
for(const [map,points] of groups){
 const model=loadBallisticLine(map);
 let prev;
 for(const row of points){
   const {r,a,b,flag}=row,blocked=!model.arc(a,b).clear;
   if(typeof flag==='boolean'){
     record('boolean',flag,blocked);
     if(prev&&prev.r.trial===r.trial&&prev.r.frame+1===r.frame&&prev.flag===flag&&Math.hypot(b.x-prev.b.x,b.n-prev.b.n)<.15){
       record('stable',flag,blocked);
       if(['38_CANADA','54_FAROE','20_NE_TWO_BROTHERS','51_GREECE','18_NE_ICE_ISLANDS'].includes(map))record('heldOutStable',flag,blocked);
     }
   }
   prev=row;
 }
}
const report={scope:'Archived HUD at its own water endpoint only. Not ship visibility or an actual collision verdict.',
 stableRule:'Two consecutive frames, unchanged boolean label, endpoints less than 0.15 game km apart.',
 maps:groups.size,counts:count};
fs.writeFileSync('output/wp-reports/wp15-endpoint-check.json',JSON.stringify(report,null,2));
console.log(report);
