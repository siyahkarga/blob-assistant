"""
Blob Assistant — Universal Linux Desktop & Application Control (GNOME/Wayland + XWayland).

Works with ANY installed program on the computer — not limited to Blender or ComfyUI:
  - Automatic `.desktop` application discovery
  - Launch / Close / List Windows / Focus Window
  - GNOME AT-SPI Accessibility Tree inspector (reads real UI elements & bounding boxes!)
  - Clipboard (`wl-copy`/`wl-paste`), System Audio (`pactl`), Desktop Notifications
  - Persistent App Playbooks (`config/app_playbooks/*.yaml`) so the agent learns ANY app
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import yaml

from capabilities.registry import ToolContext, tool
from config.settings import PLAYBOOKS_DIR, settings
from core.models import ToolResult

log = logging.getLogger("my_assistant.desktop")


def _detect_display() -> str:
    if os.environ.get("DISPLAY"):
        return os.environ["DISPLAY"]
    for disp in (":1", ":0"):
        try:
            r = subprocess.run(
                ["xdotool", "search", "--name", "."],
                capture_output=True,
                timeout=2,
                env={**os.environ, "DISPLAY": disp},
            )
            if r.returncode == 0 and r.stdout.strip():
                return disp
        except Exception:
            continue
    return ":0"


def _desktop_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("DISPLAY", _detect_display())
    return env


def discover_desktop_apps() -> list[dict[str, str]]:
    """Scan standard Linux .desktop files to build a live catalog of EVERY installed GUI app."""
    dirs = [
        Path("/usr/share/applications"),
        Path("/usr/local/share/applications"),
        Path.home() / ".local/share/applications",
        Path("/var/lib/snapd/desktop/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    ]
    apps: dict[str, dict[str, str]] = {}
    for d in dirs:
        if not d.exists():
            continue
        for f in d.glob("*.desktop"):
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
                if "NoDisplay=true" in text:
                    continue
                name_m = re.search(r"^Name=(.+)$", text, re.M)
                exec_m = re.search(r"^Exec=(.+)$", text, re.M)
                if not name_m or not exec_m:
                    continue
                name = name_m.group(1).strip()
                raw_exec = re.sub(r"\s+%[fFuUdDnNickvm]", "", exec_m.group(1)).strip()
                apps[name.lower()] = {
                    "name": name,
                    "exec": raw_exec,
                    "desktop_id": f.stem,
                }
            except Exception:
                continue
    return sorted(apps.values(), key=lambda a: a["name"].lower())


@tool(
    name="list_installed_apps",
    description="Bilgisayarda kurulu tüm masaüstü uygulamalarını arar veya listeler (GIMP, OBS, Blender, VS Code, tarayıcı, ofis vb.).",
    group="desktop",
    parameters={"filter_query": {"type": "string", "description": "Opsiyonel arama filtresi (ör. 'gimp', 'audio', 'code')"}},
    keywords=["uygulama", "program", "kurulu", "app", "aç"],
)
def list_installed_apps(filter_query: str = "") -> str:
    apps = discover_desktop_apps()
    q = filter_query.strip().lower()
    if q:
        apps = [a for a in apps if q in a["name"].lower() or q in a["exec"].lower() or q in a["desktop_id"].lower()]
    if not apps:
        return f"'{filter_query}' ile eşleşen .desktop uygulaması bulunamadı."
    lines = [f"🖥️ Bulunan Uygulamalar ({len(apps)}):"]
    for a in apps[:60]:
        lines.append(f"  • {a['name']}  →  `{a['exec']}`")
    return "\n".join(lines)


@tool(
    name="launch_app",
    description="Bilgisayardaki herhangi bir programı başlatır (ör. 'blender', 'firefox', 'gimp', 'code', 'obs', 'libreoffice').",
    group="desktop",
    risk="moderate",
    parameters={
        "app": {"type": "string", "description": "Uygulama adı veya komutu", "required": True},
        "args": {"type": "string", "description": "Opsiyonel argümanlar (ör. açılacak dosya yolu)"},
    },
    keywords=["aç", "başlat", "çalıştır", "program", "uygulama", "launch", "open"],
)
def launch_app(app: str, args: str = "") -> str:
    query = app.strip()
    cmd = ""
    if query.lower() == "blender":
        cfg_bl = Path(settings.get("capabilities.blender_bin", "~/.local/bin/blender")).expanduser()
        if cfg_bl.exists():
            cmd = str(cfg_bl)
    if not cmd and shutil.which(query):
        cmd = query
    else:
        for entry in discover_desktop_apps():
            if query.lower() == entry["name"].lower() or query.lower() in entry["desktop_id"].lower():
                cmd = entry["exec"]
                break
        if not cmd:
            for entry in discover_desktop_apps():
                if query.lower() in entry["name"].lower():
                    cmd = entry["exec"]
                    break
    if not cmd:
        return f"❌ '{app}' bulunamadı. `list_installed_apps` ile kurulu uygulamaları kontrol et."

    # K4: Never re-launch an already open app (and never steal focus!)
    bin_hint = Path(cmd.split()[0]).name
    try:
        from capabilities.window_placement import is_app_already_open

        existing_win = is_app_already_open(query, hints=[query, bin_hint])
        if existing_win:
            return (
                f"ℹ️ `{query}` zaten açık (pencere: '{existing_win.get('title', '')}', PID={existing_win.get('pid', '?')}). "
                f"Yeniden başlatılmadı; mevcut pencereyi kullan."
            )
    except Exception:
        pass
    try:
        if not args:
            pg = subprocess.run(["pgrep", "-fi", bin_hint], capture_output=True, text=True, timeout=2)
            if pg.returncode == 0 and pg.stdout.strip():
                pids = pg.stdout.strip().splitlines()[:3]
                return f"ℹ️ `{query}` süreci zaten çalışıyor (PID: {', '.join(pids)}). Yeniden başlatılmadı."
    except Exception:
        pass

    # No shell: desktop-entry field codes are dropped and `args` can never inject extra shell commands
    import shlex

    try:
        argv = [a for a in shlex.split(cmd) if not re.fullmatch(r"%[a-zA-Z]", a)]
        argv += shlex.split(args or "")
    except ValueError as exc:
        return f"❌ Could not parse the command/arguments: {exc}"
    if not argv:
        return f"❌ '{app}' has no runnable command."
    full_cmd = shlex.join(argv)
    proc = subprocess.Popen(
        argv,
        env=_desktop_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        from core.lifecycle import track

        track(proc.pid, kind="app", label=str(query or cmd)[:60], cmd=full_cmd)
    except Exception:
        pass
    place_note = ""
    try:
        from capabilities.window_placement import place_app_window

        place_note = place_app_window(proc.pid, query, hints=[query, bin_hint], timeout=8.0)
    except Exception as _pe:
        place_note = f"⚠️ pencere yerleştirilemedi: {_pe}"
    tail = f"\n{place_note}" if place_note else ""
    return f"✅ Başlatıldı: `{full_cmd}` (PID={proc.pid}){tail}"


@tool(
    name="close_app",
    description=(
        "Çalışan bir masaüstü uygulamasını kapatır (ör. 'firefox', 'blender', 'gimp'). "
        "KURAL (K5): YALNIZCA kullanıcı açıkça 'kapat' dediğinde veya program yanıt vermiyorsa çağır — "
        "görev ortasında çalışan programı ASLA kapatıp yeniden açma!"
    ),
    group="desktop",
    risk="moderate",
    parameters={"app": {"type": "string", "description": "Kapatılacak süreç veya uygulama adı", "required": True}},
    keywords=["kapat", "durdur", "sonlandır", "close", "quit"],
)
def close_app(app: str) -> str:
    target = re.sub(r"[^a-zA-Z0-9._-]", "", app.strip())
    if not target:
        return "❌ Geçersiz uygulama adı."
    res = subprocess.run(["pkill", "-fi", target], capture_output=True, text=True)
    if res.returncode == 0:
        try:
            from capabilities.window_placement import PLACED_STATE

            PLACED_STATE.pop(target.lower(), None)
        except Exception:
            pass
        return f"✅ '{target}' kapatıldı."
    return f"ℹ️ '{target}' çalışan süreçler arasında bulunamadı."


@tool(
    name="list_windows",
    description="Masaüstünde açık olan pencereleri ID, monitör/konum ve başlıklarıyla listeler.",
    group="desktop",
    parameters={},
    keywords=["pencere", "açık", "ekran", "window"],
)
def list_windows() -> str:
    # 1. GNOME Wayland WindowControl D-Bus (most accurate — includes bounds, monitor, focus!)
    try:
        from capabilities.window_placement import list_windows as _wp_list

        dwins = _wp_list()
        if dwins:
            lines = []
            for w in dwins[:40]:
                b = w.get("bounds") or {}
                foc = " [FOCUSED]" if w.get("focused") else ""
                lines.append(
                    f"  • [{w.get('window_id')}] ({w.get('wm_class') or w.get('app_id') or '?'}) "
                    f"{w.get('title', '')} @({b.get('x', 0)},{b.get('y', 0)} {b.get('width', 0)}x{b.get('height', 0)}){foc}"
                )
            return "🪟 Açık Pencereler (GNOME Wayland):\n" + "\n".join(lines)
    except Exception:
        pass
    env = _desktop_env()
    # 2. Try AT-SPI (works natively on GNOME Wayland for ALL windows!)
    atspi_wins = _list_windows_atspi()
    if atspi_wins:
        return "🪟 Açık Pencereler (AT-SPI):\n" + "\n".join(atspi_wins)

    # 3. Fallback to xdotool (XWayland windows)
    try:
        ids = subprocess.check_output(["xdotool", "search", "--onlyvisible", "--name", "."], text=True, env=env, timeout=4)
        lines = []
        for wid in ids.splitlines()[:40]:
            try:
                title = subprocess.check_output(["xdotool", "getwindowname", wid], text=True, env=env, timeout=2).strip()
                if title:
                    lines.append(f"  • [{wid}] {title}")
            except Exception:
                continue
        if lines:
            return "🪟 Açık Pencereler (XWayland):\n" + "\n".join(lines)
    except Exception:
        pass
    return "ℹ️ Açık pencere listelenemedi (headless oturum olabilir)."


def _list_windows_atspi() -> list[str]:
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        desktop = Atspi.get_desktop(0)
        out: list[str] = []
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            app_name = app.get_name() or "?"
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if not win:
                    continue
                wname = win.get_name() or ""
                if wname:
                    out.append(f"  • [{app_name}] {wname}")
        return out
    except Exception:
        return []


@tool(
    name="focus_window",
    description="İsmi verilen bir pencereyi öne getirir ve odaklar.",
    group="desktop",
    parameters={"title_query": {"type": "string", "description": "Pencere başlığı veya uygulama adı", "required": True}},
    keywords=["odakla", "öne getir", "pencere", "focus"],
)
def focus_window(title_query: str) -> str:
    q = (title_query or "").strip().lower()
    # 1. Wayland GNOME D-Bus activation (activates IN PLACE on its current monitor — never drags onto browser's monitor!)
    try:
        from capabilities.window_placement import activate_window, list_windows as _wp_list

        for w in _wp_list():
            hay = f"{w.get('title', '')} {w.get('wm_class', '')} {w.get('app_id', '')}".lower()
            if q and q in hay:
                ok, msg = activate_window(int(w["window_id"]))
                if ok:
                    return f"✅ Pencere kendi monitöründe odaklandı: {w.get('title')} (id={w['window_id']})"
                return f"⚠️ Odaklama başarısız: {msg}"
    except Exception:
        pass
    env = _desktop_env()
    try:
        wids = subprocess.check_output(
            ["xdotool", "search", "--name", title_query], text=True, env=env, timeout=4
        ).splitlines()
        if wids:
            subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]], env=env, timeout=4)
            return f"✅ Pencere odaklandı: {title_query} (id={wids[0]})"
    except Exception:
        pass
    return f"⚠️ '{title_query}' penceresi bulunamadı."


def collect_atspi_elements(app_filter: str = "", max_nodes: int = 120) -> list[dict[str, Any]]:
    """
    Query GNOME/Wayland AT-SPI Accessibility Tree for clickable/editable UI nodes
    with exact screen coordinates — works across GTK, Qt, LibreOffice, Firefox, Electron apps!
    """
    elements: list[dict[str, Any]] = []
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        desktop = Atspi.get_desktop(0)
        interesting_roles = {
            "push button", "toggle button", "menu item", "menu", "text", "entry",
            "password text", "check box", "radio button", "combo box", "page tab",
            "link", "slider", "spin button", "list item", "tree item", "tool bar",
        }

        def walk(node: Any, app_name: str, depth: int) -> None:
            if len(elements) >= max_nodes or depth > 9 or node is None:
                return
            try:
                role = node.get_role_name() or ""
                name = (node.get_name() or "").strip()
                if role in interesting_roles and name:
                    comp = node.get_component_iface()
                    if comp:
                        ext = comp.get_extents(Atspi.CoordType.SCREEN)
                        if ext.width > 4 and ext.height > 4 and ext.x >= 0 and ext.y >= 0:
                            elements.append(
                                {
                                    "id": len(elements) + 1,
                                    "app": app_name,
                                    "role": role,
                                    "name": name[:80],
                                    "x": int(ext.x + ext.width / 2),
                                    "y": int(ext.y + ext.height / 2),
                                    "bbox": [int(ext.x), int(ext.y), int(ext.width), int(ext.height)],
                                }
                            )
                for idx in range(min(node.get_child_count(), 60)):
                    walk(node.get_child_at_index(idx), app_name, depth + 1)
            except Exception:
                return

        flt = app_filter.strip().lower()
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if not app:
                continue
            aname = app.get_name() or ""
            if flt and flt not in aname.lower():
                continue
            walk(app, aname, 0)
            if len(elements) >= max_nodes:
                break
    except Exception as exc:
        log.debug("AT-SPI unavailable: %s", exc)
    return elements


@tool(
    name="inspect_ui_tree",
    description="Açık bir masaüstü programının gerçek UI öğelerini (butonlar, menüler, metin kutuları ve koordinatları) GNOME AT-SPI ağacından okur.",
    group="desktop",
    parameters={
        "app_name": {"type": "string", "description": "İncelenecek uygulama adı (boşsa tümü)"},
        "max_elements": {"type": "integer", "description": "Maksimum öğe sayısı (varsayılan 80)"},
    },
    keywords=["ui", "buton", "menü", "arayüz", "at-spi", "ekran"],
)
def inspect_ui_tree(app_name: str = "", max_elements: int = 80) -> str:
    els = collect_atspi_elements(app_filter=app_name, max_nodes=min(150, int(max_elements)))
    if not els:
        return "ℹ️ AT-SPI erişilebilirlik ağacında öğe bulunamadı (Wayland/Canvas uygulama olabilir; `gui_computer_use` kullan)."
    lines = [f"🌳 UI Öğeleri ({len(els)}):"]
    for e in els:
        lines.append(f"  #{e['id']:02d} [{e['app']}] ({e['role']}) \"{e['name']}\" @ ({e['x']}, {e['y']})")
    return "\n".join(lines)


@tool(
    name="clipboard_read_write",
    description="Linux panosunu (Wayland wl-clipboard) okur veya panoya metin kopyalar.",
    group="desktop",
    parameters={
        "action": {"type": "string", "enum": ["read", "write"], "required": True},
        "text": {"type": "string", "description": "write için panoya yazılacak metin"},
    },
    keywords=["pano", "clipboard", "kopyala", "yapıştır"],
)
def clipboard_read_write(action: str, text: str = "") -> str:
    if action == "read":
        res = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3)
        return res.stdout[:4000] if res.returncode == 0 else f"❌ Pano okunamadı: {res.stderr}"
    res = subprocess.run(["wl-copy"], input=text, text=True, capture_output=True, timeout=3)
    return "✅ Panoya kopyalandı." if res.returncode == 0 else f"❌ Panoya yazılamadı: {res.stderr}"


@tool(
    name="system_audio_control",
    description="Bilgisayar ses seviyesini ayarlar veya susturur (pactl).",
    group="desktop",
    parameters={
        "action": {"type": "string", "enum": ["get", "set", "mute", "unmute"], "required": True},
        "volume_percent": {"type": "integer", "description": "set için 0-100 arası ses yüzdesi"},
    },
    keywords=["ses", "volume", "kıs", "aç", "sustur", "mute"],
)
def system_audio_control(action: str, volume_percent: int = 50) -> str:
    if action == "get":
        out = subprocess.check_output(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], text=True, timeout=3)
        return f"🔊 {out.strip()}"
    if action == "mute":
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], timeout=3)
        return "🔇 Ses kapatıldı."
    if action == "unmute":
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=3)
        return "🔊 Ses açıldı."
    pct = max(0, min(150, int(volume_percent)))
    subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], timeout=3)
    return f"🔊 Ses %{pct} yapıldı."


def capture_screen_to_file() -> Path | None:
    """Capture desktop screenshot into the data disk screenshots directory."""
    out = settings.data_path("screenshots", f"screen_{int(time.time()*1000)}.png")
    env = _desktop_env()
    for cmd in (
        ["grim", str(out)],
        ["gnome-screenshot", "-f", str(out)],
        ["scrot", "-z", str(out)],
        ["import", "-window", "root", str(out)],
    ):
        if not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=8, env=env)
            if r.returncode == 0 and out.exists() and out.stat().st_size > 1024:
                return out
        except Exception:
            continue
    return None


@tool(
    name="take_screenshot",
    description="Bilgisayar ekranının anlık görüntüsünü alır ve görsel olarak döner.",
    group="desktop",
    parameters={},
    keywords=["ekran görüntüsü", "screenshot", "ekran", "göster"],
)
def take_screenshot() -> ToolResult:
    p = capture_screen_to_file()
    if not p:
        return ToolResult.error("❌ Ekran görüntüsü alınamadı (grim / gnome-screenshot / scrot bulunamadı).")
    return ToolResult(text="📸 Ekran görüntüsü alındı.", attachment=p, kind="image")


@tool(
    name="get_app_playbook",
    description="Bir programın nasıl kullanılacağına dair kayıtlı rehberi/kısayolları okur.",
    group="desktop",
    parameters={"app_name": {"type": "string", "description": "Uygulama adı (ör. 'blender', 'gimp', 'general')", "required": True}},
    keywords=["rehber", "playbook", "kısayol", "nasıl kullanılır"],
)
def get_app_playbook(app_name: str) -> str:
    from config.settings import USER_PLAYBOOKS_DIR

    slug = re.sub(r"[^a-z0-9_-]", "", app_name.lower().strip())
    for folder in (USER_PLAYBOOKS_DIR, PLAYBOOKS_DIR):
        path = folder / f"{slug}.yaml"
        if path.exists():
            return path.read_text(encoding="utf-8")
    avail = sorted({p.stem for d in (PLAYBOOKS_DIR, USER_PLAYBOOKS_DIR) if d.is_dir() for p in d.glob("*.yaml")})
    return f"ℹ️ '{app_name}' için kayıtlı rehber yok. Mevcutlar: {avail}"


@tool(
    name="save_app_playbook",
    description="Yeni bir programda öğrendiğin çalışan kısayolları, menüleri veya CLI tariflerini kişisel kullanıcı rehberine (`~/.my_assistant/playbooks/`) kaydeder.",
    group="desktop",
    parameters={
        "app_name": {"type": "string", "description": "Uygulama adı (ör. 'gimp', 'obs', 'audacity', 'godot')", "required": True},
        "title": {"type": "string", "description": "Rehber başlığı", "required": True},
        "notes": {"type": "string", "description": "Öğrenilen kullanım kuralları ve kısayollar", "required": True},
    },
    keywords=["öğren", "rehber kaydet", "playbook"],
)
def save_app_playbook(app_name: str, title: str, notes: str) -> str:
    from config.settings import USER_PLAYBOOKS_DIR

    slug = re.sub(r"[^a-z0-9_-]", "", app_name.lower().strip())
    if not slug:
        return "❌ Geçersiz uygulama adı."
    USER_PLAYBOOKS_DIR.mkdir(parents=True, exist_ok=True)
    path = USER_PLAYBOOKS_DIR / f"{slug}.yaml"
    data = {"app": slug, "title": title, "notes": notes}
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return f"✅ '{slug}' uygulama rehberi `{path}` içine kaydedildi."
