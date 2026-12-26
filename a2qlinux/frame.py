"""Extend Questlog's own colours into the remaining Wine frame (§6.14)."""

import re
import time

MEASUREMENT = re.compile(r"borderless: X11 window ([0-9]{1,10}), margin ([0-9]{1,2}|deferred)\.")


def measurement(lines):
    """Only trust a single, small inset measured by questlog_ctl on this launch."""
    matches = [match for line in lines if (match := MEASUREMENT.fullmatch(line))]
    if len(matches) == 1:
        xid = int(matches[0][1])
        margin = None if matches[0][2] == "deferred" else int(matches[0][2])
        if 0 < xid <= 0xffffffff and (margin is None or 0 < margin <= 8):
            return xid, margin
    return None


def fill(window, gc, width, height, margin):
    """Copy one adjacent column per side, then the last row including both corners."""
    if width <= 2 * margin or height <= margin:
        return
    for i in range(margin):
        window.copy_area(gc, window, margin, 0, 1, height - margin, i, 0)
        window.copy_area(gc, window, width - margin - 1, 0, 1, height - margin, width - i - 1, 0)
    for i in range(margin):
        window.copy_area(gc, window, 0, height - margin - 1, width, 1, 0, height - i - 1)


def _wait_for_restore(screen, X, state_atom, changes):
    """Wine may still be minimized when X11 maps the window. Ignore ordinary repaints."""
    while True:
        event = screen.next_event()
        if event.type == X.DestroyNotify:
            return False
        if (event.type in (X.MapNotify, X.ConfigureNotify)
                or (event.type == X.PropertyNotify and event.atom == state_atom)
                or (changes is not None and getattr(event, "damage", None) == changes)):
            time.sleep(0.25)
            return True


def watch(xid, margin, pids, measure=None):
    """Run in the existing tray helper thread until this exact window goes away."""
    from Xlib import X, Xatom, display
    from Xlib.ext import damage

    screen = display.Display()
    try:
        window = screen.create_resource_object("window", xid)
        pid_atom = screen.intern_atom("_NET_WM_PID")
        state_atom = screen.intern_atom("_NET_WM_STATE")
        enlarged = {screen.intern_atom("_NET_WM_STATE_" + state)
                    for state in ("FULLSCREEN", "MAXIMIZED_HORZ", "MAXIMIZED_VERT")}
        mask = X.StructureNotifyMask
        if margin is None:
            mask |= X.PropertyChangeMask
        window.change_attributes(event_mask=mask)
        if window.get_attributes().override_redirect:
            return
        screen.damage_query_version()
        changes = window.damage_create(damage.DamageReportNonEmpty)
        restore_damage = changes
        gc = window.create_gc(graphics_exposures=False)
        recheck = False
        while True:
            # DAMAGE sends one event for the initial window, then one per
            # batch. Allow Wine and Chromium to finish resizing and drawing.
            if not recheck:
                if screen.next_event().type == X.DestroyNotify:
                    return
                time.sleep(0.15)
            recheck = False
            while screen.pending_events():
                if screen.next_event().type == X.DestroyNotify:
                    return
            pid = window.get_full_property(pid_atom, Xatom.CARDINAL)
            if not pid or len(pid.value) != 1 or pid.value[0] not in pids:
                return
            state = window.get_full_property(state_atom, Xatom.ATOM)
            attrs = window.get_attributes()
            if (not attrs.override_redirect and attrs.map_state == X.IsViewable and window.get_wm_name() == "Questlog"
                    and not (state and enlarged.intersection(state.value))):
                if margin is None:
                    result = measure()
                    if not result or result[0] != xid:
                        return
                    margin = result[1]
                    if margin is None:
                        # Without a window manager the only sign of a restore
                        # can be a repaint. Allow one such retry, never a loop.
                        screen.damage_subtract(changes)
                        screen.flush()
                        if not _wait_for_restore(screen, X, state_atom, restore_damage):
                            return
                        restore_damage = None
                    else:
                        window.change_attributes(event_mask=X.StructureNotifyMask)
                    # Proton can take seconds to answer. Recheck the window
                    # and drain any queued destruction before drawing.
                    recheck = True
                    continue
                size = window.get_geometry()
                fill(window, gc, size.width, size.height, margin)
            # Include our own copies in this acknowledgement to avoid a loop.
            screen.damage_subtract(changes)
            screen.flush()
    finally:
        screen.close()
