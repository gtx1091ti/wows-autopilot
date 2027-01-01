"""Physical actions are resolved against the current client, never a default layout.

The stock 13699633 scheme supplies command names and contexts only. The
client's mapping table supplies key identities. Do not infer a binding from
keyboard position, a ship icon or the text shown on a button.
"""
from .client_data import profile as client_profile
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
from threading import RLock
from time import time

from .ship_identity import PORT_SHIPS, KNIFE_SHIPS, desired_ship
from .ship_roles import role_for
from .operator_keys import KEYS as TOGGLE_KEYS
from .fleet_weapons import BUILD,battery

NATIVE_KEYS={
    **{c:ord(c.upper()) for c in 'abcdefghijklmnopqrstuvwxyz0123456789'},
    **{'f%d'%i:111+i for i in range(1,13)},
    **{'numpad%d'%i:96+i for i in range(10)},
    'lshift':160,'rshift':161,'lcontrol':162,'rcontrol':163,
    'space':32,'tab':9,'insert':45,'delete':46,'home':36,'end':35,
    'pgup':33,'pgdn':34,'uparrow':38,'downarrow':40,'leftarrow':37,'rightarrow':39,
    'minus':189,'equals':187,'comma':188,'period':190,'slash':191,'backslash':220,
    'semicolon':186,'apostrophe':222,'lbracket':219,'rbracket':221,'grave':192,
    'multiply':106,'add':107,'subtract':109,'decimal':110,'divide':111,
}
MOUSE_KEYS={'leftmouse':'left','rightmouse':'right','middlemouse':'middle','mouse3':'x1','mouse4':'x2'}
EXTENDED=frozenset(('rcontrol','insert','delete','home','end','pgup','pgdn',
                    'uparrow','downarrow','leftarrow','rightarrow','divide'))
# The old tokens continue to describe axes in the planner, its lease,
# pending ACKs and old recordings. Only this boundary converts to hardware.
LOGICAL={'w':'increase_speed','s':'decrease_speed','q':'rudder_port','e':'rudder_starboard',
         'shift':'scope','x':'lock','1':'ammo_1','2':'ammo_2','3':'launcher',
         '4':'ammo_4','p':'secondary','ctrl':'cursor'}
SLOT_ACTIONS={f'consumable_{i}' for i in range(6)}|{'instruction','switch_fire','depth'}


class UnboundControls(ValueError):
    pass


@lru_cache(maxsize=1)
def schema():
    data=json.loads((Path(__file__).resolve().parents[1]/'assets/fleet/duty-controls.json').read_bytes())
    if (data.get('schema')!=1 or data.get('build')!=BUILD or
            set(data.get('slots',{}))!={str(k) for k in PORT_SHIPS}):
        raise UnboundControls('当前版本的按键校准表不可用')
    return data


def commands_for(pid):
    role=role_for(pid)
    if role.ship_class!='Destroyer':
        yield from ('secondary','cursor','select_marker')
    yield from ('increase_speed','decrease_speed','rudder_port','rudder_starboard',
                'scope','lock','zoom_in','zoom_out','shoot')
    arm=battery(pid)
    if role.main_ammunition=='HE' or arm['torpedo']:yield 'ammo_1'
    if arm['torpedo']:
        yield 'launcher'
        if role.main_ammunition!='HE':yield 'ammo_2'
    if pid in KNIFE_SHIPS:yield 'depth'
    if arm.get('instruction'):yield 'instruction'
    if 'CS_ALT' in arm['shells']:yield 'switch_fire'
    for i in schema()['slots'][str(pid)]:yield 'consumable_'+str(i)


@dataclass(frozen=True)
class Button:
    action:str
    key:str
    code:int
    index:int

    @property
    def vk(self):
        return NATIVE_KEYS.get(self.key)

    @property
    def hardware(self):
        return ('mouse',MOUSE_KEYS[self.key]) if self.key in MOUSE_KEYS else ('key',self.key)


def _choices(rows,action,toggle):
    command,context,_=schema()['actions'][action]
    slots=rows.get(command)
    if not isinstance(slots,list) or len(slots)>2:return ()
    candidates=[]
    for slot in slots:
        if not isinstance(slot,(tuple,list)) or len(slot)!=5:continue
        index,code,name,mods,observed=slot
        if (type(index) is not int or index not in (0,1) or observed!=context or
                type(code) is not int or code<=0 or type(mods) is not int or mods!=0 or
                not isinstance(name,str) or name not in NATIVE_KEYS and name not in MOUSE_KEYS):
            continue
        if NATIVE_KEYS.get(name) in (0x7b,toggle):continue  # F12 must always stop the host
        candidates.append(Button(action,name,code,index))
    if len({s.index for s in candidates})!=len(candidates):return ()
    return sorted(candidates,key=lambda x:x.index)


def _collides(a,b):
    # A marker is selected only while the free cursor is down.
    if {a.action,b.action} in ({'shoot','select_marker'},{'salvo','select_marker'}):
        return False
    return a.code==b.code or a.hardware==b.hardware


def resolve(profile,pid,toggle):
    if (not isinstance(profile,dict) or profile.get('schema')!=1 or
            profile.get('state')!='observed' or not isinstance(profile.get('commands'),dict)
            or type(toggle) is not int or not 0<toggle<256):
        raise UnboundControls('等待游戏按键设置，请在港口确认模组已加载')
    rows=profile['commands']
    requests=list(commands_for(pid))
    choices={a:_choices(rows,a,toggle) for a in requests}
    # On the current client the same trigger can be exposed both as
    # CMD_SHOOT and as its double-click gesture CMD_SHOOT_SALVO.
    # A single press is a salvo only on an independent physical binding.
    separate=[s for s in _choices(rows,'salvo',toggle)
              if not any(_collides(s,b) for b in choices['shoot'])]
    if separate:
        requests.append('salvo')
        choices['salvo']=separate
    missing=[a for a in requests if not choices[a]]
    if missing:
        names='、'.join(schema()['actions'][k][2] for k in missing)
        raise UnboundControls(PORT_SHIPS[pid]+' 的按键未绑定、与接管键冲突或无法确认：'+names)
    selected={}
    # Prefer primary bindings. Try the remaining alternative if a command
    # competes for the only possible key of another active action.
    todo=sorted(requests,key=lambda k:len(choices[k]))
    def place(i):
        if i==len(todo):return True
        action=todo[i]
        for key in choices[action]:
            if any(_collides(key,v) for v in selected.values()):continue
            selected[action]=key
            if place(i+1):return True
            del selected[action]
        return False
    if not place(0):
        failed=[a for a in requests if any(_collides(i,j) for i in choices[a]
                for b in requests if a!=b for j in choices[b])]
        raise UnboundControls(PORT_SHIPS[pid]+' 按键冲突，请检查'+'、'.join(
            schema()['actions'][k][2] for k in failed))
    return selected


def plan_ships(cards):
    from .duty_plan import allowed_ship
    selected=set()
    for card in cards:
        requested=desired_ship(card['ship_choice'])
        candidates=[requested] if requested is not None else PORT_SHIPS
        selected.update(k for k in candidates if allowed_ship(k,card['mode']))
    if not selected:raise UnboundControls('没有可校准的任务舰船')
    return sorted(selected)


def preflight(state,cards):
    if not isinstance(state,dict) or not state.get('session') or state.get('key_capture'):
        raise UnboundControls('按键设置正在编辑或港口会话不可用')
    profile=state.get('battle_controls')
    toggle=state.get('toggle_vk')
    if type(toggle) is not int or toggle not in TOGGLE_KEYS:
        raise UnboundControls('当前接管键无效，请确认客户端按键设置')
    ships=plan_ships(cards)
    for pid in ships:resolve(profile,pid,toggle)
    return dict(schema=1,build=client_profile.build(),session=state['session'],toggle=toggle,ships=ships,profile=profile)


def read_port(source):
    # Never accept a persistent copy of an earlier successful check.
    try:
        data=(Path(source).parent/'AutoTask'/'auto-task.json').read_bytes()
        if len(data)>65536:raise ValueError()
        state=json.loads(data)
        age=time()-float(state.get('at'))
        if state.get('schema')!=3 or not -5<=age<=6:raise ValueError()
        return state
    except (OSError,ValueError,TypeError,AttributeError) as exc:
        raise UnboundControls('客户端按键快照已过期，请回港重试') from exc


def check_before_queue(source,expected,card):
    actual=preflight(read_port(source),[card])
    if (not expected or actual['session']!=expected.get('session') or
            actual['toggle']!=expected.get('toggle')):
        raise UnboundControls('值守会话或接管键已变化，请重新开始')
    for pid in actual['ships']:
        if (pid not in expected['ships'] or
                resolve(actual['profile'],pid,actual['toggle'])!=resolve(expected['profile'],pid,expected['toggle'])):
            raise UnboundControls('当前按键已变化，请重新开始以重新校准')

def verify_plan(proof,pid):
    if (not isinstance(proof,dict) or proof.get('schema')!=1 or proof.get('build')!=client_profile.build() or
            not proof.get('session') or not isinstance(proof.get('ships'),list) or pid not in proof['ships']
            or type(proof.get('toggle')) is not int or proof['toggle'] not in TOGGLE_KEYS
            or not isinstance(proof.get('profile'),dict)):
        raise UnboundControls('缺少本次任务的港口按键校准')
    return resolve(proof['profile'],pid,proof['toggle'])


class BattleKeys:
    """One port calibration, repeatedly corroborated by this ship's HUD.

    Buttons in 'held' are the actual down events, including pending helm
    key-ups. A remap, missing sample or lost focus must never redirect a
    release to another key.
    """
    def __init__(self,proof,pid):
        self._edges=RLock()
        self.pid=pid
        self.selected=verify_plan(proof,pid)
        self.toggle=proof['toggle']
        self.held={}
        self.checked=False
        self.last=None
        self.revision=0
        self.preflight=self.selected.copy()

    def control_view(self,frame):
        """Attach the port reservation only to the host's derived input view."""
        components=frame.get('components') or {}
        profile=components.get('battle_controls')
        if not isinstance(profile,dict):return frame
        return dict(frame,components=dict(components,battle_controls=dict(profile,toggle=self.toggle)))

    def observe(self,frame):
        with self._edges:
            self._observe(frame)

    def _observe(self,frame):
        from .fleet_weapons import own_id
        self.checked=False
        if own_id(frame)!=self.pid:
            raise UnboundControls('按键所属舰船变化')
        profile=(frame.get('components') or {}).get('battle_controls')
        if profile is None:
            raise UnboundControls('缺少战斗内按键回执')
        if profile!=self.last:
            current=resolve(profile,self.pid,self.toggle)
            # The port and battle command ids may be rebuilt on entry.
            # Their semantic action and actual physical codes must agree.
            if self.last is None and current!=self.preflight:
                raise UnboundControls('港口与战斗按键不一致，请回港重新校准')
            if current!=self.selected:
                self.revision+=1
                self.selected=current
            self.last=profile
        self.checked=True

    def action(self,name):
        if not self.checked or name not in self.selected:
            raise UnboundControls('操作未通过当前按键复核 '+name)
        return self.selected[name]

    def slot(self,identity):
        cmd=identity['command']
        action=next((k for k in SLOT_ACTIONS if schema()['actions'][k][0]==cmd),None)
        item=self.action(action or cmd)
        if (item.key!=identity.get('key') or item.code!=identity.get('code') or
                item.index!=identity.get('index') or identity.get('mods')!=0):
            raise UnboundControls('武器或消耗品按键变化，等待新观测')
        return '@'+action

    def command(self,kind,token):
        if kind=='mouse':
            return 'select_marker' if ('key','ctrl') in self.held else 'shoot'
        if token.startswith('@'):return token[1:]
        try:return LOGICAL[token]
        except KeyError as exc:raise UnboundControls('未声明的战斗操作 '+token) from exc

    def send(self,backend,event,token,operator=None):
        # Independent helm releases and the camera/fire owner may run on
        # different threads. Keep the press ledger and native edge atomic.
        with self._edges:
            return self._edge(backend,event,token,operator)

    def _edge(self,backend,event,token,operator):
        kind,phase=event.split('_')
        pair=(kind,token)
        if phase=='up':
            held=self.held.get(pair)
            if held is not None:
                physical,code=held.hardware
                backend.send(physical+'_up',code)
                del self.held[pair]
            return
        if phase!='down':raise ValueError('unknown control edge')
        action=self.command(kind,token)
        selected=self.action(action)
        if selected.vk and selected.vk==getattr(operator,'toggle_vk',None):
            raise UnboundControls('按键与当前接管键冲突')
        if any(x.hardware==selected.hardware for x in self.held.values()):
            raise UnboundControls('按键仍在使用')
        self.held[pair]=selected
        physical,code=selected.hardware
        backend.send(physical+'_down',code)
