import sys
from types import SimpleNamespace
import unittest
from unittest import mock

from a2qlinux import frame


class FrameTest(unittest.TestCase):
    def test_require_one_valid_measurement_from_the_windows_helper(self):
        hint = "borderless: X11 window 79691782, margin 3."
        self.assertEqual(frame.measurement(["hide-tray: hidden", hint]), (79691782, 3))
        for lines in ([], [hint, hint], ["borderless: no standard frame to remove."],
                      [hint.replace("79691782", "0")], [hint.replace("3.", "0.")],
                      [hint.replace("3.", "90.")], [hint + " extra"]):
            with self.subTest(lines=lines):
                self.assertIsNone(frame.measurement(lines))

    def test_wait_for_a_measurement_when_the_window_starts_minimized(self):
        self.assertEqual(frame.measurement(["borderless: X11 window 123, margin deferred."]), (123, None))

    def test_copy_only_the_measured_margin_including_the_bottom_corners(self):
        for width, height, margin in ((12, 8, 3), (16, 5, 1), (21, 17, 5)):
            with self.subTest(size=(width, height, margin)):
                pixels = [[(x, y) for x in range(width)] for y in range(height)]
                window = mock.Mock()
                gc = object()

                def copy(context, src, x, y, w, h, dx, dy):
                    self.assertIs(context, gc)
                    self.assertIs(src, window)
                    for row in range(h):
                        for col in range(w):
                            pixels[dy + row][dx + col] = pixels[y + row][x + col]

                window.copy_area.side_effect = copy
                frame.fill(window, gc, width, height, margin)
                for y, row in enumerate(pixels):
                    for x, pixel in enumerate(row):
                        self.assertEqual(pixel, (min(max(x, margin), width - margin - 1),
                                                 min(y, height - margin - 1)))

    def test_do_not_draw_when_there_is_no_client_area(self):
        window = mock.Mock()
        for width, height, margin in ((6, 8, 3), (8, 3, 3), (8, 6, 0)):
            frame.fill(window, None, width, height, margin)
        window.copy_area.assert_not_called()


class WatchTest(unittest.TestCase):
    def setUp(self):
        xlib = mock.Mock()
        self.enterContext(mock.patch.dict(sys.modules, {"Xlib": xlib, "Xlib.ext": mock.Mock()}))
        self.enterContext(mock.patch.object(frame.time, "sleep"))
        self.x = xlib.X
        self.x.StructureNotifyMask = 1 << 17
        self.x.PropertyChangeMask = 1 << 22
        self.screen = xlib.display.Display.return_value
        self.screen.intern_atom.side_effect = lambda name: name
        self.screen.pending_events.return_value = 0
        self.window = self.screen.create_resource_object.return_value
        self.window.get_attributes.return_value = SimpleNamespace(override_redirect=False, map_state=self.x.IsViewable)
        self.window.get_wm_name.return_value = "Questlog"
        self.window.get_geometry.return_value = SimpleNamespace(width=800, height=600)
        self.pid = 42
        self.states = []
        self.window.get_full_property.side_effect = lambda atom, kind: SimpleNamespace(
            value=[self.pid] if atom == "_NET_WM_PID" else self.states)

    def follow(self):
        self.screen.next_event.side_effect = [SimpleNamespace(type=event)
                                              for event in (self.x.MapNotify, self.x.DestroyNotify)]
        frame.watch(123, 3, {42})

    def test_draw_then_acknowledge_and_stop_on_destroy(self):
        self.follow()
        self.screen.create_resource_object.assert_called_once_with("window", 123)
        self.assertEqual(self.window.copy_area.call_count, 9)
        self.screen.damage_subtract.assert_called_once_with(self.window.damage_create.return_value)
        self.screen.close.assert_called_once()

    def test_stop_if_the_window_is_destroyed_during_the_wait(self):
        self.screen.pending_events.return_value = 1
        self.follow()
        self.window.copy_area.assert_not_called()
        self.screen.close.assert_called_once()

    def test_leave_overlays_unmapped_windows_and_unrelated_owners_alone(self):
        attrs = self.window.get_attributes.return_value
        attrs.override_redirect = True
        self.follow()
        attrs.override_redirect = False
        attrs.map_state = self.x.IsUnmapped
        self.follow()
        attrs.map_state = self.x.IsViewable
        self.window.get_wm_name.return_value = "Other"
        self.follow()
        self.window.get_wm_name.return_value = "Questlog"
        self.pid = 43
        self.follow()
        self.window.copy_area.assert_not_called()

    def test_skip_maximized_and_fullscreen(self):
        for state in ("FULLSCREEN", "MAXIMIZED_VERT", "MAXIMIZED_HORZ"):
            self.states = ["_NET_WM_STATE_" + state]
            self.follow()
        self.window.copy_area.assert_not_called()

    def test_skip_a_window_that_becomes_unmanaged_on_remap(self):
        self.window.get_attributes.side_effect = [
            SimpleNamespace(override_redirect=False),
            SimpleNamespace(override_redirect=True, map_state=self.x.IsViewable)]
        self.follow()
        self.window.copy_area.assert_not_called()

    def test_restore_then_repaint_with_updated_geometry(self):
        self.screen.next_event.side_effect = [SimpleNamespace(type=event) for event in
                                              (self.x.MapNotify, self.x.ConfigureNotify, 110, self.x.DestroyNotify)]
        self.window.get_full_property.side_effect = [
            SimpleNamespace(value=[42]), SimpleNamespace(value=["_NET_WM_STATE_MAXIMIZED_VERT"]),
            SimpleNamespace(value=[42]), None, SimpleNamespace(value=[42]), None, SimpleNamespace(value=[42]), None]
        self.window.get_geometry.side_effect = [SimpleNamespace(width=800, height=600),
                                                SimpleNamespace(width=960, height=640)]
        measure = mock.Mock(return_value=(123, 3))
        with mock.patch.object(frame, "fill") as paint:
            frame.watch(123, None, {42}, measure)
        measure.assert_called_once_with()
        self.assertEqual([call.args[2:] for call in paint.call_args_list], [(800, 600, 3), (960, 640, 3)])

    def test_never_use_a_deferred_measurement_from_another_window(self):
        self.screen.next_event.return_value.type = self.x.MapNotify
        frame.watch(123, None, {42}, lambda: (999, 3))
        self.window.copy_area.assert_not_called()

    def test_wait_for_restore_if_wine_still_reports_minimized(self):
        events = (self.x.MapNotify, 110, self.x.ConfigureNotify, 110, self.x.DestroyNotify)
        self.screen.next_event.side_effect = [SimpleNamespace(type=event) for event in events]
        measure = mock.Mock(side_effect=[(123, None), (123, 3)])
        frame.watch(123, None, {42}, measure)
        self.assertEqual(measure.call_count, 2)
        self.assertGreater(self.window.copy_area.call_count, 0)

    def test_only_one_extra_measurement_when_restoring_only_emits_damage(self):
        damage = SimpleNamespace(type=110, damage=self.window.damage_create.return_value)
        self.screen.next_event.side_effect = [damage, damage, damage, damage, SimpleNamespace(type=self.x.DestroyNotify)]
        measure = mock.Mock(return_value=(123, None))
        frame.watch(123, None, {42}, measure)
        self.assertEqual(measure.call_count, 2)
        self.window.copy_area.assert_not_called()
