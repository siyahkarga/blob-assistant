#!/usr/bin/env python3
"""
Blob Assistant launcher used by the dock / desktop / Start-menu icon (Linux, macOS, Windows).

  open     (default) start the assistant if it is not running, then open its window
  start    start in the background only
  stop     close everything the assistant started (agent browser, background processes, ComfyUI,
           programs the agent opened such as Blender, local models in VRAM) and stop the assistant
           --keep-apps  leave programs the agent opened (Blender …) running
  restart  stop (keeping apps) + start (+ open unless --no-open)
  status   show what is running

The assistant runs detached from any terminal; its console output goes to <data_dir>/logs/daemon_console.log.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import settings  # noqa: E402
from core.lifecycle import (  # noqa: E402
    IS_WINDOWS,
    detached_children,
    find_processes,
    list_alive,
    proc_cmdline,
    proc_start_ticks,
    read_control_token,
    read_daemon_pid,
    terminate_tracked,
    terminate_tree,
)
from core.version import PRODUCT_NAME  # noqa: E402

HOST = "127.0.0.1"
PORT = int(settings.get("app.port", 8090))
URL = f"http://{HOST}:{PORT}/"
MAIN_PY = str(ROOT / "main.py")
ICON_SVG = ROOT / "integrations" / "desktop" / "blob-assistant.svg"


def _notify(msg: str, urgent: bool = False) -> None:
    print(msg, flush=True)
    try:
        if sys.platform.startswith("linux") and shutil.which("notify-send"):
            args = ["notify-send", "-a", PRODUCT_NAME, "-i", str(ICON_SVG)]
            if urgent:
                args += ["-u", "critical"]
            subprocess.run(args + [PRODUCT_NAME, msg], check=False, timeout=5)
        elif sys.platform == "darwin":
            safe = msg.replace('"', "'")
            subprocess.run(["osascript", "-e", f'display notification "{safe}" with title "{PRODUCT_NAME}"'], check=False, timeout=5)
    except Exception:
        pass


def _http(path: str, *, method: str = "GET", body: dict | None = None, timeout: float = 2.0, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://{HOST}:{PORT}{path}", data=data, method=method)  # noqa: S310 (fixed http URL)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return resp.status, json.loads(resp.read() or b"{}")


def is_running_here() -> bool:
    """Something answers on the port AND it is this assistant (another project may use the same port)."""
    try:
        status, data = _http("/api/auth/status", timeout=1.5)
        return status == 200 and isinstance(data, dict) and "require_auth" in data and "needs_setup" in data
    except Exception:
        return False


def port_in_use() -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def find_daemon_pid() -> int | None:
    pid, start = read_daemon_pid()
    if pid and proc_start_ticks(pid) is not None and MAIN_PY in proc_cmdline(pid):
        return pid
    hits = [p for p in find_processes(MAIN_PY) if "python" in proc_cmdline(p).lower()]
    return hits[0] if hits else None


def _python() -> str:
    """The console interpreter (python.exe, not pythonw.exe): its hidden console is inherited by the commands
    the agent runs, so no console windows flash up on Windows."""
    if IS_WINDOWS:
        py = Path(sys.executable).with_name("python.exe")
        return str(py if py.exists() else sys.executable)
    return sys.executable


def start(wait: float = 120.0) -> bool:
    if is_running_here():
        return True
    if port_in_use():
        _notify(f"Port {PORT} is used by another program; {PRODUCT_NAME} could not start.", urgent=True)
        return False
    log_path = Path(settings.data_path("logs", "daemon_console.log"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 20 * 1024 * 1024:
        log_path.replace(log_path.with_suffix(".log.1"))
    _notify("Starting…")
    start_sh = ROOT / "scripts" / "start.sh"
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"  # read/write every file as UTF-8, also on Windows
    env["PYTHONIOENCODING"] = "utf-8"
    with open(log_path, "ab") as log_fh:
        if IS_WINDOWS:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
            subprocess.Popen(
                [_python(), "-X", "utf8", MAIN_PY], cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log_fh,
                stderr=subprocess.STDOUT, creationflags=flags, env=env,
            )
        else:
            bash = shutil.which("bash")
            cmd = [bash, str(start_sh)] if bash and start_sh.exists() else [sys.executable, MAIN_PY]
            subprocess.Popen(
                cmd, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=log_fh, stderr=subprocess.STDOUT, start_new_session=True,
                env=env,
            )
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if is_running_here():
            return True
        time.sleep(0.7)
    _notify(f"Start did not finish within {int(wait)} s. Log: {log_path}", urgent=True)
    return False


def _should_use_software_gpu() -> bool:
    """
    Use a zero-VRAM software-composited Chromium window when explicitly requested OR automatically
    on Linux Wayland + NVIDIA, where Chromium's Skia/Viz Wayland tile pool can corrupt/duplicate tiles
    when local LLMs + 3D apps saturate VRAM (>90%).
    """
    val = settings.get("app.launcher_software_gpu", "auto")
    if isinstance(val, bool):
        return val
    s = str(val or "auto").strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off"):
        return False
    # "auto": enable on Linux Wayland with an NVIDIA GPU
    if sys.platform.startswith("linux"):
        is_wayland = os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
        has_nvidia = Path("/dev/nvidia0").exists()
        return is_wayland and has_nvidia
    return False


def _app_window_cmd() -> list[str] | None:
    """A chromeless app window (Chromium-based --app mode) when such a browser is available."""
    preferred = str(settings.get("app.launcher_browser", "") or "").strip()
    if sys.platform == "darwin":
        for app in ([preferred] if preferred else []) + ["Google Chrome", "Brave Browser", "Microsoft Edge", "Chromium"]:
            if app and Path(f"/Applications/{app}.app").exists():
                return ["open", "-na", app, "--args", f"--app={URL}"]
        return None
    if IS_WINDOWS:
        for exe in (
            preferred,
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        ):
            if exe and Path(exe).exists():
                return [exe, f"--app={URL}"]
        return None
    candidates = [preferred] if preferred else []
    try:
        default = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        default = ""
    if "brave" in default:
        candidates.append("brave-browser")
    elif "chrome" in default:
        candidates.append("google-chrome")
    elif "chromium" in default:
        candidates.append("chromium")
    candidates += ["brave-browser", "google-chrome", "chromium", "microsoft-edge"]
    sw_gpu = _should_use_software_gpu()
    for c in candidates:
        if c and shutil.which(c):
            cmd = [c, f"--app={URL}"]
            if sw_gpu:
                prof = Path(settings.data_path("ui_browser_profile"))
                prof.mkdir(parents=True, exist_ok=True)
                cmd += [f"--user-data-dir={prof}", "--disable-gpu", "--disable-gpu-compositing"]
            return cmd
    return None


def open_ui() -> None:
    cmd = _app_window_cmd()
    if cmd:
        kwargs = {"start_new_session": True} if not IS_WINDOWS else {}
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    else:
        import webbrowser

        webbrowser.open(URL)


def _unload_ollama_models() -> list[str]:
    base = str(settings.get("llm.ollama_url", "http://127.0.0.1:11434")).rstrip("/")
    names: list[str] = []
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=3) as r:  # noqa: S310
            names = [m.get("name", "") for m in json.loads(r.read()).get("models") or []]
        for n in names:
            req = urllib.request.Request(
                f"{base}/api/generate", data=json.dumps({"model": n, "keep_alive": 0}).encode(), method="POST"
            )
            req.add_header("Content-Type", "application/json")
            urllib.request.urlopen(req, timeout=10).read()  # noqa: S310
    except Exception:
        pass
    return names


def stop(close_apps: bool = True, quiet: bool = False, restart: bool = False) -> None:
    pid = find_daemon_pid()
    graceful = False
    token = read_control_token()
    if token and is_running_here():
        try:
            _http(
                "/api/system/shutdown",
                method="POST",
                body={"close_apps": close_apps, "restart": restart},
                timeout=90,
                headers={"X-Control-Token": token},
            )
            graceful = True
        except Exception as exc:
            print(f"Graceful shutdown request failed ({exc}); stopping the process directly.")
    if pid:
        start_ticks = proc_start_ticks(pid)
        deadline = time.monotonic() + (25 if graceful else 0)
        while time.monotonic() < deadline and proc_start_ticks(pid) == start_ticks:
            time.sleep(0.3)
        if proc_start_ticks(pid) == start_ticks and start_ticks is not None:
            # Keep apps: tracked agent-opened programs AND anything running in its own session
            # (older daemons did not track their launches)
            keep = set() if close_apps else ({int(e["pid"]) for e in list_alive({"app"})} | set(detached_children(pid)))
            terminate_tree(pid, start_ticks=start_ticks, timeout=10, exclude=keep)
    # Leftovers from an earlier crash, then free the GPU
    kinds = {"process", "service"} | ({"app"} if close_apps else set())
    leftovers = terminate_tracked(kinds)
    unloaded = _unload_ollama_models()
    if not quiet:
        extra = []
        if leftovers:
            extra.append("closed: " + ", ".join(leftovers))
        if unloaded:
            extra.append("removed from VRAM: " + ", ".join(unloaded))
        _notify("Closed." + (" " + "; ".join(extra) if extra else "") if (pid or leftovers or unloaded) else "It was not running.")


def status() -> None:
    pid = find_daemon_pid()
    print(f"{PRODUCT_NAME}: {'RUNNING (PID ' + str(pid) + ')' if pid else 'stopped'} — {URL} {'(responding)' if is_running_here() else ''}")
    for e in list_alive():
        print(f"  • {e.get('kind'):8} {e.get('label')} (PID {e.get('pid')})")


def main() -> None:
    ap = argparse.ArgumentParser(description=f"Open / stop {PRODUCT_NAME}")
    ap.add_argument("command", nargs="?", default="open", choices=["open", "start", "stop", "restart", "status"])
    ap.add_argument("--keep-apps", action="store_true", help="stop: keep programs the agent opened (Blender …)")
    ap.add_argument("--no-open", action="store_true", help="restart: do not open a window afterwards")
    ap.add_argument("--delay", type=float, default=0.0, help="wait this many seconds first (used by the updater)")
    args = ap.parse_args()
    if args.delay > 0:
        time.sleep(args.delay)
    if args.command == "status":
        status()
    elif args.command == "start":
        sys.exit(0 if start() else 1)
    elif args.command == "stop":
        stop(close_apps=not args.keep_apps)
    elif args.command == "restart":
        stop(close_apps=False, quiet=True, restart=True)
        if start() and not args.no_open:
            open_ui()
    else:
        if start():
            open_ui()


if __name__ == "__main__":
    main()
