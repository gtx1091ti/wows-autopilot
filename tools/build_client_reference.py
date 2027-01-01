"""Refresh the compact compatibility reference alongside a reviewed developer build."""
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.client_data.compatibility import REFERENCE,reference
from wows_autopilot.client_data.profile import SCHEMA_BUILD
from wows_autopilot.client_data.catalogue import digest,decode_parameters
from wows_autopilot.fleet_motion import catalogue


def build():
    raw=(ROOT/'assets/parameters'/SCHEMA_BUILD/'GameParams.pickle').read_bytes()
    if digest(raw)!=catalogue()['source_sha256']:
        raise ValueError('reviewed source does not match fleet')
    return reference(decode_parameters(raw),digest(raw))


if __name__=='__main__':
    import json
    (ROOT/REFERENCE).write_bytes((json.dumps(build(),sort_keys=True,indent=2)+'\n').encode('ascii'))
