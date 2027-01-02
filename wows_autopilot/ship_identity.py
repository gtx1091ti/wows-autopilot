"""Build 13699633. Keep the player's actual ID distinct from the shared model."""

SCHLIEFFEN = 4074714928
VON_ZUCKERHOFF = 3319740208
LIBERTAD = 4284429648
NAPOLI = 3760109296
NAPOLI_B = 3676223216
LATOUCHE_TREVILLE = 3539908432
MARCEAU = 4074649424
BARBIANO = 3550361328
KHABAROVSK = 4179506640
DELNY = 3864933840
OPEN_WATER_GUNBOATS = (MARCEAU, BARBIANO, KHABAROVSK, DELNY)
GUNBOATS = frozenset(OPEN_WATER_GUNBOATS)
KLEBER = 4179507024
KLEBER_CLR = 3445503824
KLEBER_TE = 3435018064
KLEBER_FAMILY = (KLEBER, KLEBER_CLR, KLEBER_TE)
KNIFE_SHIPS = frozenset(KLEBER_FAMILY)
DUTY_DESTROYERS = KNIFE_SHIPS | GUNBOATS
IPIRANGA = 4276041040
LOS_ANDES = 4274992464
DEUTSCHLAND = 4278105904
ADMIRAL_SCHEER = 4277057328
KNESEBECK = 4276008752
MANTEUFFEL = 4274960176
PRINZ_ADALBERT = 4284397360
MACKENSEN = 4078909232
PRINZ_HEINRICH = 4077860656
ZIETEN = 4076812080
PRINZ_RUPPRECHT = 4075763504
PAN_AMERICAN_BATTLESHIPS = (IPIRANGA, LOS_ANDES)
GERMAN_LARGE_CRUISERS = (DEUTSCHLAND, ADMIRAL_SCHEER, KNESEBECK, MANTEUFFEL, PRINZ_ADALBERT)
SCHLIEFFEN_LINE = (MACKENSEN, PRINZ_HEINRICH, ZIETEN, PRINZ_RUPPRECHT)
MODULE_FLEET = frozenset(PAN_AMERICAN_BATTLESHIPS+GERMAN_LARGE_CRUISERS+SCHLIEFFEN_LINE)
LIMITED_DAMAGE_CONTROL = frozenset((SCHLIEFFEN, VON_ZUCKERHOFF, *GERMAN_LARGE_CRUISERS, *SCHLIEFFEN_LINE))
PORT_SHIPS = {SCHLIEFFEN: '施里芬', VON_ZUCKERHOFF: '冯·祖克霍夫',
              LIBERTAD: '自由', NAPOLI: '那不勒斯', NAPOLI_B: '那不勒斯B',
              LATOUCHE_TREVILLE: '拉图什·特雷维尔',
              IPIRANGA: '伊皮兰加', LOS_ANDES: '安第斯',
              DEUTSCHLAND: '德意志', ADMIRAL_SCHEER: '舍尔', KNESEBECK: '克尼塞伯克',
              MANTEUFFEL: '曼陀菲尔', PRINZ_ADALBERT: '阿达尔伯特亲王',
              MACKENSEN: '马肯森', PRINZ_HEINRICH: '海因里希亲王', ZIETEN: '齐滕', PRINZ_RUPPRECHT: '鲁普雷希特亲王',
              KLEBER: '克莱贝尔', KLEBER_CLR: '克莱贝尔 炫彩', KLEBER_TE: '克莱贝尔 TE',
              MARCEAU: '玛索', BARBIANO: '阿诺',
              KHABAROVSK: '哈巴罗夫斯克', DELNY: '德尔尼'}
# Stable player preferences, independent of the visual order of UI rows.
# Slot 7 is retired (Marceau). Do not compact the remaining choices or
# interpret the hole as the explicit any-ship choice at 0.
SHIP_CHOICES = (None,SCHLIEFFEN,VON_ZUCKERHOFF,LIBERTAD,NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE,
                None,KLEBER,IPIRANGA,LOS_ANDES,ADMIRAL_SCHEER,KNESEBECK,MANTEUFFEL,PRINZ_ADALBERT,
                PRINZ_HEINRICH,ZIETEN,PRINZ_RUPPRECHT,KLEBER_CLR,KLEBER_TE,*OPEN_WATER_GUNBOATS,
                MACKENSEN,DEUTSCHLAND)
DUTY_CHOICES = frozenset(i for i,p in enumerate(SHIP_CHOICES) if not i or p is not None)


def desired_ship(choice):
    if type(choice) is not int or choice not in DUTY_CHOICES:
        raise ValueError('unknown duty ship choice')
    return SHIP_CHOICES[choice]


def reviewed_ui_ship(frame, reference, build, formal_ui):
    """Share only the reviewed model, after checking the *actual* formal identity."""
    observed = ((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
    if formal_ui is None:
        return type(observed) is int and observed == reference
    # Reuse only same-build UI semantics after the formal plan binds an
    # actual hull and ammunition. This never aliases its steering profile.
    actual=getattr(formal_ui,'parameter_id',None)
    if actual is not None and not supported_ship(actual):
        from .fixed_training import TrialBattery
        return (type(formal_ui) is TrialBattery and build=='13699633' and reference==SCHLIEFFEN
                and actual==observed and formal_ui.matches(frame))
    if actual is not None:
        return (build=='13699633' and reference in (SCHLIEFFEN,actual) and supported_ship(actual)
                and observed==actual and formal_ui.matches(frame))
    return profile_matches(observed, reference, build) and formal_ui.matches(frame)


def supported_ship(parameter):
    return type(parameter) is int and parameter in PORT_SHIPS


def unlimited_damage_control(parameter):
    """Current build's reviewed surface-ship roster. Unknown profiles must not inherit this."""
    return supported_ship(parameter) and parameter not in LIMITED_DAMAGE_CONTROL


def profile_matches(observed, reference, build):
    """The model is shared. The observed ship ID must not be rewritten."""
    if type(observed) is not int or type(reference) is not int:
        return False
    return observed==reference or (build=='13699633' and reference==SCHLIEFFEN and observed==VON_ZUCKERHOFF)
