"""Pure HUD-stage to physical-client mapping validation; no window API calls."""
from math import isclose, isfinite


def _positive(value):
    return type(value) in (int,float) and isfinite(value) and value>0


def validate_stage_client_mapping(frame,binding,*,require_physical=True):
    """Validate one current HUD stage against an explicit client-area binding.

    Window desktop position is intentionally excluded: ClientToScreen resolves
    that translation at each absolute event. A resize/DPI change needs rebinding.
    """
    width,height=getattr(binding,'width',None),getattr(binding,'height',None)
    dpi=getattr(binding,'dpi',None);space=getattr(binding,'coordinate_space',None)
    physical=type(dpi) is int and dpi>0 and space=='physical_client_pixels'
    if type(width) is not int or type(height) is not int or min(width,height)<=0:
        raise ValueError('positive observed client dimensions required')
    if require_physical and not physical:
        raise ValueError('explicit physical client and DPI binding required')
    if not isinstance(frame,dict):raise ValueError('current HUD frame required')
    rows=(frame.get('components') or {}).get('global',{}).get('stage')
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict) or not isinstance(rows[0].get('data'),dict):
        raise ValueError('one current HUD stage required')
    stage=rows[0]['data'];w,h,scale=(stage.get(key) for key in ('width','height','scale'))
    if (not all(_positive(value) for value in (w,h,scale)) or
        not isclose(w*scale,width,rel_tol=0.,abs_tol=.01) or
        not isclose(h*scale,height,rel_tol=0.,abs_tol=.01)):
        raise ValueError('HUD stage scale differs from observed physical client dimensions')
    for key,expected in (('widthNotScaled',width),('heightNotScaled',height)):
        if key in stage and (not _positive(stage[key]) or not isclose(stage[key],expected,rel_tol=0.,abs_tol=.01)):
            raise ValueError('HUD unscaled dimensions differ from client binding')
    return {'state':'verified_stage_client_mapping','client_width_px':width,'client_height_px':height,
        'stage_width_ui':w,'stage_height_ui':h,'ui_to_client_scale':scale,
        'dpi':dpi,'coordinate_space':space,'physical_binding_verified':physical,
        'source_session':frame.get('session'),'battle_serial':frame.get('battle_serial'),'source_frame':frame.get('sequence'),
        'mapping':'client_x=ui_x*scale; client_y=ui_y*scale; desktop translation via current ClientToScreen',
        'window_position_is_not_frozen':True,'camera_gain_verified':False}
