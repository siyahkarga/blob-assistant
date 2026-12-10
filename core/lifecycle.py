"""
Blob Assistant — Process lifecycle: what did the assistant start, and how do we close all of it?

  - Every external program the assistant launches on its own (agent-opened apps such as Blender,
    background servers from `process_manager`, ComfyUI it started) is recorded with `track()`.
    The list is persisted in `<data_dir>/run/spawned.json`, so it can still be cleaned up even if the
    daemon itself crashed. Process identity is checked with the process creation time, so a recycled PID
    of an unrelated program is never killed.
  - The daemon writes `<data_dir>/run/daemon.pid` and a private `control.token` (owner-only) that the
    launcher (`scripts/my_assistant_ctl.py`) uses to ask for a clean shutdown.

Cross-platform (Linux, macOS, Windows) via psutil.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import psutil

from config.settings import settings

log = logging.getLogger("my_assistant.lifecycle")

_lock = threading.Lock()
IS_WINDOWS = os.name == "nt"


def run_dir() -> Path:
    d = Path(settings.data_path("run"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _registry_path() -> Path:
    return run_dir() / "spawned.json"


def proc_start_ticks(pid: int) -> float | None:
    """Process creation time (seconds since epoch, rounded) or None if it does not exist."""
    try:
        return round(psutil.Process(int(pid)).create_time(), 2)
    except Exception:
        return None


def _same_process(pid: int, start: Any) -> bool:
    now = proc_start_ticks(pid)
    if now is None or start is None:
        return False
    try:
        return abs(float(now) - float(start)) < 0.05
    except (TypeError, ValueError):
        return False


def proc_cmdline(pid: int) -> str:
    try:
        return " ".join(psutil.Process(int(pid)).cmdline())
    except Exception:
        return ""


def proc_session_id(pid: int) -> int | None:
    if IS_WINDOWS:
        return None
    try:
        return os.getsid(int(pid))
    except Exception:
        return None


def _load() -> list[dict[str, Any]]:
    try:
        data = json.loads(_registry_path().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(entries: list[dict[str, Any]]) -> None:
    p = _registry_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def track(pid: int, *, kind: str, label: str, cmd: str = "") -> None:
    """Remember a process the assistant started. kind: app | service | process."""
    if not pid:
        return
    start = proc_start_ticks(pid)
    if start is None:
        return
    entry = {
        "pid": int(pid),
        "start": start,
        "kind": kind,
        "label": label[:80],
        "cmd": (cmd or proc_cmdline(pid))[:300],
        "ts": time.time(),
    }
    with _lock:
        entries = [e for e in _load() if is_alive(e)]
        entries.append(entry)
        _save(entries)


def is_alive(entry: dict[str, Any]) -> bool:
    pid = int(entry.get("pid") or 0)
    return bool(pid) and _same_process(pid, entry.get("start"))


def list_alive(kinds: set[str] | None = None) -> list[dict[str, Any]]:
    with _lock:
        alive = [e for e in _load() if is_alive(e)]
        _save(alive)
    return [e for e in alive if kinds is None or e.get("kind") in kinds]


def _descendants(pid: int) -> list[int]:
    try:
        return [c.pid for c in psutil.Process(int(pid)).children(recursive=True)]
    except Exception:
        return []


def detached_children(pid: int) -> list[int]:
    """
    Direct children started in their own session — how the assistant launches desktop programs
    (Blender, launch_app). Helpers such as the Playwright browser are grandchildren and not included.
    """
    if IS_WINDOWS:
        return []
    sid = proc_session_id(pid)
    out: list[int] = []
    try:
        for c in psutil.Process(int(pid)).children(recursive=False):
            csid = proc_session_id(c.pid)
            if csid is not None and csid != sid:
                out.append(c.pid)
    except Exception:
        pass
    return out


def terminate_tree(
    pid: int, *, start_ticks: Any = None, timeout: float = 6.0, exclude: set[int] | None = None
) -> bool:
    """
    Terminate a process and all its descendants, kill whatever is left after `timeout`.
    `exclude`: PIDs whose whole subtree must be left running (e.g. apps the user wants to keep).
    """
    if start_ticks is not None and not _same_process(pid, start_ticks):
        return False
    skip: set[int] = set()
    for ex in exclude or set():
        skip.add(ex)
        skip.update(_descendants(ex))
    procs: list[psutil.Process] = []
    for p in [pid] + _descendants(pid):
        if p in skip:
            continue
        try:
            procs.append(psutil.Process(p))
        except Exception:
            continue
    for p in procs:
        try:
            p.terminate()
        except Exception:
            pass
    _, alive = psutil.wait_procs(procs, timeout=timeout)
    for p in alive:
        try:
            p.kill()
        except Exception:
            pass
    return True


def terminate_tracked(kinds: set[str] | None = None, *, timeout: float = 6.0) -> list[str]:
    """Close tracked processes (optionally only some kinds). Returns the labels that were closed."""
    closed: list[str] = []
    for e in list_alive(kinds):
        try:
            if terminate_tree(int(e["pid"]), start_ticks=e.get("start"), timeout=timeout):
                closed.append(f"{e.get('label')} (PID {e.get('pid')})")
        except Exception as exc:
            log.warning("Could not close %s: %s", e.get("label"), exc)
    with _lock:
        _save([e for e in _load() if is_alive(e)])
    return closed


def find_processes(cmd_substring: str) -> list[int]:
    out: list[int] = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmd = " ".join(p.info.get("cmdline") or [])
        except Exception:
            continue
        if cmd_substring in cmd and p.info["pid"] != os.getpid():
            out.append(p.info["pid"])
    return out


# ── Daemon PID & control token ─────────────────────────────────────────────


def write_daemon_files(port: int) -> str:
    token = secrets.token_urlsafe(32)
    d = run_dir()
    (d / "daemon.pid").write_text(json.dumps({"pid": os.getpid(), "start": proc_start_ticks(os.getpid()), "port": port}))
    tok = d / "control.token"
    tok.write_text(token)
    try:
        os.chmod(tok, 0o600)
    except OSError:
        pass
    return token


def remove_daemon_files() -> None:
    """Remove the PID/token files — only if they still belong to this process (a newer daemon may own them)."""
    d = run_dir()
    try:
        info = json.loads((d / "daemon.pid").read_text())
        if int(info.get("pid", 0)) != os.getpid():
            return
    except Exception:
        pass
    for name in ("daemon.pid", "control.token"):
        try:
            (d / name).unlink(missing_ok=True)
        except Exception:
            pass


def read_control_token() -> str:
    try:
        return (run_dir() / "control.token").read_text().strip()
    except Exception:
        return ""


def read_daemon_pid() -> tuple[int, Any]:
    try:
        info = json.loads((run_dir() / "daemon.pid").read_text())
        return int(info.get("pid", 0)), info.get("start")
    except Exception:
        return 0, None
