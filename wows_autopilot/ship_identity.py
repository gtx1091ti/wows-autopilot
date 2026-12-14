"""Build 13699633. Keep the player's actual ID distinct from the shared model."""

SCHLIEFFEN = 4074714928
VON_ZUCKERHOFF = 3319740208
PORT_SHIPS = {SCHLIEFFEN: '施里芬', VON_ZUCKERHOFF: '冯·祖克霍夫'}


def supported_ship(parameter):
    return type(parameter) is int and parameter in PORT_SHIPS
