"""Semantic one-frame input selection; no input backend and no target selection."""
from copy import deepcopy


def choose_input(*,auxiliary,view_action,navigation_key,desired_controls,navigation_due,urgent_navigation):
    navigation={'kind':'navigation','key':navigation_key,'desired':dict(desired_controls)} if navigation_key and navigation_due else None
    if urgent_navigation and navigation:return navigation
    if auxiliary:return deepcopy(auxiliary)
    if navigation:return navigation
    if urgent_navigation:return None
    return deepcopy(view_action)
