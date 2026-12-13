'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {lineRankedFocus}=require('../wows_autopilot/sustained_tactics.js');
// Live battle 4 (2026-12-13, 711-735 s): prevent_intervention named an invisible carrier as focus while the
// engagement line ranked the Monarch at 3.8 km; the torpedo designation followed the carrier.
const line={engagementSubject:'monarch',fireCandidates:['monarch','cruiser'],
  targetPriority:{reason:'focus_is_top_priority',ranking:[{id:'monarch'},{id:'cruiser'}]}};
test('the line ranking, not the intervention mode, supplies the focus',()=>{
  const strategy={mode:'prevent_intervention',focus:'cruiser',interventionThreat:'carrier',lockTarget:true};
  const next=lineRankedFocus(strategy,line,[]);
  assert.equal(next.focus,'monarch');
  assert.equal(next.mode,'prevent_intervention');
  assert.equal(next.interventionThreat,'carrier');
  assert.equal(next.modeFocus,'cruiser');
  assert.equal(next.targetPriority.reason,'engagement_line_ranking');
  assert.equal(strategy.focus,'cruiser');
});
test('a subject outside the current fire candidates is never designated',()=>{
  const gap={...line,engagementSubject:'blocked',fireCandidates:['monarch']};
  assert.equal(lineRankedFocus({mode:'sustain_duel',focus:'monarch'},gap,[]),null);
  assert.equal(lineRankedFocus({mode:'sustain_duel',focus:'monarch'},{...line,engagementSubject:null},[]),null);
});
test('emergency modes keep their own subject',()=>{
  for(const mode of ['emergency_evade','contain_torpedo_approach','survival_first','transit','control_uncertain_contact'])
    assert.equal(lineRankedFocus({mode,focus:'dd'},line,[]),null);
});
