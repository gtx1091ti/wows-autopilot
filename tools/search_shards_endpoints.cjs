const fs=require('fs');
const {routeTo,segmentClear}=require('../wows_autopilot/battle_director.js');
const {arena,start,old}=JSON.parse(fs.readFileSync('output/wp-reports/WP3-Shards-search-binding.json'));
const origin={x:start[0],n:start[1]};
const dist=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
const bearing=(a,b)=>Math.atan2(b.x-a.x,b.n-a.n)*180/Math.PI;
const turn=(a,b)=>(b-a+540)%360-180;
const rows=[];
for(let x=-19;x<=19;x+=2) for(let n=-19;n<=19;n+=2){
  const goal={x,n};
  if(dist(origin,goal)<12 || !segmentClear(goal,goal,arena,1.2))continue;
  const res=routeTo(origin,goal,arena);
  if(!res.reachable||!res.points.length||dist(goal,res.points.at(-1))>.075)continue;
  const path=[origin,...res.points], legs=path.slice(1).map((b,i)=>bearing(path[i],b));
  const turns=legs.slice(1).map((v,i)=>turn(legs[i],v));
  const length=path.slice(1).reduce((s,b,i)=>s+dist(path[i],b),0);
  const close=path.slice(1).some((b,i)=>!segmentClear(path[i],b,{...arena,widthKm:1000,heightKm:1000},1.5));
  if(length>=15 && close)rows.push({goal,length,turns,hard:turns.filter(v=>Math.abs(v)>=45).length,offset:Math.hypot(x-old[0],n-old[1]),path});
}
rows.sort((a,b)=>b.hard-a.hard||a.offset-b.offset);
fs.writeFileSync('output/wp-reports/WP3-Shards-endpoints.json',JSON.stringify(rows,null,2));
console.log(rows.length,rows.slice(0,4));
