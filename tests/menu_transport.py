"""A successful menu send for port-flow tests. No desktop or OS calls."""
def deliver_menu_press(point, *, before_press=None, reserve_press=None):
    if before_press:
        before_press()
    if reserve_press:
        reserve_press()
        if before_press:
            before_press()
