"""Client command observations for tests only. Never used by a live host."""
from wows_autopilot.battle_keys import schema,preflight
from wows_autopilot.ship_identity import SHIP_CHOICES,SCHLIEFFEN

DEFAULT=dict(increase_speed='w',decrease_speed='s',rudder_port='q',rudder_starboard='e',
             scope='lshift',lock='x',zoom_in='pgup',zoom_out='pgdn',shoot='leftmouse',salvo=None,
             cursor='lcontrol',select_marker='leftmouse',secondary='p',ammo_1='1',ammo_2='2',launcher='3',
             ammo_4='4',instruction='f',switch_fire='f',depth='g',
             **{'consumable_'+str(i):key for i,key in enumerate('rtyui9')})


def table(**custom):
    keys={**DEFAULT,**custom}
    commands={}
    ids={}
    for key,option in keys.items():
        command,context,_=schema()['actions'][key]
        choices=[option] if isinstance(option,str) else option or ()
        commands[command]=[[j,ids.setdefault(v,len(ids)+1),v,0,context] for j,v in enumerate(choices)]
    return dict(schema=1,state='observed',commands=commands)


def state(profile=None,**settings):
    return dict(dict(schema=3,session='controls-test',toggle_vk=45,battle_controls=profile or table()),**settings)


def proof(pid=SCHLIEFFEN,profile=None):
    return preflight(state(profile),[dict(mode=2,ship_choice=SHIP_CHOICES.index(pid))])
