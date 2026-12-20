/* Single local document. No game entrypoints, key injection, external requests or automatic play. */
(function(){
'use strict';
const M=DutyPlan, {icon,use,shipFace}=FleetArt, $=selector=>document.querySelector(selector);
const dock=$('#dock'), sheet=$('#sheet'), pools=M.makePools(DutyFixture);
$('#symbols').innerHTML=FleetArt.definitions();
const esc=value=>String(value).replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const query=new URLSearchParams(location.search);
const endpoint=key=>'wows-duty-preview.v1.'+key;
const poolKey=endpoint('last-pool:'+location.pathname);
function preferredPool(){
  if(query.has('pool'))return query.get('pool');
  try{return localStorage.getItem(poolKey)||DutyFixture.pool}
  catch{return DutyFixture.pool}
}
const stack=[], limit=48;
let pool,plan,editor,compact=false,review=false,saved=null,closed=false;
let basic=false, removed={};
let transient='',layoutFrame,actionBank={},dialogOrigin=null,noticeTimer,drag=null,basePlan;
const current=()=>editor?M.withGroup(plan,editor):plan;
const hasEdit=()=>editor&&!M.equal(editor.ships,M.groupFor(plan,editor.mode)?.ships||[]);
const changed=()=>saved?!M.equal(current(),saved):Boolean(current().groups.length)||!M.equal(plan.prefs,M.initial().prefs);
const picks=()=>pool.options[editor.mode].choices;
const nameOf=ship=>pool.fleet[ship].name;
const modeName=mode=>M.modes[mode].name;
const badge=(mode)=>use('em-'+M.modes[mode].icon,'0 0 72 72','emblem');
const num=index=>String(index).padStart(2,'0');
const attr=(k,v)=>v===undefined?'':` data-${k}="${esc(v)}"`;
const labelAttr=label=>` aria-label="${esc(label)}" title="${esc(label)}"`;
const graphicButton=(action,glyph,title,extra='',cls='icon-button',size=18)=>`<button type="button" class="${cls}" data-action="${action}" ${labelAttr(title)} ${extra}>${icon(glyph,size)}</button>`;
function say(text){$('#speak').textContent=text}
function notice(text){
  const bar=$('#notice');
  bar.textContent=text;bar.classList.add('on');
  clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>bar.classList.remove('on'),2900);
}
function indexOfMode(mode){return plan.groups.findIndex(g=>g.mode===mode)}
function focus(selector){
  const node=typeof selector==='string'?$(selector):selector;
  if(node){node.focus({preventScroll:true});node.scrollIntoView({block:'nearest',inline:'nearest'});}
}
function announceDecision(text,after){say(text);if(after)focus(after)}
function readPool(key,view){
  pool=Object.hasOwn(pools,key)?pools[key]:pools.extended;
  saved=null;plan=M.initial();editor=null;transient='';compact=false;review=false;closed=false;
  stack.length=0;basic=false;removed={};
  let raw;
  try{raw=localStorage.getItem(endpoint(pool.id))}catch{transient='浏览器未开放本地存储，可导出计划。'}
  if(raw)try{saved=M.decode(pool,JSON.parse(raw))}catch{transient='原计划与当前船池不匹配，未自动载入。'}
  if(saved&&(view!=='start'||!query.has('view')))plan=M.copy(saved);
  else if(!saved&&view!=='start'&&!transient)plan=M.example(pool);
  if(view==='settings'){
    basic=true;
    // This view is an opt-in local demo. Don't override a saved choice.
    if(!saved && pool.demo && !transient){plan.prefs.collect=true;plan.prefs.box=2}
  }
  basePlan=M.copy(plan);
  if(view==='summary'||view==='review'||(saved&&!query.has('view')))compact=Boolean(plan.groups.length);
  if(view==='review'&&plan.groups.length){review=true}
  if(!compact && view==='edit' && plan.groups.length)openGroup(plan.groups[0].mode,undefined,false);
  else if(!saved && !view && pool.id==='extended' && plan.groups.length)openGroup('asymmetric',undefined,false);
}
function snapshot(){
  return {plan:M.copy(plan),editor:editor?M.copy(editor):null,compact,removed:M.copy(removed)};
}
function remember(){
  const entry=snapshot();
  if(stack.length && M.equal(stack[stack.length-1],entry))return;
  stack.push(entry);if(stack.length>limit)stack.shift();
}
function restorePrevious(){
  if(!stack.length)return;
  const old=stack.pop();
  plan=old.plan;editor=old.editor;compact=old.compact;review=false;removed=old.removed;
  render({reveal:editor?.focus});say('已撤销上一步');
}
function openGroup(mode,ship,redraw=true){
  const spec=pool.options[mode];
  if(!spec?.enabled){notice('当前船池未开放该模式');return}
  const units=M.groupFor(plan,mode)?.ships||[];
  const focused=ship&&units.some(u=>u.ship===ship)?ship:units[0]?.ship||null;
  editor={mode,ships:M.copy(units),focus:focused,search:''};
  compact=false;review=false;
  if(redraw)render({reveal:focused,top:true});
}
function applyGroup(){
  if(!editor)return;
  if(editor.ships.length)M.normalizedGroup(pool,editor);
  plan=M.withGroup(plan,editor);editor=null;
}
function commitGroup(){
  if(!editor)return;
  const id=editor.mode;
  if(!editor.ships.length && !M.groupFor(plan,id))return;
  const finish=()=>{
    if(hasEdit())remember();
    applyGroup();render();
    announceDecision(M.groupFor(plan,id)?'已确认'+modeName(id):'已移除'+modeName(id),
                     '[data-action="choose-mode"][data-mode="'+id+'"]');
  };
  if(editor.ships.length)finish();
  else confirmBox('移除模式','移除「'+modeName(id)+'」及其全部局数？','移除',finish);
}
function askMode(mode,ship,force=false){
  if(editor?.mode===mode){
    if(ship||force){
      if(ship&&M.unitFor(editor,ship))editor.focus=ship;
      editor.search='';render({top:true,reveal:editor.focus});
      return;
    }
    if(hasEdit())commitGroup();else{editor=null;render()}
    return;
  }
  if(hasEdit()){
    const prev=modeName(editor.mode),next=modeName(mode);
    showSheet('切换模式',`<p>要先确认「${prev}」的调整，再编辑「${next}」吗？</p>`,[
      ['继续编辑','muted',null],['放弃更改','plain',()=>openGroup(mode,ship)],
      [editor.ships.length?'确认并切换':'移除并切换','primary',()=>{remember();applyGroup();openGroup(mode,ship)}]
    ]);
  }else openGroup(mode,ship);
}
function discardGroup(){
  if(!editor)return;
  const mode=editor.mode;
  editor=null;render();
  focus('[data-action="choose-mode"][data-mode="'+mode+'"]');
  say('取消本次编辑，已恢复原安排');
}
function pick(ship){
  if(!editor||!picks().includes(ship))return;
  const unit=M.unitFor(editor,ship);
  if(!unit){remember();editor.ships.push({ship,count:1});}
  editor.focus=ship;
  render({keep:true});focus('[data-action="pick"][data-ship="'+ship+'"]');
  revealScheduled(editor.mode,ship);
  say(nameOf(ship)+(unit?' 已选中，当前 '+unit.count+' 局':' 已加入，1 局'));
}
function removeUnit(mode,ship){
  const target=editor?.mode===mode?editor:M.groupFor(plan,mode);
  if(!target)return;
  const at=target.ships.findIndex(v=>v.ship===ship);
  if(at<0)return;
  remember();
  target.ships.splice(at,1);
  if(target===editor){
    if(editor.focus===ship)editor.focus=target.ships[Math.min(at,target.ships.length-1)]?.ship||null;
  }else if(!target.ships.length)plan.groups=plan.groups.filter(g=>g.mode!==mode);
  if(!plan.groups.length)compact=false;
  render({keep:true});
  say('已移除'+nameOf(ship));
}
function toggleGroup(mode){
 const row=M.groupFor(current(),mode);
 if(!row&&!removed[mode])return;
 remember();
 const order=current().groups.map(g=>g.mode);
 if(editor?.mode===mode)editor=null;
 if(row){
    removed[mode]={group:M.copy(row),slot:order.indexOf(mode)};
    plan.groups=plan.groups.filter(g=>g.mode!==mode);
    if(editor&&Number.isInteger(editor.slot)&&editor.slot>removed[mode].slot)editor.slot--;
    say('已移除'+modeName(mode)+'全部安排');
 }else{
    const {group,slot}=removed[mode];
    if(editor&&Number.isInteger(editor.slot)&&editor.slot>=slot)editor.slot++;
    plan.groups=plan.groups.filter(g=>g.mode!==mode);
    plan.groups.splice(Math.min(slot,plan.groups.length),0,group);
    delete removed[mode];
    say('已恢复'+modeName(mode));
 }
 compact=false;
 render({keep:true});
}
function removeMode(mode){
  const group=M.groupFor(current(),mode);
  if(!group)return;
  confirmBox('移除模式',`移除「${modeName(mode)}」及其中的 ${M.groupTotal(group)} 局？其他模式的顺序不变。`,'移除',()=>{
    remember();
    if(editor?.mode===mode)editor=null;
    plan.groups=plan.groups.filter(g=>g.mode!==mode);
    if(!plan.groups.length)compact=false;
    render({keep:true});say('已移除'+modeName(mode));
  });
}
function reorder(kind,mode,from,to){
  if(from===to)return;
  if(kind==='group'){
    const all=current().groups;
    if(from<0||to<0||from>=all.length||to>=all.length)return;
    remember();
    // Reordering the new, not-yet-confirmed row changes only its slot.
    const ids=M.move(all.map(g=>g.mode),from,to);
    plan.groups.sort((a,b)=>ids.indexOf(a.mode)-ids.indexOf(b.mode));
    if(editor&&indexOfMode(editor.mode)<0&&ids.includes(editor.mode))editor.slot=ids.indexOf(editor.mode);
    say(modeName(mode)+' 移至第 '+(to+1)+' 位');
  }else{
    const target=editor?.mode===mode?editor:M.groupFor(plan,mode);
    if(!target||from<0||to<0||to>=target.ships.length||from>=target.ships.length)return;
    remember();target.ships=M.move(target.ships,from,to);
    say(nameOf(target.ships[to].ship)+' 移至第 '+(to+1)+' 位');
  }
  render({keep:true,sort:true});
  const selector=kind==='group'?'[data-sort="group"][data-mode="'+mode+'"]':
    '[data-sort="ship"][data-mode="'+mode+'"][data-index="'+to+'"]';
  focus(selector);
}
function revealScheduled(mode,ship){
 const rail=$('.rail[data-mode="'+mode+'"]');
 const item=rail?.querySelector('.slot[data-ship="'+ship+'"]');
 if(!item)return;
 const r=item.getBoundingClientRect(),box=rail.getBoundingClientRect();
 if(r.right>box.right)rail.scrollLeft+=r.right-box.right+2;
 if(r.left<box.left)rail.scrollLeft-=box.left-r.left+2;
 railEdges(rail);
}
function reset(){
  if(!current().groups.length&&!editor)return;
  confirmBox('新建计划','清空当前编排，保留值守设置。保存前不会替换上次的计划。','新建',()=>{
    remember();plan.groups=[];editor=null;compact=false;removed={};render({top:true});say('请先选择战斗模式');
  });
}
function save(){
  if(!current().groups.length)return;
  const validated=M.normalize(pool,current());
  if(hasEdit())remember();
  plan=validated;editor=null;
  const raw=JSON.stringify(M.encode(pool,plan));
  try{
    localStorage.setItem(endpoint(pool.id),raw);
    if(localStorage.getItem(endpoint(pool.id))!==raw)throw Error('not saved');
    saved=M.copy(plan);basePlan=M.copy(plan);compact=true;transient='';review=false;removed={};
    render({top:true});notice('已保存到本机 · 共 '+M.total(plan)+' 局');
  }catch{
    transient='浏览器未开放本地存储，请导出计划文件。';
    render();notice(transient);
  }
}
function exportFile(){
  const raw=JSON.stringify(M.encode(pool,current()),null,2);
  const blob=new Blob([raw],{type:'application/json'});
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a');a.href=url;
  a.download='值守计划-'+pool.title+'.json';document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
}
async function importFile(file){
  if(!file)return;
  try{
    if(file.size>256*1024)throw Error('计划文件过大');
    const next=M.decode(pool,JSON.parse(await file.text()));
    confirmBox('导入计划',`导入 ${next.groups.length} 种模式，共 ${M.total(next)} 局。确认后可撤销。`,'导入',()=>{
      remember();plan=next;compact=false;editor=null;removed={};render({top:true});notice('计划已导入，请核对后保存');
    });
  }catch(e){notice(e instanceof SyntaxError?'无法读取此计划文件':e.message)}
}

function header(){
 return `<header class="head">
    <button class="pool-button" data-action="pool" aria-haspopup="dialog" title="切换预览船池">
        ${icon('layers',17)}<span>${pool.title}</span>${icon('down',13)}<em>预览</em>
    </button>
    <h1 class="title">${icon('anchor',25)}自动任务</h1>
    <div class="top-actions">
      ${graphicButton('help','info','操作说明','aria-haspopup="dialog"','icon-button',19)}
      <button data-action="close-top" class="icon-button close" aria-label="关闭" title="关闭窗口"><kbd>ESC</kbd>${icon('close',21)}</button>
    </div>
 </header>`;
}
function navigation(){
 return `<nav class="page-bar" aria-label="自动任务">
  <button class="page-tab" data-action="daily" aria-pressed="${!basic}">每日计划</button>
  <button class="page-tab" data-action="settings" aria-pressed="${basic}">基本设置</button>
  <span class="bar-space"></span>
  ${compact?'<button class="tiny" data-action="expand">编辑计划</button>':''}
  ${graphicButton('new-plan','add','新建计划',current().groups.length||editor?'':'disabled')}
  ${graphicButton('undo','undo','撤销上一步',stack.length?'':'disabled')}
  ${graphicButton('manage','more','管理计划','aria-haspopup="dialog"','icon-button',21)}
 </nav>`;
}
function tabs(){
 return `<nav class="chooser" aria-label="战斗模式">${M.registry.map(({id})=>{
    const m=pool.options[id],group=M.groupFor(current(),id),open=editor?.mode===id;
    const state=!m.enabled?(m.future?'待开放':'未开放'):group?M.groupTotal(group)+' 局':'添加舰船';
    const clear=m.enabled&&(group||removed[id]);
    return `<div class="mode-cell ${clear?'can-clear':''}">
     <button class="mode-tab ${id} ${open?'chosen':''}" data-action="choose-mode" data-mode="${id}" aria-expanded="${open}" ${!m.enabled?'disabled':''} title="${m.name} · ${state}">
       ${badge(id)}<span class="mode-copy"><b>${m.name}${m.future&&m.enabled?'<span class="tag">示例</span>':''}</b>
       <small data-mode-total="${id}">${state}</small></span>
       ${!clear?`<span class="mode-mark">${icon(m.enabled?'add':'lock',16)}</span>`:''}
     </button>
     ${clear?`<button class="mode-clear" data-action="toggle-group" data-mode="${id}" aria-label="${group?'移除':'撤销移除'}${m.name}" title="${group?'移除':'恢复'}${m.name}的全部安排">${group?'移除':'撤销'}</button>`:''}
    </div>`;
   }).join('')}</nav>`;
}
function visibleChoices(){
 const term=editor.search.trim().toLowerCase();
 return picks().filter(ship=>!term||nameOf(ship).toLowerCase().includes(term)||
      (ship===M.ANY?'随机自动可用':pool.fleet[ship].id).includes(term));
}
function candidate(ship){
 const model=pool.fleet[ship], unit=M.unitFor(editor,ship), active=editor.focus===ship;
 const tip=ship===M.ANY?'任意舰船 · 每局从本模式的可用舰船中选择一艘':model.name;
 return `<button class="vessel pick ${ship===M.ANY?'any':''} ${unit?'picked':''} ${active?'focused':''}" data-action="pick" data-ship="${ship}"
   aria-label="${model.name}${unit?'，已选 '+unit.count+' 局':'，加入'}" aria-pressed="${Boolean(unit)}" title="${tip}${unit?' · 点击调整局数':''}">
      ${shipFace(model,unit?.count)}<span class="choice">${icon('check',14)}</span>
    </button>`;
}
function grid(){
 const ids=visibleChoices();
 if(ids.length===0)return `<div class="zero">${picks().length?'没有匹配的舰船':'当前船池没有此模式可用的受支持舰船'}</div>`;
 return `<div class="fleet-grid">${ids.map(candidate).join('')}</div>`;
}
function quantities(){
 const unit=M.unitFor(editor,editor.focus);
 if(!unit)return `<span class="help-hint">${icon('info',16)}${picks().length?'点击船卡添加，按选择顺序排列':'请检查所选船池或切换模式'}</span>`;
 const qty=unit.count;
 return `<div class="field">
    <span class="field-name">${nameOf(unit.ship)}</span><span class="field-meta">值守局数</span>
    <div class="quantity" role="group" aria-label="值守局数">
     ${graphicButton('dec','remove','减少一局',qty<=1?'disabled':'','less',17)}
     <input id="count" type="text" inputmode="numeric" role="spinbutton" autocomplete="off" pattern="[0-9]*" aria-label="${nameOf(unit.ship)}值守局数" maxlength="3"
        aria-valuemin="1" aria-valuemax="999" aria-valuenow="${qty}" value="${qty}" title="可输入 1 到 999，点击移除可取消这项安排">
     ${graphicButton('inc','add','增加一局',qty>=M.MAX?'disabled':'','more',17)}
    </div>
    <button class="tiny danger remove" data-action="remove-active" title="取消选择${nameOf(unit.ship)}">${icon('trash',15)}<span>移除</span></button>
   </div>`;
}
function drawer(){
 const spec=pool.options[editor.mode], n=editor.ships.length;
 const existing=!!M.groupFor(plan,editor.mode);
 return `<section class="drawer" aria-label="选择${spec.name}舰船">
  <div class="line drawer-head">
    <h2 class="subheading">选择舰船<span class="count-label">${spec.eligible.length} 艘可用</span></h2>
    <span class="selected-count small">已选 <b>${n}</b> 项</span>
    ${spec.eligible.length>7?`<div class="search">${icon('search',16)}<input type="search" id="search" value="${esc(editor.search)}" autocomplete="off" placeholder="搜索舰船" aria-label="搜索可用舰船"></div>`:''}
  </div>
  <div class="fleet-window">
    <div id="fleet" class="fleet" role="region" aria-label="可用舰船" tabindex="0">${grid()}</div>
    <div class="scroll-track" role="scrollbar" aria-controls="fleet" aria-label="船池滚动条" aria-orientation="vertical" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" tabindex="0" hidden><div class="thumb"></div></div>
  </div>
  <div class="editor-actions">
    ${quantities()}<span class="spacer"></span>
    <button class="btn plain" data-action="discard">取消</button>
    <button class="btn" data-action="confirm" ${!n&&!existing?'disabled':''}>${!n&&existing?'移除模式':'确定'}</button>
  </div>
 </section>`;
}

function slot(mode,unit,index,staticView=false){
 const v=pool.fleet[unit.ship],a=unit.ship===M.ANY;
 const data=attr('mode',mode)+attr('ship',unit.ship);
 const attrs=`class="vessel ${a?'any':''}"${data}`;
 const tip=`${v.name}，${unit.count} 局`;
 return `<div class="slot" data-ship="${unit.ship}">
   ${staticView?`<div ${attrs} aria-label="${tip}">${shipFace(v,unit.count)}</div>`:
   `<button ${attrs} data-sort="ship" data-index="${index}" data-action="edit-ship"
      aria-keyshortcuts="Alt+ArrowLeft Alt+ArrowRight" aria-label="${tip}，编辑或左右拖动排序"
      title="${tip} · 点击编辑，左右拖动排序">
      ${shipFace(v,unit.count)}<span class="grip"></span>
    </button>
    ${graphicButton('remove-ship','close','移除'+v.name,data,'delete-card',15)}`}
  </div>`;
}
function segment(g,i){
 const m=pool.options[g.mode], active=editor?.mode===g.mode;
 const attrMode=attr('mode',m.id);
 return `<li class="segment ${m.id} ${active?'live':''}" data-mode="${m.id}">
  <button class="mode-lead" data-sort="group" data-index="${i}" data-action="edit-mode"${attrMode} aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
    aria-label="第 ${i+1} 项，${m.name}，编辑或上下拖动排序" title="点击编辑${m.name}，上下拖动改变模式顺序">
    <i class="grip"></i><span class="position">${num(i+1)}</span>
    ${badge(g.mode)}
    <span class="text"><span class="name">${m.name}</span><span class="sub"><span data-sub="${g.mode}">${M.groupTotal(g)}</span> 局</span></span>
    ${icon('down',14,'chev')}
  </button>
  <div class="rail-wrap">
   ${graphicButton('prev-ships','left','向左查看舰船','hidden','pan',15)}
   <div class="rail" tabindex="0" role="region" aria-label="${m.name}的出战顺序"${attrMode}>
     ${g.ships.map((item,j)=>slot(m.id,item,j)).join('')}
   </div>
   ${graphicButton('next-ships','right','向右查看舰船','hidden','pan',15)}
  </div>
  ${graphicButton('append','add','调整'+m.name+'舰船',attrMode,'add-ship',21)}
  ${graphicButton('remove-mode','close','移除'+m.name,attrMode,'row-remove danger',18)}
 </li>`;
}
function sequence(){
 const v=current(), groups=v.groups,n=M.total(v);
 return `<div class="plan-heading ${compact?'solo':''}">
    <h2 class="subheading">出战顺序</h2>
    ${groups.length?`<span class="help-hint reorder-hint">${icon('move',15)}拖动模式上下排序，拖动船卡左右排序</span>`:''}
    <span class="rule"></span>
    ${n?`<span class="plan-meta">共 <strong data-total>${n}</strong> 局</span>`:'<span class="small">尚未安排</span>'}
  </div>
  ${groups.length?`<ol class="groups">${groups.map(segment).join('')}</ol>`:
     `<div class="empty-plan ${editor?'compact':''}">${icon('book',20)}${editor?'选择舰船后将在这里预览顺序':'先选择上方的战斗模式，再添加舰船和局数'}</div>`}`;
}

const boxLabels=['更多经济奖励','更多信号旗','更多煤炭','试试您的运气'];
const boxIcons=['economy','signals','coal','luck'];
const prefText={login:'登录后自动值守',exit:'完成后退出游戏',guard:'前台守护',collect:'自动收集补给箱'};
function basicSettings(){
 const notes={login:'登录并进入港口后，自动开始可执行的每日计划。',exit:'完成全部局数并返回港口后，自动退出游戏。',guard:'值守期间保持游戏窗口在前台。',collect:'全部计划完成回港后领取，不自动开箱。'};
 return `<section class="basic-panel" aria-label="基本设置">${Object.entries(prefText).map(([key,text])=>`<label class="settings-row">
  <span><b>${text}</b><small>${notes[key]}</small></span>
  <input type="checkbox" data-pref="${key}" ${plan.prefs[key]?'checked':''}><i>${icon('check',15)}</i>
 </label>`).join('')}<div class="box-types" role="group" aria-label="补给箱种类" ${plan.prefs.collect?'':'hidden'}>
   ${boxLabels.map((title,index)=>`<button type="button" class="box-choice" data-action="box-type" data-type="${index+1}"
     aria-pressed="${plan.prefs.box===index+1}" ${plan.prefs.collect?'':'disabled'}>
     ${icon(boxIcons[index],32)}<span>${title}</span><i aria-hidden="true"></i></button>`).join('')}
  </div></section>`;
}
function footer(){
 const n=M.total(current());
 if(review)return `<footer class="foot">
    <button class="quiet" data-action="back">${icon('left')}返回编排</button>
    <span class="small flex spacer preview-only">仅预览，不会启动游戏</span>
    <button class="btn" data-action="export">${icon('export',16)}导出计划</button>
    </footer>`;
 return `<footer class="foot">
   <span class="footer-note">${saved&&!changed()?`<span class="saved">${icon('check',15)}已保存</span>`:'本地预览，开始仅演示出战顺序'}</span>
   <button class="btn" data-action="review" title="本地预演，不会进入游戏" ${!n?'disabled':''}>开始</button>
   <button class="btn" data-action="save" ${n?'':'disabled'}>保存</button>
   <button class="btn" data-action="close">关闭</button>
 </footer>`;
}

function reviewBody(){
 const groups=M.itinerary(current()), n=M.total(current());
 const range=x=>x.from===x.to?'第 '+x.from+' 局':'第 '+x.from+' – '+x.to+' 局';
 return `<section class="review">
    <div class="plan-heading solo"><h2 class="subheading">顺序预览</h2><span class="rule"></span><span class="plan-meta">总计 <strong>${n}</strong> 局</span></div>
    <ol class="review-list">${groups.map(g=>`<li class="review-group ${g.mode}">
     <div class="summary-head">${badge(g.mode)}<span>${modeName(g.mode)}</span>
       <span class="small">${range(g)}</span>
     </div>
     <ol class="review-units">${g.items.map(u=>`<li>
       ${slot(g.mode,u,0,true)}<span class="range">${range(u)}</span>
       <span class="muted-label">${u.ship===M.ANY?'每局在本模式可用船池中选择':'连续 '+u.count+' 局'}</span>
     </li>`).join('')}</ol>
    </li>`).join('')}</ol>
    <div class="finish">${icon('anchor',17)}第 ${n} 局结束后返回港口${plan.prefs.collect?'，收集「'+boxLabels[plan.prefs.box-1]+'」':''}${plan.prefs.exit?'，确认回港后退出游戏':''}</div>
 </section>`;
}

// Animate an existing identity from its last visual position, even when the
// HTML is regenerated for a changed fleet or a new order. Nothing owns input
// while a former surface is leaving.
const motionOK=()=>typeof Element.prototype.animate==='function'&&!matchMedia('(prefers-reduced-motion: reduce)').matches;
function glide(node,frames,duration=205,delay=0){
 if(!node||!motionOK())return;
 return node.animate(frames,{duration,delay,fill:'backwards',easing:'cubic-bezier(.18,.78,.24,1)'});
}
function enter(el,delay=0,y=9){
 glide(el,[{opacity:0,translate:'0 '+y+'px'},{opacity:1,translate:'0 0'}],205,delay);
}
function snapshotLayer(el,rect){
 if(!motionOK()||!el||!rect.width||!rect.height)return;
 const overlay=el.cloneNode(true);
 const positions=[...el.querySelectorAll('.rail,.fleet,.content')].map(n=>[n.scrollLeft,n.scrollTop]);
 overlay.inert=true;
 overlay.setAttribute('aria-hidden','true');
 overlay.classList.add('leaving-panel');
 // A shadow root prevents stale controls matching selectors while they fade.
 const host=document.createElement('div');
 Object.assign(host.style,{position:'fixed',left:rect.left+'px',top:rect.top+'px',width:rect.width+'px',
   height:rect.height+'px',zIndex:94,pointerEvents:'none',overflow:'hidden'});
 host.setAttribute('aria-hidden','true');host.inert=true;
 const root=host.attachShadow({mode:'closed'});
 const styles=document.querySelector('style').cloneNode(true);
 root.append(styles,$('#symbols').cloneNode(true),overlay);
 Object.assign(overlay.style,{display:el===sheet?'block':'',position:'relative',inset:'auto',margin:'0',width:'100%',height:'100%'});
 $('#floating').append(host);
 overlay.querySelectorAll('.rail,.fleet,.content').forEach((e,i)=>e.scrollTo(...positions[i]));
 return host;
}
function departing(el,rect,clip=false){
 const host=snapshotLayer(el,rect);
 if(!host)return;
 const animation=glide(host,[{opacity:.98,translate:'0 0',clipPath:'inset(0)'},{opacity:0,translate:'0 -7px',
   clipPath:clip?'inset(0 0 72% 0)':'inset(0)'}],145);
 if(animation)animation.onfinish=animation.oncancel=()=>host.remove();else host.remove();
}
const floatingMoves=new Set();
function finishMoves(){for(const end of [...floatingMoves])end()}
function moveArtwork(el,rect,x,y,duration,fromDrag=false){
 if(!motionOK())return;
 const host=snapshotLayer(el,rect);
 if(!host)return;
 const base=el.style.opacity;
 el.style.opacity='0';
 const animation=glide(host,[{translate:x+'px '+y+'px',opacity:fromDrag?.84:1},
   {translate:'0 0',opacity:1}],duration);
 function end(){
    floatingMoves.delete(end);
    el.style.opacity=base;
    host.remove();
 }
 if(animation){
    floatingMoves.add(end);
    animation.onfinish=animation.oncancel=end;
 }else end();
}
function pose(){
 const p=new Map();
 if(!motionOK())return p;
 for(const el of dock.querySelectorAll('.surface,.drawer,.segment,.segment .slot,.plan-heading,.foot,.chooser,.head,.editor-actions,.box-types:not([hidden])')){
    const row=el.closest('.segment');
    const key=el.classList.contains('slot')?'card:'+row.dataset.mode+':'+el.dataset.ship:
      row?'row:'+row.dataset.mode:el.classList[0];
    p.set(key,{el,rect:el.getBoundingClientRect()});
 }
 return p;
}
function settle(before,opts){
 if(!motionOK())return;
 const after=pose();
 if(!before.has('surface')){
   enter($('.head'),0,6);
   dock.querySelectorAll('.mode-tab').forEach((el,i)=>enter(el,35+i*30,8));
   enter($('.drawer'),105);
   enter($('.plan-heading'),125);
   dock.querySelectorAll('.segment').forEach((el,i)=>enter(el,145+i*33));
   enter($('.foot'),178);
   return;
 }
 const delta=new Map();
 for(const [key,{el,rect}] of after){
   if(key==='surface')continue;
   const prior=before.get(key);
   if(!prior){
      if(key==='drawer'){
        glide(el,[{clipPath:'inset(0 0 90% 0)',opacity:.15},{clipPath:'inset(0)',opacity:1}],220);
        el.querySelectorAll('.pick').forEach((p,i)=>enter(p,Math.min(135,40+i*17),5));
      }else if(key==='box-types'){
        glide(el,[{clipPath:'inset(0 0 100% 0)',opacity:0},{clipPath:'inset(0)',opacity:1}],180);
      }else if(key.startsWith('card:'))enter(el,25,5);
      else enter(el,30);
      continue;
   }
   let x=prior.rect.left-rect.left,y=prior.rect.top-rect.top;
   if(key.startsWith('row:'))delta.set(el.dataset.mode,{x,y});
   else if(key.startsWith('card:')){
     const parent=delta.get(el.closest('.segment').dataset.mode);
     if(parent){x-=parent.x;y-=parent.y}
   }else if(key==='editor-actions' && after.has('drawer')){
     y-=before.get('drawer')?.rect.top-after.get('drawer').rect.top||0;
   }
   if(Math.abs(x)+Math.abs(y)<1)continue;
   if(key.startsWith('row:')||key.startsWith('card:')){
     moveArtwork(el,rect,x,y,opts.sort?225:185);
   }else glide(el,[{translate:x+'px '+y+'px'},{translate:'0 0'}],192);
 }
}

function scrollBookmarks(){
 return {top:$('.content')?.scrollTop||0, fleet:$('.fleet')?.scrollTop||0,
   rails:Object.fromEntries([...document.querySelectorAll('.rail')].map(el=>[el.dataset.mode,el.scrollLeft]))};
}
function render(opts={}){
 finishMoves();
 const before=pose();
 const old=scrollBookmarks();
 const closing=before.get(closed?'surface':'drawer');
 if(closing&&(closed||!editor||basic))departing(closing.el,closing.rect,!closed);
  if(drag)endPointer(null,false);
 if(closed){
   dock.innerHTML=`<div class="standby"><div class="title-tiny">自动任务 · 交互预览</div>
      <button class="btn primary" data-action="reopen">${icon('anchor',21)} 打开值守计划</button></div>`;
   return;
 }
 const content=review?reviewBody():basic?basicSettings():`
    ${tabs()}
    ${editor?drawer():''}
    ${sequence()}
 `;
 dock.innerHTML=`<section aria-label="值守计划" class="surface${compact?' is-saved':''}${review?' is-review':''}">
  ${header()}${review?'':navigation()}
  <div class="content">${transient?`<p class="warning">${esc(transient)}</p>`:''}${content}</div>
  ${footer()}
 </section>`;
 $('.content').scrollTop=opts.top?0:old.top;
 if(opts.keep && $('.fleet'))$('.fleet').scrollTop=old.fleet;
 if($('.fleet'))$('.fleet').addEventListener('scroll',thumbPosition,{passive:true});
 for(const rail of document.querySelectorAll('.rail')){
   rail.addEventListener('scroll',()=>railEdges(rail),{passive:true});
   rail.scrollLeft=old.rails[rail.dataset.mode]||0;
 }
 layout();
 if(opts.reveal){reveal(opts.reveal);if(editor)revealScheduled(editor.mode,opts.reveal)}
 settle(before,opts);
}
function layout(){
 const box=$('.fleet');
 if(box){
   const tr=$('.scroll-track');
   tr.hidden=true;
   const first=box.querySelector('.pick');
   // Whole rows only, at most two by default. Retain enough height at 720p.
   if(first){
     const columns=getComputedStyle($('.fleet-grid')).gridTemplateColumns.trim().split(/\s+/).length;
     const rows=Math.ceil(box.querySelectorAll('.pick').length/columns);
     const visible=Math.min(rows,innerHeight<650?1:2);
     tr.hidden=rows<=visible;
     const h=first.getBoundingClientRect().height;
     const gap=parseFloat(getComputedStyle($('.fleet-grid')).rowGap);
     box.style.maxHeight=(Math.ceil(h*visible+gap*(visible-1))+3)+'px';
   }else box.style.maxHeight='';
   thumbPosition();
 }
 for(const rail of document.querySelectorAll('.rail')){
   const before=rail.previousElementSibling,after=rail.nextElementSibling;
   const parent=rail.parentElement;
   const enough=[...rail.children].reduce((sum,c)=>sum+c.offsetWidth,0)+
      Math.max(0,rail.children.length-1)*parseFloat(getComputedStyle(rail).columnGap)+2<=parent.clientWidth+1;
   before.hidden=after.hidden=enough;
   railEdges(rail);
 }
}
function railEdges(rail){
 rail.previousElementSibling.disabled=rail.scrollLeft<1;
 rail.nextElementSibling.disabled=rail.scrollLeft+rail.clientWidth>=rail.scrollWidth-1;
}
function thumbPosition(){
 const box=$('.fleet'),tr=$('.scroll-track');
 if(!box||tr.hidden)return;
 const th=tr.firstElementChild;
 const perc=box.scrollTop/Math.max(1,box.scrollHeight-box.clientHeight);
 const height=Math.min(tr.clientHeight,Math.max(26,tr.clientHeight*box.clientHeight/box.scrollHeight));
 th.style.height=height+'px';th.style.top=(tr.clientHeight-height)*perc+'px';
 tr.setAttribute('aria-valuenow',Math.round(perc*100));
}
function reveal(ship){
 const node=$('.pick[data-ship="'+ship+'"]'),box=$('.fleet');
 if(!node)return;
 const rect=node.getBoundingClientRect(),bound=box.getBoundingClientRect();
 if(rect.top<bound.top)box.scrollTop-=bound.top-rect.top+1;
 if(rect.bottom>bound.bottom)box.scrollTop+=rect.bottom-bound.bottom+1;
 thumbPosition();
}
function scrollTrack(e){
 const bar=e.target.closest('.scroll-track'), box=$('.fleet');
 const th=bar.firstElementChild, tr=bar.getBoundingClientRect(),size=th.getBoundingClientRect();
 const offset=th.contains(e.target)?e.clientY-size.top:size.height/2;
 const track=ev=>{
   const frac=Math.min(1,Math.max(0,(ev.clientY-tr.top-offset)/Math.max(1,tr.height-size.height)));
   box.scrollTop=(box.scrollHeight-box.clientHeight)*frac;
   thumbPosition();
 };
 e.preventDefault();bar.setPointerCapture(e.pointerId);
 track(e);bar.addEventListener('pointermove',track);
 bar.addEventListener('lostpointercapture',()=>bar.removeEventListener('pointermove',track),{once:true});
}
window.addEventListener('resize',()=>{
 cancelAnimationFrame(layoutFrame);layoutFrame=requestAnimationFrame(layout);
});
function setCount(n,takeSnapshot=true){
 const unit=editor&&M.unitFor(editor,editor.focus);
 if(!unit||!M.validCount(n)||n===unit.count)return;
 if(takeSnapshot)remember();
 unit.count=n;
 const f=$('#count');f.value=n;f.setAttribute('aria-valuenow',n);
 const ref='[data-ship="'+unit.ship+'"]';
 const pick=$('.pick'+ref),target=$('.segment[data-mode="'+editor.mode+'"] .slot'+ref+' .times b');
 if(pick){
    pick.querySelector('.times b').textContent=n;
    pick.setAttribute('aria-label',nameOf(unit.ship)+'，已选 '+n+' 局');
 }
 if(target){
   target.textContent=n;
   const item=target.closest('button');
   item.setAttribute('aria-label',nameOf(unit.ship)+'，'+n+' 局，编辑或左右拖动排序');
   item.title=nameOf(unit.ship)+'，'+n+' 局 · 点击编辑，左右拖动排序';
 }
 $('[data-sub="'+editor.mode+'"]').textContent=M.groupTotal(editor);
 const displayed=$('[data-mode-total="'+editor.mode+'"]');
 if(displayed)displayed.textContent=M.groupTotal(editor)+' 局';
 $('[data-total]').textContent=M.total(current());
 $('[data-action="dec"]').disabled=n===1;$('[data-action="inc"]').disabled=n===M.MAX;
 $('[data-action="undo"]').disabled=!stack.length;
 const indicator=$('.saved');if(indicator)indicator.hidden=changed();
 say(nameOf(unit.ship)+' '+n+' 局');
}
function finishNumber(field){
 if(!editor||!field||!field.isConnected)return;
 const n=field.value===''?M.unitFor(editor,editor.focus)?.count:Math.max(1,Math.min(M.MAX,Number(field.value)));
 if(!M.validCount(n))return;
 const invalid=field.value===''||Number(field.value)===0;
 setCount(n,!field.dataset.started);field.value=String(n);delete field.dataset.started;
 if(invalid)notice('每项至少 1 局，取消该项请点“移除”');
}
function updateQuery(input){
 editor.search=input.value;
 $('#fleet').innerHTML=grid();$('#fleet').scrollTop=0;layout();
}
dock.addEventListener('input',e=>{
 const field=e.target;
 if(field.id==='count'){
    const raw=field.value.normalize('NFKC').replace(/[^0-9]/g,'').slice(0,3);field.value=raw;
    if(raw && M.validCount(Number(raw))){
       setCount(Number(raw),!field.dataset.started);field.dataset.started='yes';
    }
 }else if(field.id==='search')updateQuery(field);
});
dock.addEventListener('focusout',e=>{if(e.target.id==='count')finishNumber(e.target)});
dock.addEventListener('focusin',e=>{if(e.target.id==='count')e.target.select()});
dock.addEventListener('change',e=>{
 const k=e.target.dataset.pref;
 if(k&&Object.hasOwn(prefText,k)){remember();plan.prefs[k]=e.target.checked;render({keep:true});focus('[data-pref="'+k+'"]')}
});

function hideSheet(restore=true){
 if(sheet.open){departing(sheet,sheet.getBoundingClientRect());sheet.close()}
 sheet.innerHTML='';
 if(restore&&dialogOrigin?.isConnected)dialogOrigin.focus({preventScroll:true});
 dialogOrigin=null;
}
function showSheet(title,html,buttons=[],local={}){
 if(!sheet.open)dialogOrigin=document.activeElement;
 actionBank={...local};
 sheet.innerHTML=`<div class="sheet-title"><h2 id="sheet-heading">${title}</h2>${graphicButton('close-sheet','close','关闭对话框')}</div>
   <div class="sheet-body">${html}</div>
   ${buttons.length?`<div class="sheet-foot">${buttons.map(([label,style,fn],i)=>{
      actionBank['sheet-'+i]=fn;
      return `<button data-action="sheet-${i}" class="btn ${style}">${label}</button>`;
   }).join('')}</div>`:''}`;
 if(!sheet.open)sheet.showModal();
 enter(sheet,0,7);
 const focusTarget=sheet.querySelector('[autofocus]')||sheet.querySelector('.sheet-foot button')||sheet.querySelector('button');
 focusTarget?.focus({preventScroll:true});
}
function confirmBox(title,text,verb,callback){
 showSheet(title,'<p>'+esc(text)+'</p>',[['取消','muted',null],[verb,'primary',callback]]);
}
function manage(){
 const disabled=!current().groups.length;
 const defs=[
    ['new','add','新建计划',disabled&&!editor,reset],
    ['saved','undo','还原已保存的计划',!saved||!changed(),()=>{
       confirmBox('还原计划','放弃本次调整，恢复到上次保存的计划？','还原',()=>{
        remember();plan=M.copy(saved);editor=null;compact=true;removed={};render({top:true});
       })
    }],
    ['export','export','导出计划文件',disabled,exportFile],
    ['import','import','导入计划文件',false,()=>$('#file').click()],
    ['demo','layers','恢复示例编排',!pool.demo||!pool.ships.length,()=>{
      remember();plan=M.example(pool);compact=false;editor=null;removed={};render({top:true});
    }]
 ];
 const bank={};
 const body=defs.filter(([k])=>k!=='demo'||(pool.demo&&pool.ships.length))
   .map(([k,glyph,label,off,fn])=>{
     bank[k]=fn;
     return `<button class="menu-item" data-action="${k}" ${off?'disabled':''}>${icon(glyph)}${label}</button>`;
   }).join('');
 showSheet('管理计划',body,[],bank);
}
function changePool(){
 const labels={
   port:pools.port.recorded?`${pools.port.recorded} 的港口记录，只读取已支持且未锁定的船。`:'未载入港口记录。',
   pair:'施里芬、冯·祖克霍夫和任意舰船。',
   extended:'体验长列表、拖动排序和未来的剧情模式。',
   empty:'查看没有符合条件的舰船时的状态。'
 };
 const bank={};
 const body=Object.values(pools).map(p=>{
   const key='switch-'+p.id;
   bank[key]=()=>{
     if(p.id===pool.id)return;
     const sw=()=>{
       try{localStorage.setItem(poolKey,p.id)}catch{/* the file still works without browser storage */}
       readPool(p.id,null);render({top:true});notice('当前船池 · '+pool.title)
     };
     if(editedSinceLoad())confirmBox('切换船池','将放弃本船池未保存的调整。继续切换？','切换',sw);
     else sw();
   };
   return `<button class="pool-item ${pool.id===p.id?'on':''}" data-action="${key}" ${p.id==='port'&&!p.supplied?'disabled':''}>
     <span><b>${p.title} · ${p.ships.length} 艘</b><small>${esc(labels[p.id])}</small></span>
     ${icon(pool.id===p.id?'check':'right',19)}</button>`;
 }).join('');
 showSheet('预览船池',body+'<p class="note">船池之间独立保存。示例只用于试排，不代表账号拥有或求解器已支持。</p>',[],bank);
}
function help(){
 showSheet('编排说明',`<dl class="help">
   <dt>选择模式</dt><dd>先点模式，再点船卡。新加入的船从 1 局开始。点击已选船可修改局数，点「移除」取消该项。</dd>
   <dt>任意舰船</dt><dd>每局从该模式可用的舰船中选择一艘。可与指定舰船并列，单独计数。</dd>
   <dt>调整顺序</dt><dd>拖动左侧模式上下排序，拖动右侧船卡左右排序。也可以在聚焦后按 Alt 加方向键。长列表支持滚轮和滚动条。</dd>
   <dt>确认与保存</dt><dd>「确定」应用当前模式，「取消」还原本次选船。「保存计划」保存整个编排。「预览顺序」可核对每一局。每项 1 至 999 局。</dd>
   <dt>预览范围</dt><dd>本页只在本地保存和预览，不启动游戏。局数用完即结束，不会无限循环。</dd>
 </dl>`,[['知道了','primary',null]]);
}
function editedSinceLoad(){
 return !M.equal(current(),basePlan);
}
function closePanel(){
 if(review){review=false;render({top:true});return}
 if(basic){basic=false;render();return}
 if(editor){discardGroup();return}
 closed=true;render();
}
function activate(button){
 const {action,ship,mode}=button.dataset;
 if(sheet.contains(button)){
    if(action==='close-sheet'){hideSheet();return}
    const fn=actionBank[action];
    hideSheet();if(fn)fn();return;
 }
 switch(action){
  case 'close-top':closePanel();break;
  case 'close':closed=true;render();break;
  case 'daily':basic=false;render();break;
  case 'toggle-group':toggleGroup(mode);break;
  case 'reopen':closed=false;render();break;
  case 'settings':basic=true;render();break;
  case 'box-type':{
    const id=Number(button.dataset.type);
    if(plan.prefs.collect && Number.isInteger(id) && boxLabels[id-1]){
      remember();plan.prefs.box=id;render({keep:true});
      focus('[data-action="box-type"][data-type="'+id+'"]');
    }
    break;
  }
  case 'pool':changePool();break;
  case 'manage':manage();break;
  case 'new-plan':reset();break;
  case 'help':help();break;
  case 'choose-mode':askMode(mode);break;
  case 'edit-mode':askMode(mode);break;
  case 'edit-ship':askMode(mode,ship,true);break;
  case 'append':askMode(mode,null,true);break;
  case 'pick':pick(ship);break;
  case 'remove-active':removeUnit(editor.mode,editor.focus);break;
  case 'remove-ship':removeUnit(mode,ship);break;
  case 'remove-mode':removeMode(mode);break;
  case 'inc':case 'dec':setCount(M.unitFor(editor,editor.focus).count+(action==='inc'?1:-1));break;
  case 'prev-ships':case 'next-ships':{
    const rail=button.parentElement.querySelector('.rail');
    rail.scrollBy({left:(action==='prev-ships'?-1:1)*Math.max(rail.clientWidth*.7,170),behavior:'smooth'});
    break;
  }
  case 'discard':discardGroup();break;
  case 'confirm':commitGroup();break;
  case 'save':save();break;
  case 'expand':basic=false;compact=false;render({top:true});break;
  case 'review':basic=false;review=true;render({top:true});break;
  case 'back':review=false;render({top:true});break;
  case 'export':exportFile();break;
  case 'undo':restorePrevious();break;
 }
}
let swallowClick=false;
// Capture the next real press even if it lands in a separate dialog.
// Re-rendering a dragged card can cancel the browser's synthetic click.
document.addEventListener('pointerdown',()=>{swallowClick=false},true);
document.addEventListener('click',e=>{
 if(swallowClick&&e.detail){e.preventDefault();e.stopPropagation();swallowClick=false;return}
 const b=e.target.closest('button[data-action]');
 if(b&&!b.disabled)activate(b);
},true);
sheet.addEventListener('cancel',ev=>{ev.preventDefault();hideSheet()});
$('#file').addEventListener('change',e=>{importFile(e.target.files[0]);e.target.value=''});

// Pointer sorting is local to a mode. A drag never silently edits a different mode.
function startPointer(e){
 if(e.button!==0||!e.isPrimary||sheet.open)return;
 finishMoves();
 const bar=e.target.closest('.scroll-track');
 if(bar)return scrollTrack(e);
 const handle=e.target.closest('[data-sort]')||
   (!e.target.closest('button,input')&&e.target.closest('.segment')?.querySelector('[data-sort="group"]'));
 if(!handle)return;
 const {mode,sort:kind}=handle.dataset;
 const horizontal=kind==='ship';
 const rail=handle.closest(horizontal?'.rail':'.groups');
 const source=handle.closest(horizontal?'.slot':'.segment');
 if(rail.children.length<2)return;
 const from=+handle.dataset.index;
 drag={id:e.pointerId,kind,mode,from,to:from,startX:e.clientX,startY:e.clientY,
       x:e.clientX,y:e.clientY,handle,rail,source,horizontal,active:false,valid:true};
}
function movePointer(e){
 const d=drag;
 if(!d||d.id!==e.pointerId)return;
 d.x=e.clientX;d.y=e.clientY;
 if(!d.active){
    const dx=Math.abs(d.x-d.startX),dy=Math.abs(d.y-d.startY);
    if(Math.max(dx,dy)<6)return;
    if(e.pointerType==='touch'&&(d.horizontal?dy>dx:dx>dy)){drag=null;return}
    d.active=true;swallowClick=true;document.body.classList.add('sorting');
    const r=d.source.getBoundingClientRect();
    d.offsetX=d.startX-r.left;d.offsetY=d.startY-r.top;
    d.copy=d.source.cloneNode(true);d.copy.inert=true;
    d.copy.classList.add('drag-copy');
    d.copy.style.width=r.width+'px';d.copy.style.height=r.height+'px';
    if(d.horizontal)d.copy.style.minWidth=r.width+'px';
    $('#floating').append(d.copy);
    for(const rail of d.copy.querySelectorAll('.rail'))rail.scrollLeft=d.source.querySelector('.rail')?.scrollLeft||0;
    d.source.classList.add('drag-source');
    d.handle.setPointerCapture(e.pointerId);
    d.frame=requestAnimationFrame(autoPan);
 }
 e.preventDefault();
 positionDrag(d);
}
function positionDrag(d){
 d.copy.style.left=d.x-d.offsetX+'px';
 d.copy.style.top=d.y-d.offsetY+'px';
 const box=d.rail.getBoundingClientRect(),axis=d.horizontal?'x':'y';
 const inCrossAxis=d.horizontal ? d.y>box.top-22&&d.y<box.bottom+22 : d.x>box.left-30&&d.x<box.right+30;
 d.valid=inCrossAxis && d.x>box.left-65 && d.x<box.right+65 && d.y>box.top-70 && d.y<box.bottom+70;
 let best=Infinity,at=d.from;
 [...d.rail.children].forEach((el,i)=>{
     const r=el.getBoundingClientRect();
     const dist=Math.abs(d[axis]-(d.horizontal?(r.left+r.right)/2:(r.top+r.bottom)/2));
     if(dist<best){at=i;best=dist}
     el.classList.remove('drop-before','drop-after');
 });
 d.to=at;
 if(at!==d.from&&d.valid)d.rail.children[at].classList.add(at<d.from?'drop-before':'drop-after');
 d.copy.style.opacity=d.valid?'.96':'.45';
}
function autoPan(){
 const d=drag;if(!d?.active)return;
 const view=d.horizontal?d.rail:$('.content');
 const r=view.getBoundingClientRect();
 const edge=d.horizontal?38:46;
 const v=d.horizontal?d.x:d.y,lo=d.horizontal?r.left:r.top,hi=d.horizontal?r.right:r.bottom;
 const dir=v<lo+edge?-1:v>hi-edge?1:0;
 if(dir&&d.valid){
    if(d.horizontal)view.scrollLeft+=dir*8;else view.scrollTop+=dir*8;
    positionDrag(d);
 }
 d.frame=requestAnimationFrame(autoPan);
}
function endPointer(e,accept){
 const d=drag;
 if(!d||e&&e.pointerId!==d.id)return;
 drag=null;
 if(!d.active)return;
 cancelAnimationFrame(d.frame);
 if(d.handle.hasPointerCapture(d.id))d.handle.releasePointerCapture(d.id);
 document.body.classList.remove('sorting');
 d.copy.remove();
 for(const el of d.rail.children)el.classList.remove('drop-before','drop-after','drag-source');
 if(accept&&d.valid&&d.from!==d.to)reorder(d.kind,d.mode,d.from,d.to);
 else if(d.valid&&d.source.isConnected){
   const r=d.source.getBoundingClientRect();
   moveArtwork(d.source,r,d.x-d.offsetX-r.left,d.y-d.offsetY-r.top,150,true);
 }
}
dock.addEventListener('pointerdown',startPointer);
document.addEventListener('pointermove',movePointer,{passive:false});
document.addEventListener('pointerup',e=>endPointer(e,true));
document.addEventListener('pointercancel',e=>endPointer(e,false));
window.addEventListener('blur',()=>endPointer(null,false));
document.addEventListener('keydown',e=>{
 if(sheet.open)return;
 if(e.key==='Escape'){
   e.preventDefault();
   if(drag){endPointer(null,false);return}
   if(e.target.id==='search'&&editor?.search){
     e.target.value='';updateQuery(e.target);return;
   }
   if(closed){closed=false;render()}else closePanel();
   return;
 }
 if(e.target.id==='count'){
   if(['ArrowUp','ArrowDown','Enter'].includes(e.key)){
     e.preventDefault();finishNumber(e.target);
     if(e.key==='Enter')e.target.blur();
     else setCount(+e.target.value+(e.key==='ArrowUp'?1:-1));
   }
   return;
 }
 if(e.target.tagName==='INPUT'||closed)return;
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'&&!review){
   e.preventDefault();restorePrevious();return;
 }
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'&&!review){
   e.preventDefault();save();return;
 }
 if(e.target.classList.contains('scroll-track')){
   const dir={ArrowDown:45,ArrowUp:-45,PageUp:-120,PageDown:120,Home:-10000,End:10000}[e.key];
   if(dir){e.preventDefault();$('#fleet').scrollTop+=dir}
 }
 const item=e.target.closest('[data-sort]');
 if(item&&e.altKey){
    const {sort,mode,index}=item.dataset;
    const keys=sort==='ship'?['ArrowLeft','ArrowRight']:['ArrowUp','ArrowDown'];
    if(keys.includes(e.key)){
       e.preventDefault();reorder(sort,mode,+index,+index+(keys[0]===e.key?-1:1));
    }
 }
});
dock.addEventListener('wheel',e=>{
 if(e.ctrlKey)return;
 const rail=e.target.closest('.rail');
 if(rail&&rail.scrollWidth>rail.clientWidth+1&&Math.abs(e.deltaY)>Math.abs(e.deltaX)){
   const at=rail.scrollLeft;rail.scrollLeft+=e.deltaY;
   if(rail.scrollLeft!==at)e.preventDefault();
 }
 const bar=e.target.closest('.scroll-track');
 if(bar){$('.fleet').scrollTop+=e.deltaY;e.preventDefault()}
},{passive:false});

readPool(preferredPool(),query.get('view')||DutyFixture.view);
render({top:true,reveal:editor?.focus});
})();
