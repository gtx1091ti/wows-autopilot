"""Cross-check UI range against API landing geometry before pairing flight time.

Interfaces can disagree transiently or persistently near a locked target.
This check rejects an unproven pairing; it does not diagnose update skew.
The tolerance is provisional and does not establish shot accuracy.
"""
from math import hypot
from .world_state import component_rows,number,vector


def assess_ranging(frame,tolerance_m=25.):
    if not number(tolerance_m) or tolerance_m<=0:raise ValueError('positive range tolerance required')
    rows=component_rows(frame,'aimAssist');hoop=(frame.get('own_ship') or {}).get('fire_control',{}).get('hoop',{})
    gun=vector(hoop.get('gunPos'),('x','z'));hit=vector(hoop.get('hitPos'),('x','z'))
    unit=frame.get('world_units',{}).get('native_unit_meters')
    ui_range=rows[0].get('distance') if len(rows)==1 else None
    base={'consistent':False,'tolerance_m':tolerance_m,'tolerance_live_calibrated_over_motion':False}
    if gun is None or hit is None or not number(unit) or unit<=0:return dict(base,state='ranging_geometry_missing')
    geometric=hypot(hit[0]-gun[0],hit[1]-gun[1])*unit/1000
    if not number(ui_range) or ui_range<=0:
        return dict(base,state='ui_range_invalid_or_out_of_range',geometric_range_km=geometric,ui_range_km=ui_range)
    error=abs(geometric-ui_range)*1000
    return dict(base,consistent=error<=tolerance_m,state='consistent' if error<=tolerance_m else 'ranging_sources_disagree',
                geometric_range_km=geometric,ui_range_km=ui_range,range_disagreement_m=error)
