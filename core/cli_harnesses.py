"""
Blob Assistant — Official External CLI Harness Backends.

Lets users run their own officially installed & signed-in coding-agent CLIs
(Claude Code, Gemini CLI, Codex CLI, OpenCode, DeepSeek Harness) directly from
Blob Assistant chats — using their existing accounts/subscriptions honestly via
each vendor's official CLI, with zero token copying or identity spoofing.

Features:
  - Auto-detects installed CLI executables (cross-platform: Linux, macOS, Windows)
  - Streams NDJSON events live (partial text deltas, thinking, tool steps, usage)
  - Persists each CLI's native session/thread ID per Blob chat so follow-up turns
    automatically pass `--resume` / `exec resume` / `-s`
  - Integrates with Blob's Contacts Wall (treated as non-local), Checkpoints/Undo,
    Stop button cancellation, and "Continue in Blob" for imported Other Agents chats.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from core.llm.remote_providers import ANTHROPIC_EFFORT_LEVELS, OPENAI_EFFORT_LEVELS, STANDARD_CLOUD_EFFORT_LEVELS
from core.models import ToolResult

log = logging.getLogger("my_assistant.cli_harnesses")

IS_WINDOWS = os.name == "nt"

_EFFORT_META: dict[str, dict[str, Any]] = {
    "none": {"label": "None", "desc": "No extended thinking — fastest"},
    "minimal": {"label": "Minimal", "desc": "Minimal reasoning"},
    "low": {"label": "Low", "desc": "Fast response, light reasoning"},
    "medium": {"label": "Medium", "desc": "Balanced speed & reasoning"},
    "high": {"label": "High", "desc": "Deep multi-step reasoning"},
    "xhigh": {"label": "XHigh", "desc": "Extra-high reasoning depth"},
    "extra": {"label": "Extra", "desc": "Extra-high reasoning depth"},
    "max": {"label": "Max", "desc": "Maximum reasoning budget", "warn": "High usage"},
    "ultra": {"label": "Ultra", "desc": "Ultra reasoning budget", "warn": "Highest usage"},
}
_EFFORT_ORDER = ["none", "minimal", "low", "medium", "high", "xhigh", "extra", "max", "ultra"]


def _build_effort_levels(
    level_ids: list[str],
    *,
    descs: dict[str, str] | None = None,
    default_level: str = "",
) -> list[dict[str, Any]]:
    """Normalize a model's supported reasoning/effort ids into Blob UI effort-level descriptors."""
    clean = [str(x).strip().lower() for x in level_ids if str(x).strip()]
    if not clean:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for k in _EFFORT_ORDER:
        if k in clean and k not in seen:
            ordered.append(k)
            seen.add(k)
    for k in clean:
        if k not in seen:
            ordered.append(k)
            seen.add(k)
    rec = (default_level or "").strip().lower()
    if rec not in ordered:
        rec = "medium" if "medium" in ordered else ordered[len(ordered) // 2]
    out: list[dict[str, Any]] = []
    for eid in ordered:
        meta = _EFFORT_META.get(eid) or {"label": eid.capitalize(), "desc": f"{eid} reasoning effort"}
        item: dict[str, Any] = {
            "id": eid,
            "label": meta["label"],
            "desc": (descs or {}).get(eid) or meta["desc"],
        }
        if eid == rec:
            item["recommended"] = True
        if meta.get("warn"):
            item["warn"] = meta["warn"]
        out.append(item)
    return out


# ── Registry of supported official CLI harnesses ──────────────────────────

CLI_HARNESSES: list[dict[str, Any]] = [
    {
        "id": "claude_cli",
        "name": "Claude Code (CLI)",
        "exe": "claude",
        "agent_chat_id": "claude_code",
        "account_hint": "Uses your Claude Pro / Max or Console sign-in via the official `claude` CLI",
        "install_hint": "npm install -g @anthropic-ai/claude-code   (or official installer at claude.ai/code)",
        "login_hint": "Run `claude` once in a terminal to sign in with your Claude account.",
        "docs_url": "https://docs.anthropic.com/en/docs/claude-code",
        "effort_levels": _build_effort_levels(["low", "medium", "high", "max"], default_level="medium"),
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto", "effort_levels": _build_effort_levels(["low", "medium", "high", "max"], default_level="medium")},
            {"name": "sonnet", "label": "Claude Sonnet", "tier": "Balanced", "effort_levels": _build_effort_levels(["low", "medium", "high"], default_level="medium")},
            {"name": "opus", "label": "Claude Opus", "tier": "Flagship", "effort_levels": _build_effort_levels(["low", "medium", "high", "max"], default_level="medium")},
            {"name": "haiku", "label": "Claude Haiku", "tier": "Fast", "effort_levels": [], "effort_fixed": True},
        ],
    },
    {
        "id": "gemini_cli",
        "name": "Gemini CLI",
        "exe": "gemini",
        "agent_chat_id": "",
        "account_hint": "Uses your Google account via the official `gemini` CLI",
        "install_hint": "npm install -g @google/gemini-cli",
        "login_hint": "Run `gemini` once in a terminal to sign in with your Google account.",
        "docs_url": "https://github.com/google-gemini/gemini-cli",
        "effort_levels": _build_effort_levels(["low", "medium", "high"], default_level="medium"),
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto", "effort_levels": [], "effort_fixed": True},
            {"name": "gemini-2.5-pro", "label": "Gemini 2.5 Pro", "tier": "Flagship", "effort_levels": _build_effort_levels(["low", "medium", "high"], default_level="medium")},
            {"name": "gemini-2.5-flash", "label": "Gemini 2.5 Flash", "tier": "Fast", "effort_levels": _build_effort_levels(["low", "medium", "high"], default_level="medium")},
        ],
    },
    {
        "id": "codex_cli",
        "name": "Codex (CLI)",
        "exe": "codex",
        "agent_chat_id": "codex",
        "account_hint": "Uses your ChatGPT / OpenAI sign-in via the official `codex` CLI",
        "install_hint": "npm install -g @openai/codex",
        "login_hint": "Run `codex login` in a terminal to sign in with your ChatGPT account.",
        "docs_url": "https://github.com/openai/codex",
        "effort_levels": _build_effort_levels(["low", "medium", "high", "xhigh"], default_level="medium"),
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto", "effort_levels": _build_effort_levels(["low", "medium", "high", "xhigh"], default_level="medium")},
            {"name": "gpt-5-codex", "label": "GPT-5 Codex", "tier": "Flagship", "effort_levels": _build_effort_levels(["low", "medium", "high", "xhigh"], default_level="medium")},
            {"name": "o3", "label": "o3", "tier": "Reasoning", "effort_levels": _build_effort_levels(["low", "medium", "high"], default_level="medium")},
            {"name": "o4-mini", "label": "o4-mini", "tier": "Fast", "effort_levels": _build_effort_levels(["low", "medium", "high"], default_level="medium")},
        ],
    },
    {
        "id": "opencode_cli",
        "name": "OpenCode (CLI)",
        "exe": "opencode",
        "agent_chat_id": "opencode",
        "account_hint": "Uses whichever providers & subscriptions you configured in OpenCode",
        "install_hint": "See opencode.ai/docs for official install instructions",
        "login_hint": "Run `opencode` once in a terminal and sign in to your provider(s).",
        "docs_url": "https://opencode.ai/docs",
        "effort_levels": [],
        "default_models": [
            {"name": "default", "label": "Default (OpenCode setting)", "tier": "Auto", "effort_levels": [], "effort_fixed": True},
        ],
    },
    {
        "id": "deepseek_cli",
        "name": "DeepSeek Harness (dsh)",
        "exe": "dsh",
        "agent_chat_id": "",
        "account_hint": "Uses your local DeepSeek Harness (`dsh`) configuration & plugins (MIT)",
        "install_hint": "npm install -g @deepseek-ai/dsh",
        "login_hint": "Run `dsh` once in a terminal to configure your DeepSeek model/provider.",
        "docs_url": "https://github.com/deepseek-ai/deepseek-harness",
        "effort_levels": [],
        "default_models": [
            {"name": "default", "label": "Default (dsh profile)", "tier": "Auto", "effort_levels": [], "effort_fixed": True},
            {"name": "deepseek-reasoner", "label": "DeepSeek Reasoner", "tier": "Reasoning", "effort_levels": [], "effort_fixed": True},
            {"name": "deepseek-chat", "label": "DeepSeek Chat", "tier": "Balanced", "effort_levels": [], "effort_fixed": True},
        ],
    },
]

CLI_HARNESS_MAP: dict[str, dict[str, Any]] = {h["id"]: h for h in CLI_HARNESSES}
AGENT_CHAT_TO_CLI: dict[str, str] = {
    h["agent_chat_id"]: h["id"] for h in CLI_HARNESSES if h.get("agent_chat_id")
}

_PROBE_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_PROBE_TTL_S = 600.0
_MODELS_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_MODELS_TTL_S = 600.0
_VERSION_CACHE: dict[str, tuple[str, float]] = {}
_LOCK_GUARD = threading.Lock()
_PROBE_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_MODELS_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def _get_lock(table: dict[tuple[str, str], threading.Lock], key: tuple[str, str]) -> threading.Lock:
    with _LOCK_GUARD:
        lk = table.get(key)
        if lk is None:
            lk = threading.Lock()
            table[key] = lk
        return lk

# Matches npm-generated Windows .cmd wrapper pointing to a JS entry under %dp0%
_NPM_SHIM_JS_RE = re.compile(r'"%(?:dp0|~dp0)%(?:\\)?([^"]+\.(?:c?m?js))"', re.IGNORECASE)


def is_cli_harness(backend_id: str | None) -> bool:
    return (backend_id or "").strip().lower() in CLI_HARNESS_MAP


def cli_id_for_agent_chat(agent: str | None) -> str:
    return AGENT_CHAT_TO_CLI.get((agent or "").strip().lower(), "")


def cli_session_kv_key(blob_session_id: str, harness_id: str) -> str:
    return f"cli_session.{blob_session_id}.{harness_id}"


def resolve_cli_exe(harness_id: str, custom_exe: str = "") -> str:
    """Locate the official CLI executable on disk (custom override first, then PATH / known dirs)."""
    spec = CLI_HARNESS_MAP.get((harness_id or "").strip().lower())
    if not spec:
        return ""
    raw_custom = (custom_exe or "").strip()
    if raw_custom:
        expanded = os.path.expandvars(os.path.expanduser(raw_custom))
        p = Path(expanded)
        if p.is_file():
            return str(p)
        found = shutil.which(expanded)
        if found:
            return found
    from core.agent_chats import find_exe

    return find_exe(spec["exe"])


def _run_version_probe(exe: str, *, force: bool = False) -> str:
    """Best-effort short version line (cached per exe path; never pops a console on Windows)."""
    if not exe:
        return ""
    now = time.monotonic()
    if not force:
        cached = _VERSION_CACHE.get(exe)
        if cached and (now - cached[1]) < _PROBE_TTL_S:
            return cached[0]
    argv = _prepare_exec_argv(exe, ["--version"])
    kw: dict[str, Any] = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 10}
    if IS_WINDOWS:
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    ver = ""
    try:
        r = subprocess.run(argv, **kw)
        out = (r.stdout or r.stderr or "").strip().splitlines()
        if out:
            ver = out[0].strip()[:80]
    except Exception:
        pass
    _VERSION_CACHE[exe] = (ver, time.monotonic())
    return ver


def probe_cli(harness_id: str, custom_exe: str = "", *, force: bool = False) -> dict[str, Any]:
    """Check whether the official CLI is installed (cached 10 min, single-flight per key unless `force`)."""
    hid = (harness_id or "").strip().lower()
    key = (hid, (custom_exe or "").strip())
    now = time.monotonic()
    cached = _PROBE_CACHE.get(key)
    if not force and cached and (now - cached.get("_ts", 0.0)) < _PROBE_TTL_S:
        return {k: v for k, v in cached.items() if not k.startswith("_")}
    with _get_lock(_PROBE_LOCKS, key):
        now = time.monotonic()
        cached = _PROBE_CACHE.get(key)
        if not force and cached and (now - cached.get("_ts", 0.0)) < _PROBE_TTL_S:
            return {k: v for k, v in cached.items() if not k.startswith("_")}
        exe = resolve_cli_exe(hid, custom_exe)
        version = _run_version_probe(exe, force=force) if exe else ""
        res = {
            "installed": bool(exe),
            "exe": exe,
            "version": version,
            "_ts": time.monotonic(),
        }
        _PROBE_CACHE[key] = res
        return {k: v for k, v in res.items() if not k.startswith("_")}


def clear_probe_cache(harness_id: str | None = None) -> None:
    if not harness_id:
        _PROBE_CACHE.clear()
        _MODELS_CACHE.clear()
        _VERSION_CACHE.clear()
        return
    hid = harness_id.strip().lower()
    for k in [k for k in _PROBE_CACHE if k[0] == hid]:
        item = _PROBE_CACHE.pop(k, None)
        if item and item.get("exe"):
            _VERSION_CACHE.pop(str(item["exe"]), None)
    for k in [k for k in _MODELS_CACHE if k[0] == hid]:
        _MODELS_CACHE.pop(k, None)


# ── Live model & per-model effort discovery ───────────────────────────────


def _load_opencode_models_cache() -> dict[str, dict[str, Any]]:
    """Read OpenCode's local `~/.cache/opencode/models.json` (read-only) keyed by `provider/model`."""
    cache_path = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")).expanduser() / "opencode" / "models.json"
    if not cache_path.is_file():
        return {}
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for prov_id, prov_obj in raw.items():
        if not isinstance(prov_obj, dict):
            continue
        models_map = prov_obj.get("models")
        if not isinstance(models_map, dict):
            continue
        for mid, mobj in models_map.items():
            if isinstance(mobj, dict):
                out[f"{prov_id}/{mid}"] = mobj
    return out


def _extract_opencode_reasoning_levels(obj: dict[str, Any]) -> list[str]:
    """Extract effort variant ids from either v1 `variants` dict or v2 `reasoning_options` list."""
    variants_raw = obj.get("variants") if isinstance(obj.get("variants"), dict) else {}
    if variants_raw:
        return [str(k).strip().lower() for k in variants_raw.keys() if str(k).strip()]
    ropts = obj.get("reasoning_options")
    if isinstance(ropts, list):
        vals: list[str] = []
        has_toggle = False
        for item in ropts:
            if not isinstance(item, dict):
                continue
            itype = str(item.get("type") or "").lower()
            if itype == "toggle":
                has_toggle = True
            elif itype == "effort" and isinstance(item.get("values"), list):
                for v in item["values"]:
                    s = str(v).strip().lower()
                    if s and s not in vals:
                        vals.append(s)
        if has_toggle and vals and "none" not in vals:
            vals.insert(0, "none")
        return vals
    return []


def parse_opencode_models_verbose(raw_text: str, *, cache_map: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """
    Parse OpenCode model listings from either v1 (`opencode models --verbose`, alternating
    `provider/model` + JSON) or v2 (`opencode models`, plain `provider/model` lines enriched
    from `~/.cache/opencode/models.json`).
    """
    lines = (raw_text or "").splitlines()
    parsed: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if s and "/" in s and not s.startswith("{") and " " not in s:
            slug = s
            j = i + 1
            if j < len(lines) and lines[j].lstrip().startswith("{"):
                buf: list[str] = []
                depth = 0
                while j < len(lines):
                    ln = lines[j]
                    depth += ln.count("{") - ln.count("}")
                    buf.append(ln)
                    j += 1
                    if depth <= 0 and buf:
                        break
                try:
                    obj = json.loads("\n".join(buf))
                except ValueError:
                    obj = {}
            else:
                obj = dict((cache_map or {}).get(slug) or {})
            prov_id = str(obj.get("providerID") or slug.split("/", 1)[0]).strip()
            cost = obj.get("cost") if isinstance(obj.get("cost"), dict) else {}
            if "input" in cost or "output" in cost:
                is_free = (cost.get("input", 1) == 0 and cost.get("output", 1) == 0)
            else:
                low_slug = slug.lower()
                is_free = low_slug.endswith("-free") or low_slug == "opencode/big-pickle"
            caps = obj.get("capabilities") if isinstance(obj.get("capabilities"), dict) else {}
            reasoning = bool(caps.get("reasoning")) if caps else bool(obj.get("reasoning"))
            variant_keys = _extract_opencode_reasoning_levels(obj)
            eff_levels = _build_effort_levels(variant_keys) if variant_keys else []
            if prov_id.lower() == "ollama":
                tier = "Local"
                sort_bucket = 3
            elif is_free:
                tier = "Free"
                sort_bucket = 0 if prov_id.lower() == "opencode" else 1
            else:
                tier = prov_id.capitalize()
                sort_bucket = 2
            label = str(obj.get("name") or slug.split("/", 1)[-1]).strip()
            parsed.append({
                "name": slug,
                "label": label,
                "provider": prov_id,
                "tier": tier,
                "free": is_free,
                "reasoning": reasoning,
                "effort_levels": eff_levels,
                "effort_fixed": not bool(eff_levels),
                "default_effort": (next((e["id"] for e in eff_levels if e.get("recommended")), eff_levels[0]["id"]) if eff_levels else "default"),
                "_sort": (sort_bucket, label.lower()),
            })
            i = j
        else:
            i += 1
    parsed.sort(key=lambda x: x["_sort"])
    for item in parsed:
        item.pop("_sort", None)
    return parsed


def _is_opencode_v2(exe: str) -> bool:
    ver = _run_version_probe(exe)
    return bool(re.search(r"\bv?2\.\d+", ver))


def _discover_opencode_models(exe: str) -> list[dict[str, Any]]:
    if not exe:
        return []
    kw: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": 15,
        "env": _sanitized_cli_env(exe),
    }
    if IS_WINDOWS:
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    models: list[dict[str, Any]] = []
    # OpenCode v2 removed `--verbose` from `opencode models`; try plain `models` + local models.json cache first on v2
    is_v2 = _is_opencode_v2(exe)
    if not is_v2:
        try:
            r = subprocess.run(_prepare_exec_argv(exe, ["models", "--verbose"]), **kw)
            if r.returncode == 0 and r.stdout:
                models = parse_opencode_models_verbose(r.stdout)
        except Exception as exc:
            log.debug("opencode models --verbose failed: %s", exc)
    if not models:
        try:
            r = subprocess.run(_prepare_exec_argv(exe, ["models"]), **kw)
            if r.returncode == 0 and r.stdout:
                cache_map = _load_opencode_models_cache()
                models = parse_opencode_models_verbose(r.stdout, cache_map=cache_map)
        except Exception as exc:
            log.debug("opencode models failed: %s", exc)
    default_entry = {
        "name": "default",
        "label": "Default (OpenCode setting)",
        "tier": "Auto",
        "effort_levels": [],
        "effort_fixed": True,
        "default_effort": "default",
    }
    return [default_entry, *models]


def parse_codex_models_cache(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse Codex's `$CODEX_HOME/models_cache.json` (read-only) into model + per-model effort entries."""
    raw_models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(raw_models, list):
        return []
    visible = [m for m in raw_models if isinstance(m, dict) and str(m.get("visibility") or "").lower() == "list"]
    if not visible:
        visible = [m for m in raw_models if isinstance(m, dict) and str(m.get("visibility") or "").lower() != "hide"]
    out: list[dict[str, Any]] = []
    for idx, m in enumerate(visible):
        slug = str(m.get("slug") or "").strip()
        if not slug:
            continue
        label = str(m.get("display_name") or slug).strip()
        raw_levels = m.get("supported_reasoning_levels") if isinstance(m.get("supported_reasoning_levels"), list) else []
        eids: list[str] = []
        descs: dict[str, str] = {}
        for lv in raw_levels:
            if isinstance(lv, dict) and lv.get("effort"):
                eid = str(lv["effort"]).strip().lower()
                eids.append(eid)
                if lv.get("description"):
                    descs[eid] = str(lv["description"]).strip()
        def_lv = str(m.get("default_reasoning_level") or "").strip().lower()
        eff_levels = _build_effort_levels(eids, descs=descs, default_level=def_lv)
        tier = "Flagship" if idx == 0 else ("Fast" if any(k in slug.lower() for k in ("mini", "luna", "flash")) else "")
        out.append({
            "name": slug,
            "label": label,
            "tier": tier,
            "effort_levels": eff_levels,
            "effort_fixed": not bool(eff_levels),
            "default_effort": def_lv or (eff_levels[0]["id"] if eff_levels else "default"),
        })
    return out


def _discover_codex_models() -> list[dict[str, Any]]:
    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()
    cache_path = codex_home / "models_cache.json"
    if not cache_path.is_file():
        return []
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return []
    live = parse_codex_models_cache(data)
    if not live:
        return []
    top_effs = live[0].get("effort_levels") or []
    top_def = live[0].get("default_effort") or "medium"
    default_entry = {
        "name": "default",
        "label": "Default (Codex setting)",
        "tier": "Auto",
        "effort_levels": list(top_effs),
        "effort_fixed": not bool(top_effs),
        "default_effort": top_def,
    }
    return [default_entry, *live]


def discover_cli_models(harness_id: str, exe: str = "", *, force: bool = False) -> list[dict[str, Any]]:
    """Return live models + per-model effort_levels for a CLI harness (cached 10 min, single-flight per key)."""
    hid = (harness_id or "").strip().lower()
    spec = CLI_HARNESS_MAP.get(hid)
    if not spec:
        return []
    key = (hid, exe or "")
    now = time.monotonic()
    cached = _MODELS_CACHE.get(key)
    if not force and cached and (now - cached.get("_ts", 0.0)) < _MODELS_TTL_S:
        return list(cached["models"])

    with _get_lock(_MODELS_LOCKS, key):
        now = time.monotonic()
        cached = _MODELS_CACHE.get(key)
        if not force and cached and (now - cached.get("_ts", 0.0)) < _MODELS_TTL_S:
            return list(cached["models"])
        models: list[dict[str, Any]] = []
        if hid == "opencode_cli" and exe:
            models = _discover_opencode_models(exe)
        elif hid == "codex_cli":
            models = _discover_codex_models()
        if not models:
            models = [dict(m) for m in (spec.get("default_models") or [])]

        _MODELS_CACHE[key] = {"models": models, "_ts": time.monotonic()}
        return list(models)


def valid_efforts_for_cli_model(harness_id: str, model: str, exe: str = "") -> list[str] | None:
    """Return the exact valid effort IDs for `(harness_id, model)`, `[]` if fixed, or `None` if unknown."""
    models = discover_cli_models(harness_id, exe)
    target = (model or "default").strip() or "default"
    for m in models:
        if m.get("name") == target:
            if m.get("effort_fixed"):
                return []
            lvls = m.get("effort_levels")
            if isinstance(lvls, list):
                return [str(e.get("id") or "").lower() for e in lvls if isinstance(e, dict) and e.get("id")]
    return None


def _find_windows_node(near_dir: Path) -> str:
    """Locate node.exe for npm `.cmd` shims even if Blob Assistant started before Node was on PATH."""
    found = shutil.which("node")
    if found:
        return found
    home = Path.home()
    localapp = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    progfiles = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
    for cand in (
        near_dir / "node.exe",
        localapp / "Programs" / "nodejs" / "node.exe",
        progfiles / "nodejs" / "node.exe",
    ):
        if cand.is_file():
            return str(cand)
    return ""


def _prepare_exec_argv(exe: str, args: list[str]) -> list[str]:
    """
    Build a subprocess argv list safe for create_subprocess_exec across OSes.
    On Windows, npm global CLIs are `.cmd` shims; resolving the underlying `node <entry.js>`
    avoids `cmd.exe` escaping/newline corruption and lets process-tree cancellation work cleanly.
    """
    if IS_WINDOWS and exe.lower().endswith((".cmd", ".bat")):
        try:
            shim_path = Path(exe)
            txt = shim_path.read_text(encoding="utf-8", errors="replace")
            m = _NPM_SHIM_JS_RE.search(txt)
            if m:
                rel_js = m.group(1).replace("\\", os.sep)
                js_path = (shim_path.parent / rel_js).resolve()
                node_exe = _find_windows_node(shim_path.parent)
                if js_path.is_file() and node_exe:
                    return [node_exe, str(js_path), *args]
        except OSError:
            pass
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        return [comspec, "/d", "/s", "/c", exe, *args]
    return [exe, *args]


def _sanitized_cli_env(exe: str) -> dict[str, str]:
    """
    Build environment for the official CLI subprocess:
    - Keeps user's OS profile, PATH, XDG/APPDATA so the CLI finds its own official login.
    - Prepends the CLI's own folder to PATH (needed for npm/nvm `node`).
    - Strips Blob Assistant's private MY_ASSISTANT_* env vars and nested-session guards.
    """
    env: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku.startswith("MY_ASSISTANT_"):
            continue
        # Claude Code refuses to run if CLAUDECODE=1 is inherited from an outer Claude terminal
        if ku in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            continue
        env[k] = v
    exe_dir = str(Path(exe).parent) if exe else ""
    extra_dirs = [exe_dir] if exe_dir else []
    if IS_WINDOWS:
        node_exe = _find_windows_node(Path(exe).parent if exe else Path.home())
        if node_exe:
            extra_dirs.append(str(Path(node_exe).parent))
    cur_path = env.get("PATH") or env.get("Path") or ""
    existing_lower = {p.lower() for p in cur_path.split(os.pathsep) if p}
    prepend = [d for d in extra_dirs if d and d.lower() not in existing_lower]
    if prepend:
        env["PATH"] = os.pathsep.join(prepend + ([cur_path] if cur_path else []))
    env["PYTHONUTF8"] = "1"
    env["NO_COLOR"] = "1"
    return env


# ── Command builders per official CLI ─────────────────────────────────────


def build_cli_command(
    harness_id: str,
    exe: str,
    prompt: str,
    *,
    model: str = "",
    cli_session_id: str = "",
    permission_mode: str = "auto",
    effort: str = "medium",
    valid_efforts: list[str] | None = None,
    opencode_v2: bool = False,
) -> tuple[list[str], str | None]:
    """
    Build `(argv, stdin_text)` for one turn on an official CLI harness.
    Passing `prompt` via stdin where supported prevents shell/length limits on long prompts.
    `valid_efforts`: when provided (`list`), effort flags are forwarded only if supported by the chosen model.
    """
    hid = (harness_id or "").strip().lower()
    mod = (model or "").strip()
    if mod.lower() in ("", "default", "auto"):
        mod = ""
    sid = (cli_session_id or "").strip()
    perm = (permission_mode or "auto").strip().lower()
    eff = (effort or "").strip().lower()
    if eff in ("default", "auto"):
        eff = ""

    def _effort_allowed(val: str) -> bool:
        if not val:
            return False
        if valid_efforts is None:
            return True
        return val in valid_efforts

    if hid == "claude_cli":
        args = [
            "-p",
            "--output-format", "stream-json",
            "--verbose",
            "--include-partial-messages",
        ]
        if mod:
            args += ["--model", mod]
        if sid:
            args += ["--resume", sid]
        if perm == "plan":
            args += ["--permission-mode", "plan"]
        elif perm == "auto":
            args += ["--permission-mode", "acceptEdits"]
        else:
            args += ["--permission-mode", "default"]
        cl_eff = "high" if eff in ("extra", "xhigh") else eff
        if cl_eff in ("low", "medium", "high", "max") and mod.lower() != "haiku" and _effort_allowed(cl_eff):
            args += ["--effort", cl_eff]
        return _prepare_exec_argv(exe, args), prompt

    if hid == "gemini_cli":
        args = ["--output-format", "stream-json", "--skip-trust"]
        if mod:
            args += ["-m", mod]
        if sid:
            args += ["--resume", sid]
        if perm == "plan":
            args += ["--approval-mode", "plan"]
        elif perm == "auto":
            args += ["--approval-mode", "auto_edit"]
        # Gemini CLI reads piped stdin as prompt in headless mode (when -p is given or stdin is piped)
        args += ["-p", prompt]
        return _prepare_exec_argv(exe, args), None

    if hid == "codex_cli":
        sandbox = "read-only" if perm == "plan" else "workspace-write"
        cx_eff = "xhigh" if eff == "extra" else eff
        eff_args = ["-c", f'model_reasoning_effort="{cx_eff}"'] if _effort_allowed(cx_eff) else []
        if sid:
            args = ["exec", "resume", sid, "--json", "--skip-git-repo-check", *eff_args]
        else:
            args = ["exec", "--json", "--skip-git-repo-check", "-s", sandbox, *eff_args]
        if mod:
            args += ["-m", mod]
        args.append("-")  # read prompt cleanly from stdin
        return _prepare_exec_argv(exe, args), prompt

    if hid == "opencode_cli":
        args = ["run", "--format", "json", "--thinking"]
        if perm == "auto" and opencode_v2:
            args.append("--auto")
        if sid:
            args += ["-s", sid]
        oc_eff = "xhigh" if eff == "extra" else eff
        use_eff = _effort_allowed(oc_eff)
        if mod:
            if opencode_v2 and use_eff:
                args += ["-m", f"{mod}#{oc_eff}"]
            else:
                args += ["-m", mod]
                if not opencode_v2 and use_eff:
                    args += ["--variant", oc_eff]
        elif not opencode_v2 and use_eff:
            args += ["--variant", oc_eff]
        args.append(prompt)
        return _prepare_exec_argv(exe, args), None

    if hid == "deepseek_cli":
        args = ["--profile", "headless", "--json"]
        if sid:
            args += ["--session-id", sid]
        if perm == "plan":
            args += ["--permission-mode", "read-only"]
        elif perm == "auto":
            args += ["--permission-mode", "workspace-write"]
        args.append("-")  # read task text cleanly from stdin
        return _prepare_exec_argv(exe, args), prompt

    raise ValueError(f"Unknown CLI harness: {harness_id}")


# ── NDJSON stream parser (normalized across all 5 CLIs) ───────────────────


def _short_preview(val: Any, limit: int = 240) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        s = val.strip()
    else:
        try:
            s = json.dumps(val, ensure_ascii=False)
        except Exception:
            s = str(val)
    return s[:limit]


def parse_cli_stream_line(harness_id: str, raw_line: str) -> list[dict[str, Any]]:
    """
    Parse one stdout line from a CLI harness into zero or more normalized events:
      - {"type": "session", "session_id": str}
      - {"type": "delta", "text": str}
      - {"type": "text", "text": str}            # full message text (fallback if no deltas arrived)
      - {"type": "thinking", "text": str}
      - {"type": "tool_start", "tool": str, "args": dict | None, "preview": str}
      - {"type": "tool_done", "tool": str, "status": "done"|"error", "preview": str}
      - {"type": "result", "text": str, "session_id": str, "usage": dict}
      - {"type": "error", "message": str}
    Non-JSON lines are returned as `{"type": "raw", "text": line}` so plain-text CLIs still work.
    """
    line = (raw_line or "").strip()
    if not line:
        return []
    try:
        obj = json.loads(line)
    except ValueError:
        return [{"type": "raw", "text": line}]
    if not isinstance(obj, dict):
        return []

    hid = (harness_id or "").strip().lower()
    events: list[dict[str, Any]] = []

    # Common top-level session id fields across CLIs
    top_sid = obj.get("session_id") or obj.get("sessionID") or obj.get("thread_id") or ""
    if isinstance(top_sid, str) and top_sid.strip():
        events.append({"type": "session", "session_id": top_sid.strip()})

    etype = str(obj.get("type") or "").strip().lower()

    # ── Claude Code (`claude -p --output-format stream-json --verbose --include-partial-messages`)
    if hid == "claude_cli":
        if etype == "stream_event":
            ev = obj.get("event") if isinstance(obj.get("event"), dict) else {}
            ev_type = str(ev.get("type") or "")
            if ev_type == "content_block_delta":
                delta = ev.get("delta") if isinstance(ev.get("delta"), dict) else {}
                dtype = delta.get("type")
                if dtype == "text_delta" and delta.get("text"):
                    events.append({"type": "delta", "text": str(delta["text"])})
                elif dtype == "thinking_delta" and delta.get("thinking"):
                    events.append({"type": "thinking", "text": str(delta["thinking"])})
            elif ev_type == "content_block_start":
                cb = ev.get("content_block") if isinstance(ev.get("content_block"), dict) else {}
                if cb.get("type") == "tool_use" and cb.get("name"):
                    events.append({"type": "tool_start", "tool": str(cb["name"]), "args": None, "preview": ""})
            return events

        if etype == "assistant":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            content = msg.get("content")
            if isinstance(content, list):
                text_parts: list[str] = []
                for blk in content:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype == "text" and blk.get("text"):
                        text_parts.append(str(blk["text"]))
                    elif btype == "thinking" and blk.get("thinking"):
                        events.append({"type": "thinking", "text": str(blk["thinking"])})
                    elif btype == "tool_use" and blk.get("name"):
                        inp = blk.get("input") if isinstance(blk.get("input"), dict) else None
                        events.append({
                            "type": "tool_start",
                            "tool": str(blk["name"]),
                            "args": inp,
                            "preview": _short_preview(inp, 180),
                        })
                if text_parts:
                    events.append({"type": "text", "text": "".join(text_parts)})
            return events

        if etype == "user":
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            content = msg.get("content")
            if isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict) and blk.get("type") == "tool_result":
                        is_err = bool(blk.get("is_error"))
                        events.append({
                            "type": "tool_done",
                            "tool": str(blk.get("name") or "tool"),
                            "status": "error" if is_err else "done",
                            "preview": _short_preview(blk.get("content"), 220),
                        })
            return events

        if etype == "result":
            if obj.get("is_error"):
                events.append({"type": "error", "message": str(obj.get("result") or obj.get("error") or "Claude CLI error")})
            else:
                events.append({
                    "type": "result",
                    "text": str(obj.get("result") or ""),
                    "session_id": str(top_sid or ""),
                    "usage": obj.get("usage") if isinstance(obj.get("usage"), dict) else {},
                })
            return events
        return events

    # ── Gemini CLI (`gemini -p ... --output-format stream-json`)
    if hid == "gemini_cli":
        if etype == "message":
            role = str(obj.get("role") or "").lower()
            if role == "assistant":
                txt = str(obj.get("content") or "")
                if txt:
                    events.append({"type": "delta" if obj.get("delta") else "text", "text": txt})
            return events
        if etype == "tool_use":
            tname = str(obj.get("tool_name") or obj.get("name") or "tool")
            params = obj.get("parameters") if isinstance(obj.get("parameters"), dict) else None
            events.append({"type": "tool_start", "tool": tname, "args": params, "preview": _short_preview(params, 180)})
            return events
        if etype == "tool_result":
            tname = str(obj.get("tool_name") or obj.get("name") or "tool")
            st = str(obj.get("status") or "success").lower()
            events.append({
                "type": "tool_done",
                "tool": tname,
                "status": "error" if st in ("error", "failed") else "done",
                "preview": _short_preview(obj.get("output") or obj.get("error"), 220),
            })
            return events
        if etype == "result":
            stats = obj.get("stats") if isinstance(obj.get("stats"), dict) else {}
            st = str(obj.get("status") or "success").lower()
            if st in ("error", "failed"):
                err = obj.get("error")
                msg = err.get("message") if isinstance(err, dict) else str(err or "Gemini CLI error")
                events.append({"type": "error", "message": str(msg)})
            else:
                events.append({
                    "type": "result",
                    "text": str(obj.get("response") or obj.get("result") or ""),
                    "session_id": str(top_sid or ""),
                    "usage": stats,
                })
            return events
        if etype == "error":
            events.append({"type": "error", "message": str(obj.get("message") or obj.get("error") or "Gemini CLI error")})
            return events
        return events

    # ── Codex CLI (`codex exec --json`)
    if hid == "codex_cli":
        if etype == "thread.started":
            tid = str(obj.get("thread_id") or "")
            if tid:
                events.append({"type": "session", "session_id": tid})
            return events
        if etype in ("item.started", "item.updated", "item.completed"):
            item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
            itype = str(item.get("type") or "").lower()
            if itype == "reasoning":
                txt = str(item.get("text") or "")
                if txt:
                    events.append({"type": "thinking", "text": txt})
            elif itype == "agent_message":
                txt = str(item.get("text") or "")
                if txt:
                    events.append({"type": "delta" if etype == "item.updated" else "text", "text": txt})
            elif itype in ("command_execution", "mcp_tool_call", "file_change", "web_search"):
                label = str(item.get("tool") or item.get("command") or itype)[:80]
                if etype == "item.started":
                    events.append({"type": "tool_start", "tool": label, "args": None, "preview": _short_preview(item.get("command") or item.get("changes"), 180)})
                elif etype == "item.completed":
                    exit_code = item.get("exit_code")
                    is_err = (isinstance(exit_code, int) and exit_code != 0) or str(item.get("status") or "").lower() == "failed"
                    events.append({
                        "type": "tool_done",
                        "tool": label,
                        "status": "error" if is_err else "done",
                        "preview": _short_preview(item.get("aggregated_output") or item.get("output") or item.get("changes"), 220),
                    })
            return events
        if etype == "turn.completed":
            events.append({
                "type": "result",
                "text": "",
                "session_id": str(top_sid or ""),
                "usage": obj.get("usage") if isinstance(obj.get("usage"), dict) else {},
            })
            return events
        if etype in ("error", "turn.failed"):
            err = obj.get("error")
            msg = err.get("message") if isinstance(err, dict) else str(obj.get("message") or err or "Codex CLI error")
            events.append({"type": "error", "message": str(msg)})
            return events
        return events

    # ── OpenCode (`opencode run --format json`) & DeepSeek Harness (`dsh --profile headless --json`)
    part = obj.get("part") if isinstance(obj.get("part"), dict) else obj
    if etype == "step_start":
        events.append({"type": "step_start"})
    elif etype in ("text", "message", "delta", "content"):
        txt = str(part.get("text") or part.get("content") or obj.get("delta") or "")
        if txt:
            events.append({"type": "delta" if etype == "delta" else "text", "text": txt})
    elif etype in ("reasoning", "thinking"):
        txt = str(part.get("text") or part.get("thinking") or part.get("content") or "")
        if txt:
            events.append({"type": "thinking", "text": txt})
    elif etype in ("tool_use", "tool_call", "tool_start"):
        tname = str(part.get("tool") or part.get("name") or "tool")
        state = part.get("state") if isinstance(part.get("state"), dict) else {}
        inp = state.get("input") if isinstance(state.get("input"), dict) else (part.get("input") if isinstance(part.get("input"), dict) else None)
        status = str(state.get("status") or "").lower()
        if status in ("completed", "done", "error"):
            events.append({
                "type": "tool_done",
                "tool": tname,
                "args": inp,
                "status": "error" if status == "error" else "done",
                "preview": _short_preview(state.get("output") or state.get("error") or inp, 220),
            })
        else:
            events.append({"type": "tool_start", "tool": tname, "args": inp, "preview": _short_preview(inp, 180)})
    elif etype == "tool_result":
        events.append({
            "type": "tool_done",
            "tool": str(part.get("tool") or part.get("name") or "tool"),
            "args": part.get("input") if isinstance(part.get("input"), dict) else None,
            "status": "error" if part.get("is_error") else "done",
            "preview": _short_preview(part.get("output") or part.get("content"), 220),
        })
    elif etype in ("result", "done", "step_finish"):
        raw_usage = part.get("usage") if isinstance(part.get("usage"), dict) else (part.get("tokens") if isinstance(part.get("tokens"), dict) else {})
        events.append({
            "type": "result",
            "text": str(part.get("result") or part.get("text") or ""),
            "session_id": str(top_sid or ""),
            "usage": raw_usage,
        })
    elif etype == "error":
        err = obj.get("error")
        msg = err.get("message") if isinstance(err, dict) else str(obj.get("message") or err or f"{hid} CLI error")
        events.append({"type": "error", "message": str(msg)})
    return events


# ── Live turn execution ───────────────────────────────────────────────────


async def run_cli_harness_turn(
    *,
    harness_id: str,
    prompt: str,
    workspace_dir: str,
    model: str = "",
    permission_mode: str = "auto",
    effort: str = "medium",
    persona_id: str = "age",
    blob_session_id: str = "",
    db: Any = None,
    bus: Any = None,
    stream_callback=None,
    custom_exe: str = "",
    timeout_s: float = 1800.0,
) -> ToolResult:
    """
    Execute one user turn through the user's installed official CLI harness.
    Streams live deltas/thinking/tool steps back to Blob Assistant and persists
    the CLI's native session ID so follow-up messages resume seamlessly.
    """
    hid = (harness_id or "").strip().lower()
    spec = CLI_HARNESS_MAP.get(hid)
    if not spec:
        raise ValueError(f"Unknown CLI harness: {harness_id}")

    if not custom_exe and db is not None:
        try:
            rec = db.get_provider_secret(hid)
            if rec and rec.get("base_url"):
                custom_exe = str(rec["base_url"]).strip()
        except Exception:
            pass

    exe = resolve_cli_exe(hid, custom_exe)
    if not exe:
        return ToolResult(
            text=(
                f"### ⚠️ {spec['name']} is not installed\n\n"
                f"Blob Assistant runs the official `{spec['exe']}` CLI on your computer with your own sign-in.\n\n"
                f"- **Install:** `{spec['install_hint']}`\n"
                f"- **Sign in:** {spec['login_hint']}\n"
                f"- Or set a custom executable path under **Settings → Providers & Keys → Official CLI Agents**."
            ),
            kind="error",
        )

    cwd_path = Path(workspace_dir).expanduser() if workspace_dir else Path.home()
    try:
        cwd_path.mkdir(parents=True, exist_ok=True)
    except OSError:
        cwd_path = Path.home()

    kv_key = cli_session_kv_key(blob_session_id, hid) if blob_session_id else ""
    saved_cli_sid = ""
    if kv_key and db is not None:
        try:
            saved_cli_sid = str(db.get_kv(kv_key, "") or "").strip()
        except Exception:
            saved_cli_sid = ""

    valid_effs = await asyncio.to_thread(valid_efforts_for_cli_model, hid, model, exe)
    oc_v2 = bool(hid == "opencode_cli" and await asyncio.to_thread(_is_opencode_v2, exe))
    argv, stdin_text = build_cli_command(
        hid,
        exe,
        prompt,
        model=model,
        cli_session_id=saved_cli_sid,
        permission_mode=permission_mode,
        effort=effort,
        valid_efforts=valid_effs,
        opencode_v2=oc_v2,
    )
    env = _sanitized_cli_env(exe)

    popen_kw: dict[str, Any] = {
        "cwd": str(cwd_path),
        "env": env,
        "stdin": asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "limit": 8 * 1024 * 1024,  # 8 MiB line buffer for large tool outputs in NDJSON
    }
    if IS_WINDOWS:
        popen_kw["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        )
    else:
        popen_kw["start_new_session"] = True

    t0 = time.monotonic()
    proc = await asyncio.create_subprocess_exec(*argv, **popen_kw)

    try:
        from core.lifecycle import track

        if proc.pid:
            track(proc.pid, kind="process", label=spec["name"], cmd=" ".join(argv[:4]))
    except Exception:
        pass

    if stdin_text is not None and proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
        except Exception:
            pass

    delta_parts: list[str] = []
    full_text_parts: list[str] = []
    raw_lines: list[str] = []
    thinking_parts: list[str] = []
    steps: list[dict[str, Any]] = []
    result_text = ""
    cli_sid = saved_cli_sid
    usage: dict[str, Any] = {}
    cli_errors: list[str] = []
    streamed_any = False
    has_deltas = False
    step_count = 0
    live_tokens = 0
    active_tool = ""
    cwd_label = cwd_path.name or str(cwd_path)
    status_note = f"{spec['name']} active in {cwd_label} · Waiting for first step…"
    last_progress = 0.0
    model_for_ui = model if (model and model not in ("default", "auto")) else spec["name"]
    block_thinking = hid in ("opencode_cli", "codex_cli")

    def _thinking_text() -> str:
        sep = "\n\n" if block_thinking else ""
        return sep.join(thinking_parts)[-4800:]

    async def _emit_progress(phase: str, *, force: bool = False) -> None:
        nonlocal last_progress
        if bus is None:
            return
        now = time.monotonic()
        if not force and now - last_progress < 0.25 and phase not in ("tool_call", "error"):
            return
        last_progress = now
        try:
            await bus.publish(
                "agent_progress",
                {
                    "persona_id": persona_id,
                    "session_id": blob_session_id or "default",
                    "step": max(1, step_count or len(steps) + 1),
                    "phase": phase,
                    "elapsed_s": round(now - t0, 1),
                    "model": model_for_ui,
                    "effort": effort,
                    "tokens": live_tokens,
                    "tool_names": [active_tool] if active_tool else [],
                    "thinking": _thinking_text(),
                    "status_note": status_note,
                },
            )
        except Exception:
            pass

    async def _emit_tool(tool: str, status: str, *, args: dict[str, Any] | None = None, preview: str = "") -> None:
        nonlocal active_tool
        step_entry = {
            "step": f"{len(steps) + 1}",
            "tool": tool,
            "args": args,
            "status": status,
            "preview": preview[:300],
        }
        if status != "running":
            active_tool = ""
            for i in range(len(steps) - 1, -1, -1):
                if steps[i].get("status") == "running" and (steps[i].get("tool") == tool or tool == "tool"):
                    step_entry["tool"] = steps[i]["tool"]
                    if not step_entry.get("args") and steps[i].get("args"):
                        step_entry["args"] = steps[i]["args"]
                    steps[i] = step_entry
                    break
            else:
                steps.append(step_entry)
        else:
            active_tool = tool
            steps.append(step_entry)
        if bus is not None:
            try:
                await bus.publish(
                    "tool_activity",
                    {
                        "persona_id": persona_id,
                        "session_id": blob_session_id or "default",
                        **step_entry,
                    },
                )
            except Exception:
                pass

    stderr_chunks: list[bytes] = []

    async def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        while True:
            chunk = await proc.stderr.read(4096)
            if not chunk:
                break
            stderr_chunks.append(chunk)
            if sum(len(c) for c in stderr_chunks) > 128 * 1024:
                break

    async def _heartbeat() -> None:
        while proc.returncode is None:
            await asyncio.sleep(5.0)
            if proc.returncode is not None:
                break
            await _emit_progress("tool_call" if active_tool else "thinking", force=True)

    stderr_task = asyncio.create_task(_drain_stderr())
    heartbeat_task = asyncio.create_task(_heartbeat())
    await _emit_progress("thinking", force=True)

    try:
        assert proc.stdout is not None
        async def _read_stdout() -> None:
            nonlocal result_text, cli_sid, usage, streamed_any, has_deltas, step_count, live_tokens, status_note
            while True:
                raw_b = await proc.stdout.readline()
                if not raw_b:
                    break
                line = raw_b.decode("utf-8", errors="replace")
                for ev in parse_cli_stream_line(hid, line):
                    et = ev.get("type")
                    if et == "session" and ev.get("session_id"):
                        cli_sid = str(ev["session_id"])
                    elif et == "step_start":
                        step_count += 1
                        status_note = f"{spec['name']} · Step {step_count} running in {cwd_label}…"
                        await _emit_progress("thinking", force=True)
                    elif et == "delta" and ev.get("text"):
                        chunk_txt = str(ev["text"])
                        delta_parts.append(chunk_txt)
                        has_deltas = True
                        streamed_any = True
                        if stream_callback:
                            await stream_callback(chunk_txt)
                        await _emit_progress("generating")
                    elif et == "text" and ev.get("text"):
                        txt = str(ev["text"])
                        full_text_parts.append(txt)
                        if stream_callback and not has_deltas and hid in ("opencode_cli", "codex_cli", "deepseek_cli"):
                            prefix = "\n\n" if streamed_any else ""
                            streamed_any = True
                            await stream_callback(prefix + txt)
                        await _emit_progress("generating", force=True)
                    elif et == "thinking" and ev.get("text"):
                        thinking_parts.append(str(ev["text"]))
                        await _emit_progress("thinking", force=block_thinking)
                    elif et == "tool_start":
                        tname = str(ev.get("tool") or "tool")
                        status_note = f"{spec['name']} · Running tool: {tname}…"
                        await _emit_tool(
                            tname,
                            "running",
                            args=ev.get("args") if isinstance(ev.get("args"), dict) else None,
                            preview=str(ev.get("preview") or ""),
                        )
                        await _emit_progress("tool_call", force=True)
                    elif et == "tool_done":
                        tname = str(ev.get("tool") or "tool")
                        status_note = f"{spec['name']} · Finished {tname}, continuing…"
                        await _emit_tool(
                            tname,
                            str(ev.get("status") or "done"),
                            args=ev.get("args") if isinstance(ev.get("args"), dict) else None,
                            preview=str(ev.get("preview") or ""),
                        )
                        await _emit_progress("thinking", force=True)
                    elif et == "result":
                        if ev.get("text"):
                            result_text = str(ev["text"])
                        if ev.get("session_id"):
                            cli_sid = str(ev["session_id"])
                        if isinstance(ev.get("usage"), dict) and ev["usage"]:
                            usage = ev["usage"]
                            step_out = int(usage.get("output") or usage.get("output_tokens") or 0)
                            step_reas = int(usage.get("reasoning") or usage.get("reasoning_tokens") or 0)
                            if step_out or step_reas:
                                live_tokens += step_out + step_reas
                                await _emit_progress("thinking", force=True)
                    elif et == "error" and ev.get("message"):
                        cli_errors.append(str(ev["message"]))
                    elif et == "raw" and ev.get("text"):
                        raw_lines.append(str(ev["text"]))

        await asyncio.wait_for(_read_stdout(), timeout=timeout_s)
        await asyncio.wait_for(proc.wait(), timeout=15.0)
    except asyncio.CancelledError:
        if proc.pid:
            from core.lifecycle import terminate_tree

            await asyncio.to_thread(terminate_tree, proc.pid, timeout=4.0)
        heartbeat_task.cancel()
        stderr_task.cancel()
        raise
    except asyncio.TimeoutError:
        if proc.pid:
            from core.lifecycle import terminate_tree

            await asyncio.to_thread(terminate_tree, proc.pid, timeout=4.0)
        heartbeat_task.cancel()
        stderr_task.cancel()
        return ToolResult(
            text=f"### ⏱️ {spec['name']} timed out after {int(timeout_s)}s",
            kind="error",
        )
    finally:
        heartbeat_task.cancel()
        if not stderr_task.done():
            try:
                await asyncio.wait_for(stderr_task, timeout=2.0)
            except Exception:
                stderr_task.cancel()

    stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()

    # Persist CLI session ID for seamless follow-up turns (`--resume` / `exec resume` / `-s`)
    if cli_sid and kv_key and db is not None:
        try:
            db.set_kv(kv_key, cli_sid)
        except Exception:
            pass

    # Assemble final reply text: prefer streamed deltas → full assistant text → result text → raw text
    final_text = (
        "".join(delta_parts).strip()
        or "\n\n".join(p for p in full_text_parts if p.strip()).strip()
        or result_text.strip()
        or "\n".join(raw_lines).strip()
    )

    if (proc.returncode or 0) != 0 and not final_text:
        err_detail = ("; ".join(cli_errors) or stderr_text or f"exit code {proc.returncode}").strip()[:1200]
        auth_hint = ""
        if any(k in err_detail.lower() for k in ("login", "auth", "sign in", "unauthorized", "credential", "api key", "token")):
            auth_hint = f"\n- **Sign-in tip:** {spec['login_hint']}"
        return ToolResult(
            text=f"### ❌ {spec['name']} error\n\n```\n{err_detail}\n```{auth_hint}",
            kind="error",
        )

    if cli_errors and not final_text:
        return ToolResult(
            text=f"### ❌ {spec['name']} error\n\n{cli_errors[-1]}",
            kind="error",
        )

    if not final_text:
        final_text = f"*(No text response returned by {spec['name']}.)*"

    # If the CLI didn't emit incremental deltas (e.g. non-streaming items), send the final text to stream_callback once
    if stream_callback and not streamed_any:
        await stream_callback(final_text)

    tools_summary = ", ".join(dict.fromkeys(s["tool"] for s in steps if s.get("tool")))[:300]
    meta: dict[str, Any] = {
        "cli_harness": hid,
        "cli_session_id": cli_sid,
        "tools_summary": tools_summary,
        "tool_count": len(steps),
        "steps": steps[-40:],
        "thinking": _thinking_text(),
        "usage": usage,
    }
    return ToolResult(text=final_text, kind="text", meta=meta)
