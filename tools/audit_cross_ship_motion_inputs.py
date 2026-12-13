"""Exercise the shared structural pipeline on uniquely resolved hull and engine variants."""
import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.ship_motion_inputs import ShipMotionInputs
from wows_autopilot.propulsion import PropulsionState,advance
from tools.build_tactical_catalog import component_names


def sample(file):
    data=file.read_bytes()
    record=json.loads(data)
    raw=record['raw_ship']
    hulls,engines=(component_names(raw,kind) for kind in ('hull','engine'))
    if len(hulls)!=1 or len(engines)!=1:
        return dict(ship=record['parameter_name'],status='variant_selection_required',hulls=hulls,engines=engines)
    source=ShipMotionInputs.from_components(raw[hulls[0]],raw[engines[0]])
    state=PropulsionState()
    speeds={}
    for i in range(1,601):
        state,_=advance(state,4,source.propulsion,.1)
        if i in (50,150,300,600):
            speeds[i//10]=state.speed
    return dict(ship=record['parameter_name'],parameter_id=record['parameter_id'],build=record['build'],
                source_sha256=hashlib.sha256(data).hexdigest(),hull=hulls[0],engine=engines[0],
                propulsion=asdict(source.propulsion),rudder=source.actuator,turning_radius_km=source.turning_radius_km,
                hull_resource_values=source.hull_resource_values,full_ahead_from_rest_knots=speeds)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    ships=[sample(p) for p in sorted((ROOT/'assets/parameters/13699633').glob('P*.json'))]
    args.output.write_text(json.dumps(dict(ships=ships,
        scope='Stock hull and engine. Full ahead from rest, straight, no boost or equipment modifiers. Predictions only; no transfer of Schlieffen empirical calibration.'),indent=2),encoding='utf8')
    for ship in ships:
        if 'propulsion' in ship:
            print(ship['ship'],ship['turning_radius_km'],round(ship['rudder']['center_to_full_seconds'],2),
                  round(ship['full_ahead_from_rest_knots'][15],2))
