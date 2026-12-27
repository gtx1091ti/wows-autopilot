'use strict';
const DEFAULT_MARGIN=.650, grid=.10, sample=.025;
const distance=(a,b)=>Math.hypot(a.x-b.x,a.n-b.n);
// Keep the original binary heap and tie order. Parallel arrays avoid
// allocating a new [distance, id] pair on every successful relaxation.
class Queue{
  constructor(){
    this.dist=new Float64Array(256);
    this.ids=new Int32Array(256);
    this.length=0;
  }
  push(cost,id){
    if(this.length===this.ids.length){
      const costs=new Float64Array(this.length*2),ids=new Int32Array(this.length*2);
      costs.set(this.dist);ids.set(this.ids);
      this.dist=costs;this.ids=ids;
    }
    const {dist,ids}=this;
    let i=this.length++;
    while(i){
      const p=(i-1)>>1;
      if(dist[p]<=cost)break;
      dist[i]=dist[p];ids[i]=ids[p];i=p;
    }
    dist[i]=cost;ids[i]=id;
  }
  pop(){
    const {dist,ids}=this,n=--this.length;
    if(!n)return;
    const cost=dist[n],id=ids[n];
    let i=0;
    while(2*i+1<n){
      let k=2*i+1;if(k+1<n&&dist[k+1]<dist[k])k++;
      if(cost<=dist[k])break;
      dist[i]=dist[k];ids[i]=ids[k];i=k;
    }
    dist[i]=cost;ids[i]=id;
  }
}
class FieldRouter{
  constructor(field,options={}){
    this.field=field;const margin=this.margin=options.margin??DEFAULT_MARGIN;this.trackingKm=options.trackingKm??.3;
    // WP14: edges near the shore cost more (slower attainable speed) so cost-to-go prefers water with
    // room to manoeuvre at speed; connectivity still uses only the hard route clearance.
    this.manoeuvreKm=options.manoeuvreKm??0;this.nearShoreSlowdown=options.nearShoreSpeedRatio?1/options.nearShoreSpeedRatio-1:0;this.uncertainty=Math.hypot(field.dx,field.dn)/2;
    this.nx=Math.floor(field.width/grid)+1;this.nn=Math.floor(field.height/grid)+1;
    this.water=new Uint8Array(this.nx*this.nn);
    this.gap=new Float32Array(this.nx*this.nn);
    for(let id=0;id<this.water.length;id++)
      {
        const gap=this.gap[id]=this.clearance(this.point(id));
        this.water[id]=gap>=margin+grid/Math.sqrt(2)?2:(gap>=margin?1:0);
      }
    this.prepareGrid();
    this.trees=new Map();
    this.treeLimit=Math.max(1,Math.min(16,Math.floor(48*1024*1024/(13*this.water.length))));
    this.expansions=0;
  }
  point(id){return {x:-this.field.width/2+Math.floor(id/this.nn)*grid,n:-this.field.height/2+(id%this.nn)*grid};}
  clearance(p){return Math.min(this.field.at(p.x,p.n)-this.uncertainty,this.field.width/2-Math.abs(p.x),this.field.height/2-Math.abs(p.n));}
  // Build a second search graph over the same authenticated samples.
  // This only proposes an alternative. The original narrow water graph
  // remains available and controls still use the original hull margin.
  withClearance(required){
    if(!(required>this.margin))return this;
    if(this.wider?.margin===required)return this.wider;
    const alt=Object.create(FieldRouter.prototype);
    for(const k of ['field','trackingKm','manoeuvreKm','nearShoreSlowdown','uncertainty','nx','nn','gap'])
      alt[k]=this[k];
    alt.margin=required;
    alt.trees=new Map();alt.treeLimit=Math.min(4,this.treeLimit);alt.expansions=0;
    alt.water=new Uint8Array(this.water.length);
    const safe=required+grid/Math.sqrt(2);
    for(let id=0;id<this.water.length;id++){
      const value=this.gap[id];
      const g=Math.min(Math.abs(value-safe),Math.abs(value-required))<1e-6?this.clearance(this.point(id)):value;
      alt.water[id]=g>=safe?2:g>=required?1:0;
    }
    alt.prepareGrid(this);
    this.wider=alt;
    return alt;
  }
  prepareGrid(sameField=null){
    const n=this.nn;
    this.edges=new Uint16Array(this.water.length);
    this.offsets=new Int32Array([-n-1,-n,-n+1,-1,1,n-1,n,n+1]);
    if(sameField){
      this.weightKm=sameField.weightKm;
      return;
    }
    this.weightKm=new Float64Array(2*this.water.length);
    for(let k=0;k<this.water.length;k++){
      const w=this.weight(k);
      this.weightKm[2*k]=grid*w;
      this.weightKm[2*k+1]=Math.SQRT2*grid*w;
    }
  }
  weight(id){
    if(!this.manoeuvreKm||!this.nearShoreSlowdown)return 1;
    return 1+this.nearShoreSlowdown*Math.max(0,this.manoeuvreKm-this.gap[id])/this.manoeuvreKm;
  }
  segment(a,b,required=this.margin){
    const d=distance(a,b);
    for(const spacing of [sample,sample/4,sample/16]){
      const steps=Math.max(1,Math.ceil(d/spacing)),bound=required+d/(2*steps);
      const drop=Math.max(1,this.field.gradientBound)*d/steps;
      let proven=true;
      for(let i=0;i<=steps;i++){
        const u=i/steps,clear=this.clearance({x:a.x+(b.x-a.x)*u,n:a.n+(b.n-a.n)*u});
        if(clear<required)return false;
        if(clear<bound)proven=false;
        // The field and map edge are Lipschitz. Skip only samples whose
        // clearance is provably above this exact pass's original bound.
        else if(drop>0&&clear>bound+drop)i+=Math.min(steps-i,Math.floor((clear-bound-1e-9)/drop));
      }
      if(proven)return true;
    }
    return false;
  }
  anchor(p,project){
    const ix=Math.round((p.x+this.field.width/2)/grid),iy=Math.round((p.n+this.field.height/2)/grid);
    // A projected destination may need a wider search if it lies on an island.
    const max=project?Math.max(this.nx,this.nn):5;
    let best=-1,cost=Infinity;
    for(let ring=0;ring<=max;ring++){
      for(let i=Math.max(0,ix-ring);i<=Math.min(this.nx-1,ix+ring);i++)
        for(let j=Math.max(0,iy-ring);j<=Math.min(this.nn-1,iy+ring);j++){
          if(Math.max(Math.abs(i-ix),Math.abs(j-iy))!==ring)continue;
          const id=i*this.nn+j;if(!this.water[id])continue;
          const q=this.point(id),d=distance(p,q);
          if(d<cost&&(project||this.segment(p,q))){best=id;cost=d;}
        }
      if(best>=0&&grid*(ring+.5)>=cost)return best;
    }
    return best;
  }
  tree(goal,stop=-1){
    // Each cached reverse search resumes at the same heap frontier. Only
    // settled costs may be consumed, even when a finite estimate exists.
    let entry=this.trees.get(goal);
    if(!entry){
      const next=new Int32Array(this.water.length).fill(-1);
      next.costs=new Float64Array(this.water.length).fill(Infinity);
      next.costs[goal]=0;
      entry={next,queue:new Queue(),done:new Uint8Array(this.water.length)};
      entry.queue.push(0,goal);
      if(this.trees.size>=this.treeLimit)this.trees.delete(this.trees.keys().next().value);
    }else this.trees.delete(goal);
    this.trees.set(goal,entry);
    const {next,queue,done}=entry,costs=next.costs;
    const {water,nx,nn,edges,weightKm,offsets}=this;
    while(queue.length&&!done[stop]){
      const d=queue.dist[0],id=queue.ids[0];
      queue.pop();
      if(costs[id]!==d)continue;
      done[id]=1;this.expansions++;
      const i=Math.floor(id/nn),j=id-i*nn;
      // Neighbour order is unchanged, including tie breaks. Each bit
      // refers to one directed edge under this router's exact margin.
      let mask=edges[id];
      if(!mask){
        mask=256;
        for(let di=-1,bit=1;di<=1;di++)for(let dj=-1;dj<=1;dj++){
          if(!di&&!dj)continue;
          if(i+di>=0&&i+di<nx&&j+dj>=0&&j+dj<nn){
            const q=id+di*nn+dj;
            if(water[q]&&((water[id]===2&&water[q]===2)||this.segment(this.point(id),this.point(q))))mask|=bit;
          }
          bit<<=1;
        }
        edges[id]=mask;
      }
      for(let k=0;k<8;k++){
        if(!(mask&(1<<k)))continue;
        const q=id+offsets[k];
        if(done[q])continue;
        const nd=d+weightKm[2*q+(k===0||k===2||k===5||k===7?1:0)];
        if(nd<costs[q]){next[q]=id;costs[q]=nd;queue.push(nd,q);}
      }
    }
    return next;
  }
  // WP14: geodesic cost-to-go (km) from any point to a destination over the same water graph the
  // routes use. Continuous in space, so scoring envelope trajectories by it does not flip with the
  // choice of the first route waypoint. Returns null where the destination is not reachable.
  costToGo(p,goal){
    if(![p.x,p.n,goal.x,goal.n].every(Number.isFinite))return null;
    const project=this.clearance(goal)<this.margin;
    if(!project&&this.clearance(p)>=this.margin&&this.segment(p,goal))return {km:distance(p,goal),toward:goal,direct:true};
    const t=this.anchor(goal,project);if(t<0)return null;
    const end=project?this.point(t):goal,offset=distance(this.point(t),end);
    const required=Math.max(0,Math.min(this.margin,this.clearance(p)-sample));
    const ix=Math.round((p.x+this.field.width/2)/grid),iy=Math.round((p.n+this.field.height/2)/grid);
    let best=null,tree=null;
    for(let ring=0;ring<=3&&!best;ring++)
      for(let i=Math.max(0,ix-ring);i<=Math.min(this.nx-1,ix+ring);i++)
        for(let j=Math.max(0,iy-ring);j<=Math.min(this.nn-1,iy+ring);j++){
          if(Math.max(Math.abs(i-ix),Math.abs(j-iy))!==ring)continue;
          const id=i*this.nn+j;if(!this.water[id])continue;
          tree=this.tree(t,id);
          const costs=tree.costs;
          if(!Number.isFinite(costs[id]))continue;
          const q=this.point(id),km=distance(p,q)+costs[id]+offset;
          if((!best||km<best.km)&&this.segment(p,q,required))best={km,node:id};
        }
    if(!best)return null;
    // Direction of steepest descent: the farthest node along the tree still in line of sight.
    let toward=this.point(best.node);
    for(let id=best.node,k=0;id!==t&&tree[id]>=0&&k<60;k++){
      id=tree[id];const q=this.point(id);if(!this.segment(p,q,required))break;toward=q;
    }
    return {km:best.km,toward,direct:false};
  }
  // A transit rollout must compare the same metric on both sides of the
  // direct-visibility boundary. Use the length of checked water chords,
  // not octile grid costs on one side and Euclidean length on the other.
  transitGuide(p,goal){
    if(this.clearance(p)<this.margin)return this.costToGo(p,goal);
    const route=this.route(p,goal);
    if(!route.reachable||!route.points.length)return this.costToGo(p,goal);
    let km=0,previous=p;
    for(const point of route.points){
      km+=distance(previous,point);
      previous=point;
    }
    return {km,toward:route.points[0],direct:route.points.length===1};
  }
  // A clear first leg can lead away from the entire search area. Compare
  // both water legs, allowing a temporary turn away to clear a headland.
  // Only used at the strategic stall review. Keep the two tree roots fixed.
  searchDetour(own,goal,options,turnRadius=0){
    if(this.clearance(own)<this.margin)return null;
    const remaining=this.transitGuide(own,goal)?.km;
    if(!Number.isFinite(remaining))return null;
    let result=null,best=Infinity;
    for(const point of options){
      if(this.clearance(point)<this.margin)continue;
      const tail=this.transitGuide(point,goal);
      if(!tail||tail.km>=remaining||distance(own,point)+tail.km>=best)continue;
      // The visibility graph is undirected. Reverse the approach for
      // ranking only. The winning point still gets a fresh forward rollout.
      const leg=this.route(point,own);
      if(!leg.reachable||leg.clearanceRecovery||!leg.points.length)continue;
      let cost=tail.km,from=point;
      for(const q of leg.points){cost+=distance(from,q);from=q;}
      const exit=leg.points.at(-2)||point;
      const bearing=Math.atan2(exit.x-own.x,exit.n-own.n);
      const turn=bearing-own.h*Math.PI/180;
      cost+=turnRadius*Math.abs(Math.atan2(Math.sin(turn),Math.cos(turn)));
      if(cost<best){result=point;best=cost;}
    }
    return result;
  }
  route(own,goal){
    const margin=this.margin;
    const miss={points:[],reachable:false};
    if(![own.x,own.n,goal.x,goal.n].every(Number.isFinite))return miss;
    if(this.clearance(own)<margin){
      const lower=this.clearance(own);
      const candidates=[];
      for(let i=0;i<32;i++){
        const a=i*Math.PI/16;
        for(const km of [.5,1,1.5,2.5]){
          const q={x:own.x+km*Math.sin(a),n:own.n+km*Math.cos(a)};
          if(this.clearance(q)>=margin&&this.segment(own,q,Math.max(0,lower-sample))){
            candidates.push(q);break;
          }
        }
      }
      candidates.sort((a,b)=>distance(a,goal)-distance(b,goal));
      return candidates.length?{points:[candidates[0]],reachable:true,clearanceRecovery:true}:miss;
    }
    if(this.segment(own,goal))return {points:[goal],reachable:true};
    const project=this.clearance(goal)<margin;
    const s=this.anchor(own,false),t=this.anchor(goal,project);
    if(s<0||t<0)return miss;
    const tree=this.tree(t,s);
    if(s!==t&&tree[s]<0)return miss;
    const route=[own,this.point(s)];
    for(let p=s;p!==t;){p=tree[p];route.push(this.point(p));}
    if(!project)route.push(goal);
    const points=[];
    for(let i=0;i<route.length-1;){
      let j=route.length-1;while(j>i&&!this.segment(route[i],route[j]))j--;
      if(j===i)return miss;
      points.push(route[j]);i=j;
    }
    return {points,reachable:true,projectedDestination:project};
  }
}
module.exports={FieldRouter};
