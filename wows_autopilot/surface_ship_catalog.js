const revision=require('./client_revision');
/* Versioned surface facts. Reviewed four-ship records override whole records. */
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const SURFACE_KINDS = new Set(['Battleship','Cruiser','Destroyer','AirCarrier']);

function readCatalog(file) {
  const raw = fs.readFileSync(file);
  const catalog = JSON.parse(raw.toString('utf8'));
  if (catalog.schema !== 1 || !catalog.build || !catalog.ships || Array.isArray(catalog.ships))
    throw Error('versioned surface catalog schema required');
  for (const [id, ship] of Object.entries(catalog.ships)) {
    if (String(ship.parameter_id) !== id || ship.build !== catalog.build || !ship.source_sha256)
      throw Error('surface catalog ship identity/build/source mismatch');
    if (!SURFACE_KINDS.has(ship.kind)) throw Error('unsupported non-surface ship kind: '+ship.kind);
    if (!ship.batteries || !['artillery','atba','torpedoes'].every(k => Array.isArray(ship.batteries[k])))
      throw Error('explicit surface battery collections required');
  }
  return {catalog, sha256:crypto.createHash('sha256').update(raw).digest('hex')};
}

function loadSurfaceShipCatalog(root=path.resolve(__dirname,'..')) {
  if(path.resolve(root)===revision.root)root=revision.home;
  const expanded = readCatalog(path.join(root,'output/live-expanded-ship-catalog.json'));
  const reviewed = readCatalog(path.join(root,'output/tactical-ship-catalog.json'));
  if (expanded.catalog.build !== reviewed.catalog.build) throw Error('surface catalog builds disagree');
  return {schema:1, build:reviewed.catalog.build,
    ships:{...expanded.catalog.ships,...reviewed.catalog.ships},
    provenance:{method:'expanded_surface_with_exact_reviewed_record_overrides',
      expandedSha256:expanded.sha256, reviewedSha256:reviewed.sha256,
      expandedCount:Object.keys(expanded.catalog.ships).length,
      reviewedOverrideIds:Object.keys(reviewed.catalog.ships),
      equippedEnemyLoadoutsInferred:false, submarineModelAvailable:false, airThreatModelled:false}};
}

module.exports = {loadSurfaceShipCatalog};
