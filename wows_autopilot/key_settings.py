"""Build the settings override from this client's own UI, only at mod setup."""
from pathlib import Path
import hashlib
import json
import re
import struct
import zlib
from xml.etree import ElementTree as ET

from .operator_keys import KEYS

PREFS = 'gui/unbound2/pc/preferences/'
MODAL = PREFS + 'modal_window_preferences.unbound'
ROWS = PREFS + 'mw_prefs_controls.unbound'
SCHEME = 'system/data/commands.scheme.xml'
CONFIG = 'PnFMods/AutoTask/operator-keys.json'


def resources(build, package, wanted):
    """Read named files only. The supported build stores UI plain and XML deflated."""
    idx = (build/'idx'/(package+'.idx')).read_bytes()
    n, count = struct.unpack_from('<II', idx, 16)
    if n > 1000000 or count > 1000000:
        raise ValueError('unknown UI resource index')
    pos = 56 + n * 32
    nodes = {}
    for i in range(n):
        ident, parent = struct.unpack_from('<QQ', idx, 72+i*32)
        end = idx.index(b'\0', pos)
        nodes[ident] = parent, idx[pos:end].decode('utf8')
        pos = end+1
    folder = (build.parents[1]/'res_packages').resolve()
    filename = idx[pos+48*count+24:].rstrip(b'\0').decode('utf8')
    pkg = (folder/filename).resolve()
    if pkg.parent != folder:
        raise ValueError('unexpected game resource package')
    result = {}
    with pkg.open('rb') as stream:
        names = {Path(w).name for w in wanted}
        for i in range(count):
            ident, offset, length = struct.unpack_from('<Q8xI12xI', idx, pos+i*48)
            if ident not in nodes or nodes[ident][1] not in names:
                continue
            parts = []
            while ident in nodes and len(parts) < 32:
                ident, part = nodes[ident]
                parts.append(part)
            path = '/'.join(reversed(parts))
            if path not in wanted:
                continue
            # Only the native container page needs the larger size ceiling.
            limit = 3*1024*1024 if path == 'gui/gameface/build/barge/index.js' else 1024*1024
            if length > limit:
                raise ValueError('oversized UI resource')
            stream.seek(offset)
            data = stream.read(length)
            if len(data) != length:
                raise ValueError('truncated UI resource')
            if path == SCHEME:
                decoder = zlib.decompressobj(-15)
                data = decoder.decompress(data, 1024*1024)
                if not decoder.eof or decoder.unused_data:
                    raise ValueError('invalid command scheme')
            result[path] = data
    if set(result) != set(wanted):
        raise ValueError('missing original keyboard settings')
    return result


def catalogue(scheme, layout=b''):
    # Retain plain replay bindings such as Insert. They are never changed.
    used = set()
    for cmd in ET.fromstring(scheme).findall('./scheme/commands/*'):
        if cmd.get('context') == 'replay':
            continue
        for slot in cmd:
            if slot.findtext('MODS') == 'KEY_NULL':
                used.add(slot.findtext('KEY'))
    config = {k: [suffix, full, short, 'KEY_'+suffix in used]
              for k, (suffix, full, short) in KEYS.items()}
    config['layout_sha256'] = hashlib.sha256(layout).hexdigest()
    return json.dumps(config, separators=(',', ':')).encode()


def once(text, original, replacement):
    if text.count(original) != 1:
        raise ValueError('incompatible settings anchor: '+original[:50])
    return text.replace(original, replacement, 1)


def between(text, start, end):
    a = text.index(start)
    return text[a:text.index(end, a+len(start))]


# The game owns all normal command IDs. This separate renderer never sends
# startKeyCapture with a fabricated or borrowed command ID.
SCOPE = """
        (macro USER_PREF_DATA)
        (var apPrefs:gfx = "userPrefs.chatBoxWidth")
        (var apToken:number = "apPrefs && apPrefs.gtxap_edit ? apPrefs.gtxap_edit : 0")
        (var apCollection:gfx = "$datahub.getCollection(CC.mods_DataComponent)")
        (var apEntity:gfx = "$datahub.getPrimaryEntity(CC.mods_DataComponent, 'autotask.binding')"
            (event "apCollection.evAdded") (event "apCollection.evRemoved"))
        (var apComponent:gfx = "apEntity ? apEntity.mods_DataComponent : null")
        (var apData:gfx = "apComponent ? apComponent.data : null" (event "apComponent.evDataChanged"))
        (var apCurrent:bool = "apToken != 0 && apData && apData.token == apToken")
        (var apDirty:bool = "apCurrent && apData.draft != apData.saved")
        (var apEditing:bool = "apCurrent && apData.editing")
"""

APPLY = """_methods = "apDirty ? [{type:'inputMapping.onAction', name:'setUserPref',
                args:{name:'chatBoxWidth', subName:'gtxap_key', value:apData.draft}}] : []" """
CLOSE = """
    (bindcall externalCall "apToken ? 'inputMapping.onAction' : ''"
        "['setUserPref', {name:'chatBoxWidth', subName:'gtxap_edit', value:0}]"
        init=false watch=false on='removedFromStage')
"""

ROW = """
(def element AutoTaskKeyRow (_data:dict, _currentlyEditingCommandMappingId:number, _currentlyEditingCommandIndex:number)
    (scope
        @SCOPE@
        (var isCommandInEditState:bool = "apEditing")
        (var isAnyKeybindingsAssigned:bool = true)
        (var rowStatus:str = "apCurrent && apData.error ? SC.Ui_styles.UNIFIED_STATUS.ATTENTION : SC.Ui_styles.UNIFIED_STATUS.DEFAULT")
        (var commandName:str = "apCurrent && apData.error ? apData.error : '切换接管 / 中断自动任务'")
    )
    (bindcall externalCall "apEditing && _currentlyEditingCommandMappingId ? 'inputMapping.onAction' : ''"
        "['setUserPref', {name:'chatBoxWidth', subName:'gtxap_edit', value:-1}]"
        init=false (bind trigger "_currentlyEditingCommandMappingId"))
    @ROW_STYLE@
    (block
        (style
            (position = "absolute")
            (top = 13px)
            (right = "PREF_ROW_SIZES.KEYBINDING_RIGHT_PADDING + PREF_ROW_SIDE_PADDING")
        )
        (block
            (class $SingleLinePrefRowHeaderSubColumnInitPosition)
            (style (right = "PREF_ROW_SIZES.KEYBINDING_SPACE_BETWEEN_KEYS"))
            (element AutoTaskKeyButton
                _label = "apData ? apData.label : 'INS'"
                _editing = "apEditing"
                _available = "!_currentlyEditingCommandMappingId && apData != null"
                _token = "apToken"
            )
        )
    )
)

(def element AutoTaskKeyButton (_label:str, _editing:bool, _available:bool, _token:number)
    (scope
        (event evCloseKeyAssignmentTooltipByScroll)
        (macro MOUSE_HANDLER_SCOPE)
        (var isCapturing:bool = "_editing")
        @HOVER@
    (block
        (bind alpha "isCapturing ? 0 : 1")
        (style
            (minWidth = "HOTKEY_SIZE[SIZE.LARGE]")
            (minHeight = "HOTKEY_SIZE[SIZE.LARGE]")
            (align = "center|middle")
        )
        (element HotkeyBackground _hotkeyState="HotkeyState.DEFAULT" (class $FullsizeAbsolute))
        (tf
            (style (bind marginLeft "_label.length == 1 ? 0 : 6px") (bind marginRight "_label.length == 1 ? 0 : 6px"))
            (bind class "HOTKEY_FONTS[SIZE.LARGE]")
            (bind text "_label")
        )
    )
    @CAPTURE@
    (macro MOUSE_HANDLER
        _enabled = "_available"
        _soundSet = "'button_tab'"
        _methods = "[{type:'inputMapping.onAction', name:'setUserPref',
            args:{name:'chatBoxWidth', subName:'gtxap_edit', value:_editing ? -1 : max(0, _token) % 900000 + 1}}]"
    )
    (bindcall externalCall "_editing ? 'inputMapping.onAction' : ''"
        "['setUserPref', {name:'chatBoxWidth', subName:'gtxap_edit', value:-1}]"
        init=false watch=false (event "evCloseKeyAssignmentTooltipByScroll"))
    (bindcall externalCall "_editing ? 'inputMapping.onAction' : ''"
        "['setUserPref', {name:'chatBoxWidth', subName:'gtxap_edit', value:-1}]"
        init=false watch=false on='removedFromStage')
)
"""


def render(rows):
    stock = between(rows, '(def element PrefRowKeyBinding (', '(def element HotkeyAssignmentButton (')
    style = between(stock, '(macro UNIFIED_STATUS_TO_COLOR_AND_ALPHA',
                    '\n\t(block\n\t\t(style\n\t\t\t(position = "absolute")\n\t\t\t(height = 100%)')
    button = rows[rows.index('(def element HotkeyAssignmentButton ('):]
    hover = between(button, '(var ctRollOver:dict', '(block\n\t\t(controller $Instance')
    capture = between(button, '(block\n\t\t(bind visible "isCapturing")', '(macro MOUSE_HANDLER\n')
    return (ROW.replace('@SCOPE@', SCOPE).replace('@ROW_STYLE@', style)
            .replace('@HOVER@', hover).replace('@CAPTURE@', capture))


def patch_modal(modal, controls):
    text = modal.decode('utf8').replace('\r\n','\n')
    if 'AutoTaskKeyRow' in text:
        raise ValueError('unrecognized pre-existing takeover row')
    anchor = re.search(r'^\s*\{ commandId: Cmd\.CRUISE_ANGLE_RIGHT,.*isLastInSection: true \},', text, re.M)
    if not anchor:
        raise ValueError('ship movement settings missing')
    text = once(text, anchor[0], anchor[0].replace('isLastInSection: true', 'isLastInSection: false')+
                "\n\t{ type: 'AutoTaskKeyRow', isLastInSection: true },")
    # Keep the original Apply/Close animation and slider events. This local
    # list is used only for empty/non-empty checks, never written to DataHub.
    anchor = '(var diffItems:array = "mainDiffCollection.items"'
    text = once(text, anchor, SCOPE + '\n\t\t(var diffItems:array = "apDirty ? [1] : mainDiffCollection.items"')
    apply = '''_name = "'btn_apply'"'''
    text = once(text, apply, apply+'\n\t\t\t\t\t'+APPLY.strip())
    text = once(text, '(dispatch evScrollKeybindingsToBegin dir=', CLOSE+'\n\t(dispatch evScrollKeybindingsToBegin dir=')
    text += render(controls.decode('utf8').replace('\r\n','\n'))
    return text.replace('\n','\r\n').encode('utf8')


def settings_files(base):
    """Never replace another mod's settings override or redistribute game UI."""
    build = base.parent
    if not (build/'idx/gui.idx').is_file():
        return {}
    ui = resources(build, 'gui', {MODAL, ROWS})
    scheme = resources(build, 'system_data', {SCHEME})[SCHEME]
    patched = patch_modal(ui[MODAL], ui[ROWS])
    target = base/MODAL
    if target.exists():
        if not target.resolve().is_relative_to(base.resolve()) or target.stat().st_size > 1024*1024:
            raise ValueError('invalid settings override')
        current = target.read_bytes()
        if current not in (ui[MODAL], patched):
            # Only upgrade an earlier generated page if it is still byte-identical
            # to the last installation. Never discard another mod's edits.
            receipt = base/CONFIG
            previous = {}
            if receipt.is_file() and receipt.resolve().is_relative_to(base.resolve()) and receipt.stat().st_size <= 4096:
                previous = json.loads(receipt.read_bytes())
            if (b'(def element AutoTaskKeyRow ' not in current or
                    previous.get('layout_sha256') != hashlib.sha256(current).hexdigest()):
                raise ValueError('已有其他模组修改按键设置，已保留原文件，请先解决冲突 '+str(target))
    return {MODAL: patched, CONFIG: catalogue(scheme, patched)}
