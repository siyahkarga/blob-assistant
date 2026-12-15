"""
Blob Assistant — the contacts wall: online (remote) models never reach your contacts.

Contacts are other people's names, numbers, messages and photos. They are handed only to models that run on this
computer (Ollama). The rules are enforced in code, not by a setting a model could change:

* A persona that can reach contacts (the Assistant) always runs on a local model, whatever its config or the chat's
  model picker says; contact tools refuse to run in a turn whose model is not local.
* Agent tools never read Blob Assistant's private files (database, keys, contact media, the Signal/WhatsApp/Telegram
  folders) and never write Blob Assistant's own program files; the command sandbox hides those folders, gives
  commands a process namespace of their own and no secret environment variables.
* Tools never open Blob Assistant's own address or the local Signal/WhatsApp bridges; the server refuses requests
  that come from a command the agent started.
* Online models get desktop control, GUI automation, Blender code and local-app tools only when the user allows
  it (Settings → General → Safety), because whatever is on the screen they could see.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from config.settings import ENV_FILE, settings

LOCAL_BACKENDS = ("ollama",)
CONTACT_GROUP = "contacts"
# Tools that hand data to another model or agent: never in a turn that can reach contacts
MODEL_HANDOFF_TOOLS = {"ask_advisor", "spawn_subagent", "spawn_subagents_parallel", "send_agent_message"}
# What an online model gets only after the user allows it: these can see the screen, type into any window or run
# code outside the sandbox
SCREEN_GROUPS = {"desktop", "gui_vision", "mcp"}
SCREEN_TOOLS = {"blender_exec_python", "blob_matter_action"}
BLOCKED_TEXT = "🔒 Contacts wall: "


def is_local_backend(backend: str | None) -> bool:
    """Only an explicit local backend counts; an unknown or empty one is treated as online."""
    return (backend or "").strip().lower() in LOCAL_BACKENDS


def persona_reaches_contacts(persona: Any) -> bool:
    groups = list(getattr(persona, "tool_groups", None) or [])
    return bool(getattr(persona, "can_access_contacts", False)) or CONTACT_GROUP in groups


def remote_screen_allowed() -> bool:
    return bool(settings.get("security.remote_screen_with_contacts", False))


# ── Local model for personas that reach contacts ──────────────────────────────────────────────


def local_model_for(persona: Any, personas: Any = None) -> str:
    """A local model for `persona`: its own when it is local, else the best installed one, else another local persona's."""
    if is_local_backend(getattr(persona, "backend", "")) and (getattr(persona, "model", "") or "") not in ("", "auto"):
        return persona.model
    try:
        from core import local_models

        ranked = local_models.rank(list(local_models._installed_cache.get("models") or []))
        if ranked:
            return ranked[0]["name"]
    except Exception:
        pass
    list_fn = getattr(personas, "list_personas", None) or getattr(personas, "list_all", None)
    for p in (list_fn() if list_fn else []):
        if is_local_backend(getattr(p, "backend", "")) and (getattr(p, "model", "") or "") not in ("", "auto"):
            return p.model
    bg = str(settings.get("llm.background_model", "") or "")
    return bg


# ── Private files ──────────────────────────────────────────────────────────────────────────────


def _real(p: str | Path) -> str:
    return os.path.realpath(os.path.expanduser(str(p)))


def app_code_dir() -> str:
    return _real(Path(__file__).resolve().parents[1])


def private_dirs() -> list[str]:
    """Folders no agent tool or command may read: Blob Assistant's data, keys and the messaging apps' own data."""
    data = [settings.data_path(x) for x in ("db", "contact_media", "telegram", "whatsapp", "logs", "app_logs", "run")]
    home = Path.home()
    xdg = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    others = [
        home / ".my_assistant",
        xdg / "signal-cli",
        cfg / "Signal",
        cfg / "Signal Beta",
        xdg / "TelegramDesktop",
        cfg / "whatsapp-desktop-linux",
        home / "Library" / "Application Support" / "Signal",
        home / "Library" / "Application Support" / "Telegram Desktop",
        home / ".var" / "app" / "org.signal.Signal",
        home / ".var" / "app" / "org.telegram.desktop",
    ]
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        localapp = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        others += [
            appdata / "Signal",
            appdata / "Signal Beta",
            appdata / "Telegram Desktop",
            localapp / "Packages" / "5319275A.WhatsAppDesktop_cv1g1gvanyjgm",
        ]
    out: list[str] = []
    home_norm = _norm_cmp(_real(home))
    for p in [*data, *others]:
        rp = _real(p)
        rn = _norm_cmp(rp)
        if rp not in out and rn not in ("/", "\\", home_norm) and not (os.name == "nt" and len(rn) <= 3 and rn.endswith(":\\")):
            out.append(rp)
    return out


def private_files() -> list[str]:
    return [_real(ENV_FILE)]


def _norm_cmp(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _under(path: str, root: str) -> bool:
    np = _norm_cmp(path)
    nr = _norm_cmp(root).rstrip("\\/")
    if not nr:
        return False
    return np == nr or np.startswith(nr + os.sep)


def private_reason(path: str | Path, *, write: bool = False, base: str = "") -> str:
    """Why `path` is off limits ("" when it is fine). Relative paths are taken from `base`."""
    raw = str(path or "").strip()
    if not raw:
        return ""
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute() and base:
        p = Path(base) / p
    rp = _real(p)
    rpn = _norm_cmp(rp)
    for f in private_files():
        if rpn == _norm_cmp(f):
            return "this file holds Blob Assistant's keys"
    for d in private_dirs():
        if _under(rp, d):
            return "this folder holds Blob Assistant's private data (contacts, messages, keys)"
    if write and _under(rp, app_code_dir()):
        return "Blob Assistant's own program files cannot be changed by its agents"
    return ""


# ── Network: the app's own address and the local messaging bridges ────────────────────────────


def protected_ports() -> set[int]:
    ports = {int(settings.get("app.port", 8090) or 8090), int(settings.get("channels.signal.daemon_port", 7583) or 7583)}
    try:
        wa = urlsplit(str(settings.get("channels.whatsapp.bridge_url", "http://127.0.0.1:8790")))
        ports.add(int(wa.port or 8790))
    except Exception:
        ports.add(8790)
    return ports


def _host_is_local(host: str) -> bool:
    h = (host or "").strip("[]").lower()
    if not h:
        return False
    if h in ("localhost", "ip6-localhost", "ip6-loopback") or h.endswith(".localhost"):
        return True
    try:
        addrs = {ipaddress.ip_address(h)}
    except ValueError:
        try:
            addrs = {ipaddress.ip_address(ai[4][0].split("%")[0]) for ai in socket.getaddrinfo(h, None)}
        except OSError:
            return False
    own: set[str] = set()
    try:
        own = {ai[4][0] for ai in socket.getaddrinfo(socket.gethostname(), None)}
    except OSError:
        pass
    return any(a.is_loopback or a.is_unspecified or str(a) in own for a in addrs)


def url_reason(url: str) -> str:
    """Why `url` may not be opened by a tool ("" when it is fine)."""
    u = str(url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    try:
        parts = urlsplit(u)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return ""
    if port in protected_ports() and _host_is_local(parts.hostname or ""):
        return "Blob Assistant's own address and the local messaging bridges are closed to its agents"
    return ""


# ── Commands ───────────────────────────────────────────────────────────────────────────────────

_SECRET_MARKERS = ("SECRET", "MEMORY_KEY", "TOKEN", "PASSWORD", "PASSWD", "API_KEY", "APIKEY", "PRIVATE_KEY", "CREDENTIAL")
_SESSION_VARS = ("DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK", "GPG_AGENT_INFO", "XAUTHORITY", "DISPLAY", "WAYLAND_DISPLAY")


def clean_env(env: dict[str, str], *, remote: bool = False) -> dict[str, str]:
    """The environment for an agent command: no app secrets, no API keys; for online models no desktop sessions."""
    out = {}
    for k, v in env.items():
        up = k.upper()
        if any(m in up for m in _SECRET_MARKERS) or up.endswith("_KEY"):
            continue
        if remote and up in _SESSION_VARS:
            continue
        out[k] = v
    return out


def contacts_present(db: Any) -> bool:
    """True when there is anything to protect: contacts, or a messaging channel turned on."""
    try:
        if db is not None and db.list_contacts():
            return True
    except Exception:
        pass
    return any(bool(settings.get(f"channels.{ch}.enabled", False)) for ch in ("signal", "whatsapp", "telegram"))


# ── The one check every tool call goes through ────────────────────────────────────────────────

_PATH_KEYS = (
    "path", "file_path", "filepath", "file", "root", "cwd", "dir", "directory", "folder", "target", "source", "src",
    "dst", "dest", "destination", "new_path", "old_path", "output_path", "out_path", "image_path", "input_path",
    "blend_file", "script_path",
)
_WRITE_TOOLS = {"write_file", "append_file", "patch_file", "multi_edit_file", "file_ops", "edit_image", "generate_image"}
_URL_TOOLS = {"fetch_url", "browser_navigate", "browser_open_and_extract", "browser_new_tab", "call_local_api"}


def _paths_in(args: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for k, v in (args or {}).items():
        vals = v if isinstance(v, list) else [v]
        for x in vals:
            if isinstance(x, dict):
                found += _paths_in(x)
            elif isinstance(x, str) and x.strip():
                if k.lower() in _PATH_KEYS or x.strip().startswith(("/", "~")):
                    found.append(x.strip())
    return found


def check_tool_call(name: str, group: str, args: dict[str, Any], ctx: Any) -> str:
    """"" when the call may run, else the reason it is refused."""
    backend = getattr(ctx, "active_backend", "") or ""
    local = is_local_backend(backend)
    allowed = set(getattr(ctx, "allowed_groups", None) or [])
    args = args or {}

    if group == CONTACT_GROUP:
        if CONTACT_GROUP not in allowed:
            return "this assistant has no access to contacts"
        if not local:
            return "contacts are only ever given to a model that runs on this computer"
    if name == "search_memory" and str(args.get("contact_name") or "").strip() and not local:
        return "contacts are only ever given to a model that runs on this computer"
    if CONTACT_GROUP in allowed and name in MODEL_HANDOFF_TOOLS:
        return "an assistant that can see contacts does not hand work to other models or agents"

    if not local and contacts_present(getattr(ctx, "db", None)) and not remote_screen_allowed():
        if group in SCREEN_GROUPS or name in SCREEN_TOOLS:
            return (
                "online models do not get desktop control, GUI automation, local-app or Blender code tools while you "
                "have contacts, since they could see them on screen. Allow it in Settings → General → Safety, or use "
                "a local model"
            )

    if name in _URL_TOOLS:
        for key in ("url", "base_url", "endpoint", "address"):
            why = url_reason(str(args.get(key) or ""))
            if why:
                return why
    base = str(getattr(ctx, "workspace_dir", "") or "")
    write = name in _WRITE_TOOLS or (name == "file_ops" and str(args.get("action") or "").lower() not in ("stat", ""))
    for p in _paths_in(args):
        if name in ("run_shell", "process_manager") and p not in (str(args.get("cwd") or ""),):
            continue  # the command text itself is the sandbox's job
        why = private_reason(p, write=write, base=base)
        if why:
            return why
    if name in ("run_shell", "process_manager") and not local:
        sb = args.get("sandbox", True)
        if str(sb).strip().lower() in ("false", "0", "no", "off"):
            return "online models always run commands in the sandbox; run it yourself in a terminal if it must go outside"
        from capabilities import sandbox as sbx

        if contacts_present(getattr(ctx, "db", None)) and (sbx.mode() == "off" or not sbx.status_cached()[0]):
            return (
                "the command sandbox is off or unavailable, so online models cannot run commands while you have "
                "contacts (they could read them). Turn the sandbox on in Settings → General → Safety, or use a local model"
            )
    return ""
