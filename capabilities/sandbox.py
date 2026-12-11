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


def _bwrap_argv(command: str, *, workspace_dir: str, work_dir: str, network: bool) -> list[str]:
    argv = [
        "bwrap",
        "--ro-bind", "/", "/",
        "--dev-bind", "/dev", "/dev",
        "--proc", "/proc",
        "--die-with-parent",
    ]
    for p in _writable_paths(workspace_dir, work_dir):
        argv += ["--bind", p, p]
    if not network:
        argv.append("--unshare-net")
    argv += ["--chdir", _real(work_dir) if work_dir else "/", "/bin/bash", "-c", command]
    return argv


def _seatbelt_profile(*, workspace_dir: str, work_dir: str, network: bool) -> str:
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'

    writable = _writable_paths(workspace_dir, work_dir) + ["/private/tmp", "/private/var/folders"]
    rules = " ".join(f"(subpath {q(_real(p))})" for p in writable)
    prof = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f"(allow file-write* {rules} (literal \"/dev/null\") (literal \"/dev/zero\") (subpath \"/dev/fd\") "
        "(regex #\"^/dev/tty\") (regex #\"^/dev/ptmx\"))",
    ]
    if not network:
        prof += ["(deny network*)", '(allow network* (remote ip "localhost:*"))', '(allow network* (local unix))']
    return "\n".join(prof)


def build_argv(command: str, *, workspace_dir: str, work_dir: str, network: bool | None = None) -> list[str] | None:
    """argv that runs `command` inside the sandbox, or None when it must run unsandboxed."""
    if mode() == "off":
        return None
    ok, _ = status_cached()
    if not ok:
        return None
    net = network_allowed() if network is None else network
    eng = _engine()
    if eng == "bwrap":
        return _bwrap_argv(command, workspace_dir=workspace_dir, work_dir=work_dir, network=net)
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
