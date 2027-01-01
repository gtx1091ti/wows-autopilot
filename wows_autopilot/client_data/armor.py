"""Content-addressed, persistent plate measurements."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
from time import perf_counter

from tools.build_plate_views import compile_hull
from wows_autopilot import plate_views as atlas
from wows_autopilot.section_evidence import NAMES
from .catalogue import digest, encoded


# Reusing a geometry measurement also requires an unchanged material interpretation.
RECIPE = digest(encoded(['first-contact-v6', atlas.PARTS, NAMES, atlas.FALL, atlas.SPACING, atlas.STEP]))


def fingerprint(recipe):
    return digest(encoded([RECIPE, recipe['key']]))


def compile_shape(client, spec):
    blob = client.geometry(spec['file'])
    if digest(blob) != spec['geometry']:
        raise ValueError('local geometry changed since catalogue import')
    inputs = json.dumps([spec['deck'],spec['length'],spec['armor']]).encode('ascii')
    if digest(bytes.fromhex(spec['geometry']) + inputs) != spec['key']:
        raise ValueError('armor metadata changed')
    meta, block, panels = compile_hull(blob,dict(spec['armor']),spec['length'],
                                       spec['deck'],spec['geometry'])
    return dict(meta, panel_sha256=digest(panels), key=spec['key']), block, panels


def valid(data, spec):
    if data is None:
        return False
    try:
        record, block, panels = data
        meta = json.loads(record)
        return (meta['geometry'] == spec['geometry'] and spec['key'] == meta['key']
                and digest(block) == meta['sha256'] and len(block) == meta['size']
                and len(panels) == atlas.N*len(atlas.PARTS)*2
                and digest(panels) == meta['panel_sha256'])
    except (TypeError, KeyError, ValueError):
        return False


def recipes(rows):
    return {m['key']:m for row in rows.values() for m in row.get('recipes',{}).values()}


def block_for(db, spec):
    return db.execute('SELECT meta,block,panels FROM armor WHERE fingerprint=?',
                      (fingerprint(spec),)).fetchone()


def prepare(catalogue, client, rows, *, workers=2, cancelled=lambda:False):
    # The same ship often has an alternate hull or an alias. Compile a
    # physical shape only once. All database writes share a single owner.
    start=perf_counter()
    stats=Counter()
    pending=[]
    requested=recipes(rows)
    with closing(catalogue.connect()) as db:
        for spec in requested.values():
            row=block_for(db,spec)
            if valid(row,spec):
                stats['reused']+=1
            else:
                if row is not None:
                    stats['corrupt']+=1
                pending.append(spec)
        if pending and not cancelled():
            # Load the index once before any concurrent read.
            first=pending[0]
            client.geometry(first['file'])
            def work(spec):
                if cancelled():
                    raise InterruptedError('cancelled before plate measurement')
                return compile_shape(client,spec)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                # Bound the number of completed but not-yet-persisted rasters.
                for j in range(0,len(pending),workers*2):
                    batch=pending[j:j+workers*2]
                    for spec, (meta,block,panels) in zip(batch,pool.map(work,batch)):
                        if cancelled():
                            raise InterruptedError('cancelled during plate measurement')
                        data=encoded(meta),block,panels
                        if not valid(data,spec):
                            raise ValueError('invalid plate measurement')
                        with db:
                            db.execute('INSERT OR REPLACE INTO armor VALUES(?,?,?,?)',
                                       (fingerprint(spec), *data))
                        stats['built']+=1
        if cancelled():
            raise InterruptedError('cancelled before handoff')
    return dict(shapes=len(requested),new=stats['built'],reused=stats['reused'],
                corrupt=stats['corrupt'],seconds=round(perf_counter()-start,4))


def export_for_match(catalogue, rows, source, build, target, *, calibration, schema_build):
    """Write only the current match slice for the fixed-ammunition readers."""
    selected=recipes(rows)
    directory=target/'plate-views'
    directory.mkdir(exist_ok=False)
    book=dict(schema=6,build=schema_build,source_sha256=calibration,client_build=build,
              client_source_sha256=source,parts=atlas.PARTS,compartments=NAMES,
              spacing=atlas.SPACING,step=atlas.STEP,fall=atlas.FALL,minimum_ricochet=45,
              maximum_sap_mm=120,ships={},planes={},missing={})
    import zstandard
    sections=[]
    with closing(catalogue.connect()) as db:
        for key,spec in sorted(selected.items()):
            unit=block_for(db,spec)
            if not valid(unit,spec):
                raise ValueError('unverified plate data')
            meta, block, panels=unit
            with (directory/(key[0]+'.bin')).open('ab') as dest:
                book['planes'][key]=dict(json.loads(meta),offset=dest.tell(),section=len(sections))
                dest.write(block)
            sections.append(panels)
    for pid,row in rows.items():
        if row.get('recipes'):
            book['ships'][str(pid)]=dict(kind=row['kind'],
                variants={c:k['key'] for c,k in row['recipes'].items()})
    packed=zstandard.ZstdCompressor(level=3).compress(b''.join(sections))
    (directory/'panels.bin').write_bytes(packed)
    book['panel_sha256']=digest(packed)
    (target/'plate-views.json').write_bytes(encoded(book))
    return book
