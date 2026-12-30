"""External task mode, without modifying the port toolbar or shared USS settings."""
from . import key_settings

CAROUSEL = 'gui/unbound2/pc/carousel.unbound'
SCOPE = """
        (var apPortCollection:gfx = "$datahub.getCollection(CC.mods_DataComponent)")
        (var apPortEntity:gfx = "$datahub.getPrimaryEntity(CC.mods_DataComponent, 'autotask.selection')"
             (event "apPortCollection.evAdded") (event "apPortCollection.evRemoved"))
        (var apPortComponent:gfx = "apPortEntity ? apPortEntity.mods_DataComponent : null")
"""
LEGACY_ACTION = """
    (bindcall externalCall "apPortComponent && apPortComponent.data.shipId > 0 && !disableShipActions ? 'inputMapping.onAction' : ''"
       "['selectShip', {shipId: apPortComponent.data.shipId}]" init=false watch=false (event "apPortComponent.evDataChanged"))
    (bindcall externalCall "apPortComponent && apPortComponent.data.modeId > 0 && !disableShipActions ? 'inputMapping.onAction' : ''"
       "['setBattleType', {battleType: SC.Common.BATTLE_TYPES.EVENT_BATTLE, battleTypeGameParamId: apPortComponent.data.modeId}]" init=false watch=false (event "apPortComponent.evDataChanged"))
"""
# The UI's genuine Co-op parameter is 0, also the idle value on the mod
# bridge. Only a fresh -1 request dispatches the typed cooperative action.
MODE_ACTION = LEGACY_ACTION.replace('apPortComponent.data.modeId > 0',
    '(apPortComponent.data.modeId == -1 || apPortComponent.data.modeId == 4266503088)').replace(
    'SC.Common.BATTLE_TYPES.EVENT_BATTLE, battleTypeGameParamId: apPortComponent.data.modeId',
    'apPortComponent.data.modeId == -1 ? SC.Common.BATTLE_TYPES.COOPERATIVE_BATTLE : SC.Common.BATTLE_TYPES.EVENT_BATTLE, '
    'battleTypeGameParamId: apPortComponent.data.modeId == -1 ? 0 : apPortComponent.data.modeId')

DAILY_ACTION = MODE_ACTION + """
    (bindcall externalCall "apPortComponent && apPortComponent.data.openDaily == 1 && !disableShipActions ? 'inputMapping.onAction' : ''"
       "['navigateTo', {route: SC.Ui_windows.ROUTE.BARGE}]" init=false watch=false (event "apPortComponent.evDataChanged"))
"""

ACTION = DAILY_ACTION + """
    (bindcall externalCall "apPortComponent && apPortComponent.data.joinBattle == 1 && !disableShipActions && apQueueResource && !apQueueResource.accountResource.operationsLocked ? 'inputMapping.onAction' : ''"
       "['onBattleButtonClick', {}]" init=false watch=false (event "apPortComponent.evDataChanged"))
"""


def extend_carousel(raw, actions=ACTION):
    # Preserve the exact source including the encoding and line endings outside the two inserts.
    if b'autotask.selection' in raw:
        raise ValueError('duplicate carousel extension')
    scope=SCOPE
    if actions==ACTION:
        scope+='        (var apQueueResource:gfx = "$datahub.getSingleEntity(CC.accountResource)")\n'
    for anchor,block in [(b'(event ShipsCarouselScrollPrev)',scope),
                         (b'(bind name "\'carouselPlayerShips\'")',actions)]:
        if raw.count(anchor)!=1:
            raise ValueError('unrecognized carousel structure')
        raw=raw.replace(anchor,block.encode('ascii')+anchor)
    return raw


def selection_files(base, mode):
    target=base/CAROUSEL
    if not (base.parent/'idx/gui.idx').is_file() or mode=='internal' and not target.exists():
        return {}
    original=key_settings.resources(base.parent,'gui',{CAROUSEL})[CAROUSEL]
    generated=extend_carousel(original)
    if target.exists():
        if not target.resolve().is_relative_to(base.resolve()) or target.stat().st_size>1024*1024:
            raise ValueError('invalid carousel override')
        if target.read_bytes() not in (generated,extend_carousel(original,DAILY_ACTION),
                                       extend_carousel(original,MODE_ACTION),extend_carousel(original,LEGACY_ACTION)):
            if mode=='internal':return {}
            raise ValueError('其他模组已修改舰船列表，已保留原文件。请改用局内控制或解决船栏冲突。')
    return {CAROUSEL:generated if mode=='external' else None}
