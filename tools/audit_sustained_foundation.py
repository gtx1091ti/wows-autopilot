"""Requirement-level evidence audit for the offline tactical foundation deliverable."""
import hashlib,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
VIS=Path('output/sustained-engagements.html')


def read(name):return json.loads((ROOT/name).read_text(encoding='utf-8'))


def main():
    report=read('output/sustained-rehearsal.json');cases={c['scene']['id']:c for c in report['results']}
    checks=read('output/sustained-checks.json');api=read('output/decision-foundation-checks.json')
    cli=read('output/decision-foundation-cli-check.json');stress=read('output/sustained-stress.json')
    catalog=read('output/tactical-ship-catalog.json');lessons=read('assets/sustained_lessons.json')
    design=read('output/sustained-foundation-design.json');plan=read('output/fire-control-live-trial-plan.json')
    visual=VIS.read_text(encoding='utf-8')
    data=json.loads(re.search(r'<script type="application/json"[^>]*>([\s\S]*?)</script>',visual)[1])
    adaptive=lambda name:cases[name]['policies'][0]
    requirements={
      'repeated_one_vs_three_with_behavior_and_strength_changes':all(k in cases for k in
        ['stable','turn-far','turn-near','turn-away','brawler','wrong-side','weak-confirmed','weak-missed','low-health','already-crossfire','fast-chaser']),
      'variable_counts_and_contact_changes':all(k in cases for k in
        ['one-opponent','two-opponents','five-opponents','eight-opponents','eight-active','reinforcement','target-lost']),
      'strategy_tactics_execution_have_distinct_precision':len(design['layers'])==3 and
        adaptive('stable')['summary']['combinationChanges']==0 and adaptive('one-opponent')['summary']['combinationChanges']==0,
      'single_committed_fire_direction_and_real_switch_cost':checks['passed']>=26 and
        all('bank' in p['rows'][0] for c in cases.values() for p in c['policies']),
      'longer_term_continuity_and_reengagement':len(stress['cases'])==12 and
        all(c['duration']==300 for c in stress['cases']) and adaptive('reentry')['summary']['shotCount']>0,
      'no_hidden_state_or_future_schedule_used_for_aim':checks['passed']>=26 and
        not any(e['kind']=='salvo' and e.get('target')=='B' and 50<=e['t']<90 for e in adaptive('target-lost')['events']),
      'case_diagrams_followups_and_explanations':set(cases)=={c['id'] for c in data} and
        all(k in lessons and all(lessons[k].get(v) for v in ['initial','choice','followup']) for k in cases) and
        all(len(c['policies'])==3 and all(len(p['rows'])>30 for p in c['policies']) for c in data),
      'versioned_ship_facts_and_explicit_unknowns':len(catalog['ships'])==4 and
        catalog['ships']['4282267344']['torpedo_configuration_ambiguous'] and all(not s['expected_damage_modelled'] for s in catalog['ships'].values()),
      'usable_passive_integration_boundary':api['passed']>=21 and cli['passed'] and cli['continuedAfterRejection'] and
        read('output/decision-foundation-proposal-example.json')['execute'] is False,
      'no_game_testing_or_inputs':plan['live_tests_paused_by_user'] is True and report['gameInputs']==0 and
        all(p['summary']['gameInputs']==0 for c in cases.values() for p in c['policies']),
      'limits_and_counterexamples_disclosed':len(design['known_limits'])>=6 and '并未' in design['known_limits'][2]
    }
    for ship in catalog['ships'].values():
        source=ROOT/'assets/parameters'/catalog['build']/(ship['name']+'.json')
        assert hashlib.sha256(source.read_bytes()).hexdigest()==ship['source_sha256']
    measured=[{'case':c['scene']['id'],'adaptive_pressure':c['policies'][0]['summary']['pressureIntegral'],
               'fixed_pressure':c['policies'][1]['summary']['pressureIntegral']} for c in cases.values()
              if c['policies'][0]['summary']['pressureIntegral']>c['policies'][1]['summary']['pressureIntegral']*1.01]
    sources=['wows_autopilot/sustained_tactics.js','wows_autopilot/decision_foundation.js',
             'tools/rehearse_sustained.cjs','tools/check_sustained_tactics.cjs','tools/check_decision_foundation.cjs',
             'output/sustained-foundation-design.json','output/tactical-ship-catalog.json']
    evidence={'requirements':requirements,'all_satisfied_for_offline_foundation':all(requirements.values()),
        'scenario_families':len(cases),'scenario_policy_runs':sum(len(c['policies']) for c in cases.values()),
        'research_checks':checks['passed'],'interface_checks':api['passed'],'stress_experiments':len(stress['cases']),
        'pressure_counterexamples_preserved':measured,
        'source_hashes':{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in sources},
        'visual_sha256':hashlib.sha256(VIS.read_bytes()).hexdigest(),
        'not_proven':['live performance or win rate','calibrated damage/penetration probabilities',
                      'every enemy maneuver or arbitrary battle size','actual browser visual rendering'],
        'live_integration_enabled':False,'client_inputs':0}
    (ROOT/'output/sustained-foundation-audit.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in evidence.items() if k not in ['source_hashes','visual_sha256']},ensure_ascii=False))
    if not all(requirements.values()):raise SystemExit(1)


if __name__=='__main__':main()
