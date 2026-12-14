"""Build 13699633. Keep the player's actual ID distinct from the shared model."""

SCHLIEFFEN = 4074714928
VON_ZUCKERHOFF = 3319740208
PORT_SHIPS = {SCHLIEFFEN: '施里芬', VON_ZUCKERHOFF: '冯·祖克霍夫'}


def reviewed_ui_ship(frame, reference, build, formal_ui):
    """Share only the reviewed model, after checking the *actual* formal identity."""
    observed = ((frame.get('own_ship') or {}).get('parameter_binding') or {}).get('parameter_id')
    if formal_ui is None:
        return type(observed) is int and observed == reference
    return profile_matches(observed, reference, build) and formal_ui.matches(frame)


def supported_ship(parameter):
    return type(parameter) is int and parameter in PORT_SHIPS


def profile_matches(observed, reference, build):
    """The model is shared. The observed ship ID must not be rewritten."""
    if type(observed) is not int or type(reference) is not int:
        return False
    return observed==reference or (build=='13699633' and reference==SCHLIEFFEN and observed==VON_ZUCKERHOFF)
