"""Read-only visual checks for the ResultsScreen layout observed on build 13699633."""
from .viewport_contract import ClientRect, validate_stage_client_mapping


def _layout(snapshot,binding):
    if not snapshot or snapshot.get('in_battle') is not False or not snapshot.get('changes'):
        return None
    fields=snapshot['changes'][-1]['fields']
    stage=fields.get('stage') or {}
    if stage.get('state')!='observed' or stage.get('count')!=1 or len(stage.get('rows') or [])!=1:
        return None
    raw=stage['rows'][0]
    try:
        return validate_stage_client_mapping({'components':{'global':{'stage':[{'data':raw}]}}},binding)
    except ValueError:
        return None


def button_regions(snapshot,binding):
    """Only reuse the two measured regions with the matching full-client UI."""
    m=_layout(snapshot,binding)
    if not m:return None
    if (m['stage_width_ui'],m['stage_height_ui'],m['ui_to_client_scale'])!=(1920,1080,1):
        return None
    return ClientRect(1464,944,236,94),ClientRect(840,944,240,94)


def scan_results(grab,engine,snapshot,binding):
    """On other displays locate the physical button before OCR of two small tiles.

    Layout hypotheses restrict the search only. A hypothesis alone cannot supply
    a point to press. Require exactly one matching component and both labels.
    """
    native=button_regions(snapshot,binding)
    if native:return scan_buttons(grab,engine,native)
    m=_layout(snapshot,binding)
    if not m:return []
    import cv2
    import numpy as np
    from PIL import Image
    w,h=binding.width,binding.height
    fit=min(w/1920,h/1080)
    scales={s for s in (fit,m['ui_to_client_scale']) if 1/3<=s<=min(6,w/480,h/260)}
    if not scales:return []
    # On build 13699633 the button size stays fixed in UI units, while
    # its row moves with the results panel. Measure the component separately.
    depth=min(h//3,max(round(136*max(scales)),round(.15*h)))
    strip=ClientRect(w//2,h-depth,w-w//2,depth)
    tile=grab(strip)
    if tile.size!=(strip.width,strip.height):return []
    mask=cv2.inRange(np.asarray(tile.convert('RGB')),(140,35,0),(245,115,50))
    matches=[]
    for x,y,bw,bh,area in cv2.connectedComponentsWithStats(mask)[2][1:].tolist():
        if bw<44 or bh<9 or area<.60*bw*bh:continue
        cx,cy=strip.left+x+bw/2,strip.top+y+bh/2
        for s in sorted(scales,key=lambda s:abs(bw/s-146)):
            if not (138<=bw/s<=154 and 27<=bh/s<=35):continue
            fixed=abs((h-cy)/s-80)<=6 and min(abs(cx-a) for a in (w/2+622*s,w-338*s))<=6*s
            panel=(s==m['ui_to_client_scale'] and
                   abs(cx-.767*w-108*s)<=6*s and abs(cy-.85*h-82*s)<=6*s)
            if not (fixed or panel) or cx-w/2<240*s:continue
            matches.append((cx,cy,s))
            break
    if len(matches)!=1:return []
    cx,cy,s=matches[0]
    # The reference points are bottom-anchored. Crop locally, undo the
    # uniform scale for recognition, then map the recognized point back.
    reference=(ClientRect(1464,944,236,94),ClientRect(840,944,240,94))
    physical=[]
    for center,rect in zip((cx,w/2),reference):
        left,top=round(center-rect.width*s/2),round(cy-56*s)
        width,height=round(rect.width*s),round(rect.height*s)
        # At 720p the last 13 pixels of context are below the desktop.
        # Never capture outside the client or accept a cropped control.
        if left<0 or top<0 or left+width>w or cy+18*s>h:return []
        physical.append((ClientRect(left,top,width,min(height,h-top)),height))
    def normalized(rect):
        region,full_height=physical[reference.index(rect)]
        crop=grab(region)
        if crop.size!=(region.width,region.height):return None
        if full_height>region.height:
            from PIL import ImageOps
            crop=ImageOps.expand(crop,border=(0,0,0,full_height-region.height))
        if crop.size==(rect.width,rect.height):return crop
        return crop.resize((rect.width,rect.height),Image.Resampling.LANCZOS)
    checked=scan_buttons(normalized,engine,reference)
    if not checked:return []
    label,(u,v)=checked[0]
    origin=reference[0]
    region,full_height=physical[0]
    point=(region.left+round((u-origin.left)*region.width/origin.width),
           region.top+round((v-origin.top)*full_height/origin.height))
    if not (0<=point[0]<w and 0<=point[1]<h):return []
    return [(label,point)]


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
        if tile is None or tile.size!=(rect.width,rect.height):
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
