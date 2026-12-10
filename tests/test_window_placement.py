"""Unit tests for Window Placement (Spec: next_features/pencere-yerlesimi.md K1–K8)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from capabilities import window_placement as wp


class TestWindowPlacement(unittest.TestCase):
    def setUp(self) -> None:
        wp.PLACED_STATE.clear()

    def test_k1_single_monitor_split(self) -> None:
        mons = [{"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": True}]
        br = {
            "window_id": 101,
            "title": "Blob Assistant — sample_project - Google Chrome",
            "wm_class": "google-chrome",
            "bounds": {"x": 0, "y": 32, "width": 1920, "height": 1048},
            "focused": True,
        }
        app_w = {"window_id": 202, "title": "Blender 5.3", "wm_class": "blender", "pid": 999, "bounds": {"x": 0, "y": 32, "width": 1920, "height": 1048}}
        plan = wp.compute_placement_plan(mons, app_w, br)
        self.assertEqual(plan["mode"], "single_split")
        # App on LEFT half (x=0, w=960), browser on RIGHT half (x=960, w=960), top panel 32px preserved!
        self.assertEqual(plan["app_rect"], (0, 32, 960, 1048))
        self.assertEqual(plan["browser_rect"], (960, 32, 960, 1048))
        self.assertEqual(plan["refocus_browser_id"], 101)
        self.assertFalse(plan["maximize_app"])

    def test_k2_two_monitors_browser_on_right_puts_app_on_left(self) -> None:
        mons = [
            {"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": False},
            {"index": 1, "x": 1920, "y": 0, "width": 1920, "height": 1080, "primary": True},
        ]
        br = {
            "window_id": 101,
            "title": "Blob Assistant — Local AI Hub - Google Chrome",
            "wm_class": "google-chrome",
            "bounds": {"x": 1920, "y": 32, "width": 1920, "height": 1048},
            "focused": True,
        }
        app_w = {"window_id": 202, "title": "Blender", "wm_class": "blender", "pid": 999, "bounds": {"x": 1920, "y": 32, "width": 1920, "height": 1048}}
        plan = wp.compute_placement_plan(mons, app_w, br)
        self.assertEqual(plan["mode"], "multi_other_monitor")
        self.assertEqual(plan["app_monitor"], 0)
        self.assertEqual(plan["app_rect"], (0, 0, 1920, 1080))
        self.assertTrue(plan["maximize_app"])
        self.assertIsNone(plan["browser_rect"])  # Browser untouched!
        self.assertEqual(plan["refocus_browser_id"], 101)

    def test_k2_two_monitors_browser_on_left_puts_app_on_right(self) -> None:
        mons = [
            {"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": False},
            {"index": 1, "x": 1920, "y": 0, "width": 1920, "height": 1080, "primary": True},
        ]
        br = {
            "window_id": 101,
            "title": "Blob Assistant — Project",
            "wm_class": "brave-browser",
            "bounds": {"x": 0, "y": 32, "width": 1920, "height": 1048},
            "focused": True,
        }
        app_w = {"window_id": 202, "title": "Blender", "wm_class": "blender", "pid": 999, "bounds": {"x": 0, "y": 0, "width": 1200, "height": 800}}
        plan = wp.compute_placement_plan(mons, app_w, br)
        self.assertEqual(plan["app_monitor"], 1)
        self.assertEqual(plan["app_rect"], (1920, 0, 1920, 1080))
        self.assertEqual(plan["refocus_browser_id"], 101)

    def test_k2_three_monitors_never_picks_browser_monitor(self) -> None:
        mons = [
            {"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": False},
            {"index": 1, "x": 1920, "y": 0, "width": 2560, "height": 1440, "primary": True},
            {"index": 2, "x": 4480, "y": 0, "width": 1920, "height": 1080, "primary": False},
        ]
        br = {"window_id": 101, "title": "Blob Assistant — Hub", "wm_class": "google-chrome", "bounds": {"x": 2000, "y": 40, "width": 1800, "height": 1000}}
        app_w = {"window_id": 202, "title": "Void", "wm_class": "void", "pid": 333, "bounds": {"x": 2000, "y": 40, "width": 1280, "height": 720}}
        plan = wp.compute_placement_plan(mons, app_w, br)
        self.assertNotEqual(plan["app_monitor"], 1)
        self.assertIn(plan["app_monitor"], (0, 2))

    def test_browser_not_found_adds_warning_and_picks_non_primary(self) -> None:
        mons = [
            {"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": False},
            {"index": 1, "x": 1920, "y": 0, "width": 1920, "height": 1080, "primary": True},
        ]
        app_w = {"window_id": 202, "title": "Blender", "wm_class": "blender", "pid": 999, "bounds": {"x": 1920, "y": 0, "width": 800, "height": 600}}
        plan = wp.compute_placement_plan(mons, app_w, None)
        self.assertEqual(plan["app_monitor"], 0)
        self.assertTrue(plan["warnings"])

    def test_k6_respects_manual_move_k7_warning_and_k8_off(self) -> None:
        mons = [
            {"index": 0, "x": 0, "y": 0, "width": 1920, "height": 1080, "primary": False},
            {"index": 1, "x": 1920, "y": 0, "width": 1920, "height": 1080, "primary": True},
        ]
        wins_before = [
            {"window_id": 101, "title": "Blob Assistant — Hub", "wm_class": "google-chrome", "pid": 10, "bounds": {"x": 1920, "y": 32, "width": 1920, "height": 1048}, "focused": True},
            {"window_id": 202, "title": "Blender 5.3", "wm_class": "blender", "pid": 999, "bounds": {"x": 1920, "y": 32, "width": 1920, "height": 1048}, "focused": True},
        ]
        wins_after = [
            {"window_id": 101, "title": "Blob Assistant — Hub", "wm_class": "google-chrome", "pid": 10, "bounds": {"x": 1920, "y": 32, "width": 1920, "height": 1048}, "focused": True},
            {"window_id": 202, "title": "Blender 5.3", "wm_class": "blender", "pid": 999, "bounds": {"x": 0, "y": 0, "width": 1920, "height": 1080}, "focused": False},
        ]
        with patch.object(wp, "get_monitors", return_value=mons), \
             patch.object(wp, "list_windows", side_effect=[wins_before, wins_before, wins_after, wins_after]), \
             patch.object(wp, "_move_resize_window", return_value=(True, "ok")) as mock_mv, \
             patch.object(wp, "activate_window", return_value=(True, "ok")) as mock_act, \
             patch.object(wp.time, "sleep", return_value=None):
            res1 = wp.place_app_window(999, "blender", hints=["blender"], timeout=1.0)
            self.assertIn("monitör #0", res1)
            self.assertEqual(mock_mv.call_count, 1)
            mock_act.assert_called_once_with(101)

            # K6: Second call while window 202 is alive must NOT move it again!
            res2 = wp.place_app_window(999, "blender", hints=["blender"], timeout=1.0)
            self.assertIn("korunuyor", res2)
            self.assertEqual(mock_mv.call_count, 1)

        # K7: No monitor backend -> honest warning
        wp.PLACED_STATE.clear()
        with patch.object(wp, "get_monitors", return_value=[]):
            res_fail = wp.place_app_window(999, "blender", timeout=0.5)
            self.assertIn("⚠️ pencere yerleştirilemedi", res_fail)

        # K8: Disabled via config -> empty string, zero backend calls
        with patch.object(wp.settings, "get", side_effect=lambda k, d=None: "off" if k == "capabilities.window_placement" else d):
            self.assertEqual(wp.place_app_window(999, "blender", timeout=0.5), "")

    def test_ignores_text_editor_or_nautilus_with_my_assistant_in_title(self) -> None:
        wins = [
            {"window_id": 1, "title": "problems.md (~/Works/Agent/My_Assistant/problems) - Text Editor", "wm_class": "org.gnome.TextEditor", "app_id": "org.gnome.TextEditor.desktop", "focused": False, "hidden": False},
            {"window_id": 2, "title": "My_Assistant", "wm_class": "org.gnome.Nautilus", "app_id": "org.gnome.Nautilus.desktop", "focused": False, "hidden": False},
            {"window_id": 3, "title": "Blob Assistant — Local AI Hub - Google Chrome", "wm_class": "google-chrome", "app_id": "google-chrome.desktop", "focused": True, "hidden": False},
        ]
        br = wp.find_assistant_browser_window(wins)
        self.assertIsNotNone(br)
        self.assertEqual(br["window_id"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
