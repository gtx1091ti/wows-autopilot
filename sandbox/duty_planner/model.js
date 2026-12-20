/* Finite, ordered mode groups. This module never starts or talks to a game. */
(function (root) {
  'use strict';
  const ANY = 'any';
  const MAX = 999;
  const registry = [
    {id:'asymmetric', name:'非对称战斗', icon:'asym', event:'PCVE027', param:4266503088},
    {id:'cooperative', name:'联合作战', icon:'coop', type:'CooperativeBattle'},
    {id:'operations', name:'剧情战斗', icon:'ops', future:true}
  ];
  const fixture = [
    ['akasta','阿卡斯塔','gb','dd',5], ['amagi','天城','jp','bb',8],
    ['libertad','自由','pan','bb2',10], ['veneto','维内托','it','bb',8],
    ['fletcher','弗莱彻','us','dd',9], ['desmoines','得梅因','us','ca',10],
    ['richelieu','黎塞留','fr','bb2',8], ['shimakaze','岛风','jp','dd',10],
    ['bismarck','俾斯麦','de','bb',8], ['minotaur','米诺陶','gb','ca',10],
    ['yoshino','吉野','jp','ca',10], ['yamato','大和','jp','bb2',10],
    ['vermont','佛蒙特','us','bb',10], ['napoli','那不勒斯','it','ca',10],
    ['iowa','衣阿华','us','bb',9], ['hannover','汉诺威','de','bb2',11]
  ].map(([key,name,nation,hull,tier])=>({id:'demo-'+key,name,nation,hull,tier}));
  const anyTile = {id:ANY,name:'任意舰船',nation:'any',hull:'any'};
  const modes = Object.fromEntries(registry.map(m=>[m.id,m]));
  const initial = ()=>({groups:[],prefs:{login:false,exit:false,guard:true,collect:false,box:3}});
  const copy = x=>JSON.parse(JSON.stringify(x));
  const equal = (a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const groupFor = (plan,mode)=>plan.groups.find(group=>group.mode===mode);
  const unitFor = (group,ship)=>group?.ships.find(unit=>unit.ship===ship);
  const groupTotal = group=>group.ships.reduce((n,s)=>n+s.count,0);
  const total = plan=>plan.groups.reduce((n,g)=>n+groupTotal(g),0);
  const validCount = n=>Number.isInteger(n) && n>=1 && n<=MAX;
  function requireThat(ok, message){ if(!ok) throw Error(message); }

  function makePools(data) {
    // All actual IDs and names come from the solver's ship registry at build time.
    const real=data.supported.map(({id,name})=>({id:String(id),name,nation:'de',hull:'sch',tier:10}));
    function create(id,title,ships,allowed,extra={}) {
      const fleet=Object.fromEntries([anyTile,...ships].map(s=>[s.id,s]));
      const options={};
      for(const m of registry) {
        const enabled=allowed.includes(m.id);
        const candidates=enabled ? ships.filter(s=>!extra.forMode || extra.forMode(m.id,s)).map(s=>s.id) : [];
        options[m.id]={...m,enabled,eligible:candidates,choices:candidates.length?[ANY,...candidates]:[]};
      }
      return {id,title,fleet,ships,options,demo:id!=='port',...extra};
    }
    const available=real.filter(s=>data.owned.includes(s.id));
    const common=['asymmetric','cooperative'];
    const pools={
      port:create('port','本机记录',available,data.modes,{recorded:data.recorded, supplied:data.supplied}),
      pair:create('pair','双舰示例',real,common),
      extended:create('extended','扩展示例',[...real,...fixture],common.concat('operations'),{
        // Deliberately different memberships, to make cross-mode filtering testable.
        forMode:(id,s)=>id==='asymmetric'?s.tier>=6&&s.tier<=10:id==='operations'?s.tier>=6&&s.tier<=8:true
      }),
      empty:create('empty','空船池示例',[],common)
    };
    return pools;
  }

  function example(pool){
    const plan=initial(), [one,two]=pool.ships;
    if(pool.demo && one && two){
      plan.groups=[
        {mode:'asymmetric',ships:[{ship:one.id,count:3},{ship:two.id,count:4}]},
        {mode:'cooperative',ships:pool.id==='extended' ?
          [{ship:'demo-akasta',count:2},{ship:ANY,count:3}] : [{ship:ANY,count:3}]}
      ];
    }
    return plan;
  }

  function normalizedGroup(pool, raw) {
    const mode=raw?.mode;
    const spec=typeof mode==='string' && Object.hasOwn(pool.options,mode) && pool.options[mode];
    requireThat(spec?.enabled,'模式不在当前可选范围内');
    requireThat(Array.isArray(raw.ships)&&raw.ships.length>0&&raw.ships.length<=spec.choices.length,
                '每种模式请至少选择一项，且不能超过可用船池');
    const seen=new Set();
    const ships=raw.ships.map(item=>{
      requireThat(spec.choices.includes(item?.ship),'计划包含当前模式不可用的舰船');
      requireThat(!seen.has(item.ship),'同一模式下舰船重复，请合并局数');
      requireThat(validCount(item.count),'每个选项仅接受 1 到 999 的整数局数');
      seen.add(item.ship);
      return {ship:item.ship,count:item.count};
    });
    return {mode,ships};
  }

  function normalize(pool,raw,{allowEmpty=false}={}) {
    requireThat(Array.isArray(raw?.groups)&&raw.groups.length<=registry.length,'模式列表无效');
    requireThat(allowEmpty || raw.groups.length>0,'请至少安排一种模式');
    const seen=new Set(), groups=raw.groups.map(g=>{
      const next=normalizedGroup(pool,g);
      requireThat(!seen.has(next.mode),'同一模式只能安排一次');
      seen.add(next.mode);
      return next;
    });
    const prefs={};
    for(const k of ['login','exit','guard']){
      requireThat(typeof raw.prefs?.[k]==='boolean','值守选项无效');
      prefs[k]=raw.prefs[k];
    }
    prefs.collect=raw.prefs.collect??false;
    prefs.box=raw.prefs.box??3;
    requireThat(typeof prefs.collect==='boolean' && [1,2,3,4].includes(prefs.box)
      && (!prefs.collect || raw.prefs.box != null),'每日补给箱设置无效');
    return {groups,prefs};
  }

  function withGroup(plan,group) {
    const out=copy(plan),index=out.groups.findIndex(g=>g.mode===group.mode);
    const value={mode:group.mode,ships:copy(group.ships)};
    if(!group.ships.length){
      if(index>=0)out.groups.splice(index,1);
    }else if(index>=0)out.groups[index]=value;
    else out.groups.push(value);
    if(group.ships.length && Number.isInteger(group.slot)) {
      const at=out.groups.findIndex(g=>g.mode===group.mode);
      if(at!==group.slot)out.groups.splice(Math.max(0,group.slot),0,out.groups.splice(at,1)[0]);
    }
    return out;
  }
  function move(items,from,to) {
    requireThat([from,to].every(i=>Number.isInteger(i)&&i>=0&&i<items.length),'排序位置无效');
    const result=items.slice();
    result.splice(to,0,result.splice(from,1)[0]);
    return result;
  }

  // No per-match expansion. The wildcard remains a choice within this mode.
  function itinerary(plan){
    let first=1;
    return plan.groups.map((group,index)=>{
      const start=first;
      const items=group.ships.map(({ship,count})=>{
        const from=first;
        first+=count;
        return {mode:group.mode,ship,count,from,to:first-1};
      });
      return {index,mode:group.mode,from:start,to:first-1,items};
    });
  }

  function encode(pool,plan) {
    return {schema:'wows.duty-preview/1',previewOnly:true,pool:pool.id,plan:normalize(pool,plan)};
  }
  function decode(pool,record) {
    requireThat(record?.schema==='wows.duty-preview/1'&&record.previewOnly===true,'不是本原型保存的计划');
    requireThat(record.pool===pool.id,'请先切换到导出时使用的船池');
    return normalize(pool,record.plan);
  }
  const api={ANY,MAX,registry,modes,initial,copy,equal,groupFor,unitFor,groupTotal,total,validCount,
             makePools,example,normalize,normalizedGroup,withGroup,move,itinerary,encode,decode};
  if(typeof module!=='undefined' && module.exports)module.exports=api;
  else root.DutyPlan=api;
})(globalThis);
