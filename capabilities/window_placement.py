"""
Smart Window Placement for Agent-Launched Desktop Applications (Spec: K1–K8).

Ensures that whenever Blob Assistant opens a desktop application (Blender, GIMP, game engines, etc.):
  K1. Single monitor: App takes LEFT half, Blob Assistant browser takes RIGHT half; focus returns to browser.
  K2. Multi-monitor: App NEVER opens on the browser's monitor — placed maximized on another monitor.
  K3. Focus preservation: Keyboard focus stays in Blob Assistant's browser window.
  K4. No re-open / thrashing: Reuses existing windows; never spawns duplicates.
  K6. Respect user's manual moves: Places each app window ONLY on initial launch (`PLACED_STATE`).
  K7. Honest warnings: Never fails silently — returns `⚠️ pencere yerleştirilemedi: <reason>`.
  K8. Configurable via `capabilities.window_placement: auto | off`.

Backend priority order:
  1. Own GNOME Shell extension (`com.myassistant.WindowControl`)
  2. Fallback GNOME Shell extension (`com.openai.Codex.WindowControl`)
  3. X11 fallback (`wmctrl` / `xdotool`) on non-Wayland sessions
"""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import shutil
import sys
import subprocess
import time
from typing import Any

from config.settings import settings

log = logging.getLogger("my_assistant.window_placement")

DBUS_BACKENDS: tuple[tuple[str, str, str], ...] = (
    ("my-assistant-gnome", "com.myassistant.WindowControl", "/com/myassistant/WindowControl"),
    ("codex-gnome", "com.openai.Codex.WindowControl", "/com/openai/Codex/WindowControl"),
)

ASSISTANT_TITLE_PREFIX = "Blob Assistant"
# Window titles that identify the assistant UI (older builds used "Blob Assistant")
ASSISTANT_TITLE_HINTS = ("blob assistant", "my_assistant")


def _is_assistant_title(title: Any) -> bool:
    low = str(title or "").lower()
    return any(h in low for h in ASSISTANT_TITLE_HINTS)
BROWSER_CLASS_HINTS = ("brave", "chrome", "chromium", "firefox", "vivaldi", "edge", "zen")

# Tracks already-placed app windows so manual user repositions are NEVER overridden (K6)
PLACED_STATE: dict[str, dict[str, Any]] = {}


def _gui_env() -> dict[str, str]:
    env = os.environ.copy()
    uid = os.getuid() if hasattr(os, "getuid") else 0
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    if "DBUS_SESSION_BUS_ADDRESS" not in env:
        bus_sock = f"/run/user/{uid}/bus"
        if os.path.exists(bus_sock):
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus_sock}"
    if "DISPLAY" not in env:
        env["DISPLAY"] = ":0"
    return env


def _parse_gdbus_string(raw: str) -> str:
    """Parse a gdbus `(s,)` GVariant tuple output into the inner Python string."""
    txt = (raw or "").strip()
    if not txt:
        return ""
    try:
        val = ast.literal_eval(txt)
        if isinstance(val, tuple) and val and isinstance(val[0], str):
            return val[0]
        if isinstance(val, str):
            return val
    except Exception:
        pass
    # Fallback strip outer ('...',) or ("...",)
    if txt.startswith("(") and txt.endswith(",)"):
        inner = txt[1:-2].strip()
        if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in ("'", '"'):
            q = inner[0]
            return inner[1:-1].replace(f"\\{q}", q).replace("\\\\", "\\")
    return txt


def _parse_gdbus_bool_msg(raw: str) -> tuple[bool, str]:
    txt = (raw or "").strip()
    m = re.match(r"^\(\s*(true|false)\s*,\s*(.*)\s*\)$", txt, re.I | re.S)
    if m:
        ok = m.group(1).lower() == "true"
        msg = _parse_gdbus_string(f"({m.group(2)},)")
        return ok, msg
    return ("true" in txt.lower()), txt


def _gdbus_call(dest: str, path: str, iface: str, method: str, args: list[str] | None = None, timeout: float = 3.5) -> tuple[bool, str]:
    if not shutil.which("gdbus"):
        return False, "gdbus not installed"
    cmd = ["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", f"{iface}.{method}"]
    if args:
        cmd.extend(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=_gui_env())
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or f"rc={r.returncode}").strip()
        return True, r.stdout.strip()
    except Exception as exc:
        return False, str(exc)


def _detect_dbus_backend() -> tuple[str, str, str] | None:
    for label, dest, path in DBUS_BACKENDS:
        ok, _ = _gdbus_call(dest, path, dest, "GetMonitorLayout", timeout=2.0)
        if ok:
            return label, dest, path
    return None


def get_monitors() -> list[dict[str, Any]]:
    """Return monitor list: `[{index, x, y, width, height, primary, scale}, ...]`."""
    be = _detect_dbus_backend()
    if be:
        _, dest, path = be
        ok, raw = _gdbus_call(dest, path, dest, "GetMonitorLayout")
        if ok:
            try:
                data = json.loads(_parse_gdbus_string(raw))
                if isinstance(data, list) and data:
                    return data
            except Exception as exc:
                log.debug("Monitor layout JSON parse failed: %s", exc)

    # X11 fallback via xrandr
    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland" and shutil.which("xrandr"):
        try:
            out = subprocess.check_output(["xrandr", "--query"], text=True, timeout=3, env=_gui_env())
            mons: list[dict[str, Any]] = []
            for line in out.splitlines():
                if " connected" not in line:
                    continue
                m = re.search(r"(\d+)x(\d+)\+(\d+)\+(\d+)", line)
                if m:
                    mons.append(
                        {
                            "index": len(mons),
                            "x": int(m.group(3)),
                            "y": int(m.group(4)),
                            "width": int(m.group(1)),
                            "height": int(m.group(2)),
                            "primary": " primary " in line,
                            "scale": 1,
                        }
                    )
            if mons:
                return mons
        except Exception:
            pass
    return []


def list_windows() -> list[dict[str, Any]]:
    """Return open normal windows with `window_id, title, app_id, wm_class, pid, bounds, focused`."""
    be = _detect_dbus_backend()
    if be:
        _, dest, path = be
        ok, raw = _gdbus_call(dest, path, dest, "ListWindows")
        if ok:
            try:
                data = json.loads(_parse_gdbus_string(raw))
                if isinstance(data, list):
                    return data
            except Exception as exc:
                log.debug("ListWindows JSON parse failed: %s", exc)

    # X11 fallback via wmctrl -lpG
    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland" and shutil.which("wmctrl"):
        try:
            out = subprocess.check_output(["wmctrl", "-lpGx"], text=True, timeout=3, env=_gui_env())
            wins: list[dict[str, Any]] = []
            for line in out.splitlines():
                parts = line.split(None, 8)
                if len(parts) < 9:
                    continue
                wid_hex, ws, pid_s, x, y, w, h, wcls, title = parts
                wins.append(
                    {
                        "window_id": int(wid_hex, 16),
                        "title": title.strip(),
                        "app_id": wcls,
                        "wm_class": wcls,
                        "pid": int(pid_s) if pid_s.isdigit() else 0,
                        "bounds": {"x": int(x), "y": int(y), "width": int(w), "height": int(h)},
                        "workspace": int(ws) if ws.lstrip("-").isdigit() else 0,
                        "focused": False,
                        "hidden": False,
                        "backend": "x11-wmctrl",
                    }
                )
            return wins
        except Exception:
            pass
    return []


def _move_resize_window(win_id: int, x: int, y: int, w: int, h: int, *, maximize_monitor: int | None = None) -> tuple[bool, str]:
    be = _detect_dbus_backend()
    if be:
        label, dest, path = be
        if label == "my-assistant-gnome":
            if maximize_monitor is not None:
                ok, raw = _gdbus_call(dest, path, dest, "MaximizeWindow", [str(int(win_id)), str(int(maximize_monitor))])
                if ok:
                    return _parse_gdbus_bool_msg(raw)
            ok, raw = _gdbus_call(
                dest, path, dest, "MoveResizeWindow",
                [str(int(win_id)), str(int(x)), str(int(y)), str(int(w)), str(int(h))],
            )
            if ok:
                return _parse_gdbus_bool_msg(raw)
            return False, raw

        # Fallback: Codex GNOME extension exposes separate MoveWindow + ResizeWindow.
        # CRITICAL GNOME/Mutter quirk: `MoveWindow` does NOT call `unmaximize()`, so Mutter silently
        # ignores `move_frame()` on maximized windows (like Blender!). Calling `ResizeWindow` FIRST
        # unmaximizes the window, THEN `MoveWindow` moves it across monitors, THEN `ResizeWindow` fills target!
        unmax_w = max(640, int(w) - 80)
        unmax_h = max(480, int(h) - 80)
        _gdbus_call(dest, path, dest, "ResizeWindow", [str(int(win_id)), str(unmax_w), str(unmax_h)])
        time.sleep(0.18)
        ok1, raw1 = _gdbus_call(dest, path, dest, "MoveWindow", [str(int(win_id)), str(int(x)), str(int(y))])
        if not ok1:
            return False, raw1
        b1, m1 = _parse_gdbus_bool_msg(raw1)
        if not b1:
            return False, m1
        time.sleep(0.15)
        ok2, raw2 = _gdbus_call(dest, path, dest, "ResizeWindow", [str(int(win_id)), str(int(w)), str(int(h))])
        if not ok2:
            return False, raw2
        b2, m2 = _parse_gdbus_bool_msg(raw2)
        if not b2:
            return False, m2
        # Final MoveWindow pass in case ResizeWindow clamped near monitor edge
        time.sleep(0.12)
        _gdbus_call(dest, path, dest, "MoveWindow", [str(int(win_id)), str(int(x)), str(int(y))])
        return True, m2

    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland" and shutil.which("wmctrl"):
        wid_hex = hex(int(win_id))
        try:
            subprocess.run(["wmctrl", "-i", "-r", wid_hex, "-b", "remove,maximized_vert,maximized_horz"], timeout=2, env=_gui_env())
            r = subprocess.run(["wmctrl", "-i", "-r", wid_hex, "-e", f"0,{int(x)},{int(y)},{int(w)},{int(h)}"], capture_output=True, text=True, timeout=3, env=_gui_env())
            if maximize_monitor is not None:
                subprocess.run(["wmctrl", "-i", "-r", wid_hex, "-b", "add,maximized_vert,maximized_horz"], timeout=2, env=_gui_env())
            return (r.returncode == 0), (r.stderr or "ok").strip()
        except Exception as exc:
            return False, str(exc)

    return False, "GNOME WindowControl eklentisi veya wmctrl bulunamadı"


def activate_window(win_id: int) -> tuple[bool, str]:
    be = _detect_dbus_backend()
    if be:
        _, dest, path = be
        ok, raw = _gdbus_call(dest, path, dest, "ActivateWindow", [str(int(win_id))])
        if ok:
            return _parse_gdbus_bool_msg(raw)
        return False, raw
    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland" and shutil.which("wmctrl"):
        r = subprocess.run(["wmctrl", "-i", "-a", hex(int(win_id))], capture_output=True, text=True, timeout=3, env=_gui_env())
        return (r.returncode == 0), (r.stderr or "ok").strip()
    return False, "no window activation backend"


def _monitor_for_window(win: dict[str, Any], monitors: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not monitors:
        return None
    b = win.get("bounds") or {}
    cx = int(b.get("x", 0)) + max(0, int(b.get("width", 0))) // 2
    cy = int(b.get("y", 0)) + max(0, int(b.get("height", 0))) // 2
    for m in monitors:
        mx, my, mw, mh = int(m["x"]), int(m["y"]), int(m["width"]), int(m["height"])
        if mx <= cx < mx + mw and my <= cy < my + mh:
            return m
    # Fallback: closest monitor center
    return min(
        monitors,
        key=lambda m: abs((m["x"] + m["width"] // 2) - cx) + abs((m["y"] + m["height"] // 2) - cy),
    )


def find_assistant_browser_window(windows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Locate the browser window running Blob Assistant UI (Spec §4.2).
    IMPORTANT: Must be an actual browser (`wm_class`/`app_id` matches BROWSER_CLASS_HINTS)
    so a Text Editor or Nautilus window displaying `~/Works/Agent/Blob Assistant` is NEVER mistaken for the browser!
    """
    wins = windows if windows is not None else list_windows()
    if not wins:
        return None

    def _is_browser(w: dict[str, Any]) -> bool:
        cls = f"{w.get('wm_class', '')} {w.get('app_id', '')}".lower()
        return any(h in cls for h in BROWSER_CLASS_HINTS)

    # 1. Browser window whose title contains Blob Assistant (prefer focused if multiple)
    titled = [w for w in wins if _is_browser(w) and _is_assistant_title(w.get("title"))]
    if titled:
        return next((w for w in titled if w.get("focused")), titled[0])
    # 2. Currently focused browser window
    for w in wins:
        if w.get("focused") and _is_browser(w):
            return w
    # 3. Any non-hidden browser window
    for w in wins:
        if not w.get("hidden") and _is_browser(w):
            return w
    return None


def _matches_app(win: dict[str, Any], pid: int | None, hints: list[str] | None) -> bool:
    if pid and int(win.get("pid") or 0) == int(pid):
        return True
    if hints:
        hay = f"{win.get('app_id', '')} {win.get('wm_class', '')} {win.get('title', '')}".lower()
        for h in hints:
            hs = (h or "").strip().lower()
            if hs and len(hs) >= 2 and hs in hay:
                # Never confuse the browser running Blob Assistant with the target app!
                if _is_assistant_title(win.get("title")) and hs not in ("chrome", "brave", "firefox"):
                    continue
                return True
    return False


def is_app_already_open(app: str, hints: list[str] | None = None, windows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Check whether a window for `app` is already open (K4)."""
    wins = windows if windows is not None else list_windows()
    all_hints = list(hints or []) + [app]
    for w in wins:
        if _matches_app(w, None, all_hints):
            return w
    return None


def find_window_by_pid(
    pid: int | None,
    *,
    hints: list[str] | None = None,
    timeout: float = 12.0,
    poll_interval: float = 0.3,
) -> dict[str, Any] | None:
    """Poll `list_windows()` until a window matching `pid` or `hints` appears."""
    deadline = time.monotonic() + max(0.5, timeout)
    while time.monotonic() < deadline:
        wins = list_windows()
        # Prefer exact PID match first
        if pid:
            for w in wins:
                if int(w.get("pid") or 0) == int(pid):
                    return w
        if hints:
            for w in wins:
                if _matches_app(w, None, hints):
                    return w
        time.sleep(poll_interval)
    return None


def compute_placement_plan(
    monitors: list[dict[str, Any]],
    app_win: dict[str, Any],
    browser_win: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    Pure deterministic planner implementing K1, K2, K3 — easy to unit test across 1/2/3+ monitors!
    Returns dict:
      {
        "mode": "single_split" | "multi_other_monitor",
        "app_rect": (x, y, w, h),
        "app_monitor": int,
        "maximize_app": bool,
        "browser_rect": (x, y, w, h) | None,
        "refocus_browser_id": int | None,
        "warnings": [str, ...],
      }
    """
    warnings: list[str] = []
    if not monitors:
        return {"mode": "none", "warnings": ["Monitör düzeni alınamadı"]}

    refocus_id = int(browser_win["window_id"]) if browser_win and browser_win.get("window_id") else None

    if len(monitors) == 1:
        # K1: Single monitor -> App LEFT half, Blob Assistant browser RIGHT half
        m = monitors[0]
        mx, my, mw, mh = int(m["x"]), int(m["y"]), int(m["width"]), int(m["height"])
        # Respect top GNOME bar height (e.g. bounds.y = 32 when browser sits below top panel)
        top_bar = 0
        if browser_win:
            by = int((browser_win.get("bounds") or {}).get("y", my))
            if my < by <= my + 80:
                top_bar = by - my
        usable_y = my + top_bar
        usable_h = max(300, mh - top_bar)
        half_w = mw // 2
        if not browser_win:
            warnings.append("Blob Assistant tarayıcı penceresi bulunamadı; uygulama sol yarıya yerleştirildi.")
        return {
            "mode": "single_split",
            "app_rect": (mx, usable_y, half_w, usable_h),
            "app_monitor": int(m.get("index", 0)),
            "maximize_app": False,
            "browser_rect": (mx + half_w, usable_y, mw - half_w, usable_h) if browser_win else None,
            "refocus_browser_id": refocus_id,
            "warnings": warnings,
        }

    # K2: Multi-monitor -> NEVER open on the browser's monitor!
    if browser_win:
        br_mon = _monitor_for_window(browser_win, monitors)
    else:
        # Fallback when browser not detected: assume browser is on the primary monitor
        br_mon = next((m for m in monitors if m.get("primary")), monitors[0])
        warnings.append("Blob Assistant tarayıcı penceresi bulunamadı; birincil olmayan monitör seçildi.")

    others = [m for m in monitors if m.get("index") != (br_mon.get("index") if br_mon else -1)]
    if not others:
        others = [monitors[0]]
    # Prefer a primary monitor among `others` if any, else the first other monitor
    target = next((m for m in others if m.get("primary")), others[0])
    tx, ty, tw, th = int(target["x"]), int(target["y"]), int(target["width"]), int(target["height"])
    return {
        "mode": "multi_other_monitor",
        "app_rect": (tx, ty, tw, th),
        "app_monitor": int(target.get("index", 0)),
        "maximize_app": True,
        "browser_rect": None,  # K2: Browser untouched on multi-monitor!
        "refocus_browser_id": refocus_id,
        "warnings": warnings,
    }


def _bounds_near(actual: dict[str, Any], target_rect: tuple[int, int, int, int], monitors: list[dict[str, Any]], expected_mon_idx: int) -> bool:
    if not actual:
        return False
    ax = int(actual.get("x", 0))
    ay = int(actual.get("y", 0))
    aw = int(actual.get("width", 0))
    ah = int(actual.get("height", 0))
    if len(monitors) >= 2:
        # On multi-monitor, verify window center landed inside the target monitor
        m = _monitor_for_window({"bounds": actual}, monitors)
        return bool(m and int(m.get("index", -1)) == int(expected_mon_idx))
    tx, _, tw, _ = target_rect
    return abs(ax - tx) <= 80 and abs(aw - tw) <= 120 and ah >= 200


def get_preferred_launch_geometry() -> tuple[int, int, int, int] | None:
    """
    Pre-launch helper (for apps like Blender `-p <x> <y> <w> <h>`):
    Returns `(x, y, w, h)` on the non-browser monitor (or left half on 1 monitor) BEFORE spawning,
    so the window doesn't even flash onto the user's active browser screen!
    """
    if os.name == "nt" or sys.platform == "darwin":
        return None
    mode = str(settings.get("capabilities.window_placement", "auto") or "auto").strip().lower()
    if mode in ("off", "false", "0", "disabled", "none"):
        return None
    monitors = get_monitors()
    if not monitors:
        return None
    br = find_assistant_browser_window()
    plan = compute_placement_plan(monitors, {"window_id": 0, "bounds": {}}, br)
    rect = plan.get("app_rect")
    if isinstance(rect, tuple) and len(rect) == 4:
        return rect
    return None


def place_app_window(
    pid: int | None,
    app: str,
    *,
    hints: list[str] | None = None,
    timeout: float = 10.0,
    force: bool = False,
) -> str:
    """
    Place a freshly launched desktop application window according to K1–K8.
    Returns a short human-readable status note (never raises).
    """
    if os.name == "nt" or sys.platform == "darwin":
        return ""  # window placement uses the Linux desktop (GNOME/X11) APIs
    mode = str(settings.get("capabilities.window_placement", "auto") or "auto").strip().lower()
    if mode in ("off", "false", "0", "disabled", "none"):
        return ""

    app_key = re.sub(r"[^a-z0-9_-]+", "_", (app or "app").strip().lower()).strip("_") or "app"
    # K6: If this app's window was ALREADY placed and is still alive, respect user's manual moves!
    prev = PLACED_STATE.get(app_key)
    if prev and not force:
        cur_wins = list_windows()
        still_alive = any(
            int(w.get("window_id") or 0) == int(prev.get("window_id") or -1)
            or (pid and int(w.get("pid") or 0) == int(pid))
            for w in cur_wins
        )
        if still_alive:
            return f"ℹ️ `{app}` penceresi daha önce yerleştirildi (elle taşıma korunuyor)."

    monitors = get_monitors()
    if not monitors:
        return "⚠️ pencere yerleştirilemedi: GNOME WindowControl eklentisi / monitör bilgisi alınamadı."

    all_hints = list(dict.fromkeys([*(hints or []), app]))
    app_win = find_window_by_pid(pid, hints=all_hints, timeout=timeout)
    if not app_win:
        return f"⚠️ pencere yerleştirilemedi: `{app}` penceresi {timeout:.0f}sn içinde görünmedi."

    browser_win = find_assistant_browser_window()
    plan = compute_placement_plan(monitors, app_win, browser_win)
    if plan.get("mode") == "none":
        return f"⚠️ pencere yerleştirilemedi: {', '.join(plan.get('warnings') or ['bilinmeyen hata'])}"

    app_wid = int(app_win["window_id"])
    ax, ay, aw, ah = plan["app_rect"]
    max_mon = plan["app_monitor"] if plan.get("maximize_app") else None

    # If pre-launch geometry (e.g. Blender `-p`) ALREADY landed the window cleanly on the target monitor,
    # skip unnecessary unmaximize/move flicker and just ensure browser focus stays intact!
    already_in_place = (
        len(monitors) >= 2
        and _bounds_near(app_win.get("bounds") or {}, plan["app_rect"], monitors, plan["app_monitor"])
    )
    if not already_in_place:
        ok, msg = _move_resize_window(app_wid, ax, ay, aw, ah, maximize_monitor=max_mon)
        if not ok:
            return f"⚠️ pencere yerleştirilemedi: {msg}"

    # K1: Single monitor also positions browser cleanly on the RIGHT half
    if plan.get("browser_rect") and browser_win:
        bx, by, bw, bh = plan["browser_rect"]
        _move_resize_window(int(browser_win["window_id"]), bx, by, bw, bh)

    # Mutter sometimes ignores the very first move_resize right after map — verify after 0.5s & retry once
    if not already_in_place:
        time.sleep(0.5)
        check_wins = list_windows()
        cur_app = next((w for w in check_wins if int(w.get("window_id") or 0) == app_wid), None)
        if cur_app and not _bounds_near(cur_app.get("bounds") or {}, plan["app_rect"], monitors, plan["app_monitor"]):
            _move_resize_window(app_wid, ax, ay, aw, ah, maximize_monitor=max_mon)
            time.sleep(0.25)

    # K3: Restore keyboard focus to Blob Assistant browser so user can keep typing undisturbed
    if plan.get("refocus_browser_id"):
        activate_window(int(plan["refocus_browser_id"]))

    PLACED_STATE[app_key] = {
        "pid": int(app_win.get("pid") or pid or 0),
        "window_id": app_wid,
        "monitor": plan["app_monitor"],
        "placed": True,
        "placed_at": time.time(),
    }

    warn_tail = f" ({'; '.join(plan['warnings'])})" if plan.get("warnings") else ""
    if plan["mode"] == "single_split":
        return f"🪟 Pencere tek ekranda sol yarıya yerleştirildi (tarayıcı sağda, odak korundu){warn_tail}."
    return f"🪟 Pencere monitör #{plan['app_monitor']} üzerine yerleştirildi (tarayıcı monitörü korundu, odak tarayıcıda){warn_tail}."
