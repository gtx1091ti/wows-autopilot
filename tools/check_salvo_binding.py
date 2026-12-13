"""Mock-only validation of explicit single/salvo input semantics."""
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
modules=['tests.test_salvo_input_binding','tests.test_windows_input',
         'tests.test_main_weapon_executor','tests.test_foundation_combat_integration']
suite=unittest.defaultTestLoader.loadTestsFromNames(modules)
with patch('wows_autopilot.windows_input.Win32Backend.__init__',side_effect=AssertionError('native backend forbidden in offline validation')) as native:
    result=unittest.TextTestRunner(verbosity=1).run(suite)
paths=['wows_autopilot/windows_input.py','wows_autopilot/main_weapon_executor.py','tests/test_salvo_input_binding.py']
report={'schema':1,'mode':'offline_mock_backend_only','passed':result.wasSuccessful(),
 'checks':result.testsRun,'salvo_test_count':unittest.defaultTestLoader.loadTestsFromName('tests.test_salvo_input_binding').countTestCases(),
 'native_backend_constructions':native.call_count,
 'client_inputs':0,'source_sha256':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in paths},
 'api':{'executor':"commit(io, reserve, fire_mode='single'|'salvo')",'default':'single',
        'salvo_backend':'double_click(before_press=..., progress=dict)',
        'single_progress_backend':'click_with_progress(before_press=..., progress=dict)'},
 'verified':['one durable reservation covers one requested fire event, including a two-click salvo request',
             'two down/up pairs remain under one input-owner lock with target/focus/freshness/deadline rechecks',
             'foreseeable complete-salvo expiry defers before reservation and keeps the frozen lead for a fresh observation',
             'a typed second-press veto preserves the first insertion and consumed budget without retrying the remaining click',
             'navigation remains available only while the input owner has not been cancelled by focus loss, operator stop or transport failure',
             'transport ambiguity and release failure are recorded without assuming no input occurred',
             'legacy single-click adapters remain compatible; unsupported atomic salvo capability is rejected before reservation',
             'partial-shot feedback stays observable after either a recoverable precondition veto or a hard input failure'],
 'not_verified':['native game recognition of the double click','actual number of firing turrets','live focus/input timing races','new live hits or damage']}
(ROOT/'output/salvo-input-binding-checks.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'passed':report['passed'],'checks':report['checks'],'native_backends':native.call_count,'client_inputs':0}))
raise SystemExit(0 if result.wasSuccessful() and native.call_count==0 else 1)
