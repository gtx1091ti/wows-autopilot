"""Read-only visual checks for the ResultsScreen layout observed on build 13699633."""
from .viewport_contract import ClientRect, validate_stage_client_mapping


def button_regions(snapshot,binding):
    """Only reuse the two measured regions with the matching full-client UI."""
    if not snapshot or snapshot.get('in_battle') is not False:
        return None
    fields=snapshot['changes'][-1]['fields']
    stage=fields.get('stage') or {}
    if stage.get('state')!='observed' or stage.get('count')!=1 or len(stage.get('rows') or [])!=1:
        return None
    raw=stage['rows'][0]
    try:
        m=validate_stage_client_mapping({'components':{'global':{'stage':[{'data':raw}]}}},binding)
    except ValueError:
        return None
    if (m['stage_width_ui'],m['stage_height_ui'],m['ui_to_client_scale'])!=(1920,1080,1):
        return None
    return ClientRect(1464,944,236,94),ClientRect(840,944,240,94)


def check_pair(labels,buttons,regions):
    """Require one unambiguous label inside the enabled control and a separate return label."""
    again,back=regions
    if len(buttons)!=1:
        return []
    x,y,w,h,area=buttons[0]
    if not (0<=x<=again.width-w and 0<=y<=again.height-h and
            138<=w<=154 and 27<=h<=35 and .60*w*h<=area<=w*h):
        return []
    cx=again.left+x+w/2
    cy=again.top+y+h/2
    if abs(cx-1582)>6 or abs(cy-1000)>6:
        return []
    controls=[(t.rstrip('!！'),p) for t,p in labels if t.rstrip('!！') in
              ('继续战斗','再次战斗','返回港口','回到港口')]
    if len(controls)!=2:
        return []
    hits=[p for text,p in controls if text in ('继续战斗','再次战斗')]
    returns=[p for text,p in controls if text in ('返回港口','回到港口')]
    if len(hits)!=1 or len(returns)!=1:
        return []
    u,v=hits[0]
    if abs(u-cx)>w*.2 or abs(v-cy)>h*.25:
        return []
    a,b=returns[0]
    if not (back.left<=a<back.box[2] and back.top<=b<back.box[3] and
            abs(a-960)<=20 and abs(b-cy)<=8):
        return []
    return [('继续战斗',hits[0])]


def scan_buttons(grab,engine,regions):
    """Process only small crops. Return no candidate if either region is unreadable."""
    import cv2
    import numpy as np
    from .vision import character_mean_score
    labels=[]
    buttons=[]
    for i,rect in enumerate(regions):
        tile=grab(rect)
        if tile.size!=(rect.width,rect.height):
            return []
        img=np.asarray(tile.convert('RGB'))[:,:,::-1].copy()
        if i==0:
            mask=cv2.inRange(img,(0,35,140),(50,115,245))
            buttons=[b for b in cv2.connectedComponentsWithStats(mask)[2][1:].tolist() if b[4]>200]
        lines,_=engine(img)
        for quad,text,score in lines or ():
            if character_mean_score(text,score)<.90:
                continue
            pt=tuple(sum(p[j] for p in quad)/4 for j in (0,1))
            if 0<=pt[0]<rect.width and 0<=pt[1]<rect.height:
                labels.append((''.join(text.split()),rect.client_point(pt,tile.size)))
    return check_pair(labels,buttons,regions)
