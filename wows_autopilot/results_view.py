"""Read-only visual checks for the ResultsScreen layout observed on build 13699633."""
from .client_data import profile as client_profile
from .viewport_contract import ClientRect, validate_stage_client_mapping


# 13699633 SmallModalWindow uses $EyeLevelVAligned in logical stage units.
# Both exit dialogs share the anchor, never the button eligibility rules.
_MEASURED_MODAL_CLIENTS = frozenset({
    (1280,720), (1280,960), (1320,880), (1366,768), (1440,900),
    (1536,864), (1600,900), (1920,1080),
})


def _exit_tile_top(stage_height, scale_y):
    # Anchor 360 at 720, 900 at 2160. At 1080 the reference tile starts
    # 135 UI units above the anchor (495 - 135 = 360). Do not extrapolate
    # the client style beyond its endpoints; retain the old scan there.
    if 720 <= stage_height <= 2160:
        anchor = 360 + (stage_height - 720) * 3 / 8
        return round((anchor - 135) * scale_y)
    return round((stage_height / 2 - 180) * scale_y)


def _layout(snapshot,binding,*,in_battle=False):
    if not snapshot or snapshot.get('in_battle') is not in_battle or not snapshot.get('changes'):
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


def _measured_stage(snapshot,binding,*,in_battle=False):
    """Use recorded logical anchors only under an exact physical mapping."""
    m=_layout(snapshot,binding,in_battle=in_battle)
    if not m or m['logical_size_rounded']:return None
    scale=m['ui_to_client_scale']
    if scale!=1:
        # 2400x1350 / 120 DPI retained the measured 1920x1080 stage.
        # A DPI value alone cannot determine the actual game UI scale.
        raw=snapshot['changes'][-1]['fields']['stage']['rows'][0]
        if (not 1<scale<=2 or abs(binding.dpi/96-scale)>1e-6 or
                (raw.get('widthNotScaled'),raw.get('heightNotScaled'))!=(binding.width,binding.height)):
            return None
    return m


def _exit_shape(grab,snapshot,binding):
    """Shared candidate detection. An orange shape alone does not identify the action."""
    if not snapshot or snapshot.get('in_battle') is not True or not snapshot.get('changes'):
        return []
    fields=snapshot['changes'][-1].get('fields') or {}
    manager=fields.get('windowManager') or {}
    rows=manager.get('rows') or []
    if (manager.get('state')!='observed' or manager.get('count')!=1 or len(rows)!=1
            or (rows[0].get('windows') or {}).get('top')!='ConfirmExitBattleModalWindow'):
        return []
    w,h=binding.width,binding.height
    layout=_layout(snapshot,binding,in_battle=True)
    if layout:
        sx,sy=layout['scale_x'],layout['scale_y']
    elif ('stage' not in fields and (w,h)==(1920,1080)
          and binding.coordinate_space=='physical_client_pixels' and binding.dpi==96):
        # The original 13699633 probe omitted stage from spectator snapshots.
        sx=sy=1.
    else:
        return []
    left=round(w/2+40*sx)
    top=_exit_tile_top(layout['stage_height_ui'] if layout else h,sy)
    width,height=round(240*sx),round(360*sy)
    if min(left,top)<0 or min(width,height)<1 or left+width>w or top+height>h:return []
    rect=ClientRect(left,top,width,height)
    tile=grab(rect)
    if tile is None or tile.size!=(width,height):return []
    import cv2
    import numpy as np
    from PIL import Image
    if tile.size!=(240,360):tile=tile.resize((240,360),Image.Resampling.LANCZOS)
    img=np.asarray(tile.convert('RGB'))[:,:,::-1].copy()
    mask=cv2.inRange(img,(0,35,140),(50,115,245))
    candidates=[box for box in cv2.connectedComponentsWithStats(mask)[2][1:].tolist() if box[4]>200]
    if len(candidates)!=1:return []
    x,y,bw,bh,area=candidates[0]
    cx,cy=x+bw/2,y+bh/2
    if not (124<=bw<=134 and 27<=bh<=35 and .60*bw*bh<=area<=bw*bh
            and abs(cx-112.5)<=6 and abs(cy-183.5)<=10):return []
    return rect,img,candidates[0]


def measure_solo_exit(grab,snapshot,binding,*,now,build,full_row=False):
    """Observed modal on 13699633. Only a sunk, non-respawning solo ship."""
    from .continuation import review_terminal
    from .port_observation import inspect_continuation
    # A verified full row does not need a resolution whitelist or equality
    # between Windows DPI and UI scale. The single-tile fallback still does.
    m=(_layout(snapshot,binding,in_battle=True) if full_row else
       _measured_stage(snapshot,binding,in_battle=True))
    if not m or (not full_row and ((m['stage_width_ui'],m['stage_height_ui']) not in _MEASURED_MODAL_CLIENTS
            or m['ui_to_client_scale']==1 and binding.dpi!=96)):
        return None
    fields=snapshot['changes'][-1]['fields']
    if fields.get('preBattle')!='empty' or fields.get('ended') is not False:
        return None
    view=inspect_continuation(snapshot,session=snapshot.get('session'),now=now,build=build)
    if view.get('phase')!='sunk' or not review_terminal(
            (snapshot,view),serial=snapshot.get('battle_serial'),now=now,build=build):
        return None
    if full_row or m['ui_to_client_scale']!=1:
        # Require the complete three-button row on scaled displays, in
        # addition to the stricter requeue authorization above.
        return _spectator_button(grab,binding,m,again=True)
    measured=_exit_shape(grab,snapshot,binding)
    if not measured:return None
    rect,img,(x,y,w,h,area)=measured
    if (abs(x-48)>1 or abs(y-168)>1 or (w,h)!=(129,31) or abs(area-3436)>75):
        return None
    # Yes and No are also 129 units wide. Check the distinct accent fill,
    # position and title footprint in the modal before returning any point.
    import cv2
    ink=cv2.inRange(img[y+3:y+h-3,x+7:x+w-7],(160,185,185),(255,255,255))
    a,b,tw,th=cv2.boundingRect(ink)
    if (abs(a-21)>2 or abs(b-5)>1 or abs(tw-64)>2 or abs(th-13)>1
            or not 270<=cv2.countNonZero(ink)<=350):
        return None
    return rect.client_point((x+7+a+tw/2,y+3+b+th/2),(240,360))


def measure_spectator_return(grab, snapshot, binding, *, now, build):
    """Find btn_ok on a verified sunk spectator dialog, never on a generic modal.

    13699633 markup.xml: ConfirmExitBattleContent contains ModalWindowOkCancel
    (btn_ok then btn_cancel) and optionally btn_again_to_battle. Each control
    is 129 UI units wide with a 24-unit gap. Confirm the complete row in one
    small image. The header and question are never input targets.
    """
    from .continuation import review_terminal
    from .port_observation import inspect_continuation
    if str(build) != client_profile.build() or not snapshot or snapshot.get('in_battle') is not True:
        return None
    view = inspect_continuation(snapshot, session=snapshot.get('session'), now=now, build=build)
    if view.get('phase') != 'sunk' or not review_terminal(
            (snapshot, view), serial=snapshot.get('battle_serial'), now=now, build=build, returning=True):
        return None
    layout = _layout(snapshot, binding, in_battle=True)
    if not layout:
        return None
    return _spectator_button(grab,binding,layout,again=False)


def _spectator_button(grab,binding,layout,*,again):
    sx, sy = layout['scale_x'], layout['scale_y']
    w, h = binding.width, binding.height
    left = round(w/2 - 236*sx)
    top = _exit_tile_top(layout['stage_height_ui'], sy) + round(152*sy)
    width, height = round(472*sx), round(64*sy)
    if min(left, top) < 0 or min(width, height) < 1 or left+width > w or top+height > h:
        return None
    rect = ClientRect(left, top, width, height)
    tile = grab(rect)
    if tile is None or tile.size != (width, height):
        return None
    from PIL import Image
    import numpy as np
    if tile.size != (472, 64):
        tile = tile.resize((472, 64), Image.Resampling.LANCZOS)
    rgb = np.asarray(tile.convert('RGB'), dtype=np.int16)
    red, green, blue = rgb.transpose(2, 0, 1)
    neutral = ((red >= 20) & (red <= 115) & (green >= 76) & (green <= 211)
               & (blue >= 75) & (blue <= 211) & (green-red >= 22) & (abs(green-blue) < 37))
    accent = (red >= 140) & (green >= 35) & (green <= 115) & (blue <= 50)
    ink = (red >= 170) & (green >= 185) & (blue >= 160)

    def button(cx, again=False):
        fill = accent if again else neutral
        # Check the border gaps as well as the fill, so a panel or two
        # joined controls cannot pass for separate buttons.
        if (fill[21:42, cx-58:cx+58].mean() < .69
                or fill[21:42, cx-74:cx-69].mean() > .15
                or fill[21:42, cx+69:cx+74].mean() > .15
                or fill[4:9, cx-55:cx+55].mean() > .15
                or fill[54:59, cx-55:cx+55].mean() > .15):
            return False
        yy, xx = np.nonzero(ink[19:44, cx-56:cx+56])
        if not len(xx):
            return False
        tw, th = int(xx.max()-xx.min()+1), int(yy.max()-yy.min()+1)
        if again:
            # The accent caption is optically left-aligned. On the observed
            # 129x31 button its ink begins at x+28 and spans 64 pixels, as
            # in measure_solo_exit. Only the two neutral labels are centred.
            return (abs(int(xx.min())-19) <= 2 and abs(int(yy.min())-5) <= 2
                    and abs(tw-64) <= 2 and abs(th-13) <= 2 and 270 <= len(xx) <= 350)
        centred = abs((xx.max()+xx.min())/2-56) <= 4 and abs((yy.max()+yy.min())/2-12) <= 4
        return centred and 10 <= tw <= 19 and 10 <= th <= 19 and 40 <= len(xx) <= 151

    candidates = []
    if button(83) and button(236) and button(389, again=True):
        candidates.append(389 if again else 83)
    if (not again and button(159) and button(312) and accent.sum() < 80
            and neutral[21:42, :65].mean() < .05 and neutral[21:42, -65:].mean() < .05):
        candidates.append(159)
    if len(candidates) != 1:
        return None
    return rect.client_point((candidates[0], 31), (472, 64))


def scan_exit_again(grab,engine,snapshot,binding):
    """Inspect the spectator modal's accent button, never its Yes/No pair."""
    measured=_exit_shape(grab,snapshot,binding)
    if not measured:return []
    rect,img,(x,y,bw,bh,area)=measured
    cx,cy=x+bw/2,y+bh/2
    from .vision import character_mean_score
    labels=[]
    for quad,text,score in engine(img)[0] or ():
        if ''.join(text.split()).rstrip('!！') not in ('继续战斗','再次战斗'):continue
        if character_mean_score(text,score)<.90:return []
        u,v=(sum(point[i] for point in quad)/4 for i in (0,1))
        if not (abs(u-cx)<=bw*.2 and abs(v-cy)<=bh*.25):return []
        labels.append(('继续战斗',rect.client_point((u,v),(240,360))))
    return labels if len(labels)==1 else []


def button_regions(snapshot,binding):
    """Only reuse the two measured regions with the matching full-client UI."""
    m=_layout(snapshot,binding)
    if not m:return None
    if (m['stage_width_ui'],m['stage_height_ui'],m['ui_to_client_scale'])!=(1920,1080,1):
        return None
    return ClientRect(1464,944,236,94),ClientRect(840,944,240,94)


# Build 13699633, 100% UI. Centres of search tiles only. The two controls
# keep their pixel sizes while their row and column anchors move independently.
_SOLO_RESULT_REGIONS = {
    (1280,720):(1091,694), (1280,960):(1091,898), (1320,880):(1121,830),
    (1366,768):(1157,735), (1440,900):(1212,847), (1536,864):(1287,817),
    (1600,900):(1336,847), (1920,1080):(1582,1000),
}


def measure_solo_result(grab,snapshot,binding,*,now,build,return_control=False):
    """Only measured solo ResultsScreen layouts. Never applies to the exit modal."""
    from .continuation import review_results
    from .port_observation import inspect_continuation, verified_routes
    m=_measured_stage(snapshot,binding)
    if not m:return None
    center=_SOLO_RESULT_REGIONS.get((m['stage_width_ui'],m['stage_height_ui']))
    if (not center or not verified_routes(snapshot,port=False)
            or snapshot['changes'][-1]['fields'].get('division')!='empty'):
        return None
    view=inspect_continuation(snapshot,session=snapshot.get('session'),now=now,build=build)
    if not review_results((snapshot,view),serial=snapshot.get('battle_serial'),now=now,build=build,returning=return_control):
        return None
    import cv2
    import numpy as np
    cx,cy=center
    # At 720p/768p the last pixels of the background are off screen.
    # Keep the full controls and their inner checks at native resolution.
    top=cy-35
    height=min(70,int(m['stage_height_ui'])-top)
    if top<0 or height<54:return None
    sx,sy=m['scale_x'],m['scale_y']
    point=None
    for again,x in ((True,cx),(False,int(m['stage_width_ui'])//2)):
        left=round((x-110)*sx)
        y0=round(top*sy)
        rect=ClientRect(left,y0,round((x+110)*sx)-left,round((top+height)*sy)-y0)
        if rect.box[2]>binding.width or rect.box[3]>binding.height:return None
        tile=grab(rect)
        if tile is None or tile.size!=(rect.width,rect.height):return None
        if tile.size!=(220,height):
            from PIL import Image
            tile=tile.resize((220,height),Image.Resampling.LANCZOS)
        rgb=np.asarray(tile.convert('RGB'))
        mask=cv2.inRange(rgb,(140,35,0),(245,115,50))
        boxes=[b for b in cv2.connectedComponentsWithStats(mask)[2][1:].tolist() if b[4]>=200]
        if again:
            if len(boxes)!=1:return None
            left,y,w,h,area=boxes[0]
            if (abs(left-37)>2 or abs(y-20)>2 or abs(w-146)>1 or abs(h-31)>1
                    or not .78<=area/(w*h)<=.94):
                return None
            point=rect.client_point((left+w/2,y+h/2),tile.size)
        else:
            if boxes:return None
            if return_control:point=rect.client_point((110,35),tile.size)
            # Independent 168-unit return control on the same horizontal row.
            profile=np.mean(rgb[21:49],axis=0)
            edges=np.abs(np.diff(profile,axis=0)).mean(axis=1)
            if min(edges[24:28].max(),edges[191:195].max())<16:return None
        ink=cv2.inRange(rgb[23:47,55:165],(185,185,160),(255,255,255))
        ix,iy,iw,ih=cv2.boundingRect(ink)
        if (abs(ix-(18 if again else 26))>3 or abs(iy-5)>2 or abs(iw-(64 if again else 57))>3
                or abs(ih-13)>2 or not 235<=cv2.countNonZero(ink)<=370):
            return None
    return point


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
