"""Generate the port "自动任务" button and its native-style settings window.

Layout (feedback.md 40, rev. 3): the vanilla PortSwitcher block is read from the selected build
and kept intact as the first child of the override (no controller on the override root: a
shared-scope controller made the vanilla port button highlight with ours). The button is its
own className (own scope, own controller). Clicking it sets the user preference
chatBoxWidth.gtxap_open=1, which opens AutoTaskWindow through the window tooltip layer; the
window copies the "兑换银币" pattern: SmallModalWindow (blurred mask, short header, staggered
appear/hide animations) around AutoTaskWindowContent with native CheckBox rows, a
text_input_stepper for the battle count and three DefaultButtons (开始任务/停止任务, 保存, 取消).
Draft values live in a local var until 保存/开始任务 write them as gtxap_* preferences; 开始任务
also bumps gtxap_run, 停止任务 bumps gtxap_halt. The AutoTask mod mirrors them for the guest
daemon and publishes the daemon status as the 'autotask.state' data entity.
Never modifies the client.
"""
import argparse
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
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
\t\t<bind name="watch" value="'apRunning'; apData != null &amp;&amp; apData.running == true"/>
\t\t<bind name="watch" value="'apStatus'; apData &amp;&amp; apData.status ? apData.status : '值守进程未运行'"/>
""".format(s=SECTION)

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
\t\t<bind name="text" value="apRunning ? apStatus : '点击设置'"/>
\t</block>
</block>
""".format(s=SECTION)


def appear(order):
    return ("\t\t<bind name=\"appear\" value=\"'addedToStage'; 0; 0; {{alpha: 0}}; {{alpha: 0}}; {e}.OUT_QUAD\"/>\n"
            "\t\t<bind name=\"appear\" value=\"'lagAfterAddedToStage'; 0.15; {o}*0.075; {{alpha: 0, top: 10}}; {{alpha: 1, top: 0}}; {e}.OUT_QUAD\"/>\n"
            "\t\t<bind name=\"appear\" value=\"'startHide'; 0.15; {o}*0.055; {{alpha: 1, top: 0}}; {{alpha: 0, top: -10}}; {e}.IN_QUAD\"/>\n"
            ).format(o=order, e=EASE)


DIVIDER = """\t\t<block className="HorizontalDividerTwoPx">
\t\t\t<style>
\t\t\t\t<width value="100%"/>
\t\t\t\t<height value="2px"/>
\t\t\t\t<backgroundSize value="fill"/>
\t\t\t\t<backgroundImage value="url:../service_kit/dividers/divider_h.png"/>
\t\t\t</style>
\t\t</block>
"""


def check_row(order, var, event, label, hint):
    return "\t<block>\n" + appear(order) + (
            "\t\t<style>\n\t\t\t<width value=\"100%\"/>\n\t\t\t<marginBottom value=\"14px\"/>\n\t\t</style>\n"
            "\t\t<bind name=\"catch\" value=\"'{ev}'; {{{v}: !({v})}}\"/>\n"
            "\t\t<block>\n"
            "\t\t\t<bind name=\"instance\" value=\"'CheckBox'; {{_isChecked: {v}, _label: '{label}', _dispatch: '{ev}', _maxTfWidth: 420}}\"/>\n"
            "\t\t</block>\n"
            "\t\t<block type=\"text\">\n"
            "\t\t\t<style>\n\t\t\t\t<marginLeft value=\"28px\"/>\n\t\t\t\t<marginTop value=\"2px\"/>\n"
            "\t\t\t\t<width value=\"440px\"/>\n\t\t\t\t<multiline value=\"true\"/>\n\t\t\t</style>\n"
            "\t\t\t<styleClass value=\"$TextDefault13NM\"/>\n"
            "\t\t\t<bind name=\"class\" value=\"'$FontColorStrongBlueish'\"/>\n"
            "\t\t\t<bind name=\"text\" value=\"'{hint}'\"/>\n"
            "\t\t</block>\n"
            "\t</block>\n").format(v=var, ev=event, label=label, hint=hint)


def save(pref, expr):
    return "\t<bind name=\"action\" value=\"'{{ev}}'; 'setUserPref'; {{{{name: '{s}', subName: '{p}', value: {x}}}}}\"/>\n".format(
        s=SECTION, p=pref, x=expr)


SAVES = (save('gtxap_login', 'apDLogin ? 1 : 0') + save('gtxap_exit', 'apDExit ? 1 : 0') +
         save('gtxap_guard', 'apDGuard ? 1 : 0') + save('gtxap_count', 'apDCount'))


def button(label, event, name, focus, enabled='true', margin='16px'):
    return ("\t\t<block>\n\t\t\t<style>\n\t\t\t\t<width value=\"139px\"/>\n\t\t\t\t<marginRight value=\"{m}\"/>\n\t\t\t</style>\n"
            "\t\t\t<bind name=\"instance\" value=\"'DefaultButton'; {{_width: '139px', _name: '{n}', _enabled: {en}, "
            "_label: {l}, _dispatch: {ev}, _focusIndex: {f}, _defaultFocused: false}}\"/>\n\t\t</block>\n"
            ).format(m=margin, n=name, en=enabled, l=label, ev=event, f=focus)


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
""" + PREFS.replace('\t\t', '\t') + """\t<bind name="var" value="{apDLogin: apSection != null &amp;&amp; apSection.gtxap_login == 1, apDExit: apSection != null &amp;&amp; apSection.gtxap_exit == 1, apDGuard: apSection == null || apSection.gtxap_guard != 0, apDCount: apSection != null &amp;&amp; apSection.gtxap_count &gt; 0 ? apSection.gtxap_count : 0}"/>
\t<bind name="watch" value="'apNextRun'; (apSection != null &amp;&amp; apSection.gtxap_run &gt; 0 ? apSection.gtxap_run : 0) % 1000 + 1"/>
\t<bind name="watch" value="'apNextHalt'; (apSection != null &amp;&amp; apSection.gtxap_halt &gt; 0 ? apSection.gtxap_halt : 0) % 1000 + 1"/>
""" + SAVES.format(ev='apSave') + SAVES.format(ev='apStart') + """\t<bind name="action" value="'apStart'; 'setUserPref'; {name: '%(s)s', subName: 'gtxap_run', value: apNextRun}"/>
\t<bind name="action" value="'apHalt'; 'setUserPref'; {name: '%(s)s', subName: 'gtxap_halt', value: apNextHalt}"/>
\t<bind name="action" value="'apCommitClose'; 'setUserPref'; {name: '%(s)s', subName: 'gtxap_open', value: 0}"/>
\t<bind name="dispatch" value="'apSave'; 'apClosing'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP"/>
\t<bind name="dispatch" value="'apStart'; 'apClosing'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP"/>
\t<bind name="dispatch" value="'apHalt'; 'apClosing'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP"/>
\t<bind name="dispatch" value="'apCancel'; 'apClosing'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.UP"/>
\t<bind name="dispatch" value="'apSave'; 'apCommitClose'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.NONE; 0.35"/>
\t<bind name="dispatch" value="'apStart'; 'apCommitClose'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.NONE; 0.35"/>
\t<bind name="dispatch" value="'apHalt'; 'apCommitClose'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.NONE; 0.35"/>
\t<bind name="dispatch" value="'apCancel'; 'apCommitClose'; {}; SC.Common.UBSCOPE_EVENT_DIRECTIONS.NONE; 0.35"/>
\t<bind name="lag" value="'lagAfterAddedToStage'; null; true; 0.4; 'addedToStage'; 3; SC.Common.UBSCOPE_EVENT_DIRECTIONS.DOWN"/>
\t<style>
\t\t<width value="472"/>
\t\t<align value="center"/>
\t</style>
\t<block>
""" % {'s': SECTION} + appear(1.5) + """\t\t<style>
\t\t\t<width value="100%"/>
\t\t\t<marginBottom value="18px"/>
\t\t\t<flow value="horizontal"/>
\t\t</style>
\t\t<block type="text">
\t\t\t<styleClass value="$TextDefault"/>
\t\t\t<bind name="class" value="'$FontColorStrongBlueish'"/>
\t\t\t<style><multiline value="false"/></style>
\t\t\t<bind name="text" value="'当前状态：'"/>
\t\t</block>
\t\t<block type="text">
\t\t\t<styleClass value="$TextDefault"/>
\t\t\t<bind name="class" value="apRunning ? '$FontColorTurquoise' : '$FontColorWhite'"/>
\t\t\t<style><multiline value="false"/></style>
\t\t\t<bind name="text" value="apStatus"/>
\t\t</block>
\t</block>
""" + check_row(2, 'apDLogin', 'apTglLogin', '登录即开启自动任务', '进入港口后自动开始任务，无需再点开始。') \
    + check_row(2.5, 'apDExit', 'apTglExit', '打完自动退出游戏', '达到设定局数后关闭游戏客户端。') \
    + check_row(3, 'apDGuard', 'apTglGuard', '前台守护', "任务运行期间保持游戏窗口在前台并持有焦点。局外按 ' + (apData != null &amp;&amp; apData.toggleKey ? apData.toggleKey : 'Insert') + ' 立即停止任务，需重新开始。") \
    + """\t<block>
""" + appear(3.5) + """\t\t<style>
\t\t\t<flow value="horizontal"/>
\t\t\t<width value="100%"/>
\t\t\t<height value="40px"/>
\t\t\t<marginTop value="2px"/>
\t\t</style>
\t\t<block type="text">
\t\t\t<styleClass value="$TextDefault17NM"/>
\t\t\t<style>
\t\t\t\t<marginTop value="9px"/>
\t\t\t\t<multiline value="false"/>
\t\t\t\t<alpha value="0.9"/>
\t\t\t</style>
\t\t\t<bind name="text" value="'一次打多少局'"/>
\t\t</block>
\t\t<block>
\t\t\t<style>
\t\t\t\t<marginLeft value="12px"/>
\t\t\t</style>
\t\t\t<block className="text_input_stepper" type="native">
\t\t\t\t<style>
\t\t\t\t\t<width value="120px"/>
\t\t\t\t</style>
\t\t\t\t<params>
\t\t\t\t\t<param name="actAsButton" value="true"/>
\t\t\t\t\t<param name="maxChars" value="3"/>
\t\t\t\t\t<param name="restrict" value="0-9"/>
\t\t\t\t\t<param name="enabled" value="true"/>
\t\t\t\t\t<param name="maxCheckEnabled" value="true"/>
\t\t\t\t</params>
\t\t\t\t<bind name="sync" value="'text'; 'changedWithCorrection'; 'apDCount'"/>
\t\t\t\t<bind name="maxValue" value="999"/>
\t\t\t\t<bind name="ubFocus" value="1; false; true; true"/>
\t\t\t\t<bind name="name" value="'AutoTaskCountInput'"/>
\t\t\t</block>
\t\t</block>
\t</block>
\t<block type="text">
""" + appear(3.5) + """\t\t<style>
\t\t\t<marginTop value="4px"/>
\t\t\t<marginBottom value="20px"/>
\t\t\t<width value="440px"/>
\t\t\t<multiline value="true"/>
\t\t</style>
\t\t<styleClass value="$TextDefault13NM"/>
\t\t<bind name="class" value="'$FontColorStrongBlueish'"/>
\t\t<bind name="text" value="apDCount &gt; 0 ? '打满 ' + apDCount + ' 局后结束任务；填 0 表示不限局数。' : '当前为不限局数，直到手动停止；填写数字可限定局数。'"/>
\t</block>
\t<block>
""" + appear(3.5) + """\t\t<style>
\t\t\t<width value="100%"/>
\t\t\t<marginBottom value="-2px"/>
\t\t</style>
""" + DIVIDER + """\t</block>
\t<block>
""" + appear(4) + """\t\t<style>
\t\t\t<marginTop value="16px"/>
\t\t\t<width value="100%"/>
\t\t\t<align value="center"/>
\t\t\t<flow value="horizontal"/>
\t\t</style>
""" + button("apRunning ? '停止任务' : '开始任务'", "apRunning ? 'apHalt' : 'apStart'", 'btn_ap_start', 2) \
    + button("'保存'", "'apSave'", 'btn_ap_save', 3) \
    + button("'取消'", "'apCancel'", 'btn_ap_cancel', 4, margin='0px') + """\t</block>
</block>
"""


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
            '</block>\n' + BUTTON + WINDOW + modal + '\n</ui>\n')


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
    markup = Resources(args.game, args.build, 'gui').read('gui/unbound/markup.xml').decode('utf-8')
    data = build(markup).encode('utf-8')  # LF line endings, like the vanilla-derived mod files
    import xml.dom.minidom
    xml.dom.minidom.parseString(data)
    swf, count = compile_bindings(data)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    SWF.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(data)
    SWF.write_bytes(swf)
    print(OUT, len(data), 'bytes;', SWF.name, len(swf), 'bytes,', count, 'expressions')


if __name__ == '__main__':
    main()
