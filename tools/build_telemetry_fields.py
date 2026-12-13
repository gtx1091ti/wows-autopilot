"""Create a data-only allowlist from local UI component definitions."""
import ast
import json
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
tree=ast.parse((ROOT/'sandbox/TelemetryProbe/Main.py').read_text(encoding='utf-8'))
groups={}
for node in tree.body:
    if isinstance(node,ast.Assign):
        for target in node.targets:
            if isinstance(target,ast.Name) and target.id in ('GLOBAL_COMPONENTS','ENTITY_COMPONENTS'):
                groups[target.id]=ast.literal_eval(node.value)
xml=ET.parse('D:/code/wows_stream_guard/research/resources/gui/data/Components.xml')
components={c.attrib['name'][0].lower()+c.attrib['name'][1:]:c for c in xml.iter('component')}
result={'revision':1,'include_diagnostics':False,'trace_limit':0,'global':{},'entity':{}}
for source,section in [('GLOBAL_COMPONENTS','global'),('ENTITY_COMPONENTS','entity')]:
    for name,old in groups[source].items():
        component=components.get(name)
        if component is not None:
            result[section][name]=[p.attrib['name'] for p in component.findall('property')
                if p.attrib.get('type') in ('Integer','Number','Boolean','String','Point','Array','EntityId')]
        else:
            result[section][name]=old
target=ROOT/'sandbox/TelemetryProbe/fields.json'
target.write_text(json.dumps(result,indent=2),encoding='utf-8')
print('Wrote',target)
