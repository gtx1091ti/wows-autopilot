"""Build the same native AutoTask panel with no service, live preferences or queue actions."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools import build_auto_task_ui as ui
from wows_autopilot.runtime_paths import BUILD, game_root


def isolated_markup(source):
    """Keep layout, interactions and persistence; isolate all external effects."""
    xml = ui.build(source).replace(ui.SELECTION, '')
    xml = xml.replace('gtxap_plan_', 'gtxpp_').replace('gtxap_open', 'gtxpp_open').replace('gtxap_', 'gtxpp_quick_')
    root = ET.fromstring(xml)
    for panel in root.findall('block'):
        for b in panel.findall('bind'):
            name, value = b.get('name'), b.get('value', '')
            if 'CC.mods_DataComponent' in value:
                panel.remove(b)
            elif name == 'watchDH' and value.startswith("'apData';"):
                b.set('name', 'watch')
                b.set('value', "'apData'; {nonce: 1, running: false, status: '界面预览', toggleKey: 'Insert'}")
            elif name == 'action' and (value.startswith(("'apStart';", "'apHalt';")) or 'gtxpp_quick_' in value):
                panel.remove(b)
    for b in root.iter('bind'):
        name, value = b.get('name'), b.get('value', '')
        if name == 'instance' and 'btn_ap_start' in value:
            value = value.replace('_enabled: apRunning || apCanStart', '_enabled: false')
            b.set('value', value)
        if name == 'action' and ("'setUserPref'" not in value or "'gtxpp_" not in value):
            raise ValueError('Only isolated preference actions permitted')
        if name == 'request' and 'openModalWindowSelectPort' not in value:
            raise ValueError('Unexpected client request')
    xml = ET.tostring(root, encoding='unicode')
    for key in ('autotask.selection', 'CC.mods_DataComponent', 'gtxap_', 'selectShip',
                'setBattleType', 'onBattleButtonClick', 'reenterBalancer'):
        if key in xml:
            raise ValueError('Live binding in preview: ' + key)
    return xml.encode('utf-8')


def generate(directory):
    from client_resources import Resources
    raw=Resources(game_root(),BUILD,'gui').read('gui/unbound/markup.xml')
    xml=isolated_markup(raw.decode('utf8'))
    library,expressions=ui.compile_bindings(xml)
    directory.mkdir(parents=True,exist_ok=True)
    (directory/'port.xml').write_bytes(xml)
    (directory/'DutyPlannerStudy.swf').write_bytes(library)
    print('Offline port study:',len(xml),'bytes,',expressions,'compiled expressions')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out',type=Path,default=ROOT/'output/duty-planner/native')
    generate(cli.parse_args().out)
