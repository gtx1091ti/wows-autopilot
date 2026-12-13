"""Explicit client rectangles and HUD coordinate conversion; no window API calls."""
from dataclasses import dataclass
from math import isclose, isfinite


def _positive(value):
    return type(value) in (int,float) and isfinite(value) and value>0


@dataclass(frozen=True)
class ClientRect:
    """Half-open region in physical client pixels. Desktop origin is resolved at input time."""
    left: int
    top: int
    width: int
    height: int

    def __post_init__(self):
        if (any(type(v) is not int for v in (self.left,self.top,self.width,self.height)) or min(self.left,self.top)<0
                or min(self.width,self.height)<=0):
            raise ValueError('invalid physical client rectangle')

    @property
    def box(self):
        return self.left,self.top,self.left+self.width,self.top+self.height

    def client_point(self,point,size):
        x,y=point
        w,h=size
        if not _positive(w) or not _positive(h) or not (0<=x<w and 0<=y<h):
            raise ValueError('point outside source viewport')
        return self.left+min(self.width-1,round(x*self.width/w)),self.top+min(self.height-1,round(y*self.height/h))

    def logical_point(self,point,size):
        x,y=point
        w,h=size
        if (not _positive(w) or not _positive(h) or not self.left<=x<self.left+self.width
                or not self.top<=y<self.top+self.height):
            raise ValueError('outside active client rectangle')
        return (x-self.left)*w/self.width,(y-self.top)*h/self.height


def hud_marker_ui(point,stage):
    """The label offset is in logical UI units, not physical screen pixels."""
    w,h=stage.get('width'),stage.get('height')
    x,y=point
    if not _positive(w) or not _positive(h) or not 0<=x<w or not 25<=y<h:
        raise ValueError('marker outside HUD')
    return x,y-25


def hud_marker_point(point,stage,rect):
    return rect.client_point(hud_marker_ui(point,stage),(stage['width'],stage['height']))


def image_content_rect(image):
    """Detect paired, full-span dark bands only. This is screenshot evidence, not camera calibration."""
    w,h=image.size
    full=ClientRect(0,0,w,h)
    vertical=w*9<h*16
    extent=h if vertical else w
    expected=(extent-(w*9/16 if vertical else h*16/9))/2
    if not 8<=expected<=extent*.26:
        return full
    import numpy as np
    depth=int(expected)+5
    def edge(start,reverse):
        area=(0,start,w,start+depth) if vertical else (start,0,start+depth,h)
        strip=np.asarray(image.crop(area).convert('RGB'))
        if not vertical:strip=strip.transpose(1,0,2)
        if reverse:strip=strip[::-1]
        lit=np.flatnonzero(strip.max(axis=(1,2))>8)
        if not len(lit):return None
        n=int(lit[0])
        if abs(n-expected)>2 or np.mean(strip[n:n+3].max(axis=2)>16)<.5:return None
        return n
    first=edge(0,False)
    if first is None:return full
    last=edge(extent-depth,True)
    if last is None or abs(first-last)>1:return full
    if vertical:return ClientRect(0,first,w,h-first-last)
    return ClientRect(first,0,w-first-last,h)


def validate_stage_client_mapping(frame,binding,*,require_physical=True,hud_rect=None):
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
    rect=ClientRect(0,0,width,height) if hud_rect is None else hud_rect
    if not isinstance(rect,ClientRect) or rect.box[2]>width or rect.box[3]>height:
        raise ValueError('HUD outside physical client dimensions')
    if not isinstance(frame,dict):raise ValueError('current HUD frame required')
    rows=(frame.get('components') or {}).get('global',{}).get('stage')
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict) or not isinstance(rows[0].get('data'),dict):
        raise ValueError('one current HUD stage required')
    stage=rows[0]['data'];w,h,scale=(stage.get(key) for key in ('width','height','scale'))
    if not all(_positive(value) for value in (w,h,scale)):
        raise ValueError('HUD stage scale differs from observed physical client dimensions')
    unscaled=('widthNotScaled','heightNotScaled')
    explicit=all(key in stage for key in unscaled)
    if hud_rect is not None and not explicit:
        raise ValueError('an offset HUD requires explicit unscaled geometry')
    for key,expected in zip(unscaled,(rect.width,rect.height)):
        if key in stage and (not _positive(stage[key]) or not isclose(stage[key],expected,rel_tol=0.,abs_tol=.01)):
            raise ValueError('HUD unscaled dimensions differ from client binding')
    rounded=False
    for logical,pixels in ((w,rect.width),(h,rect.height)):
        if isclose(logical*scale,pixels,rel_tol=0.,abs_tol=.01):continue
        # Only a nearest integer stage backed by both independent physical
        # dimensions can explain quantization. Never infer a crop from it.
        if explicit and float(logical).is_integer() and abs(logical-pixels/scale)<=.5:
            rounded=True
            continue
        raise ValueError('HUD stage scale differs from observed physical client dimensions')
    return {'state':'verified_stage_client_mapping','client_width_px':width,'client_height_px':height,
        'stage_width_ui':w,'stage_height_ui':h,'ui_to_client_scale':scale,
        'dpi':dpi,'coordinate_space':space,'physical_binding_verified':physical,
        'source_session':frame.get('session'),'battle_serial':frame.get('battle_serial'),'source_frame':frame.get('sequence'),
        'hud_rect_px':rect.box,'scale_x':rect.width/w,'scale_y':rect.height/h,
        'logical_size_rounded':rounded,'render_rect_verified':False,
        'mapping':'client=HUD origin + logical point * per-axis scale, desktop via current ClientToScreen',
        'window_position_is_not_frozen':True,'camera_gain_verified':False}


def viewport_signature(mapping):
    return tuple(mapping[key] for key in ('stage_width_ui','stage_height_ui','ui_to_client_scale',
                                          'client_width_px','client_height_px','dpi','hud_rect_px'))


def projection_stage_matches(stage, mapping):
    """Check the short projection samples against the already validated HUD."""
    if not isinstance(stage,dict) or not isinstance(mapping,dict):
        return False
    expected={'width':mapping['stage_width_ui'],'height':mapping['stage_height_ui'],
              'scale':mapping['ui_to_client_scale']}
    left,top,right,bottom=mapping['hud_rect_px']
    for name,pixels in (('widthNotScaled',right-left),('heightNotScaled',bottom-top)):
        if name in stage:
            expected[name]=pixels
    return all(_positive(stage.get(name)) and isclose(stage[name],value,rel_tol=0.,abs_tol=1e-6)
               for name,value in expected.items())


class ViewportRefresh:
    """At one UI owner, join Windows geometry and two independent HUD frames.

    Only the host may call commit() after rechecking the live client. No
    geometry from a screenshot or late projection is evidence of a new HUD.
    """
    def __init__(self, binding, capture):
        self.identity=(binding.hwnd,binding.pid,binding.executable,binding.coordinate_space)
        self.capture=capture
        self.context=None
        self.active=None
        self.pending=False
        self.generation=0
        self.last_sequence=-1
        self.highest_seen=-1
        self.reset_candidate()

    def reset_candidate(self):
        self.candidate=None
        self.sequence=None
        self.clock=None
        self.ready=False

    def observe(self, frame, binding, *, changed, age):
        if (binding.hwnd,binding.pid,binding.executable,binding.coordinate_space)!=self.identity:
            raise ValueError('viewport owner changed')
        context=(frame.get('session'),frame.get('battle_serial'))
        capture=(frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')
        if (capture!=self.capture or not context[0] or type(context[1]) is not int or context[1]<=0
                or self.context is not None and context!=self.context):
            raise ValueError('viewport capture or battle changed')
        self.context=context
        seq,clock=frame.get('sequence'),frame.get('game_clock')
        if type(seq) is not int or seq<self.highest_seen:
            self.pending=True
            self.reset_candidate()
            return 'hold'
        self.highest_seen=seq
        try:
            key=viewport_signature(validate_stage_client_mapping(frame,binding))
        except ValueError:
            key=None
        if changed or key is None or self.active is not None and key!=self.active:
            self.pending=True
        if not self.pending:
            self.active=key
            if type(seq) is int:self.last_sequence=max(self.last_sequence,seq)
            return 'current'
        if (key is None or type(seq) is not int or seq<=self.last_sequence or
                type(age) not in (int,float) or not 0<=age<=.75 or
                type(clock) not in (int,float) or not isfinite(clock)):
            self.reset_candidate()
            return 'hold'
        if key==self.candidate and seq==self.sequence and clock==self.clock:
            return 'ready' if self.ready else 'hold'
        self.ready=(key==self.candidate and seq==self.sequence+1 and clock>self.clock)
        self.candidate,self.sequence,self.clock=key,seq,clock
        return 'ready' if self.ready else 'hold'

    def commit(self):
        if not self.pending or not self.ready:
            raise RuntimeError('viewport lacks stable observations')
        self.active=self.candidate
        self.last_sequence=self.sequence
        self.generation+=1
        self.pending=False
        self.reset_candidate()
