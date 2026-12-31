"""Resolve an own-ship consumable command, without an assumed keyboard layout."""

# Keep these separate from the unconditional input catalogue. A custom key
# requires a per-action, per-observation permit. Never permit helm, weapon,
# secondary, camera or emergency-stop keys, or a chord containing modifiers.
SLOT_COMMANDS = frozenset('CMD_CONSUMABLE_'+str(i) for i in range(6))
INSTRUCTION_COMMAND = 'CMD_ACTIVATE_RAGE_MODE'
DEPTH_COMMAND = 'CMD_AMMO_SLOT_G'
FIRE_MODE_COMMAND = 'CMD_TOGGLE_FIRE_MODE'
CONSUMABLE_VK = {
    **{k: ord(k.upper()) for k in 'bfgijklnortuvyz056789'},
    **{'f%d'%i:111+i for i in range(1,12) if i!=4},
    **{'numpad%d'%i:96+i for i in range(10)},
}


def _choices(data, *, instruction=False, depth=False, fire_mode=False, keys=CONSUMABLE_VK):
    command = data.get('command_binding')
    name = data.get('cmd_name')
    names = (DEPTH_COMMAND,) if depth else (INSTRUCTION_COMMAND,) if instruction else SLOT_COMMANDS
    context = 'ship' if depth else 'rageMode' if instruction else 'watercraft'
    if fire_mode:
        if instruction or depth:return []
        names,context=(FIRE_MODE_COMMAND,),'switchFireMode'
    if (not isinstance(command,dict) or command.get('state')!='observed'
            or not isinstance(name,str) or name not in names or (instruction and depth)
            or type(command.get('command_id')) is not int or command['command_id']<0
            or not isinstance(command.get('keys'),list) or len(command['keys'])>2):
        return []
    choices = []
    for item in command['keys']:
        if (not isinstance(item,dict) or type(item.get('index')) is not int
                or item['index'] not in (0,1) or type(item.get('entity_id')) is not int
                or type(item.get('code')) is not int or item['code']<=0
                or not isinstance(item.get('key'),str) or item['key'] not in keys
                or type(item.get('mods')) is not int or item['mods']!=0
                or item.get('context')!=context):
            continue
        choices.append(dict(command=name,command_id=command['command_id'],index=item['index'],
                            entity_id=item['entity_id'],key=item['key'],code=item['code'],
                            context=item['context'],mods=item['mods']))
    return sorted(choices,key=lambda o:o['index'])


def observed_control(ui, peers, *, instruction=False, depth=False, fire_mode=False, frame=None):
    """Return the exact command & engine key identity for prepress and ACK."""
    # A formerly reserved physical key may have been freed by a custom
    # helm layout. Only admit it with the complete, matching client table.
    profile=((frame or {}).get('components') or {}).get('battle_controls')
    if profile is not None:
        from .battle_keys import resolve,schema,UnboundControls
        from .fleet_weapons import own_id
        from .ship_identity import supported_ship
        pid=own_id(frame)
        if not supported_ship(pid):return None,'unknown_controls_owner'
        try:layout=resolve(profile,pid,profile.get('toggle',255))
        except (UnboundControls,TypeError,AttributeError):return None,'unconfirmed_action_table'
        matched=[v for k,v in layout.items() if schema()['actions'][k][0]==ui.get('cmd_name')]
        if len(matched)!=1:return None,'unconfirmed_consumable_action'
        button=matched[0]
        exact=[q for q in _choices(ui,instruction=instruction,depth=depth,fire_mode=fire_mode,
                 keys={button.key}) if q['index']==button.index and q['code']==button.code]
        return (exact[0],None) if len(exact)==1 else (None,'unconfirmed_consumable_key')
    choices = _choices(ui, instruction=instruction, depth=depth, fire_mode=fire_mode)
    if not choices:
        return None, 'no_supported_bound_consumable_key'
    occupied = [o for p in peers if p is not ui
                for o in _choices(p, instruction=p.get('cmd_name')==INSTRUCTION_COMMAND,
                                  depth=p.get('cmd_name')==DEPTH_COMMAND,
                                  fire_mode=p.get('cmd_name')==FIRE_MODE_COMMAND)]
    for choice in choices:
        if (sum(o['index']==choice['index'] for o in choices)==1 and
                not any(other[field]==choice[field] for other in occupied
                        for field in ('command','command_id','entity_id','key','code'))):
            return choice, None
    return None, 'ambiguous_consumable_command_or_key'


def command_peers(frame):
    rows = ((frame.get('components') or {}).get('global') or {}).get('battleConsumable')
    if not isinstance(rows,list):
        return []
    peers = [r['data'] for r in rows if isinstance(r,dict) and isinstance(r.get('data'),dict)]
    mode = (frame.get('own_ship') or {}).get('main_fire_mode')
    if isinstance(mode,dict) and mode.get('cmd_name')==FIRE_MODE_COMMAND:
        peers.append(mode)
    instruction = (frame.get('own_ship') or {}).get('combat_instruction')
    if isinstance(instruction,dict) and instruction.get('cmd_name')==INSTRUCTION_COMMAND:
        peers.append(instruction)
    for item in ((frame.get('components') or {}).get('global') or {}).get('weapon') or ():
        data=item.get('data') if isinstance(item,dict) else None
        if isinstance(data,dict) and data.get('type')==5 and data.get('cmd_name')==DEPTH_COMMAND:
            peers.append(data)
    return peers


def command_for_identity(frame, identity):
    """Intent only. Full identity, charge and lock checks precede each input."""
    peers = command_peers(frame)
    if identity.get('command')==INSTRUCTION_COMMAND:
        slot=(frame.get('own_ship') or {}).get('combat_instruction')
        if not isinstance(slot,dict) or slot not in peers or slot.get('name')!=identity['ident']:
            return None
        return observed_control(slot,peers,instruction=True,frame=frame)[0]
    slots = [p for p in peers if p.get('ident')==identity['ident'] and p.get('id')==identity['id']]
    if len(slots)!=1:
        return None
    return observed_control(slots[0],peers,frame=frame)[0]
