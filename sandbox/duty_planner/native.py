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
    xml = xml.replace('gtxap_plan_', 'gtxpp_ui_').replace('gtxap_open', 'gtxpp_ui_open').replace('gtxap_', 'gtxpp_ui_quick_')
    root = ET.fromstring(xml)
    for panel in root.findall('block'):
        for b in panel.findall('bind'):
            name, value = b.get('name'), b.get('value', '')
            if 'CC.mods_DataComponent' in value:
                panel.remove(b)
            elif name == 'watchDH' and value.startswith("'apData';"):
                b.set('name', 'watch')
                b.set('value', "'apData'; {nonce: 1, online: true, running: false, status: '界面预览 · 不会出航', toggleKey: 'Insert'}")
            elif name == 'watchDH' and value.startswith("'apFacts';"):
                b.set('name', 'watch')
                b.set('value', "'apFacts'; null")
            elif name == 'action' and (value.startswith(("'apStart';", "'apHalt';")) or 'gtxpp_ui_quick_' in value):
                panel.remove(b)
            elif name == 'dispatch' and value.startswith(("'apStart';", "'apHalt';", "'apRestart';")):
                panel.remove(b)
    for b in root.iter('bind'):
        name, value = b.get('name'), b.get('value', '')
        if name == 'instance' and 'btn_ap_start' in value:
            # Keep the original footprint. Remove the event and the enable
            # expression altogether, even if the regular click rule changes.
            b.set('value', "'DefaultButton'; {_width: '139px', _name: 'btn_ap_start', "
                  "_enabled: false, _label: '开始', _dispatch: '', _focusIndex: 2, _defaultFocused: false}")
        if name == 'action' and ("'setUserPref'" not in value or "'gtxpp_ui_" not in value):
            raise ValueError('Only isolated preference actions permitted')
        if name == 'request' and 'openModalWindowSelectPort' not in value:
            raise ValueError('Unexpected client request')
    xml = ET.tostring(root, encoding='unicode')
    for key in ('autotask.selection', 'CC.mods_DataComponent', 'gtxap_', 'selectShip',
                "'apStart'", "'apHalt'", 'setBattleType', 'onBattleButtonClick', 'reenterBalancer'):
        if key in xml:
            raise ValueError('Live binding in preview: ' + key)
    return xml.encode('utf-8')


def generate(directory):
    from client_resources import Resources
    from tools.auto_task_plan_ui import verify_filter_art, verify_box_art
    resources = Resources(game_root(),BUILD,'gui')
    verify_filter_art(resources)
    verify_box_art(resources)
    raw=resources.read('gui/unbound/markup.xml')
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
