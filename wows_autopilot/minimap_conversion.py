"""Check a documented world-to-minimap length helper against known geometry.

The helper's output units are unverified. A numerical match remains a candidate
until independently confirmed in the current build; this never installs a map.
"""
from math import isfinite

def inspect_length_samples(samples,native_unit_meters,aspect_ratio,reference_width_km=None,reference_height_km=None):
    if not isinstance(native_unit_meters,(float,int)) or not isfinite(native_unit_meters) or native_unit_meters<=0:
        return {'state':'missing_world_scale','trusted_metric':False}
    slopes=[]
    for sample in samples:
        length=sample.get('world_length_native');value=sample.get('minimap_length')
        if not all(isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v) and v>0 for v in (length,value)):
            return {'state':'unsupported_helper_output','trusted_metric':False}
        slopes.append(value/length)
    if len(slopes)<3:return {'state':'insufficient_samples','trusted_metric':False}
    mean=sum(slopes)/len(slopes)
    if (max(slopes)-min(slopes))/mean>.005:return {'state':'nonlinear_or_inconsistent_conversion','trusted_metric':False}
    if aspect_ratio!=1:return {'state':'non_square_semantics_unverified','trusted_metric':False}
    candidate=native_unit_meters/1000/mean
    reference_matches=None
    if reference_width_km is not None and reference_height_km is not None:
        if not all(isfinite(v) and v>0 for v in (reference_width_km,reference_height_km)):raise ValueError('invalid reference dimensions')
        reference_matches=max(abs(candidate/reference_width_km-1),abs(candidate/reference_height_km-1))<.01
    return {'state':'candidate_normalized_width_interpretation','candidate_width_km':candidate,'candidate_height_km':candidate,
            'matches_reference':reference_matches,'assumption':'helper returns a fraction of full minimap width',
            'trusted_metric':False,'cross_map_semantics_verified':False}
