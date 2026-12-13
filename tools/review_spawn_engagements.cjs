/* Review is deliberately separate from invariant checks: a passing interface is not safe tactics. */
const fs=require('node:fs');
const source=JSON.parse(fs.readFileSync('output/spawn-engagement-rehearsal.json','utf8'));
const lessons={
  'chase-left-36':['局部符合','维持同一个目标追击；敌舰到达未建模边界后停止。'],
  'risk-center-36':['仍需改进','能减速控制接近和重新选择威胁；末段仍出现高压力，未证明稳定脱险。'],
  'sequence-right-48':['局部符合','按假设伤害确认A、B归零后选择远处C并进入赶路；不是实战击杀记录。'],
  'dd-inbound-left-32':['证据不足','能区分接近与拖刀关系，但满血驱逐舰仍存活；没有鱼雷发射/来袭模型。'],
  'dd-away-left-32':['局部符合','连续掉头改变接敌关系，不再按单一距离一律处理；失联后仍保留记忆。'],
  'dd-low-left-32':['局部符合','1000 HP来袭目标的保守处理时间可落在关系余量内，选择集中处理；结果来自假设伤害。'],
  'torp-ca-right-36':['局部符合','早发现的带雷巡洋舰在较远距离被持续处理；未进入7 km观察约束。'],
  'torp-ca-late-right-36':['仍需改进','7 km才首次观测的带雷巡洋舰持续逼近且未被消灭，不能声称处理完成。'],
  'dd-inbound-right-32':['证据不足','镜像场景表现相近而非完全一致；持续主炮射界/炮塔约束仍影响后续。'],
  'dd-paired-approach-32':['局部符合','同出生同速度条件下，迎面朝向改变处理关系与机动取向。'],
  'dd-paired-chased-32':['局部符合','背逃小船被追近到7 km内时仍允许满速推进；观察窗口短，未检验最终处理。'],
  'dd-with-opposite-bb-32':['战术未通过','虽先考虑交火结构，仍多次在A、B间切换并让带雷小船进入近身；不能作为无人值守合格策略。']
};
const cases=source.results.map(c=>{
  let targetSwitches=0,sideSwitches=0,old=null;
  for(const r of c.rows){if(r.phase==='combat'&&old?.phase==='combat'){
    if(r.combo.target!==old.combo.target&&r.combo.target&&old.combo.target)targetSwitches++;
    if(r.combo.side!==old.combo.side)sideSwitches++;
  }old=r;}
  return {id:c.scene.id,title:c.scene.title,assessment:lessons[c.scene.id][0],reason:lessons[c.scene.id][1],
    firstCombat:c.summary.firstCombat,minVisibleDistanceKm:c.summary.minVisibleDistance,syntheticRemoved:c.summary.removed,
    mainTargetSwitchesDuringCombat:targetSwitches,intendedSideSwitchesDuringCombat:sideSwitches,
    termination:c.summary.terminated,gameInputs:0};
});
const snapshots=source.snapshots.map(c=>{const r=c.rows[0],a=r.threatAssessments[0];return {id:c.scene.id,title:c.scene.title,
  inputs:{ownHeading:c.scene.own.h,ownSpeed:c.scene.own.speed,enemyHeading:c.scene.enemies[0].h,enemySpeed:c.scene.enemies[0].speed,rangeKm:6.5},
  mode:r.mode,combo:r.combo,relationship:a.engagementRelation,relationshipBreakIn:a.timeToRelationshipBreakSeconds,
  relationshipBreakReason:a.relationshipBreakReason,relationshipForecastKnown:a.relationshipForecastKnown};});
const review={schema:1,kind:'offline_tactical_acceptance_review',allTacticsAccepted:false,gameInputs:0,cases,snapshots,
  unresolved:['双威胁场景仍反复切主目标且近身失控','没有来袭炮弹、鱼雷实际发射与命中模型，不能评估生存时间或胜率',
    '出生点和观测范围是明确的合成条件，没有真实地图岛屿/出生点绑定','预估有效伤害来自假设参数，不是独立校验过的伤害真值',
    '图中60秒航迹是在本次决策下的模型预测；后续闭环可能重新决策']};
fs.writeFileSync('output/spawn-engagement-review.json',JSON.stringify(review,null,2));
console.log(JSON.stringify({cases:cases.length,snapshots:snapshots.length,allTacticsAccepted:false,failed:cases.filter(c=>c.assessment==='战术未通过').map(c=>c.id),gameInputs:0}));
