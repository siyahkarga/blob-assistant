"""
Blob Assistant — Live Blender 5.x Bridge Add-on.

Install via: `python scripts/install_blender_addon.py`
(Or in Blender: Edit → Preferences → Add-ons → Install from Disk → select this file).

Opens a localhost-only TCP JSON-RPC server (127.0.0.1:9876) safely synchronized with
Blender's main UI thread via `bpy.app.timers`, allowing My_Assistant's Agent (/age)
to inspect the live scene, execute bpy scripts, capture viewport previews, and render!
"""

bl_info = {
    "name": "My_Assistant Live Bridge",
    "author": "My_Assistant",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > MyAssistant",
    "description": "Local TCP JSON-RPC bridge for live AI 3D scene control",
    "category": "Development",
}

import io
import json
import queue
import socket
import threading
import traceback
from contextlib import redirect_stdout

import bpy

HOST = "127.0.0.1"
PORT = 9876

_server_socket = None
_server_thread = None
_running = False
_cmd_queue: "queue.Queue" = queue.Queue()


def _handle_on_main_thread(req: dict) -> dict:
    method = req.get("method", "")
    params = req.get("params") or {}

    if method == "ping":
        return {"ok": True, "blender_version": bpy.app.version_string}

    if method == "scene_info":
        scene = bpy.context.scene
        objects = []
        for obj in scene.objects:
            objects.append(
                {
                    "name": obj.name,
                    "type": obj.type,
                    "location": [round(v, 3) for v in obj.location],
                    "rotation_euler": [round(v, 3) for v in obj.rotation_euler],
                    "scale": [round(v, 3) for v in obj.scale],
                    "materials": [m.name for m in getattr(obj.data, "materials", []) if m],
                    "modifiers": [mod.name for mod in obj.modifiers],
                }
            )
        return {
            "ok": True,
            "scene_name": scene.name,
            "blend_file": bpy.data.filepath,
            "render_engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y],
            "frame_current": scene.frame_current,
            "frame_range": [scene.frame_start, scene.frame_end],
            "object_count": len(objects),
            "objects": objects[:150],
        }

    if method == "exec_python":
        code = str(params.get("code", ""))
        buf = io.StringIO()
        ns = {"bpy": bpy, "scene": bpy.context.scene}
        try:
            with redirect_stdout(buf):
                exec(compile(code, "<my_assistant_bpy>", "exec"), ns, ns)
            return {"ok": True, "stdout": buf.getvalue()[:6000]}
        except Exception:
            return {"ok": False, "error": traceback.format_exc()[-4000:], "stdout": buf.getvalue()[:2000]}

    if method == "viewport_capture":
        out_path = str(params.get("output_path", "/tmp/blender_viewport.png"))
        scene = bpy.context.scene
        prev_path = scene.render.filepath
        prev_fmt = scene.render.image_settings.file_format
        try:
            scene.render.filepath = out_path
            scene.render.image_settings.file_format = "PNG"
            bpy.ops.render.opengl(write_still=True)
            return {"ok": True, "path": out_path}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            scene.render.filepath = prev_path
            scene.render.image_settings.file_format = prev_fmt

    if method == "render_still":
        out_path = str(params.get("output_path", "/tmp/blender_render.png"))
        engine = params.get("engine")
        samples = params.get("samples")
        scene = bpy.context.scene
        if engine:
            scene.render.engine = engine
        if samples and scene.render.engine == "CYCLES":
            scene.cycles.samples = int(samples)
        scene.render.filepath = out_path
        scene.render.image_settings.file_format = "PNG"
        bpy.ops.render.render(write_still=True)
        return {"ok": True, "path": out_path}

    return {"ok": False, "error": f"Unknown method: {method}"}


def _timer_pump():
    if not _running:
        return None
    while not _cmd_queue.empty():
        req, resp_box, evt = _cmd_queue.get_nowait()
        try:
            resp_box["result"] = _handle_on_main_thread(req)
        except Exception:
            resp_box["result"] = {"ok": False, "error": traceback.format_exc()}
        evt.set()
    return 0.05


def _client_worker(conn: socket.socket):
    try:
        chunks = []
        conn.settimeout(30.0)
        while True:
            data = conn.recv(65536)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return
        req = json.loads(raw)
        resp_box = {}
        evt = threading.Event()
        _cmd_queue.put((req, resp_box, evt))
        evt.wait(timeout=300.0)
        out = json.dumps(resp_box.get("result", {"ok": False, "error": "timeout"}), ensure_ascii=False) + "\n"
        conn.sendall(out.encode("utf-8"))
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _accept_loop():
    global _server_socket
    _server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    _server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    _server_socket.bind((HOST, PORT))
    _server_socket.listen(8)
    _server_socket.settimeout(1.0)
    while _running:
        try:
            conn, _ = _server_socket.accept()
            threading.Thread(target=_client_worker, args=(conn,), daemon=True).start()
        except socket.timeout:
            continue
        except OSError:
            break


def start_server():
    global _running, _server_thread
    if _running:
        return
    _running = True
    _server_thread = threading.Thread(target=_accept_loop, daemon=True)
    _server_thread.start()
    bpy.app.timers.register(_timer_pump, persistent=True)


def stop_server():
    global _running, _server_socket
    _running = False
    if _server_socket:
        try:
            _server_socket.close()
        except Exception:
            pass
        _server_socket = None


class MYASSISTANT_PT_Panel(bpy.types.Panel):
    bl_label = "My_Assistant Bridge"
    bl_idname = "MYASSISTANT_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MyAssistant"

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"Status: {'ACTIVE' if _running else 'STOPPED'}")
        layout.label(text=f"Port: {HOST}:{PORT}")


def register():
    bpy.utils.register_class(MYASSISTANT_PT_Panel)
    start_server()


def unregister():
    stop_server()
    bpy.utils.unregister_class(MYASSISTANT_PT_Panel)


if __name__ == "__main__":
    register()
