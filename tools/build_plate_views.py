"""Measure above-water first plates for common HE/SAP selection, offline only.

Emit sampled contact categories and screen backing thickness, never source
models, vertices, textures or an internal mesh. No game I/O in the solver.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
from pathlib import Path
import sys

from numba import njit
import numpy as np
import zstandard as zstd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.build_armor_exposure import (BUILD, METRES, Resources, first_faces,
                                        inflate, materials, parse_armor)
from wows_autopilot.gameparams import decode_parameters

from wows_autopilot.plate_views import STEP, FALL, ORDER, SPACING, PARTS
from wows_autopilot.section_evidence import MATERIAL,NAMES
TARGETS = ('Battleship','Cruiser','AirCarrier')
FOLDER = 'plate-views'
# Client collision material identifiers, build 13699633. See the local
# toolkit-armor/armor_materials.rs reference for the OUTER family. A bare
# exterior belt is distinct from Cas_Belt (56) and Cit_Belt (61).
OUTER = (12,31,76,77,78,79,101,104)
# Turrets and barbettes can stop a hit without dealing direct hull damage.
MODULES = (*range(32,36),*range(37,46),60,*range(73,76),*range(80,84),
           *range(97,101),*range(134,154),*range(174,194),*range(214,234),*range(238,242))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def zones(material,normals):
    """Label real external compartments, never a layer number or silhouette alone."""
    z=np.zeros(len(material),np.uint8)
    side=np.abs(normals[:,0])>=.60
    roof=np.abs(normals[:,1])>=.80
    z[side&np.isin(material,(16,19,20,21,28,56,69,85,86,106,115,118,119,122,198,200))]=1
    z[side&np.isin(material,(2,14,17,22,24,46,48,50,123,126,203,210))]=2
    z[side&np.isin(material,(3,15,18,23,25,91,93,95,127,130,205,211))]=3
    z[roof&np.isin(material,(57,87,103,116,120,158,160,166,199,201,235,236))]=4
    z[roof&np.isin(material,(49,71,124,155,163,168,202))]=5
    z[roof&np.isin(material,(72,94,128,157,165,170,204))]=6
    z[side&np.isin(material,(61,67,70,111,197,212))]=7
    z[np.isin(material,(89,90,107,108,131,132,133,206,207))]=8
    groups=np.asarray([MATERIAL.get(i,0) for i in range(256)],np.uint8)
    return z|(groups[material]<<4)


@njit(nogil=True, cache=True)
def survey(hits,pixels):
    """Report the typical visible plate for each part, not added hit area.

    Pick the most represented thickness (prefer thicker on ties) and
    median incidence on that same plate. A solitary boundary pixel cannot
    stand in for a hull section. Incidence is from its actual local normal.
    """
    counts=np.zeros((8,64),np.int32)
    contact=np.zeros((8,2),np.uint8)
    angles=np.zeros((8,91),np.int32)
    for y in range(hits.shape[0]):
        for x in range(hits.shape[1]):
            part=hits[y,x]
            if part and pixels[y,x]&63:
                counts[part-1,pixels[y,x]&63]+=1
    for part in range(8):
        n=1
        for k in range(1,64):
            if counts[part,k]>=max(n,2):
                contact[part,0]=k
                n=counts[part,k]
    for y in range(hits.shape[0]):
        for x in range(hits.shape[1]):
            part=hits[y,x]
            if part and contact[part-1,0] and (pixels[y,x]&63)==contact[part-1,0]:
                angles[part-1,(pixels[y,x]>>6)&127]+=1
    for k in range(8):
        if contact[k,0]:
            mid=counts[k,contact[k,0]]//2
            for a in range(91):
                mid-=angles[k,a]
                if mid<0:
                    contact[k,1]=a
                    break
    return contact


def face_anchors(hits,pixels,depth,summary,values,side,dx,dy,length):
    """Interior references on the measured facing shell of each compartment."""
    nx,ny=depth.shape[1]//2,depth.shape[0]//2
    sign=1. if side==90 else -1.
    scale=15./METRES
    result={}
    for label,reference in ((1,0.),(2,.36),(3,-.36),(7,0.)):
        code=int(summary[label-1,0])
        if not code:continue
        band=(hits==label)&((pixels&63)==code)&(depth>0)
        rows,cols=np.nonzero(band)
        if not len(rows):continue
        # Pick a well-supported strip close to the named point, then
        # take its actual face. Do not average through an icebreaker.
        centred=np.pad(band.astype('i4'),((1,1),(2,2)))
        support=sum(centred[rows+i,cols+j] for i in range(3) for j in range(5))
        z=-sign*(cols-nx)*dx
        proximity=np.abs(z-reference*length)/max(1.,.07*length)
        middle=np.abs(rows-np.median(rows))/max(1.,np.ptp(rows))
        score=support/15.-proximity**2-.30*middle
        winner=int(np.argmax(score))
        i,j=rows[winner],cols[winner]
        result[PARTS[label-1]]=[round(v*scale,4) for v in (
            sign*depth[i,j],(i-ny)*dy,z[winner])]+[float(values[code])]
    return result


def rasterize(tri, mm, keys, freeboard, length):
    normals, codes, values = materials(tri,mm,keys)
    values = np.asarray(values)
    material=keys & 255
    outer=np.isin(material,OUTER) & (codes!=0)
    codes[outer]=(7<<13)|(codes[outer]&63)
    codes[np.isin(material,MODULES)]=0
    part_ids=zones(material,normals)
    facts=np.zeros((len(ORDER),len(FALL),len(PARTS),2),np.uint8)
    xlim=np.linalg.norm(tri[:,:,[0,2]],axis=2).max()
    ylim=np.linalg.norm(tri,axis=2).max()
    shapes, plates, incidence, liners = [], [], [], []
    anchors={}
    compartments=[]
    for h,(fall,(dx,dy)) in enumerate(zip(FALL,SPACING)):
        nx=math.ceil(xlim/dx)+2
        ny=math.ceil(ylim/dy)+2
        for index in ORDER:
            bearing=index*STEP
            rear=np.zeros((2*ny+1,2*nx+1),np.uint16)
            hits=np.zeros_like(rear,dtype=np.uint8)
            record=fall==0 and bearing in (90,270)
            depth=np.empty(rear.shape) if record else None
            pixels=first_faces(tri,normals,codes,bearing,fall,1.,nx,ny,dx,dy,rear,part_ids,hits,freeboard,length,depth)
            labels=hits&15
            facts[index,h]=survey(labels,pixels)
            if record:
                anchors[str(bearing)]=face_anchors(labels,pixels,depth,facts[index,h],values,bearing,dx,dy,length)
            # Zero-thickness, unknown and ambiguous contacts all carry zero
            # exposure credit. Do not trace through them to a thinner plate.
            ids=(pixels & 63).astype(np.uint8)
            ys,xs=np.nonzero(ids)
            if not len(xs):
                raise ValueError('empty projection')
            x0,y0=xs.min(),ys.min()
            window=np.s_[y0:ys.max()+1,x0:xs.max()+1]
            cropped=ids[window]
            shapes.append((x0-nx,y0-ny,cropped.shape[1],cropped.shape[0]))
            angles=((pixels[window]>>6)&127).astype(np.uint8)
            # Retain whole degrees for every possible SAP ricochet band.
            # Smaller angles and plates thicker than any SAP in this build
            # have identical decisions. HE does not use incidence at all.
            angles[(angles<45)|(cropped==0)|(values[cropped]>120.)]=0
            surface=pixels[window]>>13
            screen=(surface==7)&(cropped>0)
            # High bits mark protection and roughly horizontal faces. Keep the
            # next thickness as an audit feature only, never as a second roll.
            marks=cropped|(screen.astype(np.uint8)<<6)|((surface==5).astype(np.uint8)<<7)
            backing=np.where(screen,rear[window]&63,0).astype(np.uint8)
            stride=-1 if bearing>180 else 1
            plates.append(marks[:,::stride].tobytes())
            incidence.append(angles[:,::stride].tobytes())
            liners.append(backing[:,::stride].tobytes())
            compartments.append((hits[window][:,::stride]>>4).tobytes())
    data=np.asarray(shapes,dtype='<i2').tobytes()+b''.join(plates)+b''.join(incidence)+b''.join(liners)+b''.join(compartments)
    return values, data, facts.tobytes(), anchors


def compile_hull(geometry, armor, body_length, freeboard, fingerprint):
    faces=[t for g in parse_armor(geometry,armor) for t in g['triangles']]
    if not faces:
        raise ValueError('no plates')
    tri=np.array([t['vertices'] for t in faces],dtype=float)*METRES
    mm=np.array([t['thickness_mm'] or 0. for t in faces],dtype='<f8')
    keys=np.array([t['material_key'] for t in faces])
    # Model units have twice the visual length on the map. Avoid using
    # beam here: flight decks often project well outside the waterline.
    actual=np.ptp(tri[mm>0,:,2])*15./METRES if np.any(mm>0) else 0.
    if not (.80*body_length <= actual <= 1.2*body_length and np.isfinite(tri).all()
            and np.abs(tri).max()<800. and np.isfinite(mm).all()):
        raise ValueError('hull scale mismatch')
    lut,raw,panels,anchors=rasterize(tri,mm,keys,freeboard*METRES/15.,body_length*METRES/15.)
    packed=zstd.ZstdCompressor(level=12).compress(raw)
    return dict(geometry=fingerprint,anchors=anchors,mm=lut.tolist(),sha256=sha(packed),size=len(packed),
                raw_size=len(raw)),packed,panels


def sources(game):
    blobs=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes()
    key=sha(blobs)
    facts=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())
    sections=json.loads((ROOT/'assets/fleet/fire-sections.json').read_bytes())
    if any(v['build']!=BUILD or v['source_sha256']!=key for v in (facts,sections)):
        raise ValueError('wrong build or parameter source')
    db=decode_parameters(blobs)
    index={}
    for idx in sorted((game/'bin'/BUILD/'idx').glob('vehicles*.idx')):
        package=Resources(game,BUILD,idx.stem)
        for name in package.files:
            if '/ship/' in name and name.endswith('.geometry'):
                index.setdefault(name,package)
    if not index:
        raise ValueError('no installed vehicle archives')
    return db,facts['ships'],sections,index,key


def build(game,out,workers=4):
    db,cat,sections,index,source=sources(game)
    out.mkdir(parents=True,exist_ok=True)
    folder=out/FOLDER
    folder.mkdir(exist_ok=True)
    manifest=dict(schema=6,parts=PARTS,compartments=NAMES,build=BUILD,source_sha256=source,spacing=SPACING,step=STEP,
                  fall=FALL,minimum_ricochet=45,maximum_sap_mm=120,ships={},planes={},missing={})
    missing=manifest['missing']
    blobs={}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pid,s in sorted(cat.items()):
            if s['kind'] not in TARGETS:
                continue
            ship=db[s['name']]
            variants={}
            for h in s['hull_variants']:
                body=getattr(ship,h['component'])
                fn=body.model.removesuffix('.model')+'.geometry'
                if fn not in index:
                    missing[pid]='missing_resource'
                    break
                geometry=inflate(index[fn].read(fn))
                digest=sha(geometry)
                if digest!=sections['ships'].get(pid,digest):
                    raise ValueError('unexpected geometry for '+pid)
                # Shared geometry may have different plating on a variant.
                ident=sha(bytes.fromhex(digest)+json.dumps([body.deckHeight,body.size[0],sorted(body.armor.items())]).encode('ascii'))
                if ident not in blobs:
                    blobs[ident]=pool.submit(compile_hull,geometry,body.armor,body.size[0],body.deckHeight,digest)
                variants[h['component']]=ident
            if variants and pid not in missing:
                manifest['ships'][pid]=dict(kind=s['kind'],variants=variants)
        views=manifest['planes']
        sections=[]
        for prefix in '0123456789abcdef':
            with (folder/(prefix+'.bin')).open('wb')as stream:
                for ident in sorted(i for i in blobs if i.startswith(prefix)):
                    try:
                        meta,packed,panels=blobs[ident].result()
                    except ValueError as exc:
                        for pid,entry in list(manifest['ships'].items()):
                            if ident in entry['variants'].values():
                                missing[pid]=str(exc)
                                del manifest['ships'][pid]
                        continue
                    views[ident]=dict(meta,offset=stream.tell(),section=len(sections))
                    sections.append(panels)
                    stream.write(packed)
            print(prefix,len(views),'hulls',sum(m['size']for m in views.values()),flush=True)
    print('ships',Counter(x['kind'] for x in manifest['ships'].values()),'excluded',Counter(missing.values()))
    if len(manifest['ships'])<750:
        raise ValueError('unexpected contact coverage')
    packed=zstd.ZstdCompressor(level=15).compress(b''.join(sections))
    manifest['panel_sha256']=sha(packed)
    (folder/'panels.bin').write_bytes(packed)
    (out/'plate-views.json').write_bytes((json.dumps(manifest,allow_nan=False,
                    sort_keys=True,separators=(',',':'))+'\n').encode('ascii'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'assets/fleet')
    parser.add_argument('--workers',type=int,default=4)
    args=parser.parse_args()
    build(args.game,args.output,args.workers)
