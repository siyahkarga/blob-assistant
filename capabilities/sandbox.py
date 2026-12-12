"""
Blob Assistant — operating-system sandbox for shell commands the agent runs.

With `sandbox.mode: workspace` (the default where it is available) every `run_shell` / `process_manager start`
command runs with the whole filesystem READ-ONLY except:
  * the chat's project folder (and the command's working folder when it lies inside it),
  * temporary folders (/tmp, the app's tmp dir, macOS per-user temp),
  * package-manager caches (~/.cache, ~/.npm, ~/.cargo …) so installs inside the project still work,
  * extra folders from `sandbox.writable_paths`.
Network stays on unless `sandbox.network: false`.

Engines: Linux → bubblewrap (`bwrap`), macOS → Seatbelt (`sandbox-exec`). Windows has no sandbox: commands run
normally there and Settings says so. Each engine is probed once with a harmless command; if the probe fails
(bwrap missing, unprivileged user namespaces blocked by AppArmor …) the sandbox reports itself unavailable instead
of breaking every command.

A command that really must write elsewhere can be re-run with `sandbox=false`; that always needs the user's approval.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from config.settings import settings

log = logging.getLogger("my_assistant.sandbox")

# Caches / tool homes that package managers write to; harmless to keep writable.
_CACHE_DIRS = [
    "~/.cache",
    "~/.npm",
    "~/.yarn",
    "~/.pnpm-store",
    "~/.local/share/pnpm",
    "~/.bun",
    "~/.cargo",
    "~/.rustup",
    "~/go",
    "~/.m2",
    "~/.gradle",
    "~/.nuget",
    "~/.dotnet",
    "~/.deno",
    "~/.ollama/tmp",
    "~/Library/Caches",
]

SANDBOX_HINT = (
    "[SANDBOX] This command ran in the sandbox: only the project folder, temp folders and package caches are "
    "writable, the rest of the computer is read-only. Keep the work inside the project folder (e.g. a local "
    ".venv or node_modules). If it truly has to write elsewhere, run it again with sandbox=false — the user "
    "will be asked to approve."
)


def mode() -> str:
    m = str(settings.get("sandbox.mode", "workspace") or "workspace").strip().lower()
    return m if m in ("workspace", "off") else "workspace"


def network_allowed() -> bool:
    return bool(settings.get("sandbox.network", True))


def _engine() -> str:
    sysname = platform.system()
    if sysname == "Linux" and shutil.which("bwrap"):
        return "bwrap"
    if sysname == "Darwin" and Path("/usr/bin/sandbox-exec").exists():
        return "seatbelt"
    return ""


def _real(p: str | Path) -> str:
    return os.path.realpath(os.path.expanduser(str(p)))


def _writable_paths(workspace_dir: str, work_dir: str) -> list[str]:
    paths: list[str] = []
    tmp_dir = settings.get("app.tmp_dir", "") or ""
    for p in [workspace_dir, "/tmp", "/var/tmp", tmp_dir, os.environ.get("TMPDIR", "")]:
        if p:
            paths.append(p)
    # The working folder only when it lies inside the project folder
    if work_dir and workspace_dir:
        try:
            Path(_real(work_dir)).relative_to(_real(workspace_dir))
            paths.append(work_dir)
        except ValueError:
            pass
    paths += list(_CACHE_DIRS)
    paths += [str(x) for x in (settings.get("sandbox.writable_paths", []) or []) if x]
    out: list[str] = []
    home = _real("~")
    for p in paths:
        rp = _real(p)
        if not os.path.isdir(rp) or rp in out:
            continue
        if rp in ("/", home):  # never make the whole disk or the whole home writable
            continue
        out.append(rp)
    return out


def _hidden_paths(remote: bool) -> tuple[list[str], list[str]]:
    """(folders, files) the command must not see. Contacts wall: Blob Assistant's private data always; for online
    models also the desktop session (D-Bus, Wayland/X11, agents), so a command cannot drive other windows."""
    from core import contact_wall

    dirs = [d for d in contact_wall.private_dirs() if os.path.isdir(d)]
    files = [f for f in contact_wall.private_files() if os.path.isfile(f)]
    if remote:
        run_user = f"/run/user/{os.getuid()}" if hasattr(os, "getuid") else ""
        for d in (run_user, "/tmp/.X11-unix", "/tmp/.ICE-unix"):
            if d and os.path.isdir(d):
                dirs.append(d)
        for f in ("~/.Xauthority", "~/.ICEauthority"):
            rf = _real(f)
            if os.path.isfile(rf):
                files.append(rf)
    return dirs, files


def _bwrap_argv(command: str, *, workspace_dir: str, work_dir: str, network: bool, remote: bool = True) -> list[str]:
    argv = [
        "bwrap",
        "--ro-bind", "/", "/",
        "--dev-bind", "/dev", "/dev",
        "--proc", "/proc",
        "--die-with-parent",
        "--new-session",
        # Its own process namespace: commands cannot see Blob Assistant's process (or its environment), and nothing
        # they start can leave the sandbox's process tree (the server uses that to refuse their requests)
        "--unshare-pid",
        "--unshare-ipc",
    ]
    for p in _writable_paths(workspace_dir, work_dir):
        argv += ["--bind", p, p]
    dirs, files = _hidden_paths(remote)
    for d in dirs:
        argv += ["--tmpfs", d]
    for f in files:
        argv += ["--ro-bind", "/dev/null", f]
    if not network or (remote and _isolate_remote_network()):
        argv.append("--unshare-net")
    argv += ["--chdir", _real(work_dir) if work_dir else "/", "/bin/bash", "-c", command]
    return argv


def _isolate_remote_network() -> bool:
    """Online models' commands lose the network only when a local bridge would otherwise be reachable that the server
    cannot guard itself (the WhatsApp bridge). Blob Assistant's own address checks who is calling, and Signal is
    reached through a private socket."""
    return bool(settings.get("channels.whatsapp.enabled", False))


# ── Who is calling? (the server refuses requests that come from a command an agent started) ────

_ACTIVE: set[int] = set()


def track(pid: int) -> None:
    """Remember a sandboxed command (its bwrap process); everything it starts stays below it."""
    if pid:
        _ACTIVE.add(int(pid))


def _socket_inode(client_port: int, server_port: int) -> str:
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(fn).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10:
                continue
            try:
                lp = int(parts[1].rsplit(":", 1)[1], 16)
                rp = int(parts[2].rsplit(":", 1)[1], 16)
            except (ValueError, IndexError):
                continue
            if lp == client_port and rp == server_port and parts[9] != "0":
                return parts[9]
    return ""


def _holds_socket(pid: int, target: str) -> bool:
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                if os.readlink(f"/proc/{pid}/fd/{fd}") == target:
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def agent_peer(client_port: int, server_port: int) -> str:
    """'' for an ordinary local program (your browser), else who made this loopback connection: a sandboxed agent
    command, or Blob Assistant's own process (a tool fetching its own address)."""
    if platform.system() != "Linux" or not client_port:
        return ""
    inode = _socket_inode(int(client_port), int(server_port))
    if not inode:
        return ""
    target = f"socket:[{inode}]"
    if _holds_socket(os.getpid(), target):
        return "Blob Assistant's own tools"
    if not _ACTIVE:
        return ""
    try:
        import psutil
    except Exception:
        return ""
    for root in list(_ACTIVE):
        try:
            top = psutil.Process(root)
            procs = [top, *top.children(recursive=True)]
        except Exception:
            _ACTIVE.discard(root)
            continue
        for pr in procs:
            if _holds_socket(pr.pid, target):
                return "a command run by an agent"
    return ""


def _seatbelt_profile(*, workspace_dir: str, work_dir: str, network: bool) -> str:
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'

    from core import contact_wall

    writable = _writable_paths(workspace_dir, work_dir) + ["/private/tmp", "/private/var/folders"]
    rules = " ".join(f"(subpath {q(_real(p))})" for p in writable)
    prof = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f"(allow file-write* {rules} (literal \"/dev/null\") (literal \"/dev/zero\") (subpath \"/dev/fd\") "
        "(regex #\"^/dev/tty\") (regex #\"^/dev/ptmx\"))",
    ]
    # Contacts wall: Blob Assistant's private data cannot be read, its own address and the bridges cannot be reached
    hidden = [f"(subpath {q(d)})" for d in contact_wall.private_dirs()] + [f"(literal {q(f)})" for f in contact_wall.private_files()]
    if hidden:
        prof.append(f"(deny file-read* {' '.join(hidden)})")
    prof += [f'(deny network-outbound (remote ip "localhost:{port}"))' for port in sorted(contact_wall.protected_ports())]
    if not network:
        prof += ["(deny network*)", '(allow network* (remote ip "localhost:*"))', '(allow network* (local unix))']
        prof += [f'(deny network-outbound (remote ip "localhost:{port}"))' for port in sorted(contact_wall.protected_ports())]
    return "\n".join(prof)


def current_is_remote() -> bool:
    """Is the tool call being run for an online model? (unknown counts as online)"""
    from capabilities.registry import CURRENT_BACKEND
    from core import contact_wall

    return not contact_wall.is_local_backend(CURRENT_BACKEND.get())


def build_argv(
    command: str, *, workspace_dir: str, work_dir: str, network: bool | None = None, remote: bool | None = None
) -> list[str] | None:
    """argv that runs `command` inside the sandbox, or None when it must run unsandboxed."""
    if mode() == "off":
        return None
    ok, _ = status_cached()
    if not ok:
        return None
    net = network_allowed() if network is None else network
    rem = current_is_remote() if remote is None else remote
    eng = _engine()
    if eng == "bwrap":
        return _bwrap_argv(command, workspace_dir=workspace_dir, work_dir=work_dir, network=net, remote=rem)
    if eng == "seatbelt":
        prof = _seatbelt_profile(workspace_dir=workspace_dir, work_dir=work_dir, network=net)
        return ["/usr/bin/sandbox-exec", "-p", prof, "/bin/bash", "-c", command]
    return None


@lru_cache(maxsize=1)
def _probe() -> tuple[bool, str]:
    eng = _engine()
    if not eng:
        sysname = platform.system()
        if sysname == "Linux":
            return False, "bubblewrap (bwrap) is not installed — install it with your package manager (e.g. `sudo apt install bubblewrap`)."
        if sysname == "Windows":
            return False, "Windows has no command sandbox; commands run with your normal permissions."
        return False, f"No sandbox engine for {sysname}."
    probe_dir = settings.tmp_path("sandbox_probe", "x").parent
    probe_dir.mkdir(parents=True, exist_ok=True)
    marker = probe_dir / "ok.txt"
    try:
        marker.unlink(missing_ok=True)
    except OSError:
        pass
    # Writing inside the workspace must work, writing to the home folder must fail
    home_target = Path.home() / ".blob_sandbox_probe"
    cmd = f'echo ok > "{marker}" && ( echo x > "{home_target}" 2>/dev/null && echo LEAK || echo blocked )'
    argv: list[str]
    if eng == "bwrap":
        argv = _bwrap_argv(cmd, workspace_dir=str(probe_dir), work_dir=str(probe_dir), network=True)
    else:
        argv = ["/usr/bin/sandbox-exec", "-p",
                _seatbelt_profile(workspace_dir=str(probe_dir), work_dir=str(probe_dir), network=True),
                "/bin/bash", "-c", cmd]
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=20)
    except Exception as exc:
        return False, f"{eng} could not start: {exc}"
    out = proc.stdout.decode("utf-8", "replace")
    if home_target.exists():
        try:
            home_target.unlink()
        except OSError:
            pass
        return False, f"{eng} did not block writes outside the project; sandbox disabled."
    if proc.returncode != 0 or "blocked" not in out or not marker.exists():
        err = proc.stderr.decode("utf-8", "replace").strip()[:300]
        hint = ""
        if eng == "bwrap" and ("uid map" in err or "Operation not permitted" in err or "setting up uid" in err):
            hint = (" On Ubuntu 24.04+ unprivileged user namespaces are restricted by AppArmor; see "
                    "https://ubuntu.com/blog/ubuntu-23-10-restricted-unprivileged-user-namespaces")
        return False, f"{eng} test failed (exit {proc.returncode}): {err or out.strip()[:200]}{hint}"
    return True, eng


def status_cached() -> tuple[bool, str]:
    return _probe()


def reset_probe() -> None:
    _probe.cache_clear()


def status() -> dict[str, Any]:
    ok, info = status_cached()
    return {
        "mode": mode(),
        "available": ok,
        "engine": info if ok else _engine(),
        "reason": "" if ok else info,
        "active": ok and mode() == "workspace",
        "network": network_allowed(),
        "platform": platform.system(),
    }


def looks_blocked(stderr_text: str) -> bool:
    t = (stderr_text or "").lower()
    if "read-only file system" in t:
        return True
    return platform.system() == "Darwin" and "operation not permitted" in t


def run_command(
    cmd: list[str], *, cwd: str, env: dict[str, str] | None = None, timeout: int = 60, db: Any = None
) -> subprocess.CompletedProcess:
    """Run a tool's helper command (git, pytest, cargo …) inside the sandbox like `run_shell`: these can run code from
    the project (git hooks and config, tests, build scripts), so they get the same walls."""
    import shlex

    from capabilities.registry import CURRENT_WORKSPACE
    from core import contact_wall

    remote = current_is_remote()
    run_env = contact_wall.clean_env(dict(env if env is not None else os.environ), remote=remote)
    ws = CURRENT_WORKSPACE.get() or ""
    ws = _real(ws) if ws and os.path.isdir(ws) else ""
    argv = build_argv(shlex.join(cmd), workspace_dir=ws, work_dir=cwd, remote=remote)
    if not argv:
        if remote and contact_wall.contacts_present(db):
            return subprocess.CompletedProcess(
                cmd, 126, "", "Contacts wall: the sandbox is off or unavailable, so this cannot run for an online model."
            )
        return subprocess.run(cmd, cwd=cwd, env=run_env, capture_output=True, text=True, timeout=timeout)
    proc = subprocess.Popen(
        argv, cwd=cwd, env=run_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    )
    track(proc.pid)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            proc.kill()
        proc.communicate()
        raise
    finally:
        _ACTIVE.discard(proc.pid)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
