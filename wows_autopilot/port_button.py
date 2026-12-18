"""Read-only dock header measurements for build 13699633. No click authority."""
from .port_observation import chooser_hidden, inspect_port, verified_routes
from .viewport_contract import ClientRect, validate_stage_client_mapping


def header_region(sample,binding,*,now,build,duty_mode=1):
    """Require both ship sources and the complete, active dock route."""
    if not isinstance(sample,dict):
        return None
    row=inspect_port(sample,session=sample.get('session'),now=now,build=build,duty_mode=duty_mode)
    if (row['phase']!='port_candidate' or 'active_ship' not in row
            or not verified_routes(sample,port=True)):
        return None
    fields=sample['changes'][-1]['fields']
    stage=fields.get('stage')
    if (not isinstance(stage,dict) or stage.get('state')!='observed' or stage.get('count')!=1
            or not isinstance(stage.get('rows'),list) or len(stage['rows'])!=1):
        return None
    try:
        mapping=validate_stage_client_mapping(
            {'components':{'global':{'stage':[{'data':stage['rows'][0]}]}}},binding)
    except ValueError:
        return None
    sx,sy=mapping['scale_x'],mapping['scale_y']
    w,h=round(240*sx),round(72*sy)
    if not (120<=w<=1440 and 36<=h<=432 and w<=binding.width and h<=binding.height):
        return None
    return ClientRect((binding.width-w)//2,0,w,h)


def solo_dock(sample):
    """DefaultDock can replace StartBattleButtonBig with a group-ready control."""
    if type(sample.get('battle_serial')) is not int or sample['battle_serial']<0 or not verified_routes(sample,port=True):
        return False
    fields=sample['changes'][-1]['fields']
    flags=fields['port_routes']['flags']
    return flags.get('main') is True and chooser_hidden(flags) and fields.get('division')=='empty'


def measure_header(tile,rect):
    """A layout hypothesis only. A similar looking button can mean Ready."""
    if tile is None or tile.size!=(rect.width,rect.height):
        return None
    import cv2
    import numpy as np
    from PIL import Image
    if tile.size!=(240,72):
        tile=tile.resize((240,72),Image.Resampling.LANCZOS)
    image=np.asarray(tile.convert('RGB'))
    mask=cv2.inRange(image,(140,35,0),(245,115,50))
    components=[box for box in cv2.connectedComponentsWithStats(mask)[2][1:].tolist() if box[4]>300]
    if len(components)!=1:return None
    x,y,w,h,area=components[0]
    cx,cy=x+w/2,y+h/2
    if (abs(w-149)>3 or abs(h-47)>3 or abs(cx-120)>3 or abs(cy-30)>3
            or not .66<=area/(w*h)<=.98):
        return None
    ink=cv2.inRange(image[y:y+h,x:x+w],(195,175,150),(255,255,255))
    u,v,tw,th=cv2.boundingRect(ink)
    if (not .05<=cv2.countNonZero(ink)/(w*h)<=.20 or not .55<=tw/w<=.75 or not .35<=th/h<=.65
            or abs(u+tw/2-w/2)>4 or abs(v+th/2-h/2)>4):
        return None
    return dict(center_px=rect.client_point((cx,cy),(240,72)),box_ui=(x,y,w,h))
