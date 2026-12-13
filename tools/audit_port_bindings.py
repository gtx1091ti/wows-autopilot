"""Review client UI bindings against the local Mods API docs. No game commands."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from xml.etree import ElementTree


# The owner is part of the identification. Results and the in-battle exit
# dialog both say "again", but the two controls have different bindings.
CONTROLS = (
    ('start_big', 'StartBattleButtonBig', 'IDS_START_BATTLE', '_action', 'onBattleButtonClick'),
    ('start_small', 'StartBattleButtonSmall', 'IDS_START_BATTLE', '_action', 'onBattleButtonClick'),
    ('again_results', 'ResultsScreen', 'IDS_AGAIN', '_action', 'reenterBalancer'),
    ('again_exit', 'ConfirmExitBattleContent', 'IDS_AGAIN', '_request', 'exitBattleAndTryEnterBalancer'),
    ('port_results', 'ResultsScreen', 'IDS_BATTLE_STATS_BACK_TO_DOCK', '_name', 'btn_close'),
    ('port_report', 'ExtendedSystemLogWindow', 'IDS_BATTLE_STATS_BACK_TO_DOCK', '_name', 'btn_cancel'),
    ('port_unavailable', 'UnavailableExtendedSystemLogWindow', 'IDS_BATTLE_STATS_BACK_TO_DOCK', '_name', 'btn_cancel'),
    ('survey_close', 'InGameSurveyWindowContent', 'IDS_CLOSE_UPPER_CASE', '_action', 'inGameSurveyCancel'),
)


def methods(root):
    result = {}
    for doc in sorted(root.glob('*.md')):
        text = doc.read_text(encoding='utf-8-sig')
        names = set(re.findall(r'(?m)^(?:###\s+|-\s+\[)([a-zA-Z_]\w*)\(', text))
        if names:
            result[doc.stem] = sorted(names)
    required = {'dock': 'getActiveShipId', 'events': 'onSFMEvent', 'flash': 'call',
                'ui': 'getUiElementByComponentId'}
    for module, name in required.items():
        if name not in result.get(module, []):
            raise ValueError('incomplete API documentation for ' + module)
    return result


def inspect_markup(data, api):
    tree = ElementTree.fromstring(data)
    report = []
    for key, owner, label, field, token in CONTROLS:
        blocks = tree.findall(".//block[@className='%s']" % owner)
        controls = [b.get('value', '') for node in blocks for b in node.iter('bind')
                    if b.get('name') == 'instance' and "'DefaultButton'" in b.get('value', '')
                    and "'%s'" % label in b.get('value', '')]
        # Do not conflate a name, request or action with an SDK method.
        prop = re.compile(re.escape(field) + r"\s*:\s*[^,}]*?" + re.escape("'%s'" % token))
        matched = len(blocks) == len(controls) == 1 and bool(prop.search(controls[0]))
        report.append(dict(control=key, owner=owner, field=field, token=token,
                           binding_verified=matched, matching_method_names=[
                               m for m in api if token in api[m]], execution_verified=False))
    return dict(markup_sha256=hashlib.sha256(data).hexdigest(), controls=report,
                methods=api, game_inputs=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('markup', type=Path)
    parser.add_argument('python_api_docs', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = inspect_markup(args.markup.read_bytes(), methods(args.python_api_docs))
    text = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(text, encoding='utf8')
    else:
        print(text)
    if not all(r['binding_verified'] for r in result['controls']):
        raise SystemExit('client bindings changed or ambiguous')
