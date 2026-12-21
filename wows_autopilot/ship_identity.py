"""Build 13699633. Keep the player's actual ID distinct from the shared model."""

SCHLIEFFEN = 4074714928
VON_ZUCKERHOFF = 3319740208
LIBERTAD = 4284429648
NAPOLI = 3760109296
NAPOLI_B = 3676223216
LATOUCHE_TREVILLE = 3539908432
MARCEAU = 4074649424
KLEBER = 4179507024
KNIFE_SHIPS = frozenset((MARCEAU,KLEBER))
PORT_SHIPS = {SCHLIEFFEN: '施里芬', VON_ZUCKERHOFF: '冯·祖克霍夫',
              LIBERTAD: '自由', NAPOLI: '那不勒斯', NAPOLI_B: '那不勒斯B',
              LATOUCHE_TREVILLE: '拉图什·特雷维尔', MARCEAU: '玛索', KLEBER: '克莱贝尔'}
# Stable player preferences, independent of the visual order of UI rows.
SHIP_CHOICES = (None,SCHLIEFFEN,VON_ZUCKERHOFF,LIBERTAD,NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE,MARCEAU,KLEBER)


def desired_ship(choice):
    if type(choice) is not int or not 0<=choice<len(SHIP_CHOICES):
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
    if actual is not None:
        return (build=='13699633' and reference in (SCHLIEFFEN,actual) and supported_ship(actual)
                and observed==actual and formal_ui.matches(frame))
    return profile_matches(observed, reference, build) and formal_ui.matches(frame)


def supported_ship(parameter):
    return type(parameter) is int and parameter in PORT_SHIPS


def unlimited_damage_control(parameter):
    """Current build's reviewed surface-ship roster. Unknown profiles must not inherit this."""
    return supported_ship(parameter) and parameter not in (SCHLIEFFEN,VON_ZUCKERHOFF)


def profile_matches(observed, reference, build):
    """The model is shared. The observed ship ID must not be rewritten."""
    if type(observed) is not int or type(reference) is not int:
        return False
    return observed==reference or (build=='13699633' and reference==SCHLIEFFEN and observed==VON_ZUCKERHOFF)
