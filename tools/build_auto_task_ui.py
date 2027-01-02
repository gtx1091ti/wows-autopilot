"""Generate the port "自动任务" button and its native-style settings window.

The vanilla PortSwitcher is preserved. A single native modal hosts the plan,
the basic settings, and one command bar. Old single-ship tasks are
imported as one asymmetric card.
Never modifies the client.
"""
import argparse
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, 'D:/code/wows_battle_intel')
OUT = ROOT / 'sandbox/AutoTask/gui/unbound/mods/AutoTask/port.xml'
SECTION = 'chatBoxWidth'
EASE = 'SC.Common.EASING_FUNCTIONS'

PREFS = """\t\t<bind name="collectionDH" value="CC.userPrefs; 'apPrefsCollection'"/>
\t\t<bind name="entityDH" value="'apPrefsEntity'; apPrefsCollection[0].id"/>
\t\t<bind name="watchDH" value="'apPrefs'; ['apPrefsEntity.userPrefs.evUserPrefsChanged']; apPrefsEntity.userPrefs.userPrefs"/>
\t\t<bind name="watch" value="'apSection'; apPrefs.{s}"/>
\t\t<bind name="primaryEntityDH" value="'apShared'; CC.mods_DataComponent; 'autotask.state'"/>
\t\t<bind name="watchDH" value="'apData'; ['apShared.mods_DataComponent.evDataChanged']; apShared &amp;&amp; apShared.mods_DataComponent ? apShared.mods_DataComponent.data : null"/>
\t\t<bind name="watch" value="'apNonce'; apData != null &amp;&amp; apData.nonce &gt; 0 ? apData.nonce : 0"/>
\t\t<bind name="watch" value="'apWindowOpen'; apSection != null &amp;&amp; apNonce &gt; 0 &amp;&amp; apSection.gtxap_open == apNonce"/>
\t\t<bind name="watch" value="'apOnline'; apData != null &amp;&amp; apData.online == true"/>
\t\t<bind name="watch" value="'apRunning'; apData != null &amp;&amp; apData.running == true"/>
\t\t<bind name="watch" value="'apStatus'; apData &amp;&amp; apData.status ? apData.status : '未连接值守服务'"/>
""".format(s=SECTION)

SELECTION = '''<bind name="primaryEntityDH" value="'apSelectionSource'; CC.mods_DataComponent; 'autotask.selection'"/>
	<bind name="watchDH" value="'apSelection'; ['apSelectionSource.mods_DataComponent.evDataChanged']; apSelectionSource &amp;&amp; apSelectionSource.mods_DataComponent ? apSelectionSource.mods_DataComponent.data : null"/>
	<bind name="watch" value="'apShipId'; apSelection ? apSelection.shipId : 0"/>
	<bind name="watch" value="'apModeId'; apSelection ? apSelection.modeId : 0"/>
	<bind name="watch" value="'apBarge'; apSelection ? apSelection.openDaily : 0"/>
	<bind name="firstEntityDH" value="'apResources'; CC.accountResource"/>
	<bind name="watchDH" value="'apLocked'; ['apResources.accountResource.evOperationsLockChanged']; !apResources || apResources.accountResource.operationsLocked"/>
	<bind name="watch" value="'apJoin'; apSelection ? apSelection.joinBattle : 0"/>
	<bind name="changeDispatch" value="apJoin; 'apJoinReady'"/>
	<bind name="action" value="'apJoinReady'; apJoin == 1 &amp;&amp; !apLocked ? 'onBattleButtonClick' : null; {}"/>
	<bind name="changeDispatch" value="apBarge; 'apBargeReady'"/>
	<bind name="action" value="'apBargeReady'; apBarge == 1 ? 'navigateTo' : null; {route: SC.Ui_windows.ROUTE.BARGE}"/>
	<bind name="changeDispatch" value="apShipId; 'apSelectReady'"/>
	<bind name="action" value="'apSelectReady'; apShipId &gt; 0 ? 'selectShip' : null; {shipId: apShipId}"/>
	<bind name="changeDispatch" value="apModeId; 'apModeReady'"/>
	<bind name="action" value="'apModeReady'; apModeId == -1 || apModeId == 4266503088 ? 'setBattleType' : null; {battleType: apModeId == -1 ? SC.Common.BATTLE_TYPES.COOPERATIVE_BATTLE : SC.Common.BATTLE_TYPES.EVENT_BATTLE, battleTypeGameParamId: apModeId == -1 ? 0 : apModeId}"/>'''
BUTTON = """<block className="AutoTaskButton">
\t<bind name="controller" value="'lesta.unbound.controls.UbInteractiveController'"/>
\t<bind name="name" value="'buttonAutoTask'"/>
""" + PREFS.replace('\t\t', '\t') + """\t<bind name="action" value="'click'; 'setUserPref'; {{name: '{s}', subName: 'gtxap_open', value: apNonce}}"/>
\t<block>
\t\t<styleClass value="$FullsizeAbsolute"/>
\t\t<style>
\t\t\t<hitTest value="false"/>
\t\t</style>
\t\t<bind name="tooltip" value="'AutoTaskWindow'; {{}}; TooltipBehaviour.window; null; null; null; true"/>
\t</block>
\t<bind name="soundSet" value="'dropdown'"/>
\t<style>
\t\t<height value="60px"/>
\t\t<backgroundColor value="0x01000000"/>
\t</style>
\t<block type="text">
\t\t<style>
\t\t\t<marginTop value="15px"/>
\t\t\t<multiline value="false"/>
\t\t</style>
\t\t<styleClass value="$TextDefaultBold17NM"/>
\t\t<bind name="class" value="apRunning ? '$FontColorGolden' : '$FontColorBlueish'"/>
\t\t<bind name="transition" value="rollOver &amp;&amp; !(mouseDown); 0.07; {{alpha: 0.85}}; {{alpha: 1.0}}"/>
\t\t<bind name="text" value="'自动任务'"/>
\t</block>
\t<block type="text">
\t\t<bind name="transition" value="rollOver &amp;&amp; !(mouseDown); 0.07; {{alpha: 0.75}}; {{alpha: 1.0}}"/>
\t\t<styleClass value="$TextDefault13NM"/>
\t\t<bind name="class" value="apRunning ? '$FontColorTurquoise' : '$FontColorStrongBlueish'"/>
\t\t<style>
\t\t\t<multiline value="false"/>
\t\t\t<marginTop value="8"/>
\t\t</style>
\t\t<bind name="text" value="apNonce &lt;= 0 ? '控件未就绪' : apRunning || (apData &amp;&amp; apData.startProblem) ? apStatus : '点击设置'"/>
\t</block>
</block>
""".format(s=SECTION)


DIVIDER = """\t\t<block className="HorizontalDividerTwoPx">
\t\t\t<style>
\t\t\t\t<width value="100%"/>
\t\t\t\t<height value="2px"/>
\t\t\t\t<backgroundSize value="fill"/>
\t\t\t\t<backgroundImage value="url:../service_kit/dividers/divider_h.png"/>
\t\t\t</style>
\t\t</block>
"""


def field_caption(label, hint, width):
    """Keep each label and its hint on the same left edge."""
    return f"""<block>
            <style><width value="{width}px"/><hitTest value="false"/></style>
            <block type="text">
                <styleClass value="$TextDefault17NM"/>
                <style><width value="100%"/><multiline value="false"/></style>
                <bind name="text" value="'{label}'"/>
            </block>
            <block type="text">
                <styleClass value="$TextDefault13NM"/>
                <style><width value="100%"/><marginTop value="9px"/><fontSize value="14"/><multiline value="true"/></style>
                <bind name="class" value="'$FontColorStrongBlueish'"/>
                <bind name="text" value="'{hint}'"/>
            </block>
        </block>
"""


def check_row(var, event, label, hint, width):
    # Inset only the caption and checkbox. The highlight and the click
    # surface have to meet both ends of the full-width dividers.
    inset = 22
    inner = width - 2*inset
    return '<block>\n' + f"""
        <style><width value="{width}px"/><height value="64px"/>
            <align value="middle"/></style>
        <block>
            <style><width value="{inner}px"/><flow value="horizontal"/><align value="middle"/><marginLeft value="{inset}px"/></style>
            <block>
                <style><width value="20px"/><height value="20px"/><marginRight value="14px"/><hitTest value="false"/></style>
                <bind name="instance" value="'CheckBox'; {{_isChecked: {var}}}"/>
            </block>
            {field_caption(label,hint,inner-34)}
        </block>
        <block>
            <styleClass value="$FullsizeAbsolute"/>
            <bind name="instance" value="'AutoTaskSettingHit'; {{_toggle: '{event}'}}"/>
        </block>
    </block>
"""


def quantity_rect(x, y, width, height, color):
    """Decorative line in the same logical pixels as the input."""
    return f"""<block><style>
            <position value="absolute"/><left value="{x}px"/><top value="{y}px"/>
            <width value="{width}px"/><height value="{height}px"/>
            <backgroundColor value="{color}"/><hitTest value="false"/>
        </style></block>"""


# Match the Armory signal quantity selector. Its web view and the port
# use different renderers, so draw the outline and signs in Unbound.
COUNT_KEY = """
<block className="AutoTaskCountKey">
    <style><width value="32px"/><height value="32px"/><backgroundColor value="0x01000000"/></style>
    <bind name="controller" value="'lesta.unbound.controls.UbInteractiveController'"/>
    <bind name="name" value="_name"/>
    <bind name="style" value="'hitTest'; _enabled"/>
    <bind name="soundSet" value="_enabled ? 'button_secondary' : ''"/>
    <bind name="dispatch" value="'click'; _enabled ? _stepEvent : ''; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP"/>
    <bind name="alpha" value="_enabled ? 1 : 0.36"/>
    <block>
        <styleClass value="$FullsizeAbsolute"/>
        <style><hitTest value="false"/><backgroundColor value="0xFF9DCCEA"/></style>
        <bind name="alpha" value="!_enabled ? 0 : mouseDown ? 0.32 : rollOver ? 0.17 : 0"/>
    </block>
    <block>
        <styleClass value="$FullsizeAbsolute"/>
        <style><hitTest value="false"/></style>
        <bind name="alpha" value="rollOver &amp;&amp; _enabled ? 1 : 0.65"/>
""" + ''.join(quantity_rect(*rect, '0xFFD7E7F1') for rect in (
    (0, 0, 32, 1), (0, 31, 32, 1), (0, 1, 1, 30), (31, 1, 1, 30)
)) + """
    </block>
    """ + quantity_rect(11, 15, 10, 2, '0xFFFFFFFF') + """
    <block>
        <styleClass value="$FullsizeAbsolute"/>
        <style><hitTest value="false"/></style>
        <bind name="visible" value="_plus"/>
        """ + quantity_rect(15, 11, 2, 10, '0xFFFFFFFF') + """
    </block>
</block>
"""


def count_control(key='pvInput', low=1, high=999, less='pvDecrease', more='pvIncrease', editing='pvEditing'):
    """Single finite Armory-style counter with native digit entry."""
    control = """
        <block>
            <style><width value="132px"/><height value="32px"/><flow value="horizontal"/>
                <align value="middle"/><backgroundColor value="0x4704111B"/></style>
            <block>
                <style><width value="32px"/><height value="32px"/></style>
                <bind name="instance" value="'AutoTaskCountKey'; {_name: 'btn_pv_decrease', _plus: false, _enabled: Number(pvInput) &gt; 1, _stepEvent: 'pvDecrease'}"/>
            </block>
            <block>
                <style><width value="68px"/><height value="32px"/><overflow value="hidden"/></style>
                <block className="text_input_stepper" type="native">
                    <style><position value="absolute"/><top value="-6px"/><left value="0px"/>
                        <width value="68px"/><height value="42px"/></style>
                    <params>
                        <param name="actAsButton" value="true"/>
                        <param name="maxChars" value="3"/>
                        <param name="restrict" value="0-9"/>
                        <param name="enabled" value="true"/>
                        <param name="maxCheckEnabled" value="true"/>
                    </params>
                    <bind name="text" value="pvInput"/>
                    <bind name="sync" value="'text'; 'change'; 'pvInput'"/>
                    <bind name="maxValue" value="999"/>
                    <bind name="ubFocus" value="1; false; true; true"/>
                    <bind name="name" value="'AutoTaskPlanCountInput'"/>
                    <bind name="catch" value="'focusIn'; {pvEditing: true}"/>
                    <bind name="catch" value="'click'; {pvEditing: true}"/>
                    <bind name="catch" value="'focusOut'; {pvEditing: false}"/>
                    <bind name="alpha" value="pvEditing ? 1 : 0.01"/>
                </block>
                <block>
                    <styleClass value="$FullsizeAbsolute"/>
                    <style><hitTest value="false"/><align value="middle"/></style>
                    <bind name="visible" value="!pvEditing"/>
                    <block type="text">
                        <styleClass value="$TextDefault17NM"/>
                        <style><width value="68px"/><marginLeft value="3px"/><multiline value="false"/><textAlign value="center"/>
                            <textColor value="0xC8D1DD"/><hitTest value="false"/></style>
                        <bind name="text" value="'' + pvInput"/>
                    </block>
                </block>
                """ + quantity_rect(0, 0, 68, 1, '0x8AD7E7F1') + """
                """ + quantity_rect(0, 31, 68, 1, '0x8AD7E7F1') + """
            </block>
            <block>
                <style><width value="32px"/><height value="32px"/></style>
                <bind name="instance" value="'AutoTaskCountKey'; {_name: 'btn_pv_increase', _plus: true, _enabled: Number(pvInput) &lt; 999, _stepEvent: 'pvIncrease'}"/>
            </block>
        </block>
"""
    name = key[2:]
    for old, new in (('btn_pv_decrease', 'btn_'+less), ('btn_pv_increase', 'btn_'+more), ('AutoTaskPlanCountInput', 'AutoTaskCount'+name),
                     ('pvDecrease', less), ('pvIncrease', more), ('pvEditing', editing), ('pvInput', key),
                     ('&gt; 1,', '&gt; %d,' % low), ('999', str(high))):
        if key != 'pvInput':
            control = control.replace(old, new)
    return control


def button(label, event, name, focus, enabled='true', margin='16px'):
    return ("\t\t<block>\n\t\t\t<style>\n\t\t\t\t<width value=\"139px\"/>\n\t\t\t\t<marginRight value=\"{m}\"/>\n\t\t\t</style>\n"
            "\t\t\t<bind name=\"instance\" value=\"'DefaultButton'; {{_width: '139px', _name: '{n}', _enabled: {en}, "
            "_label: {l}, _dispatch: {ev}, _focusIndex: {f}, _defaultFocused: false}}\"/>\n\t\t</block>\n"
            ).format(m=margin, n=name, en=enabled, l=label, ev=event, f=focus)


# Use the same per-ship data and renderer as the native snowflake selection row.
# Do not instantiate ShipRowSelectableElement itself: it also changes event reward selections.
def ship_bindings():
    from tools.auto_task_plan_ui import SLOTS
    ships = [(slot,parameter) for slot,parameter in SLOTS.items() if parameter is not None]
    # A sale/purchase changes the collection, whereas a lock transition
    # updates an existing entity. Re-evaluate eligibility on either event.
    items = ['<bind name="collectionDH" value="CC.ownShip; \'apOwnedShips\'"/>\n']
    for slot, ship in ships:
        items.append(f"""
    <bind name="primaryEntityDH" value="'apOwn{slot}'; CC.ownShip; {ship}.0"/>
    <bind name="watchDH" value="'apHas{slot}'; ['apOwnedShips.evAdded', 'apOwnedShips.evRemoved', 'apOwn{slot}.ownShip.evUpdateLock']; apOwn{slot} != null &amp;&amp; apOwn{slot}.ownShip != null &amp;&amp; apOwn{slot}.ownShip.isLocked == false"/>
    <bind name="watchDH" value="'apMine{slot}'; ['apOwnedShips.evAdded', 'apOwnedShips.evRemoved']; apOwn{slot} != null &amp;&amp; apOwn{slot}.ownShip != null"/>
    <bind name="watchDH" value="'apCrew{slot}'; ['apOwnedShips.evAdded', 'apOwnedShips.evRemoved', 'apOwn{slot}.ownShip.evCrewChanged']; apOwn{slot} != null &amp;&amp; apOwn{slot}.ownShip != null &amp;&amp; apOwn{slot}.ownShip.crewId &gt; 0"/>
""")
    available = ' || '.join(f'apHas{s}' for s, _ in ships)
    items.append(f"""
    <bind name="watch" value="'apHasFleet'; {available}"/>
""")
    return ''.join(items)


SETTING_HIT = """
<block className="AutoTaskSettingHit">
    <styleClass value="$Fullsize"/>
    <bind name="controller" value="'lesta.unbound.controls.UbInteractiveController'"/>
    <bind name="soundSet" value="'check_box'"/>
    <bind name="dispatch" value="'click'; _toggle; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP"/>
    <bind name="transition" value="rollOver; 0.11; {alpha: 0.01}; {alpha: 1}"/>
    <style><backgroundColor value="0x201CA8A2"/></style>
</block>
"""


WINDOW = """<block className="AutoTaskWindow">
""" + PREFS.replace('\t\t', '\t') + """\t<bind name="stageSize"/>
\t<style>
\t\t<width value="1px"/>
\t\t<height value="1px"/>
\t</style>
\t<bind name="left" value="apWindowOpen ? -8 : 0"/>
\t<bind name="top" value="apWindowOpen ? -8 : 0"/>
\t<bind name="style" value="'width'; apWindowOpen ? stageWidth + 16 : 1"/>
\t<bind name="style" value="'height'; apWindowOpen ? stageHeight + 16 : 1"/>
\t<bind name="style" value="'hitTest'; apWindowOpen"/>
\t<bind name="dispatch" value="'apClosing'; 'startHide'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.DOWN"/>
\t<bind name="instance" value="apWindowOpen ? 'AutoTaskModalWindow' : null; apWindowOpen ? {_headerText: '自动任务', _hideDivider: true, _contentElement: 'AutoTaskWindowContent'} : null"/>
</block>
<block className="AutoTaskWindowContent">
""" + PREFS.replace('\t\t', '\t')


def vanilla_block(markup, name):
    if markup.count('<block className="%s"' % name) != 1:
        raise ValueError(name + ' must be defined exactly once in the client markup')
    start = markup.index('<block className="%s"' % name)
    depth = 0
    for match in re.finditer(r'<block\b[^>]*?(/?)>|</block>', markup[start:]):
        tag = match.group(0)
        if tag.startswith('</'):
            depth -= 1
        elif not tag.endswith('/>'):
            depth += 1
        if depth == 0:
            return markup[start:start + match.end()]
    raise ValueError('unterminated block ' + name)


def build(markup):
    from tools import auto_task_plan_ui as plan
    for name in ('SmallModalWindow', 'CheckBox', 'DefaultButton', 'HorizontalDividerTwoPx'):
        if '<block className="%s"' % name not in markup:
            raise ValueError('client markup lacks ' + name)
    for name in ('text_input_stepper', 'ModalWindowConvertGoldContent'):
        if name not in markup:
            raise ValueError('client markup lacks ' + name)
    # Verbatim copy of the client's SmallModalWindow; only the mask/background fade-in is keyed to
    # addedToStage instead of startShow (the client's Python window layer fires startShow in the
    # same frame it adds the window; a markup-opened window can only fire it a frame later, which
    # showed the opaque mask for a frame before fading).
    modal = vanilla_block(markup, 'SmallModalWindow').replace(
        '<block className="SmallModalWindow">', '<block className="AutoTaskModalWindow">', 1)
    shows = modal.count("'startShow'")
    if shows != 3:
        raise ValueError('SmallModalWindow layout changed: %d startShow fades' % shows)
    modal = re.sub(r"'startShow';\s*0\.2;\s*0\.1;", "'addedToStage'; 0.2; 0;", modal)
    if modal.count("'addedToStage'; 0.2; 0;") != 3:
        raise ValueError('SmallModalWindow fade timing changed')
    original = vanilla_block(markup, 'PortSwitcher')
    inner = original.replace('<block className="PortSwitcher">', '<block>', 1)
    return ('<ui>\n<block className="PortSwitcher">\n'
            '\t<style>\n\t\t<height value="60px"/>\n\t\t<flow value="horizontal"/>\n\t</style>\n'
            '\t' + inner + '\n'
            '\t<block>\n\t\t<style>\n\t\t\t<width value="1280:16,1920:32aw"/>\n\t\t</style>\n\t</block>\n'
            '\t<block>\n\t\t<bind name="instance" value="\'AutoTaskButton\'; {}"/>\n\t</block>\n'
            '</block>\n' + BUTTON.replace('<bind name="name" value="\'buttonAutoTask\'"/>', '<bind name="name" value="\'buttonAutoTask\'"/>\n\t'+SELECTION) + WINDOW
            + plan.contents(sys.modules[__name__]) + SETTING_HIT + COUNT_KEY + modal + '\n</ui>\n')


def command_host(place):
    """Forward one port command of the research duty. 1 is the port bar, 2 an open confirmation window,
    3 the full-screen view of a line reset, which stays open below its confirmation.

    The client accepts a submission only from inside its own window, so all are needed.
    """
    # Two questions before a battle have no command of their own, only a button that the client knows
    # by its name. One like it, out of sight, gets the same click as the key bound to the real one.
    slot = '' if place != 2 else """
        <bind name="dispatch" value="'apCmdRun'; apCmdKind == 5 ? 'click' : null; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.DOWN"/>
        <block><bind name="instance" value="apCmdKind == 4 || apCmdKind == 5 ? 'DefaultButton' : null; {_name: 'btn_ok', _label: 'IDS_YES', _enabled: true, _defaultFocused: false}"/></block>
        <bind name="request" value="'apCmdRun'; apCmdKind == 3 ? 'setModernizations' : null; {shipId: apCmdArgs.shipId, slotId: apCmdArgs.slotId, modAdd: apCmdArgs.modAdd, mountFlag: apCmdArgs.mountFlag ? apCmdArgs.mountFlag : $root.mountFlag, unmountFlag: apCmdArgs.unmountFlag}"/>"""
    return f"""
    <block>
        <style><position value="absolute"/><width value="1px"/><height value="1px"/><alpha value="0"/><hitTest value="false"/></style>
        <bind name="primaryEntityDH" value="'apCmdOwner'; CC.mods_DataComponent; 'autotask.command'"/>
        <bind name="watchDH" value="'apCmd'; ['apCmdOwner.mods_DataComponent.evDataChanged']; apCmdOwner &amp;&amp; apCmdOwner.mods_DataComponent ? apCmdOwner.mods_DataComponent.data : null"/>
        <bind name="watch" value="'apCmdSeq'; apCmd &amp;&amp; apCmd.seq ? apCmd.seq : 0"/>
        <bind name="watch" value="'apCmdKind'; apCmd &amp;&amp; apCmd.host == {place} ? apCmd.kind : 0"/>
        <bind name="watch" value="'apCmdName'; apCmd &amp;&amp; apCmd.name ? apCmd.name : null"/>
        <bind name="watch" value="'apCmdArgs'; apCmd &amp;&amp; apCmd.args ? apCmd.args : null"/>
        <bind name="changeDispatch" value="apCmdSeq; 'apCmdRun'"/>
        <bind name="action" value="'apCmdRun'; apCmdKind == 1 ? apCmdName : null; apCmdArgs"/>
        <bind name="request" value="'apCmdRun'; apCmdKind == 2 ? apCmdName : null; apCmdArgs"/>{slot}
    </block>
"""


def build_focus(markup):
    # Independent of PortSwitcher, the task button and the ship carousel.
    # Preserve the client's settings button, including its hit target and layout.
    host = vanilla_block(markup, 'SettingsButtonPort')
    insert = """
    <block>
        <style><position value="absolute"/><width value="1px"/><height value="1px"/><alpha value="0"/><hitTest value="false"/></style>
        <bind name="primaryEntityDH" value="'apImeOwner'; CC.mods_DataComponent; 'autotask.selection'"/>
        <bind name="watchDH" value="'apImeData'; ['apImeOwner.mods_DataComponent.evDataChanged']; apImeOwner &amp;&amp; apImeOwner.mods_DataComponent ? apImeOwner.mods_DataComponent.data : null"/>
        <bind name="watch" value="'apImePhase'; apImeData &amp;&amp; apImeData.focusPhase ? apImeData.focusPhase : 0"/>
        <bind name="var" value="{apImeText: ''}"/>
        <bind name="changeDispatch" value="apImePhase; 'apImeChange'"/>
        <bind name="dispatch" value="'apImeChange'; apImePhase == 1 ? 'apImeIn' : (apImePhase == 2 ? 'apImeOut' : null); {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.DOWN"/>
        <bind name="watch" value="'apHome'; apImeData &amp;&amp; apImeData.openPort ? apImeData.openPort : 0"/>
        <bind name="changeDispatch" value="apHome; 'apHomeReady'"/>
        <bind name="action" value="'apHomeReady'; apHome == 1 ? 'navigateTo' : null; {route: SC.Ui_windows.ROUTE.MAIN}"/>
        <block className="text_area_default" type="native">
            <bind name="controller" value="'lesta.dialogs.ime.UbIMEWidgetInputController'; 0; 'apImeIn'; 'apImeOut'; 'apImeUnused'; 'apImeText'; 'apImeNone'"/>
            <bind name="name" value="'AutoTaskInputFocus'"/>
            <bind name="imeEnable" value="true"/>
            <bind name="ubFocus" value="0; false; true; false"/>
            <params><param name="maxChars" value="1"/><param name="restrict" value="0-9"/><param name="forceSelectionOnFocus" value="false"/></params>
            <style><width value="16px"/><height value="16px"/><hitTest value="false"/></style>
        </block>
    </block>
"""
    window, preview = vanilla_block(markup, 'SmallModalWindow'), vanilla_block(markup, 'ModalWindowParagonsDropBranch')
    return ('<ui>\n'+host.rsplit('</block>',1)[0].rstrip()+insert+command_host(1)+'</block>\n'
            +window.rsplit('</block>',1)[0].rstrip()+command_host(2)+'</block>\n'
            +preview.rsplit('</block>',1)[0].rstrip()+command_host(3)+'</block>\n</ui>').encode('utf-8')


def write_focus(markup):
    folder = ROOT/'sandbox/AutoTask/focus'
    folder.mkdir(parents=True, exist_ok=True)
    data = build_focus(markup)
    swf, count = compile_bindings(data)
    (folder/'input.xml').write_bytes(data)
    (folder/'AutoTaskInput.swf').write_bytes(swf)
    print('Input focus',len(data),len(swf),count)


def compile_bindings(xml_bytes):
    """UB1 binding expressions are precompiled (USSExpressions.swf); new ones need a mod SWF.

    Uses the ModForge UB1 compiler vendored in wows_stream_guard, the same offline path that
    builds StreamGuardPort031.swf, including its client-censored-string check.
    """
    import types
    import xml.etree.ElementTree as ET
    tools = Path('D:/code/wows_stream_guard/vendor/ModForge/PnFMods/ModForge')
    sys.path.insert(0, str(tools))
    previous = {k: sys.modules.get(k) for k in ('Paths', 'Codec')}
    try:
        sys.modules['Paths'] = types.ModuleType('Paths')
        sys.modules['Codec'] = types.SimpleNamespace(_u2=ET)
        import UssCompile, UssAbc, UssLex, UssXml, UssSet
        UssLex.str = bytes
        UssAbc.unicode = UssXml.unicode = UssSet.unicode = str
        UssAbc.unichr = chr
        UssSet.ord = lambda value: value if isinstance(value, int) else ord(value)
        UssCompile._CENSORED = tuple(v.encode('ascii') if isinstance(v, str) else v for v in UssCompile._CENSORED)
        import builtins
        builtins.basestring, builtins.unicode, builtins.unichr, builtins.long = str, str, chr, int
        import Ub1Lint
        findings = [f for f in Ub1Lint.lintDocument(ET.fromstring(xml_bytes)) if f.severity != Ub1Lint.WARN]
        if findings:
            raise ValueError('Ub1Lint refuses the markup:\n' + '\n'.join(map(repr, findings)))
        result, count = UssCompile.compileMarkup(['port'], {'port': xml_bytes})
        if not count:
            raise ValueError('empty AutoTask expression library')
        return bytes(result), count
    finally:
        sys.path.remove(str(tools))
        for k, v in previous.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


SWF = ROOT / 'sandbox/AutoTask/gui/unbound/flash/AutoTaskPort.swf'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', default='13699633')
    parser.add_argument('--game', type=Path, default=Path('D:/Games/World_of_Warships'))
    args = parser.parse_args()
    from client_resources import Resources
    from tools.auto_task_plan_ui import verify_box_art, verify_filter_art
    resources = Resources(args.game, args.build, 'gui')
    verify_box_art(resources)
    verify_filter_art(resources)
    markup = resources.read('gui/unbound/markup.xml').decode('utf-8')
    data = build(markup).encode('utf-8')  # LF line endings, like the vanilla-derived mod files
    import xml.dom.minidom
    xml.dom.minidom.parseString(data)
    swf, count = compile_bindings(data)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    SWF.parent.mkdir(parents=True, exist_ok=True)
    write_focus(markup)
    OUT.write_bytes(data)
    SWF.write_bytes(swf)
    print(OUT, len(data), 'bytes;', SWF.name, len(swf), 'bytes,', count, 'expressions')


if __name__ == '__main__':
    main()
