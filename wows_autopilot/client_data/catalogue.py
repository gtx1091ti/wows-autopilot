"""Index local client parameters and physical hulls. The SQLite file contains no account state."""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from time import perf_counter
import zlib

from .client_resources import Resources, inflate
from tools.build_live_ship_facts import extract
from wows_autopilot.gameparams import ParameterRecord, decode_parameters, plain
from wows_autopilot.surface_ship_facts import coarse_ship_spec


FORMAT = 2
SURFACE = {'Cruiser', 'Battleship', 'AirCarrier', 'Destroyer'}
# Group is a discovery hint. A ship is never authorized by membership in this set.
REGULAR = {'start', 'upgradeable', 'ultimate', 'premium', 'superShip', 'earlyAccess'}
CONDITIONAL = {'special', 'specialUnsellable', 'coopOnly'}
GEOMETRY = SURFACE - {'Destroyer'}


def digest(blob):
    return sha256(blob).hexdigest()


def encoded(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def catalogue_group(group):
    if group in REGULAR:
        return 'candidate'
    if group in CONDITIONAL:
        return 'requires_roster'
    return 'excluded'


def decompress_params(blob):
    # Match the project reader, checking the actual header on both installations.
    raw = inflate(blob)
    if not raw.startswith(b'%bin'):
        raise ValueError('unknown parameter container')
    decoder = zlib.decompressobj()
    payload = decoder.decompress(raw[4:][::-1], 256 * 1024 * 1024)
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError('invalid or oversized parameter payload')
    return payload


class InstalledBuild:
    """No executable or version discovery by filename guessing."""

    def __init__(self, game, build):
        self.game = Path(game).resolve()
        if not isinstance(build, str) or not re.fullmatch(r'[0-9]{6,10}', build):
            raise ValueError('numeric client build required')
        self.build = build
        self.directory = self.game / 'bin' / build
        self.index = self.directory / 'idx'
        if self.index.resolve() != self.index or not self.index.is_dir():
            raise ValueError('invalid resource index path')
        self._packages = None

    def parameter_file(self):
        file = Resources(self.game, self.build, 'system_data')
        name = 'content/GameParams.data'
        if not 0 < file.files[name][1] < 256 * 1024 * 1024:
            raise ValueError('unexpected resource size')
        return file.read(name)

    def stamp(self, compressed):
        # A second invocation does not decode GameParams, scan ships, or read geometry.
        entries = []
        for path in sorted(self.index.glob('vehicles*.idx')):
            if path.resolve() != path or path.stat().st_size>128*1024*1024:
                raise ValueError('unexpected linked vehicle index')
            entries.append((path.name, digest(path.read_bytes())))
        if not entries:
            raise ValueError('no vehicle indices')
        # A launcher repair can replace a package without renaming its index.
        # A changed package re-scans its proof, but identical measurements
        # keep their geometry/material fingerprint across client versions.
        packages=[]
        for path in sorted((self.game/'res_packages').glob('vehicles*.pkg')):
            info=path.stat()
            packages.append((path.name,info.st_size,info.st_mtime_ns))
        if not packages:raise ValueError('no vehicle packages')
        return digest(encoded([FORMAT, self.build, digest(compressed), entries, packages]))

    def geometry(self, name):
        if self._packages is None:
            packages = {}
            for idx in sorted(self.index.glob('vehicles*.idx')):
                pack = Resources(self.game, self.build, idx.stem)
                for fn in pack.files:
                    if '/ship/' in fn and fn.endswith('.geometry'):
                        if fn in packages:
                            raise ValueError('ambiguous hull resource')
                        packages[fn] = pack
            self._packages = packages
        source = self._packages[name]
        if not 0 < source.files[name][1] < 64 * 1024 * 1024:
            raise ValueError('invalid geometry size')
        return inflate(source.read(name))

    def scan(self, compressed, *, validate=None):
        payload = decompress_params(compressed)
        source = digest(payload)
        params = decode_parameters(payload)
        if validate:
            validate(params,source)
        rows = {}
        measured = {}
        for key, record in params.items():
            if not isinstance(record, ParameterRecord):
                continue
            info = getattr(record, 'typeinfo', None)
            if getattr(info, 'type', None) != 'Ship' or info.species not in SURFACE:
                continue
            pid = record.id
            if type(pid) is not int or pid <= 0 or pid in rows:
                raise ValueError('ambiguous ship identity')
            group = getattr(record, 'group', None)
            status = catalogue_group(group)
            row = dict(id=pid, name=key, group=group, kind=info.species,
                       level=getattr(record, 'level', None), status=status)
            rows[pid] = row
            if type(row['level']) is not int or not 1 <= row['level'] <= 11:
                row['status'] = 'excluded'
            if row['status'] == 'excluded':
                continue
            try:
                # Extract just the components used by the existing model. Build and
                # source belong to the revision, not the content-deduplicated row.
                fact = extract(key, plain(record), params, source)
                if fact['parameter_id'] != pid or fact['kind'] != info.species:
                    raise ValueError('identity mismatch')
                spec = coarse_ship_spec(fact)
                if not spec['provenance']['motion_estimator_supported']:
                    raise ValueError('unsupported speed envelope')
                fact.pop('build')
                fact.pop('source_sha256')
                row['fact'] = fact
                if info.species not in GEOMETRY:
                    continue
                recipes = {}
                for variant in fact['hull_variants']:
                    component = variant['component']
                    body = getattr(record, component)
                    name = body.model.removesuffix('.model') + '.geometry'
                    if name not in measured:
                        try:
                            measured[name] = digest(self.geometry(name))
                        except (KeyError, OSError, ValueError, zlib.error):
                            measured[name] = None
                    raw_hash = measured[name]
                    if not raw_hash:
                        row['geometry_missing'] = True
                        break
                    plates = sorted(body.armor.items())
                    # Same fingerprint as build_plate_views, including armor and
                    # waterline. A different upgrade module may share its mesh.
                    desc = json.dumps([body.deckHeight, body.size[0], plates]).encode('ascii')
                    plane = digest(bytes.fromhex(raw_hash) + desc)
                    recipes[component] = dict(key=plane, file=name, geometry=raw_hash,
                        deck=body.deckHeight, length=body.size[0], armor=plates)
                if recipes and not row.get('geometry_missing'):
                    row['recipes'] = recipes
            except (KeyError, ValueError, TypeError, ZeroDivisionError, AttributeError, IndexError) as exc:
                row.pop('fact', None)
                row['status'] = 'unsupported'
                row['issue'] = type(exc).__name__
        if len(rows) < 100 or not any(row.get('recipes') for row in rows.values()):
            raise ValueError('incomplete build')
        return source, rows


def shape(row):
    return {item['key'] for item in row.get('recipes', {}).values()}


class Catalogue:
    """Immutable revisions refer to shared content. The live pointer moves last."""

    def __init__(self, database):
        self.path = Path(database)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS revisions(
                stamp TEXT PRIMARY KEY, build TEXT, source TEXT, size INTEGER);
              CREATE TABLE IF NOT EXISTS entities(
                hash TEXT PRIMARY KEY, payload BLOB NOT NULL);
              CREATE TABLE IF NOT EXISTS inventory(
                stamp TEXT REFERENCES revisions, pid INTEGER, entity TEXT REFERENCES entities,
                PRIMARY KEY(stamp, pid));
              CREATE TABLE IF NOT EXISTS active(
                slot INTEGER PRIMARY KEY CHECK(slot=1), stamp TEXT REFERENCES revisions);
              CREATE TABLE IF NOT EXISTS armor(
                fingerprint TEXT PRIMARY KEY, meta BLOB, block BLOB, panels BLOB);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def revision(self, stamp):
        with closing(self.connect()) as db:
            return db.execute('SELECT build,source FROM revisions WHERE stamp=?',(stamp,)).fetchone()

    def current(self):
        with closing(self.connect()) as db:
            return db.execute('SELECT stamp,build,source,size FROM revisions JOIN active USING (stamp)').fetchone()

    def rows(self, stamp, ids=None):
        query = ('SELECT i.pid,e.hash,e.payload FROM inventory i '
                 'JOIN entities e ON i.entity=e.hash WHERE i.stamp=?')
        args = [stamp]
        if ids is not None:
            if not ids:
                return {}
            query += ' AND i.pid IN (' + ','.join('?' for _ in ids) + ')'
            args.extend(ids)
        with closing(self.connect()) as db:
            result = {}
            for pid, key, blob in db.execute(query, args):
                decoder=zlib.decompressobj()
                data=decoder.decompress(blob,8*1024*1024)
                if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                    raise ValueError('invalid cached ship record')
                if digest(data) != key:
                    raise ValueError('damaged cached fact')
                row = json.loads(data)
                if row.get('id') != pid:
                    raise ValueError('mismatched cached ship')
                result[pid] = row
            return result

    def bind(self, stamp):
        with closing(self.connect()) as db, db:
            if stamp is None:
                db.execute('DELETE FROM active WHERE slot=1')
            else:
                db.execute('INSERT OR REPLACE INTO active VALUES(1,?)',(stamp,))

    def activate(self, build, stamp, source, rows, *, publish=True):
        old = self.current()
        before = self.rows(old[0]) if old else {}
        content = {pid: encoded(row) for pid, row in rows.items()}
        ids = {pid: digest(b) for pid, b in content.items()}
        shared = sorted(before.keys() & rows.keys())
        changed = [i for i in shared if digest(encoded(before[i])) != ids[i]]
        def shapes(items):
            return {s for row in items.values() for s in shape(row)}
        old_shapes, new_shapes = shapes(before), shapes(rows)
        report = dict(build=build, stamp=stamp, source=source, total=len(rows),
            added=sorted(rows.keys()-before.keys()), retired=sorted(before.keys()-rows.keys()),
            modified=changed, unchanged=len(shared)-len(changed),
            reclassified=[i for i in shared if rows[i]['group'] != before[i]['group']],
            status=dict(Counter(x['status'] for x in rows.values())),
            new_shapes=len(new_shapes-old_shapes), reused_shapes=len(old_shapes & new_shapes),
            active_shapes=len(new_shapes), unavailable_shapes=sum(bool(row.get('geometry_missing')) for row in rows.values()))
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            seen = db.execute('SELECT stamp FROM active').fetchone()
            if (seen[0] if seen else None) != (old[0] if old else None):
                raise RuntimeError('another import completed during discovery')
            db.execute('INSERT INTO revisions VALUES(?,?,?,?)', (stamp,build,source,len(rows)))
            for pid, b in content.items():
                if rows[pid]['id'] != pid:
                    raise ValueError('row key changed')
                if pid not in before or pid in changed:
                    db.execute('INSERT OR IGNORE INTO entities VALUES(?,?)',
                               (ids[pid], zlib.compress(b,3)))
                db.execute('INSERT INTO inventory VALUES(?,?,?)', (stamp,pid,ids[pid]))
            if publish:
                db.execute('INSERT OR REPLACE INTO active VALUES(1,?)', (stamp,))
        return report

    def refresh(self, client, *, validate=None, publish=True):
        start = perf_counter()
        compressed = client.parameter_file()
        stamp = client.stamp(compressed)
        with closing(self.connect()) as db, db:
            cached = db.execute('SELECT build,source,size FROM revisions WHERE stamp=?',(stamp,)).fetchone()
            if cached:
                if cached[0] != client.build or db.execute(
                        'SELECT count(*) FROM inventory WHERE stamp=?',(stamp,)).fetchone()[0] != cached[2]:
                    raise ValueError('incomplete cached revision')
                if validate:
                    raw = decompress_params(compressed)
                    if digest(raw)!=cached[1]:
                        raise ValueError('inconsistent cached source')
                    validate(decode_parameters(raw),cached[1])
                if publish:
                    db.execute('INSERT OR REPLACE INTO active VALUES(1,?)',(stamp,))
                return dict(build=client.build,stamp=stamp,source=cached[1],total=cached[2],
                            cache_hit=True,seconds=round(perf_counter()-start,4))
        source, rows = client.scan(compressed,validate=validate)
        if client.stamp(client.parameter_file()) != stamp:
            raise RuntimeError('client changed during index build')
        result = self.activate(client.build, stamp, source, rows,publish=publish)
        result.update(cache_hit=False,seconds=round(perf_counter()-start,4))
        return result
