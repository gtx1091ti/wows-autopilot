"""Resolve a unique current GameParams component through upgrade links."""


def unique_component(raw,kind):
    names={name for row in raw.get('ShipUpgradeInfo',{}).values() if isinstance(row,dict)
           for name in row.get('components',{}).get(kind,[])}
    if len(names)!=1:raise ValueError('ambiguous or missing '+kind+' configuration')
    name=next(iter(names))
    if not isinstance(raw.get(name),dict):raise ValueError('missing linked '+kind+' component')
    return raw[name]
