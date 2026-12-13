"""Reproduce the pre-C1 and proposed guards against a single WorldBuilder."""
import hashlib
import importlib.util
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
CAPTURE=ROOT/'evidence/telemetry/trials/wp3-ocean-b-20261207T035333Z'
NAME='wows_autopilot/navigation_validation.py'


def load(path,label):
    spec=importlib.util.spec_from_file_location('wows_autopilot.'+label,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.validate_navigation


original=CAPTURE/'source-snapshot'/NAME
if hashlib.sha256(original.read_bytes()).hexdigest()!=json.loads((CAPTURE/'plan.json').read_bytes())['source_hashes'][NAME]:
    raise ValueError('pre-C1 navigation guard identity mismatch')
baseline=load(original,'pre_c1_navigation')
candidate=load(ROOT/'output/wp-plans/WP6-guard-candidate/navigation_validation.py','candidate_c1_navigation')
