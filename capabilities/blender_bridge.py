"""
Blob Assistant — Live Blender 5.x Bridge + Official Blender MCP (port 9876) + Headless GPU Render.

Talks natively to an open Blender GUI instance on `127.0.0.1:9876` using BOTH:
  1. Official Blender `lab_blender_org/mcp` socket protocol (null-byte `\\0` delimited JSON:
     `{"type": "execute", "code": "...", "strict_json": false}\\0`)
  2. `My_Assistant Live Bridge` add-on protocol (newline `\\n` delimited JSON)
with seamless fallback to headless `--background` Blender rendering on RTX 4090 CUDA.
All render outputs land in `<data_dir>/renders/`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from capabilities.registry import ToolContext, tool
from config.settings import PLAYBOOKS_DIR, settings
from core.models import ToolResult

log = logging.getLogger("my_assistant.blender")


def _find_blender() -> str | None:
    cfg_bin = Path(settings.get("capabilities.blender_bin", "~/.local/bin/blender")).expanduser()
    if cfg_bin.exists():
        return str(cfg_bin)
    return shutil.which("blender")


def _detect_blender_major_minor() -> str:
    """Return installed Blender major.minor version (e.g. '5.3') so we inspect the matching config dir first."""
    bl = _find_blender()
    if not bl:
        return "5.3"
    try:
        out = subprocess.check_output([bl, "--version"], stderr=subprocess.DEVNULL, timeout=3).decode("utf-8", errors="ignore")
        m = re.search(r"Blender\s+(\d+\.\d+)", out)
        if m:
            return m.group(1)
    except Exception:
        pass
    return "5.3"


def _desktop_gui_env() -> dict[str, str]:
    env = os.environ.copy()
    if not env.get("DISPLAY"):
        for disp in (":1", ":0"):
            if Path(f"/tmp/.X11-unix/X{disp.lstrip(':')}").exists():
                env["DISPLAY"] = disp
                break
        else:
            env["DISPLAY"] = ":0"
    uid = os.getuid() if hasattr(os, "getuid") else 0
    rt_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"
    if Path(rt_dir).exists():
        env["XDG_RUNTIME_DIR"] = rt_dir
        if not env.get("WAYLAND_DISPLAY"):
            for sock in sorted(Path(rt_dir).glob("wayland-*")):
                if not sock.name.endswith(".lock"):
                    env["WAYLAND_DISPLAY"] = sock.name
                    break
    return env


def _bridge_target(host: str = "", port: int = 0) -> tuple[str, int]:
    h = (host or settings.get("capabilities.blender_addon_host", "127.0.0.1")).strip() or "127.0.0.1"
    p = int(port or settings.get("capabilities.blender_addon_port", 9876))
    return h, p


def is_blender_bridge_listening(host: str = "", port: int = 0) -> bool:
    """Fast synchronous TCP probe (<15ms) used by router to detect an active Blender 9876 bridge."""
    h, p = _bridge_target(host, port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.05)
    try:
        return sock.connect_ex((h, p)) == 0
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


async def _send_official_mcp_exec(
    code: str,
    *,
    host: str = "",
    port: int = 0,
    timeout: float = 120.0,
) -> dict[str, Any] | None:
    """
    Speak Blender's official `lab_blender_org/mcp` TCP protocol (null-byte `\\0` delimited JSON).
    Request:  {"type": "execute", "code": "...", "strict_json": false}\\0
    Response: {"status": "ok"|"error", "result": {...}, "stdout": "...", "stderr": "...", "message": "..."}\\0
    """
    h, p = _bridge_target(host, port)
    writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(h, p), timeout=2.5)
        payload = json.dumps({"type": "execute", "code": code, "strict_json": False}, ensure_ascii=False) + "\0"
        writer.write(payload.encode("utf-8"))
        await writer.drain()

        buf = bytearray()
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                return {"ok": False, "error": f"Blender MCP yanıt süresi doldu ({timeout:.0f}sn).", "_protocol": "timeout"}
            chunk = await asyncio.wait_for(reader.read(65536), timeout=min(rem, 15.0))
            if not chunk:
                break
            buf.extend(chunk)
            if b"\0" in buf:
                break
            # Detect legacy newline-only server immediately instead of stalling until EOF
            if b"\n" in buf and buf.lstrip().startswith(b"{"):
                try:
                    test_obj = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
                    if isinstance(test_obj, dict) and "ok" in test_obj:
                        return {**test_obj, "_protocol": "legacy"}
                except Exception:
                    pass
            if len(buf) > 10 * 1024 * 1024:
                return {"ok": False, "error": "Blender yanıtı 10 MiB sınırını aştı."}

        if not buf:
            return None
        raw = bytes(buf[: buf.index(b"\0")]) if b"\0" in buf else bytes(buf).strip()
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            return {"ok": False, "error": f"Beklenmeyen Blender yanıtı: {raw[:200]!r}"}

        # Normalize official `lab_blender_org/mcp` response to unified `{ok, result, stdout, stderr, error}`
        if "status" in data:
            ok = data.get("status") == "ok"
            return {
                "ok": ok,
                "result": data.get("result") or {},
                "stdout": data.get("stdout", ""),
                "stderr": data.get("stderr", ""),
                "error": data.get("message", "") if not ok else "",
                "_protocol": "blender_mcp",
            }
        # Legacy My_Assistant Bridge replied directly
        return {**data, "_protocol": "legacy"}
    except (ConnectionRefusedError, OSError, asyncio.TimeoutError):
        return None
    except Exception as exc:
        log.warning("Blender MCP socket error (%s:%d): %s", h, p, exc)
        return None
    finally:
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


async def _send_legacy_rpc(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    host: str = "",
    port: int = 0,
    timeout: float = 120.0,
) -> dict[str, Any] | None:
    """Fallback protocol for My_Assistant's custom newline-delimited JSON bridge add-on."""
    h, p = _bridge_target(host, port)
    writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(h, p), timeout=2.5)
        payload = json.dumps({"method": method, "params": params or {}}, ensure_ascii=False) + "\n"
        writer.write(payload.encode("utf-8"))
        await writer.drain()
        raw = await asyncio.wait_for(reader.readline(), timeout=timeout)
        if not raw:
            return None
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return None
    finally:
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


async def _exec_live_python(
    code: str,
    *,
    host: str = "",
    port: int = 0,
    timeout: float = 120.0,
) -> dict[str, Any] | None:
    """Execute Python code in a live Blender GUI via official Blender MCP (9876) or legacy Bridge."""
    res = await _send_official_mcp_exec(code, host=host, port=port, timeout=timeout)
    if res is not None:
        # If a legacy server rejected `{"type":"execute"}` as unknown method, retry using legacy RPC
        err_low = str(res.get("error", "")).lower()
        if not res.get("ok") and ("unknown method" in err_low or res.get("_protocol") == "legacy"):
            legacy = await _send_legacy_rpc("exec_python", {"code": code}, host=host, port=port, timeout=timeout)
            if legacy is not None:
                return legacy
        return res
    return await _send_legacy_rpc("exec_python", {"code": code}, host=host, port=port, timeout=timeout)


def _format_exec_response(res: dict[str, Any] | None, *, host: str = "", port: int = 0) -> str:
    h, p = _bridge_target(host, port)
    if not res:
        return (
            f"❌ Canlı Blender MCP sunucusuna ({h}:{p}) bağlanılamadı.\n"
            "• Önce `blender_open()` aracını çağırarak Blender 5.3.0'ı MCP (port 9876) otomatik açık şekilde başlat!\n"
            "• Mevcut bir `.blend` dosyasını GUI olmadan render etmek için `blender_render` kullanabilirsiniz."
        )
    if not res.get("ok"):
        err_raw = str(res.get("error", "Bilinmeyen hata"))
        parts = [f"❌ Blender bpy hatası:\n{err_raw}"]
        if "has no attribute 'fcurves'" in err_raw:
            parts.append(
                "💡 BLENDER 5.x DÜZELTMESİ: Blender 5.x'te `action.fcurves` kaldırıldı! "
                "Bunun yerine: `for lay in act.layers: for st in lay.strips: for cb in st.channelbags: for fc in cb.fcurves: ...` kullan."
            )
        if res.get("stdout"):
            parts.append(f"stdout:\n{str(res['stdout']).strip()}")
        if res.get("stderr"):
            parts.append(f"stderr:\n{str(res['stderr']).strip()}")
        return "\n".join(parts)[:8000]

    lines: list[str] = ["✅ Blender bpy başarıyla çalıştırıldı."]
    stdout = str(res.get("stdout", "") or "").strip()
    stderr = str(res.get("stderr", "") or "").strip()
    result_obj = res.get("result")
    if stdout:
        lines.append(stdout)
    if isinstance(result_obj, dict) and result_obj:
        lines.append("result:\n" + json.dumps(result_obj, ensure_ascii=False, indent=2))
    if stderr:
        lines.append(f"stderr:\n{stderr}")
    return "\n".join(lines)[:8000]


@tool(
    name="blender_open",
    description=(
        "Blender 5.3.0 masaüstü penceresini açar ve resmi MCP köprü sunucusunu (localhost:9876) OTOMATİK olarak başlatıp "
        "bağlantı hazır olana kadar bekler. Canlı Blender MCP (9876) bağlı değilse önce mutlaka bunu çağır!"
    ),
    group="blender",
    risk="moderate",
    timeout=30,
    parameters={
        "blend_file": {"type": "string", "description": "Opsiyonel açılacak .blend dosya yolu"},
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=[
        "blender", "aç", "ac", "başlat", "baslat", "open", "launch", "9876", "mcp",
        "küp", "kup", "blob", "parçala", "parcala", "3d", "sahne",
    ],
)
async def blender_open(blend_file: str = "", port: int = 9876) -> str:
    h, p = _bridge_target("", port)
    # 1. Already listening & responsive?
    if is_blender_bridge_listening(h, p):
        ping = await _exec_live_python("import bpy; result = {'version': bpy.app.version_string, 'objects': len(bpy.context.scene.objects)}", port=p, timeout=8.0)
        if ping and ping.get("ok"):
            ver = (ping.get("result") or {}).get("version", "5.x")
            cnt = (ping.get("result") or {}).get("objects", "?")
            return f"✅ Blender {ver} zaten açık ve localhost:{p} MCP sunucusu AKTİF! (Sahnedeki obje sayısı: {cnt})"

    blender = _find_blender()
    if not blender:
        return "❌ Blender binary bulunamadı (`~/.local/bin/blender`)."

    # Launch interactive Blender 5.3.0 with an auto-start hook for `blmcp.server_start()` on port `p`
    autostart_py = (
        "import bpy\n"
        "def _start_mcp():\n"
        "    try:\n"
        "        for k in bpy.context.preferences.addons.keys():\n"
        "            if k.endswith('.mcp') or k == 'mcp':\n"
        "                pr = bpy.context.preferences.addons[k].preferences\n"
        f"                if hasattr(pr, 'port'): pr.port = {int(p)}\n"
        "                if hasattr(pr, 'use_autostart'): pr.use_autostart = True\n"
        "        if hasattr(bpy.ops, 'blmcp') and hasattr(bpy.ops.blmcp, 'server_start'):\n"
        "            bpy.ops.blmcp.server_start()\n"
        "    except Exception as _e:\n"
        "        print('[My_Assistant] blmcp autostart note:', _e)\n"
        "    return None\n"
        "bpy.app.timers.register(_start_mcp, first_interval=0.8)\n"
    )
    cmd = [blender]
    # Pre-position Blender on the non-browser monitor (or left half on single monitor) BEFORE window maps!
    try:
        from capabilities.window_placement import get_preferred_launch_geometry

        pref_rect = get_preferred_launch_geometry()
        if pref_rect:
            px, py, pw, ph = pref_rect
            cmd += ["-p", str(int(px)), str(int(py)), str(int(pw)), str(int(ph))]
    except Exception:
        pass
    if blend_file:
        bf = Path(blend_file).expanduser().resolve()
        if bf.exists():
            cmd.append(str(bf))
    cmd += ["--python-expr", autostart_py]

    log_path = settings.data_path("logs", "blender_gui.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "a", encoding="utf-8")
    try:
        proc = subprocess.Popen(
            cmd,
            env=_desktop_gui_env(),
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_fh.close()
    try:
        from core.lifecycle import track

        track(proc.pid, kind="app", label="Blender")
    except Exception:
        pass

    # Poll up to 14s for live MCP socket on `h:p`
    deadline = time.monotonic() + 14.0
    while time.monotonic() < deadline:
        await asyncio.sleep(0.5)
        if is_blender_bridge_listening(h, p):
            ping = await _exec_live_python(
                "import bpy; result = {'version': bpy.app.version_string, 'objects': len(bpy.context.scene.objects)}",
                port=p,
                timeout=8.0,
            )
            if ping and ping.get("ok"):
                ver = (ping.get("result") or {}).get("version", "5.x")
                cnt = (ping.get("result") or {}).get("objects", "?")
                place_note = ""
                try:
                    from capabilities.window_placement import place_app_window

                    place_note = await asyncio.to_thread(
                        place_app_window, proc.pid, "blender", hints=["blender"], timeout=8.0
                    )
                except Exception as _pe:
                    place_note = f"⚠️ pencere yerleştirilemedi: {_pe}"
                tail = f"\n{place_note}" if place_note else ""
                return (
                    f"✅ Blender {ver} başlatıldı (PID: {proc.pid}) ve localhost:{p} MCP sunucusu AKTİF! "
                    f"(Sahnedeki obje sayısı: {cnt}). Şimdi doğrudan `blender_scene_info`, `blender_inspect_addons` ve `blender_exec_python` çağırabilirsin.{tail}"
                )

    place_note = ""
    try:
        from capabilities.window_placement import place_app_window

        place_note = await asyncio.to_thread(
            place_app_window, proc.pid, "blender", hints=["blender"], timeout=5.0
        )
    except Exception:
        pass
    tail = f"\n{place_note}" if place_note else ""
    return (
        f"⚠️ Blender başlatıldı (PID: {proc.pid}) ancak 14 saniye içinde localhost:{p} MCP portu yanıt vermedi.{tail}\n"
        f"Log dosyası: {log_path} (`read_file` ile kontrol edebilirsin) veya Blender içinde Edit → Preferences → Get Extensions / Add-ons → MCP eklentisinin açık olduğundan emin olun."
    )


def _project_render_path(prefix: str, ctx: ToolContext | None = None) -> Path:
    """Save renders cleanly inside `<active_workspace>/renders/` for non-git projects,
    falling back to the data disk `renders/` folder for git source repos or standalone calls."""
    ws_raw = (getattr(ctx, "workspace_dir", "") if ctx else "") or ""
    if ws_raw:
        ws = Path(ws_raw).expanduser()
        if ws.is_dir() and not (ws / ".git").exists():
            rdir = ws / "renders"
            try:
                rdir.mkdir(parents=True, exist_ok=True)
                return rdir / f"{prefix}_{int(time.time()*1000)}.png"
            except Exception:
                pass
    return settings.data_path("renders", f"{prefix}_{int(time.time()*1000)}.png")


@tool(
    name="blob_matter_action",
    description=(
        "Blender içindeki resmi Blob Matter LLM API'sini (`bpy.app.driver_namespace['blob_matter_llm']`) DOĞRUDAN çağırır — "
        "tüm modüllerde (Pre-Fracture `fracture`, Live Fracture `live_fracture`, Node Fracture `node_fracture`, RBD, Blast, "
        "Debris, Smoke & Fire, Liquid, Cloth & Softbody, Hair, Emitter & Grains, Sound, Ground, Bake, Playback, Preview Render) "
        "%100 arayüz uyumlu, hatasız JSON sonuç döner. Blender kapalıysa otomatik açar. "
        "Blob Matter görevlerinde ham `blender_exec_python` veya standart Blender `rigid_body` yerine HER ZAMAN bu aracı kullan!"
    ),
    group="blender",
    risk="moderate",
    timeout=240,
    parameters={
        "action": {
            "type": "string",
            "description": (
                "Aksiyon adı: describe, scene_summary, reset_scene, create_object, transform_object, "
                "fracture (Pre-Fracture), live_fracture (Live Fracture), node_fracture (Node Fracture / BlobFXTree), "
                "configure_fracture, rbd, add_blast, add_fx, debris, smoke, liquid, cloth, hair, emitter, sound, "
                "ensure_ground, world, history, bake, free_cache, playback, render_preview, inspect, set_props, "
                "list_presets, list_operators, call_operator"
            ),
            "required": True,
        },
        "params": {
            "type": "object",
            "description": (
                "Aksiyona gönderilecek parametre sözlüğü. ÖNEMLİ ÖRNEKLER:\n"
                "• reset_scene -> {'primitive': null} (boş temiz sahne) veya {'primitive': 'cube', 'location': [0,0,0]}\n"
                "• create_object -> {'primitive': 'cube', 'name': 'Kutu1', 'location': [0,0,8], 'size': 2.0}\n"
                "• fracture (Pre-Fracture) -> {'object_name': 'Kutu1', 'pieces': 45, 'auto_ground': true, 'bake': false, 'start_frame': 1} "
                "(NOT: Çoklu objede `bake: false` geç, en sonda tek `bake` çağır; objeyi T. kareye kadar havada tutmak için `start_frame: T` geç; `frame_start` objeyi geciktirmez, global bake başlangıcıdır!)\n"
                "• live_fracture -> {'action': 'add', 'object_name': 'Kutu2', 'preset': 'CONCRETE', 'role': 'THROWN', 'props': {'pieces': 60, 'launch_frame': 45, 'velocity': [0,0,0]}} "
                "(hemen düşmesi için `role: 'FALLS'`; havada bekleyip T. karede düşüp kırılması için `role: 'THROWN'` + `props.launch_frame: T` + `velocity: [0,0,0]`; bake için `{'action': 'bake'}`!)\n"
                "• node_fracture -> {'object_name': 'Kutu3', 'pieces': 75, 'start_frame': 85, 'bake': false}\n"
                "• bake -> {'frame_start': 1, 'frame_end': 250, 'set_frame': 1} (Pre + Node dünyalarını bake eder; Live Fracture varsa ayrıca `live_fracture` `{'action': 'bake'}` çağır)\n"
                "• scene_summary -> {} (TÜM bitişlerde gerçek durumu doğrulamak için çağır)"
            ),
        },
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=[
        "blob", "matter", "fracture", "parçala", "parcala", "kır", "kir", "rbd", "blast", "patlama",
        "debris", "enkaz", "smoke", "duman", "ateş", "liquid", "sıvı", "sivi", "su", "cloth", "kumaş",
        "kumas", "hair", "saç", "sac", "emitter", "sound", "ground", "zemin", "bake", "simülasyon",
        "simulasyon", "blender", "küp", "kup", "küre", "kure", "3d", "9876", "live", "node",
    ],
)
async def blob_matter_action(
    action: str,
    params: dict[str, Any] | str | None = None,
    port: int = 9876,
    ctx: ToolContext | None = None,
) -> ToolResult:
    act = (action or "").strip()
    if not act:
        return ToolResult.error("❌ `action` boş olamaz. Kullanılabilir aksiyonlar için `action='describe'` çağır.")

    # Parse params flexibly whether LLM passed a dict or a JSON string
    if params is None or params == "":
        pdict: dict[str, Any] = {}
    elif isinstance(params, str):
        try:
            parsed = json.loads(params)
            pdict = parsed if isinstance(parsed, dict) else {}
        except Exception as exc:
            return ToolResult.error(f"❌ Geçersiz `params` JSON: {exc}")
    elif isinstance(params, dict):
        pdict = dict(params)
    else:
        return ToolResult.error(f"❌ `params` bir nesne (dict) olmalı, gelen tip: {type(params).__name__}")

    # Auto-launch Blender 5.3.0 + MCP 9876 if not listening yet!
    h, p = _bridge_target("", port)
    if not is_blender_bridge_listening(h, p):
        open_msg = await blender_open(port=p)
        if not is_blender_bridge_listening(h, p):
            return ToolResult.error(open_msg)

    # For render_preview without explicit filepath, store cleanly in active project's renders/
    preview_out: Path | None = None
    if act == "render_preview":
        fp = str(pdict.get("filepath") or "").strip()
        if not fp:
            preview_out = _project_render_path("bm_preview", ctx)
            pdict["filepath"] = str(preview_out)
        else:
            preview_out = Path(fp).expanduser()
            try:
                preview_out.parent.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass

    code = f"""
import bpy, inspect as _inspect, json as _json
bm = bpy.app.driver_namespace.get("blob_matter_llm")
if bm is None:
    try:
        from bl_ext.user_default.blob_matter import llm_api as _bm_mod
        bm = _bm_mod.API
    except Exception as _imp_exc:
        result = {{"ok": False, "action": {act!r}, "error": f"Blob Matter LLM API yüklü değil: {{_imp_exc}}"}}
        bm = None

def _node_fracture_summary():
    out = []
    for ng in bpy.data.node_groups:
        if getattr(ng, "bl_idname", "") != "BlobFXTree":
            continue
        objs = [n.obj.name for n in ng.nodes if n.bl_idname == "BlobFXObjectNode" and getattr(n, "obj", None)]
        scatters = []
        for n in ng.nodes:
            if n.bl_idname == "BlobFXScatterNode":
                try:
                    c = n.carrier()
                    cnt = c.as_dict("scatter").get("scatter_props.uniform_settings.point_count") if c else None
                    scatters.append(cnt)
                except Exception:
                    pass
        solvers = [
            {{"name": n.name, "world": getattr(n, "bfx_world", ""), "baked": bool(n.baked()) if hasattr(n, "baked") else False}}
            for n in ng.nodes if n.bl_idname == "BlobFXRigidBodyNode"
        ]
        out.append({{"tree": ng.name, "objects": objs, "piece_counts": scatters, "solvers": solvers}})
    return out

def _run_node_fracture_bridge(params_d):
    scene = bpy.context.scene
    obj_name = str(params_d.get("object_name") or "").strip()
    if not obj_name:
        return {{"ok": False, "action": "node_fracture", "error": "'object_name' is required for node_fracture"}}
    obj = scene.objects.get(obj_name)
    if obj is None:
        return {{"ok": False, "action": "node_fracture", "error": f"Object '{{obj_name}}' not found in scene"}}
    if params_d.get("location") is not None:
        loc = params_d["location"]
        obj.location = (float(loc[0]), float(loc[1]), float(loc[2]))
    pieces = max(4, int(params_d.get("pieces", 40)))
    start_frame = int(params_d.get("start_frame") or params_d.get("drop_frame") or params_d.get("launch_frame") or 1)
    do_bake = bool(params_d.get("bake", False))
    auto_ground = bool(params_d.get("auto_ground", True))
    if auto_ground:
        bm.exec("ensure_ground", {{"z": float(params_d.get("ground_z", 0.0))}})
    from bl_ext.user_default.blob_matter.modules.fracture.node_fracture.fx import cook as _nf_cook, workspace as _nf_ws
    from bl_ext.user_default.blob_matter.modules.fracture.node_fracture.nodes import setup as _nf_setup
    # Remove any old chain for this same object to stay idempotent
    existing = _nf_setup.fractured_objects().get(obj.name, [])
    if existing:
        try:
            bpy.ops.blob_fracture.node_fracture_remove("EXEC_DEFAULT", object_name=obj.name)
        except Exception:
            pass
    # Drop dead BlobFXTree graphs whose source objects were deleted (e.g. after reset_scene)
    for _old_ng in list(bpy.data.node_groups):
        if getattr(_old_ng, "bl_idname", "") == "BlobFXTree":
            _live_objs = [n.obj for n in _old_ng.nodes if n.bl_idname == "BlobFXObjectNode" and getattr(n, "obj", None) is not None and n.obj.name in scene.objects]
            if not _live_objs:
                bpy.data.node_groups.remove(_old_ng)
    tree = _nf_ws.ensure_tree()
    before_nodes = set(n.name for n in tree.nodes)
    _nf_setup.add_chains(tree, [obj])
    added_nodes = [n for n in tree.nodes if n.name not in before_nodes]
    # Make sure the newly created Output is active if multiple outputs exist
    new_out = next((n for n in added_nodes if n.bl_idname == "BlobFXOutputNode"), None)
    if new_out is not None:
        for _on in tree.nodes:
            if _on.bl_idname == "BlobFXOutputNode" and hasattr(_on, "bfx_active"):
                _on.bfx_active = (_on is new_out)
    # Configure scatter count
    sc_node = next((n for n in added_nodes if n.bl_idname == "BlobFXScatterNode"), None)
    if sc_node is not None:
        c_sc = sc_node.carrier()
        if c_sc is not None:
            c_sc.set({{"scatter_props.uniform_settings.point_count": pieces}})
    # Delayed start (hold in air until start_frame, then wake gently via BlobFXBlastNode)
    rb_node = next((n for n in added_nodes if n.bl_idname == "BlobFXBodiesNode"), None)
    join_node = next((n for n in added_nodes if n.bl_idname == "BlobFXJoinNode"), None)
    solver_node = next((n for n in added_nodes if n.bl_idname == "BlobFXRigidBodyNode"), None)
    if start_frame > 1 and rb_node is not None and join_node is not None:
        c_rb = rb_node.carrier()
        if c_rb is not None:
            c_rb.set({{"rbd_props.deactivation": True}})
        b_node = tree.nodes.new("BlobFXBlastNode")
        b_node.location = (join_node.location.x - 220, join_node.location.y - 260)
        b_empty = b_node._empty()
        b_empty.location = (float(obj.location.x), float(obj.location.y), float(obj.location.z) + 0.5)
        bs = getattr(b_empty, "blob_matter_blast", None)
        if bs is not None:
            bs.enabled = True
            bs.sim_enabled = True
            bs.active = True
            bs.frame = int(start_frame)
            bs.speed = 1.0
            bs.radius = max(3.0, float(max(obj.dimensions)) * 1.6)
            bs.crush_radius = bs.radius * 0.5
        tree.links.new(b_node.outputs[0], join_node.inputs[0])
    # Cook synchronously so pieces & solver world are ready immediately
    _nf_cook.cook(tree)
    baked_ok = False
    if do_bake and solver_node is not None:
        if params_d.get("frame_start") is not None:
            scene.frame_start = int(params_d["frame_start"])
        if params_d.get("frame_end") is not None:
            scene.frame_end = int(params_d["frame_end"])
        res_bk = bpy.ops.blobfx.bake_worlds("EXEC_DEFAULT", tree_name=tree.name, node_name=solver_node.name)
        baked_ok = "FINISHED" in res_bk
    statuses = {{n.name: _nf_cook._status.get((tree.name, n.name)) for n in added_nodes if _nf_cook._status.get((tree.name, n.name))}}
    return {{
        "ok": True,
        "action": "node_fracture",
        "object": obj.name,
        "pieces_count": pieces,
        "start_frame": start_frame,
        "tree_name": tree.name,
        "solver_node": solver_node.name if solver_node else "",
        "solver_world": getattr(solver_node, "bfx_world", "") if solver_node else "",
        "baked": baked_ok,
        "node_statuses": statuses,
    }}

if bm is not None:
    _act = {act!r}
    _p = _json.loads({json.dumps(pdict, ensure_ascii=False)!r})
    _extra_warnings = []

    # 0. Clean reset_scene: also remove stale BlobFXTree node graphs so Node Fracture starts 100% fresh!
    if _act == "reset_scene":
        for _old_ng in list(bpy.data.node_groups):
            if getattr(_old_ng, "bl_idname", "") == "BlobFXTree":
                try:
                    bpy.data.node_groups.remove(_old_ng)
                except Exception:
                    pass
        _res = bm.exec("reset_scene", _p)
    # 1. Native `node_fracture` if Blob Matter added it; otherwise official BlobFXTree bridge!
    elif _act == "node_fracture":
        if hasattr(bm, "node_fracture"):
            _res = bm.exec(_act, _p)
        else:
            _res = _run_node_fracture_bridge(_p)
    # 2. Pre-Fracture delayed start_frame helper (if native API doesn't expose start_frame yet)
    elif _act == "fracture":
        _sig_p = _inspect.signature(bm.fracture).parameters
        _delay_f = None
        for _dk in ("start_frame", "drop_frame", "wake_frame", "launch_frame"):
            if _dk in _p and _dk not in _sig_p:
                _delay_f = int(_p.pop(_dk))
        _want_bake = bool(_p.get("bake", False))
        if _delay_f is not None and _delay_f > 1 and _want_bake:
            _p["bake"] = False
        _res = bm.exec("fracture", _p)
        if _res.get("ok") and _delay_f is not None and _delay_f > 1:
            _oname = _res.get("object") or _p.get("object_name")
            _ob = bpy.context.scene.objects.get(_oname)
            bm.exec("set_props", {{"target": _oname, "group": "blob_fracture.rbd_props", "props": {{"deactivation": True}}}})
            if _ob is not None:
                _loc = [float(_ob.location.x), float(_ob.location.y), float(_ob.location.z) + 0.5]
                _rad = max(3.0, float(max(_ob.dimensions)) * 1.6)
                bm.exec("add_blast", {{"object_name": _oname, "location": _loc, "frame": _delay_f, "strength": 1.0, "radius": _rad, "name": f"Wake_{{_oname}}_F{{_delay_f}}"}})
                _res["delayed_start_frame"] = _delay_f
            if _want_bake:
                _bk = bm.exec("bake", {{"frame_start": int(_p.get("frame_start", 1)), "frame_end": int(_p.get("frame_end", 100))}})
                _res["simulation"] = _bk.get("simulation", _res.get("simulation"))
    # 3. Live Fracture ergonomics: fold misplaced pieces / launch_frame / start_frame into props cleanly!
    elif _act == "live_fracture":
        _sig_l = _inspect.signature(bm.live_fracture).parameters
        _props = dict(_p.get("props") or {{}})
        if "pieces" in _p and "pieces" not in _sig_l:
            _props["pieces"] = int(_p.pop("pieces"))
        for _lk in ("launch_frame", "start_frame", "drop_frame"):
            if _lk in _p and _lk not in _sig_l:
                _props["launch_frame"] = int(_p.pop(_lk))
        if "location" in _p and "location" not in _sig_l:
            _loc = _p.pop("location")
            _ob = bpy.context.scene.objects.get(str(_p.get("object_name") or ""))
            if _ob is not None and isinstance(_loc, (list, tuple)) and len(_loc) == 3:
                _ob.location = (float(_loc[0]), float(_loc[1]), float(_loc[2]))
        _want_bake = bool(_p.pop("bake", False)) if "bake" not in _sig_l else False
        for _drop_k in ("auto_ground", "ground_z", "frame_start", "frame_end"):
            if _drop_k in _p and _drop_k not in _sig_l:
                _val = _p.pop(_drop_k)
                if _drop_k == "auto_ground" and _val:
                    bm.exec("ensure_ground", {{"z": 0.0}})
        if _props.get("launch_frame", 0) and int(_props["launch_frame"]) > 1:
            if not _p.get("role"):
                _p["role"] = "THROWN"
            _props.setdefault("velocity", [0.0, 0.0, 0.0])
        if _props:
            _p["props"] = _props
        if not _p.get("action") and _p.get("object_name"):
            _p["action"] = "add"
        _res = bm.exec("live_fracture", _p)
        if _res.get("ok") and _want_bake:
            _res_b = bm.exec("live_fracture", {{"action": "bake"}})
            _res["live_baked"] = bool(_res_b.get("ok"))
    # 4. Global bake: also bake any BlobFXTree (Node Fracture) solvers + Live Fracture if present!
    elif _act == "bake":
        _res = bm.exec("bake", _p)
        _node_baked = []
        for _ng in bpy.data.node_groups:
            if getattr(_ng, "bl_idname", "") == "BlobFXTree":
                for _nd in _ng.nodes:
                    if _nd.bl_idname == "BlobFXRigidBodyNode" and getattr(_nd, "bfx_world", ""):
                        try:
                            _rnb = bpy.ops.blobfx.bake_worlds("EXEC_DEFAULT", tree_name=_ng.name, node_name=_nd.name)
                            if "FINISHED" in _rnb:
                                _node_baked.append(f"{{_ng.name}}.{{_nd.name}}")
                        except Exception as _nbe:
                            _extra_warnings.append(f"Node Fracture bake warning ({{_nd.name}}): {{_nbe}}")
        if _node_baked:
            _res["node_fracture_baked"] = _node_baked
            if not _res.get("ok") and "No active Blob Matter simulations" in str(_res.get("error", "")):
                _res["ok"] = True
                _res["error"] = ""
        # Also bake Live Fracture if any live breakable objects exist
        _bl_sc = getattr(bpy.context.scene, "blob_live", None)
        if _bl_sc is not None and len(getattr(_bl_sc, "live_objects", ()) or ()) > 0:
            try:
                _rlb = bm.exec("live_fracture", {{"action": "bake"}})
                _res["live_fracture_baked"] = bool(_rlb.get("ok"))
                if _rlb.get("ok") and not _res.get("ok") and "No active Blob Matter simulations" in str(_res.get("error", "")):
                    _res["ok"] = True
                    _res["error"] = ""
            except Exception as _lbe:
                _extra_warnings.append(f"Live Fracture bake warning: {{_lbe}}")
    else:
        _res = bm.exec(_act, _p)

    # Enrich scene_summary with Node Fracture trees + Live Fracture detailed props
    if isinstance(_res, dict) and _act == "scene_summary" and _res.get("ok"):
        if "node_fracture_trees" not in _res:
            _res["node_fracture_trees"] = _node_fracture_summary()
        # Add pieces & launch_frame detail to live_fracture_objects
        for _lo in (_res.get("live_fracture_objects") or []):
            _ob = bpy.context.scene.objects.get(_lo.get("name", ""))
            _bl = getattr(_ob, "blob_live", None) if _ob is not None else None
            if _bl is not None:
                _lo["pieces"] = int(getattr(_bl, "pieces", 0))
                _lo["launch_frame"] = int(getattr(_bl, "launch_frame", 0))
    if isinstance(_res, dict) and _extra_warnings:
        _res.setdefault("warnings", []).extend(_extra_warnings)
    result = _res if isinstance(_res, dict) else {{"ok": True, "action": _act, "data": _res}}
"""
    res = await _exec_live_python(code, port=p, timeout=220.0)
    if not res:
        return ToolResult.error(f"❌ Canlı Blender MCP sunucusuna ({h}:{p}) ulaşılamadı.")
    if not res.get("ok"):
        return ToolResult.error(f"❌ Blender MCP hatası: {res.get('error', 'Bilinmeyen hata')}")

    payload = res.get("result") or {}
    if not isinstance(payload, dict):
        return ToolResult(text=str(payload)[:6000])

    formatted = json.dumps(payload, ensure_ascii=False, indent=2)
    if not payload.get("ok", True):
        err_msg = payload.get("error") or "Blob Matter aksiyonu başarısız oldu."
        return ToolResult.error(
            f"❌ Blob Matter `{act}` başarısız: {err_msg}\n{formatted[:4500]}\n"
            "👉 Kullanıcıya 'tamamladım' DEME; hatayı düzeltip veya `action='describe'` ile doğru parametreleri kontrol edip tekrar dene."
        )

    if act == "render_preview" and preview_out and preview_out.exists():
        return ToolResult(
            text=f"🧊 Blob Matter önizleme render'ı alındı (`{act}`):\n{formatted[:3000]}",
            attachment=preview_out,
            kind="image",
        )
    return ToolResult(text=f"✅ Blob Matter `{act}` tamamlandı:\n{formatted[:5500]}")


@tool(
    name="blender_scene_info",
    description="Açık olan Blender penceresindeki canlı 3D sahneyi (localhost:9876 Blender MCP üzerinden objeler, materyaller, ışıklar, kameralar, modifier'lar ve aktif eklentiler) okur.",
    group="blender",
    parameters={
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=[
        "blender", "sahne", "3d", "obje", "mesh", "küp", "kup", "9876", "mcp",
        "addon", "eklenti", "blob", "parçala", "parcala", "sahneyi", "simülasyon",
    ],
)
async def blender_scene_info(port: int = 9876) -> str:
    code = """
import bpy
scene = bpy.context.scene
objs = []
for o in scene.objects[:80]:
    objs.append({
        "name": o.name,
        "type": o.type,
        "location": [round(float(v), 3) for v in o.location],
        "scale": [round(float(v), 3) for v in o.scale],
        "modifiers": [m.name for m in o.modifiers],
        "selected": bool(o.select_get()),
    })
result = {
    "blender_version": bpy.app.version_string,
    "filepath": bpy.data.filepath or "(kaydedilmemiş)",
    "scene": scene.name,
    "engine": scene.render.engine,
    "frame_current": scene.frame_current,
    "frame_range": [scene.frame_start, scene.frame_end],
    "object_count": len(scene.objects),
    "active_object": bpy.context.active_object.name if bpy.context.active_object else None,
    "camera": scene.camera.name if scene.camera else None,
    "objects": objs,
    "collections": [c.name for c in bpy.data.collections[:30]],
    "enabled_addons": sorted(bpy.context.preferences.addons.keys())[:60],
}
"""
    res = await _exec_live_python(code, port=port, timeout=25.0)
    if not res:
        h, p = _bridge_target("", port)
        return (
            f"ℹ️ Canlı Blender MCP sunucusu ({h}:{p}) şu an dinlemiyor.\n"
            "• Hemen `blender_open()` çağırarak Blender 5.3.0'ı MCP (port 9876) açık olarak başlat!\n"
            "• Not: Sistemde görünen `--factory-startup` / `xvfb-run` Blender süreçleri arka plan testleridir; kullanıcı arayüzü değildir."
        )
    if not res.get("ok"):
        return f"❌ Blender sahne okuma hatası: {res.get('error')}"
    data = res.get("result") or res
    return json.dumps(data, ensure_ascii=False, indent=2)[:8000]


@tool(
    name="blender_inspect_addons",
    description=(
        "Blender'daki kurulu/aktif eklentilerin (ör. Blob Matter, RBDLab, GeoNodes vb.) gerçek `bpy.ops.*` operatör "
        "isimlerini, parametrelerini, sahne/obje özelliklerini ve kaynak dosyalarını keşfeder. "
        "Bir eklentiyi çalıştırmadan ÖNCE mutlaka bunu çağır; operatör adını asla tahmin etme!"
    ),
    group="blender",
    timeout=30,
    parameters={
        "query": {"type": "string", "description": "Aranacak eklenti veya operatör anahtar kelimesi (ör. 'blob_matter', 'fracture', 'rbd')"},
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=[
        "blender", "addon", "eklenti", "blob", "matter", "fracture", "parçala",
        "parcala", "operator", "bpy", "rbd", "simülasyon", "9876", "mcp",
    ],
)
async def blender_inspect_addons(query: str = "", port: int = 9876) -> str:
    q = (query or "").strip().lower()
    tokens = [t for t in re.split(r"[\s_\-]+", q) if t]

    code = f"""
import bpy
q = {q!r}
tokens = {tokens!r}
def _match(name):
    if not tokens:
        return True
    low = (name or "").lower()
    return any(t in low for t in tokens)

addons = [a for a in sorted(bpy.context.preferences.addons.keys()) if _match(a)]

# 1. Authoritative discovery: EVERY bpy.types.Operator subclass whose Python module belongs to the matching addon!
#    This catches operators registered under `object.*` / `mesh.*` (like `object.set_fractured_object` "Fracture It")!
addon_ops = []
seen_ids = set()
def _walk_subs(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _walk_subs(sub)

for cls in _walk_subs(bpy.types.Operator):
    mod = getattr(cls, "__module__", "") or ""
    bid = getattr(cls, "bl_idname", "") or ""
    if not bid or bid in seen_ids:
        continue
    if _match(mod) or _match(bid):
        seen_ids.add(bid)
        info = {{
            "op": f"bpy.ops.{{bid}}",
            "label": getattr(cls, "bl_label", "") or "",
            "desc": (getattr(cls, "bl_description", "") or "")[:100],
            "module": mod.split(".")[-2] + "." + mod.split(".")[-1] if "." in mod else mod,
        }}
        # Prioritize primary creation/fracture/setup entrypoints ahead of bulk/helper/remove operators!
        hay = (bid + " " + info["label"] + " " + mod + " " + info["desc"]).lower()
        all_tokens_hit = len(tokens) > 1 and all(t in hay for t in tokens)
        is_helper = any(k in bid for k in ("_bulk", "_solo", "_select", "_toggle", "_remove", "_delete", "_clear", "_free", "_hide", "_show", "_refresh", "_duplicate", "_open_", "_close_"))
        is_entry = (not is_helper) and (
            any(k in bid for k in ("set_fractured", "new_setup", "fracture_source", "fracture_all", "live_add_object", "bake_simulations"))
            or any(info["label"].lower().startswith(p) for p in ("fracture ", "start ", "create "))
        )
        prio = 0 if (all_tokens_hit and is_entry) else (1 if is_entry else (2 if all_tokens_hit else (3 if not is_helper else 4)))
        addon_ops.append((prio, bid, info))

addon_ops.sort(key=lambda x: (x[0], x[1]))
# Round-robin across operator prefixes (max 10 per prefix) so large multi-module suites don't hide `object.*` / `blob_fracture.*`!
from collections import defaultdict as _dd
_by_pref = _dd(list)
for _prio, _bid, _info in addon_ops:
    _pref = _bid.split(".", 1)[0]
    _by_pref[_pref].append((_prio, _bid, _info))
ops_list = []
_prefs_ordered = sorted(_by_pref.keys(), key=lambda p: (_by_pref[p][0][0], p))
for _round in range(10):
    for _p in _prefs_ordered:
        if _round < len(_by_pref[_p]):
            ops_list.append(_by_pref[_p][_round][2])
            if len(ops_list) >= 60:
                break
    if len(ops_list) >= 60:
        break

# Attach RNA parameters for the top 40 operators
for item in ops_list[:40]:
    try:
        mod_n, fn_n = item["op"].replace("bpy.ops.", "").split(".", 1)
        rna = getattr(getattr(bpy.ops, mod_n), fn_n).get_rna_type()
        props = [f"{{p.identifier}}:{{p.type}}" for p in rna.properties if p.identifier != "rna_type"][:10]
        if props:
            item["params"] = props
    except Exception:
        pass

scene_props = [p for p in dir(bpy.context.scene) if not p.startswith("_") and _match(p)][:30]
obj_props = [p for p in dir(bpy.types.Object) if not p.startswith("_") and _match(p)][:30]

# Detect native LLM APIs registered in `bpy.app.driver_namespace` (e.g. `blob_matter_llm`)
native_llm_apis = {{}}
for _ns_k, _ns_v in list(bpy.app.driver_namespace.items()):
    if _ns_k.endswith("_llm") and _match(_ns_k) and hasattr(_ns_v, "describe"):
        try:
            _desc = _ns_v.describe()
            if isinstance(_desc, dict):
                _acts = _desc.get("actions") or {{}}
                native_llm_apis[_ns_k] = {{
                    "version": _desc.get("version"),
                    "action_count": len(_acts) if isinstance(_acts, dict) else 0,
                    "actions": sorted(_acts.keys()) if isinstance(_acts, dict) else [],
                    "note": "Bu eklentinin resmi LLM API'si aktif! `blob_matter_action(action=..., params={{...}})` aracını doğrudan kullan.",
                }}
        except Exception:
            native_llm_apis[_ns_k] = {{"available": True}}

result = {{
    "query": q,
    "enabled_matching_addons": addons[:40],
    "native_llm_apis": native_llm_apis,
    "total_matching_ops": len(addon_ops),
    "operators": ops_list,
    "scene_props": scene_props,
    "object_props": obj_props,
}}
"""
    res = await _exec_live_python(code, port=port, timeout=25.0)
    parts: list[str] = []

    # Auto-attach any verified App Playbook matching the queried addon (e.g. config/app_playbooks/blob_matter.yaml)
    if PLAYBOOKS_DIR.exists() and tokens:
        import yaml as _yaml

        for pb_file in sorted(PLAYBOOKS_DIR.glob("*.yaml")):
            stem = pb_file.stem.lower()
            if any(t in stem or stem in q for t in tokens):
                try:
                    pb_data = _yaml.safe_load(pb_file.read_text(encoding="utf-8")) or {}
                    pb_notes = str(pb_data.get("notes", "") or "").strip()
                    if pb_notes:
                        parts.append(f"📖 DOĞRULANMIŞ EKLENTİ TARİFİ ({pb_file.name}):\n{pb_notes[:2600]}")
                except Exception:
                    pass

    if res and res.get("ok"):
        data = res.get("result") or {}
        lines = [f"🔌 Canlı Blender Eklenti/Operatör Taraması (query={q!r}, toplam {data.get('total_matching_ops', 0)} operatör):"]
        if data.get("enabled_matching_addons"):
            lines.append("Aktif Eklentiler: " + ", ".join(data["enabled_matching_addons"]))
        if data.get("native_llm_apis"):
            lines.append("⚡ RESMİ LLM API BULUNDU (ham bpy.ops yerine bunu kullan!):\n" + json.dumps(data["native_llm_apis"], ensure_ascii=False, indent=2))
        if data.get("scene_props"):
            lines.append("Scene Props: " + ", ".join(data["scene_props"][:25]))
        if data.get("object_props"):
            lines.append("Object Props: " + ", ".join(data["object_props"][:25]))
        lines.append("\nKayıtlı Operatörler:")
        for item in data.get("operators") or []:
            pstr = ", ".join(item.get("params") or [])
            lbl = f' [{item["label"]}]' if item.get("label") else ""
            desc = (item.get("desc") or "").replace("\n", " ")[:90]
            lines.append(f"  • {item['op']}({pstr}){lbl} — {desc}")
        parts.append("\n".join(lines)[:5400])
    else:
        parts.append(
            "ℹ️ Canlı Blender MCP (localhost:9876) şu an bağlı değil — önce `blender_open()` çağırıp Blender'ı MCP açık başlat! "
            "(Şimdilik diskteki Blender eklenti klasörleri taranıyor.)"
        )

    # Always append the addon's disk directory path — prioritize the ACTUAL installed Blender version (e.g. 5.3)!
    cfg_root = Path.home() / ".config" / "blender"
    pref_ver = _detect_blender_major_minor()
    disk_hits: list[str] = []
    if cfg_root.exists():
        ver_dirs = sorted(
            [p for p in cfg_root.iterdir() if p.is_dir()],
            key=lambda p: (0 if p.name == pref_ver else 1, p.name),
        )
        for ver_dir in ver_dirs:
            for base in (ver_dir / "extensions" / "user_default", ver_dir / "scripts" / "addons"):
                if not base.exists():
                    continue
                for item in sorted(base.iterdir()):
                    if item.name.startswith(".") or item.name == "__pycache__":
                        continue
                    if not tokens or any(t in item.name.lower() for t in tokens):
                        disk_hits.append(str(item))
                        if item.is_dir() and tokens:
                            key_files = sorted(
                                [p for p in item.rglob("*.py") if p.name in ("operators.py", "panels.py", "properties.py")],
                                key=lambda p: (0 if "ui" in p.parts else 1, str(p)),
                            )[:15]
                            if key_files:
                                disk_hits.append("   önemli dosyalar: " + ", ".join(str(p) for p in key_files))
            if disk_hits:
                break
    if disk_hits:
        parts.append("📁 Diskteki Eklenti Kaynakları (tam kullanım için read_file ile incele):\n" + "\n".join(disk_hits[:25]))
    return "\n\n".join(parts)[:5500]


def _wrap_bpy_with_verification(user_code: str) -> str:
    """
    Wrap LLM-provided bpy code so:
      1. It runs inside a real `VIEW_3D` `temp_override` context whenever a 3D viewport is open
         (prevents silent `poll() failed / context.area is None` failures in Blender's MCP timer!).
      2. It snapshots BEFORE vs AFTER scene state (object count, raw + evaluated mesh polygons,
         modifiers, and `blob_fracture.is_fractured` flags) so the Agent ALWAYS sees what ACTUALLY changed!
    """
    return f"""
import bpy, json as _json

def _snap_scene():
    scene = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()
    objs = {{}}
    total_raw_polys = 0
    total_eval_polys = 0
    fractured = []
    for o in scene.objects:
        raw_p = len(o.data.polygons) if o.type == "MESH" and o.data else 0
        eval_p = raw_p
        if o.type == "MESH":
            try:
                eo = o.evaluated_get(deps)
                em = eo.to_mesh()
                if em is not None:
                    eval_p = len(em.polygons)
                    eo.to_mesh_clear()
            except Exception:
                pass
        total_raw_polys += raw_p
        total_eval_polys += eval_p
        bf = getattr(o, "blob_fracture", None)
        is_frac = bool(getattr(bf, "is_fractured", False)) if bf is not None else False
        if is_frac:
            fractured.append(o.name)
        objs[o.name] = {{
            "type": o.type,
            "raw_polys": raw_p,
            "eval_polys": eval_p,
            "mods": [m.name for m in o.modifiers],
            "is_fractured": is_frac,
        }}
    return {{
        "count": len(scene.objects),
        "names": sorted(objs.keys()),
        "active": bpy.context.active_object.name if bpy.context.active_object else None,
        "selected": sorted(o.name for o in bpy.context.selected_objects),
        "raw_polys": total_raw_polys,
        "eval_polys": total_eval_polys,
        "fractured": sorted(fractured),
        "objs": objs,
    }}

_before = _snap_scene()
_user_ns = {{"__builtins__": __builtins__, "bpy": bpy, "result": {{}}}}
_user_code = {user_code!r}

# Run inside real VIEW_3D temp_override whenever Blender GUI has a 3D Viewport
_ov = None
try:
    for _win in bpy.context.window_manager.windows:
        for _area in _win.screen.areas:
            if _area.type == "VIEW_3D":
                _reg = next((_r for _r in _area.regions if _r.type == "WINDOW"), None)
                if _reg is not None:
                    _ov = {{"window": _win, "screen": _win.screen, "area": _area, "region": _reg, "space_data": _area.spaces.active}}
                    break
        if _ov:
            break
except Exception:
    _ov = None

if _ov:
    with bpy.context.temp_override(**_ov):
        exec(compile(_user_code, "<blender_exec_python>", "exec"), _user_ns)
else:
    exec(compile(_user_code, "<blender_exec_python>", "exec"), _user_ns)

try:
    bpy.context.view_layer.update()
except Exception:
    pass

_after = _snap_scene()
_added = [n for n in _after["names"] if n not in _before["objs"]]
_removed = [n for n in _before["names"] if n not in _after["objs"]]
_geom_changed = (
    _before["count"] != _after["count"]
    or _before["raw_polys"] != _after["raw_polys"]
    or _before["eval_polys"] != _after["eval_polys"]
    or _before["fractured"] != _after["fractured"]
    or {{k: v["mods"] for k, v in _before["objs"].items()}} != {{k: v["mods"] for k, v in _after["objs"].items()}}
)

_user_res = _user_ns.get("result")
result = {{
    "user_result": _user_res if isinstance(_user_res, dict) else repr(_user_res),
    "scene_diff": {{
        "view3d_context": bool(_ov),
        "changed": _geom_changed,
        "object_count": f"{{_before['count']}} -> {{_after['count']}}",
        "raw_polygons": f"{{_before['raw_polys']}} -> {{_after['raw_polys']}}",
        "evaluated_polygons": f"{{_before['eval_polys']}} -> {{_after['eval_polys']}}",
        "added_objects": _added[:25],
        "removed_objects": _removed[:25],
        "fractured_objects": _after["fractured"][:25],
        "active_object": _after["active"],
        "modifiers": {{k: v["mods"] for k, v in _after["objs"].items() if v["mods"]}},
    }},
}}
"""


@tool(
    name="blender_exec_python",
    description=(
        "Açık Blender sahnesinde localhost:9876 MCP sunucusu üzerinden doğrudan canlı Python (bpy) kodu çalıştırır "
        "(otomatik VIEW_3D context + ÖNCE/SONRA canlı sahne doğrulaması döndürür). "
        "Operatör çağırırken dönüş değerini mutlaka yazdır: `ret = bpy.ops.xxx(); print('RET:', ret)`."
    ),
    group="blender",
    risk="moderate",
    timeout=120,
    parameters={
        "code": {"type": "string", "description": "Blender içinde çalışacak Python (bpy) kodu", "required": True},
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=[
        "blender", "bpy", "modelle", "ekle", "materyal", "ışık", "isik", "3d",
        "küp", "kup", "obje", "sahne", "addon", "blob", "parçala", "parcala",
        "fracture", "9876", "mcp", "animasyon", "simülasyon", "çalıştır", "dene",
    ],
)
async def blender_exec_python(code: str, port: int = 9876) -> ToolResult:
    wrapped = _wrap_bpy_with_verification(code)
    res = await _exec_live_python(wrapped, port=port, timeout=110.0)
    if not res or not res.get("ok"):
        return ToolResult.error(_format_exec_response(res, port=port))

    lines: list[str] = ["✅ Blender bpy kodu çalıştırıldı."]
    stdout = str(res.get("stdout", "") or "").strip()
    stderr = str(res.get("stderr", "") or "").strip()
    if stdout:
        lines.append(f"stdout:\n{stdout}")
    if stderr:
        lines.append(f"stderr:\n{stderr}")

    res_obj = res.get("result") or {}
    combined_out = f"{stdout}\n{stderr}"
    failure_signals: list[str] = []
    for pat, label in (
        (r"\{'CANCELLED'\}", "Operatör {'CANCELLED'} döndü"),
        (r"poll\(\)\s*failed", "Operatör poll() context hatası verdi"),
        (r"Baked nothing", "Simülasyon hiçbir obje bake edemedi ('Baked nothing')"),
        (r"Select a mesh object to fracture", "Kırılacak uygun (kırılmamış/görünür) mesh seçili değildi"),
        (r"Nothing else to fracture together", "fracture_all tek objede çalışmaz — tek obje için object.scatter_points kullan"),
        (r"(?:FRACTURE_ERROR|BAKE_ERROR|SETUP_ERROR|Traceback \(most recent)", "Python/operatör hatası oluştu"),
    ):
        if re.search(pat, combined_out, re.I):
            failure_signals.append(label)

    if isinstance(res_obj, dict):
        u_res = res_obj.get("user_result")
        if u_res and u_res != {}:
            lines.append("result: " + json.dumps(u_res, ensure_ascii=False))
        diff = res_obj.get("scene_diff") or {}
        if diff:
            lines.append(
                "📊 CANLI SAHNE DOĞRULAMASI (ÖNCE → SONRA):\n"
                + json.dumps(diff, ensure_ascii=False, indent=2)
            )
            # Only treat `changed: false` as a failure when the script actually invoked a geometry/modifier
            # mutating `bpy.ops.*` call — NEVER falsely fail read-only inspection, keyframe animation, or property-tuning scripts!
            _looks_like_op_mutation = bool(re.search(r"\bbpy\.ops\.(?!wm\.|screen\.)", code or ""))
            _touches_anim_or_props = bool(
                re.search(r"keyframe_insert|\.location\s*=|\.rotation_euler\s*=|\.blob_live\.|\.blob_fracture\.|use_gravity|driver_namespace", code or "")
            )
            if not diff.get("changed") and _looks_like_op_mutation and not _touches_anim_or_props:
                failure_signals.append("Sahne geometrisinde/modifier'larında/parçalama durumunda HİÇBİR DEĞİŞİKLİK OLMADI")

    if failure_signals:
        lines.append(
            "⚠️ HATA / EKSİK İŞLEM TESPİT EDİLDİ:\n"
            + "\n".join(f"  - {s}" for s in failure_signals)
            + "\n👉 Kullanıcıya 'tamamladım / parçaladım' DEME! Yukarıdaki sorunu düzeltip kodu tekrar çalıştır."
        )
        return ToolResult.error("\n".join(lines)[:8000])
    return ToolResult(text="\n".join(lines)[:8000])


@tool(
    name="blender_viewport_capture",
    description="Açık Blender penceresinin 3D viewport görüntüsünü alır (isteğe bağlı belirli bir kare `frame` seçilebilir; aksiyon/çarpışma sonrası kareyi görsel doğrulamak için kullan).",
    group="blender",
    timeout=45,
    parameters={
        "frame": {"type": "integer", "description": "Opsiyonel hedef timeline karesi (ör. çarpışma/kırılma sonrası kare 60; boşsa mevcut kare)"},
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=["blender", "viewport", "önizleme", "göster", "ekran", "3d", "9876", "kare", "frame"],
)
async def blender_viewport_capture(frame: int | None = None, port: int = 9876, ctx: ToolContext | None = None) -> ToolResult:
    out_path = _project_render_path("viewport", ctx)
    target_frame = int(frame) if frame is not None else None
    code = f"""
import bpy
scene = bpy.context.scene
old_path = scene.render.filepath
old_fmt = scene.render.image_settings.file_format
old_frame = scene.frame_current
target_frame = {target_frame!r}
scene.render.filepath = {str(out_path)!r}
scene.render.image_settings.file_format = "PNG"
captured = False
try:
    if target_frame is not None:
        scene.frame_set(int(target_frame))
        bpy.context.evaluated_depsgraph_get().update()
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                reg = next((r for r in area.regions if r.type == "WINDOW"), None)
                if reg:
                    with bpy.context.temp_override(window=win, area=area, region=reg):
                        bpy.ops.render.opengl(write_still=True)
                    captured = True
                    break
        if captured:
            break
    if not captured:
        bpy.ops.render.opengl(write_still=True)
        captured = True
finally:
    if target_frame is not None:
        scene.frame_set(old_frame)
    scene.render.filepath = old_path
    scene.render.image_settings.file_format = old_fmt
result = {{"captured": captured, "frame": target_frame if target_frame is not None else old_frame, "path": {str(out_path)!r}}}
"""
    res = await _exec_live_python(code, port=port, timeout=40.0)
    if not res or not res.get("ok") or not out_path.exists():
        return ToolResult.error(f"❌ Viewport yakalanamadı: {(res or {}).get('error', 'Blender MCP kapalı')}")
    f_lbl = f" (kare {target_frame})" if target_frame is not None else ""
    return ToolResult(text=f"🧊 Blender viewport önizlemesi alındı{f_lbl}.", attachment=out_path, kind="image")


@tool(
    name="blender_verify_animation",
    description=(
        "Blender sahnesindeki animasyon, yörünge hareketi ve fizik/kırılma simülasyonunu birden fazla karede GERÇEK "
        "değerlendirilmiş (depsgraph) verilerle ölçer: her objenin kareler arası konumu, kat ettiği mesafe, "
        "yörünge dönüş açısı (°), çarpışma yakınlığı ve değerlendirilmiş geometri/parça değişimi. "
        "Kullanıcıya 'oldu' demeden önce simülasyonun gerçekten çalıştığını doğrulamak için kullan."
    ),
    group="blender",
    timeout=60,
    parameters={
        "frames": {
            "type": "array",
            "description": "Opsiyonel kontrol edilecek kare listesi (ör. [1, 25, 45, 75]; boşsa anahtar karelerden otomatik seçilir)",
        },
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=["blender", "doğrula", "verify", "animasyon", "simülasyon", "yörünge", "kırılma", "kare", "frame", "test"],
)
async def blender_verify_animation(frames: list[int] | None = None, port: int = 9876) -> ToolResult:
    req_frames = [int(f) for f in (frames or []) if isinstance(f, (int, float))][:6]
    code = f"""
import bpy, math

scene = bpy.context.scene
orig_frame = scene.frame_current
f_start = int(scene.frame_start)
f_end = int(scene.frame_end)
req_frames = {req_frames!r}

# Collect keyframe / event frames from ACTIVE SCENE objects ONLY (ignores unlinked orphan data-blocks!)
event_frames = set()
scene_objs = list(scene.objects)
for obj in scene_objs:
    ad = getattr(obj, "animation_data", None)
    act = getattr(ad, "action", None) if ad else None
    if act:
        fcs = list(getattr(act, "fcurves", []) or [])
        for lay in (getattr(act, "layers", []) or []):
            for st in (getattr(lay, "strips", []) or []):
                for cb in (getattr(st, "channelbags", []) or []):
                    fcs.extend(list(getattr(cb, "fcurves", []) or []))
        for fc in fcs:
            for kp in (getattr(fc, "keyframe_points", []) or []):
                event_frames.add(int(round(kp.co[0])))

bm_summary = None
bm = bpy.app.driver_namespace.get("blob_matter_llm")
if bm is not None:
    try:
        bm_summary = bm.scene_summary()
        for lo in (bm_summary.get("live_fracture_objects") or []):
            if lo.get("launch_frame"):
                event_frames.add(int(lo["launch_frame"]))
        for fo in (bm_summary.get("fractured_objects") or []):
            if fo.get("break_frame"):
                event_frames.add(int(fo["break_frame"]))
    except Exception:
        bm_summary = None

if req_frames:
    sample_frames = sorted({{max(f_start, min(f_end, int(f))) for f in req_frames}})
else:
    mid_ev = sorted(f for f in event_frames if f_start < f < f_end)
    if mid_ev:
        anchor = mid_ev[0]
        cands = [f_start, max(f_start + 1, anchor // 2), anchor, min(f_end, anchor + 22), min(f_end, anchor + 55)]
    else:
        span = max(1, f_end - f_start)
        cands = [f_start, f_start + min(25, span // 4), f_start + min(60, span // 2), min(f_end, f_start + 100)]
    sample_frames = sorted({{max(f_start, min(f_end, int(x))) for x in cands}})[:5]

tracked_names = [
    o.name for o in scene_objs
    if o.type == "MESH"
    and not o.name.lower().startswith("ground")
    and not any(tok in o.name.lower() for tok in ("packedboundary", "packedcore", "packedtransforms", "cutter_"))
][:16]

per_obj = {{name: [] for name in tracked_names}}
frame_totals = []

try:
    for f in sample_frames:
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        tot_meshes = 0
        tot_polys = 0
        shard_meshes = 0
        for obj in list(scene.objects):
            if obj.type != "MESH":
                continue
            tot_meshes += 1
            lname = obj.name.lower()
            if any(tok in lname for tok in ("piece", "shard", "cell", "frag", "chunk")):
                shard_meshes += 1
            try:
                ev = obj.evaluated_get(dg)
                me = ev.to_mesh()
                pc = len(me.polygons) if me else 0
                ev.to_mesh_clear()
            except Exception:
                pc = len(obj.data.polygons) if obj.data else 0
            tot_polys += pc
            if obj.name in per_obj:
                try:
                    ev = obj.evaluated_get(dg)
                    pos = [round(float(v), 3) for v in ev.matrix_world.translation]
                    vis = not (ev.hide_viewport or ev.hide_render)
                except Exception:
                    pos = [round(float(v), 3) for v in obj.matrix_world.translation]
                    vis = not obj.hide_viewport
                per_obj[obj.name].append({{"frame": f, "pos": pos, "polys": pc, "visible": vis}})
        frame_totals.append({{"frame": f, "mesh_count": tot_meshes, "shard_meshes": shard_meshes, "total_eval_polys": tot_polys}})
finally:
    scene.frame_set(orig_frame)

obj_stats = {{}}
for name, hist in per_obj.items():
    if not hist:
        continue
    travel = 0.0
    orbit_deg = 0.0
    prev_p = None
    prev_ang = None
    radii = []
    for h in hist:
        p = h["pos"]
        r_xy = math.hypot(p[0], p[1])
        radii.append(r_xy)
        ang = math.atan2(p[1], p[0]) if r_xy > 0.25 else None
        if prev_p is not None:
            travel += math.dist(prev_p, p)
        if prev_ang is not None and ang is not None:
            da = math.degrees(ang - prev_ang)
            while da > 180.0: da -= 360.0
            while da < -180.0: da += 360.0
            orbit_deg += abs(da)
        prev_p = p
        if ang is not None:
            prev_ang = ang
    polys_list = [h["polys"] for h in hist]
    vis_list = [h["visible"] for h in hist]
    obj_stats[name] = {{
        "start_pos": hist[0]["pos"],
        "end_pos": hist[-1]["pos"],
        "travel_m": round(travel, 3),
        "orbit_sweep_deg": round(orbit_deg, 1),
        "avg_orbit_radius": round(sum(radii) / max(1, len(radii)), 2),
        "polys_range": [min(polys_list), max(polys_list)],
        "visibility_changed": len(set(vis_list)) > 1,
    }}

# Pairwise closest approach across sampled frames (helps catch missed collisions!)
closest_pairs = []
names_list = list(per_obj.keys())
for i in range(len(names_list)):
    for j in range(i + 1, len(names_list)):
        a, b = names_list[i], names_list[j]
        ha, hb = per_obj[a], per_obj[b]
        if len(ha) != len(hb) or not ha:
            continue
        best_d = 1e9
        best_f = sample_frames[0]
        for k in range(len(ha)):
            d = math.dist(ha[k]["pos"], hb[k]["pos"])
            if d < best_d:
                best_d = d
                best_f = ha[k]["frame"]
        if obj_stats[a]["travel_m"] > 0.1 or obj_stats[b]["travel_m"] > 0.1:
            closest_pairs.append({{"pair": f"{{a}} <-> {{b}}", "min_dist_m": round(best_d, 3), "at_frame": best_f}})

issues = []
poly_series = [ft["total_eval_polys"] for ft in frame_totals]
mesh_series = [ft["mesh_count"] for ft in frame_totals]
shard_max = max((ft["shard_meshes"] for ft in frame_totals), default=0)
moving_objs = [n for n, st in obj_stats.items() if st["travel_m"] > 0.05]

if not moving_objs and len(obj_stats) > 1:
    issues.append("Hiçbir obje örneklenen kareler arasında hareket etmedi (tüm objeler sabit).")

bm_info = None
if isinstance(bm_summary, dict):
    sim = bm_summary.get("simulation") or {{}}
    live_objs = bm_summary.get("live_fracture_objects") or []
    frac_objs = bm_summary.get("fractured_objects") or []
    pieces_cnt = int(bm_summary.get("pieces_count") or 0)
    baked_flag = bool(sim.get("baked"))
    bm_info = {{
        "baked": baked_flag,
        "pieces_count": pieces_cnt,
        "fractured_objects": len(frac_objs),
        "live_fracture_objects": live_objs,
        "live_strikes": int(bm_summary.get("live_strikes") or 0),
        "ground": bm_summary.get("ground") or {{}},
    }}
    geom_changed = (max(poly_series) != min(poly_series)) or (max(mesh_series) != min(mesh_series)) or shard_max > 0 or any(st["visibility_changed"] for st in obj_stats.values())
    if (live_objs or frac_objs) and pieces_cnt == 0 and not geom_changed:
        issues.append(
            "Blob Matter kırılma objesi tanımlı ama değerlendirilmiş geometri/parça sayısı kareler arasında HİÇ değişmedi (pieces_count=0, kırılma tetiklenmedi!)."
        )
    if live_objs and int(bm_summary.get("live_strikes") or 0) == 0 and not geom_changed:
        for lo in live_objs:
            if str(lo.get("role") or "").upper() == "THROWN":
                issues.append(
                    f"Live Fracture objesi '{{lo.get('name')}}' role='THROWN' ama çarpışma/kırılma gerçekleşmedi (live_strikes=0, parçalanma yok)."
                )
    if (live_objs or frac_objs) and not baked_flag and pieces_cnt == 0 and not geom_changed:
        issues.append("Simülasyon bake edilmemiş görünüyor (`simulation.baked=false`, parça yok).")

# Pick the most informative action frame for viewport capture (not boring frame 1!)
best_action_frame = sample_frames[-1] if len(sample_frames) > 1 else orig_frame
if len(sample_frames) >= 3:
    best_action_frame = sample_frames[-2]

result = {{
    "sample_frames": sample_frames,
    "best_action_frame": best_action_frame,
    "frame_totals": frame_totals,
    "objects": obj_stats,
    "closest_pairs": closest_pairs[:6],
    "blob_matter": bm_info,
    "issues": issues,
}}
"""
    res = await _exec_live_python(code, port=port, timeout=55.0)
    if not res or not res.get("ok"):
        return ToolResult.error(f"❌ Çok-kareli doğrulama çalıştırılamadı: {(res or {}).get('error', 'Blender MCP kapalı')}")
    payload = res.get("result") or {}
    issues = payload.get("issues") or []
    header = (
        "⚠️ CANLI ÇOK-KARELİ SİMÜLASYON DOĞRULAMASINDA SORUNLAR BULUNDU:"
        if issues
        else "✅ Canlı çok-kareli animasyon/simülasyon ölçümleri tamamlandı:"
    )
    txt = f"{header}\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    if issues:
        txt += (
            "\n\n🔴 TESPİT EDİLEN SORUNLAR:\n"
            + "\n".join(f"  - {it}" for it in issues)
            + "\n👉 Kullanıcıya 'oldu / parçalandı / dönüyor' DEME! Eksikleri düzeltip yeniden bake + doğrula."
        )
    return ToolResult(
        text=txt[:7500],
        kind="text",
        meta={
            "issues": issues,
            "best_action_frame": payload.get("best_action_frame"),
            "telemetry": payload,
        },
    )


@tool(
    name="blender_render",
    description="Blender sahnesini RTX 4090 GPU (Cycles CUDA veya Eevee) ile render alır. Canlı sahne (port 9876) veya belirtilen `.blend` dosyası desteklenir.",
    group="blender",
    timeout=600,
    parameters={
        "blend_file": {"type": "string", "description": "Opsiyonel .blend dosya yolu (boşsa canlı açık sahne render edilir)"},
        "engine": {"type": "string", "enum": ["cycles", "eevee"], "description": "Render motoru (varsayılan cycles)"},
        "samples": {"type": "integer", "description": "Cycles sample sayısı (varsayılan 64)"},
        "resolution_percent": {"type": "integer", "description": "Çözünürlük yüzdesi (varsayılan 100)"},
        "port": {"type": "integer", "description": "Opsiyonel Blender MCP portu (varsayılan 9876)"},
    },
    keywords=["blender", "render", "cycles", "eevee", "3d", "blend"],
)
async def blender_render(
    blend_file: str = "",
    engine: str = "cycles",
    samples: int = 64,
    resolution_percent: int = 100,
    port: int = 9876,
    ctx: ToolContext | None = None,
) -> ToolResult:
    out_path = _project_render_path("render", ctx)

    if ctx and ctx.vram and engine.lower() == "cycles":
        await ctx.vram.acquire_heavy_gpu("blender_cycles")

    try:
        # 1. Live Blender if no explicit file was given
        if not blend_file:
            eng = "CYCLES" if engine.lower() == "cycles" else "BLENDER_EEVEE_NEXT"
            code = f"""
import bpy
scene = bpy.context.scene
scene.render.engine = {eng!r}
if scene.render.engine == "CYCLES":
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "CUDA"
        prefs.get_devices()
        for d in prefs.devices:
            d.use = (d.type == "CUDA")
    except Exception:
        pass
    scene.cycles.device = "GPU"
    scene.cycles.samples = {int(samples)}
scene.render.resolution_percentage = {int(resolution_percent)}
scene.render.filepath = {str(out_path)!r}
scene.render.image_settings.file_format = "PNG"
bpy.ops.render.render(write_still=True)
result = {{"rendered": True, "path": {str(out_path)!r}}}
"""
            res = await _exec_live_python(code, port=port, timeout=540.0)
            if res and res.get("ok") and out_path.exists():
                return ToolResult(text=f"🧊 Canlı Blender render tamamlandı ({engine}).", attachment=out_path, kind="image")
            return ToolResult.error(f"❌ Canlı Blender render başarısız: {(res or {}).get('error', 'Blender MCP kapalı ve blend_file verilmedi')}")

        # 2. Headless render for a .blend file
        blender = _find_blender()
        if not blender:
            return ToolResult.error("❌ Blender binary bulunamadı.")
        bpath = Path(blend_file).expanduser().resolve()
        if not bpath.exists():
            return ToolResult.error(f"❌ Dosya bulunamadı: {bpath}")

        py_script = settings.tmp_path(f"render_{int(time.time()*1000)}.py")
        eng_code = "CYCLES" if engine.lower() == "cycles" else "BLENDER_EEVEE_NEXT"
        py_script.write_text(
            f"""
import bpy
scene = bpy.context.scene
scene.render.engine = "{eng_code}"
if scene.render.engine == "CYCLES":
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "CUDA"
    prefs.get_devices()
    for d in prefs.devices:
        d.use = (d.type == "CUDA")
    scene.cycles.device = "GPU"
    scene.cycles.samples = {int(samples)}
scene.render.resolution_percentage = {int(resolution_percent)}
scene.render.filepath = "{out_path}"
scene.render.image_settings.file_format = "PNG"
bpy.ops.render.render(write_still=True)
""",
            encoding="utf-8",
        )
        proc = await asyncio.create_subprocess_exec(
            blender, "--background", str(bpath), "--python", str(py_script),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr_b = await proc.communicate()
        py_script.unlink(missing_ok=True)
        if out_path.exists():
            return ToolResult(text=f"🧊 Render tamamlandı: {bpath.name} ({engine})", attachment=out_path, kind="image")
        err = stderr_b.decode("utf-8", errors="replace")[-1000:]
        return ToolResult.error(f"❌ Render üretilemedi:\n{err}")
    finally:
        if ctx and ctx.vram and engine.lower() == "cycles":
            await ctx.vram.release_heavy_gpu()
