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
import time
from pathlib import Path
from typing import Any

from core.llm.remote_providers import ANTHROPIC_EFFORT_LEVELS, OPENAI_EFFORT_LEVELS, STANDARD_CLOUD_EFFORT_LEVELS
from core.models import ToolResult

log = logging.getLogger("my_assistant.cli_harnesses")

IS_WINDOWS = os.name == "nt"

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
        "effort_levels": ANTHROPIC_EFFORT_LEVELS[:4],
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto"},
            {"name": "sonnet", "label": "Claude Sonnet", "tier": "Balanced"},
            {"name": "opus", "label": "Claude Opus", "tier": "Flagship"},
            {"name": "haiku", "label": "Claude Haiku", "tier": "Fast"},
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
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS[:3],
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto"},
            {"name": "gemini-2.5-pro", "label": "Gemini 2.5 Pro", "tier": "Flagship"},
            {"name": "gemini-2.5-flash", "label": "Gemini 2.5 Flash", "tier": "Fast"},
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
        "effort_levels": OPENAI_EFFORT_LEVELS,
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto"},
            {"name": "gpt-5-codex", "label": "GPT-5 Codex", "tier": "Flagship"},
            {"name": "o3", "label": "o3", "tier": "Reasoning"},
            {"name": "o4-mini", "label": "o4-mini", "tier": "Fast"},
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
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS[:3],
        "default_models": [
            {"name": "default", "label": "Default (CLI setting)", "tier": "Auto"},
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
        "effort_levels": STANDARD_CLOUD_EFFORT_LEVELS[:3],
        "default_models": [
            {"name": "default", "label": "Default (dsh profile)", "tier": "Auto"},
            {"name": "deepseek-reasoner", "label": "DeepSeek Reasoner", "tier": "Reasoning"},
            {"name": "deepseek-chat", "label": "DeepSeek Chat", "tier": "Balanced"},
        ],
    },
]

CLI_HARNESS_MAP: dict[str, dict[str, Any]] = {h["id"]: h for h in CLI_HARNESSES}
AGENT_CHAT_TO_CLI: dict[str, str] = {
    h["agent_chat_id"]: h["id"] for h in CLI_HARNESSES if h.get("agent_chat_id")
}

_PROBE_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_PROBE_TTL_S = 60.0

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


def _run_version_probe(exe: str) -> str:
    """Best-effort short version line (never blocks long or pops a console on Windows)."""
    if not exe:
        return ""
    argv = _prepare_exec_argv(exe, ["--version"])
    kw: dict[str, Any] = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": 4}
    if IS_WINDOWS:
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        r = subprocess.run(argv, **kw)
        out = (r.stdout or r.stderr or "").strip().splitlines()
        if out:
            return out[0].strip()[:80]
    except Exception:
        pass
    return ""


def probe_cli(harness_id: str, custom_exe: str = "", *, force: bool = False) -> dict[str, Any]:
    """Check whether the official CLI is installed (cached for 60 s unless `force`)."""
    hid = (harness_id or "").strip().lower()
    key = (hid, (custom_exe or "").strip())
    now = time.monotonic()
    cached = _PROBE_CACHE.get(key)
    if not force and cached and (now - cached.get("_ts", 0.0)) < _PROBE_TTL_S:
        return {k: v for k, v in cached.items() if not k.startswith("_")}
    exe = resolve_cli_exe(hid, custom_exe)
    version = _run_version_probe(exe) if exe else ""
    res = {
        "installed": bool(exe),
        "exe": exe,
        "version": version,
        "_ts": now,
    }
    _PROBE_CACHE[key] = res
    return {k: v for k, v in res.items() if not k.startswith("_")}


def clear_probe_cache(harness_id: str | None = None) -> None:
    if not harness_id:
        _PROBE_CACHE.clear()
        return
    hid = harness_id.strip().lower()
    for k in [k for k in _PROBE_CACHE if k[0] == hid]:
        _PROBE_CACHE.pop(k, None)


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
                node_exe = shutil.which("node") or str(shim_path.parent / "node.exe")
                if js_path.is_file() and Path(node_exe).is_file():
                    return [str(node_exe), str(js_path), *args]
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
    if exe_dir:
        cur_path = env.get("PATH") or env.get("Path") or ""
        if exe_dir.lower() not in cur_path.lower().split(os.pathsep):
            env["PATH"] = f"{exe_dir}{os.pathsep}{cur_path}" if cur_path else exe_dir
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
) -> tuple[list[str], str | None]:
    """
    Build `(argv, stdin_text)` for one turn on an official CLI harness.
    Passing `prompt` via stdin where supported prevents shell/length limits on long prompts.
    """
    hid = (harness_id or "").strip().lower()
    mod = (model or "").strip()
    if mod.lower() in ("", "default", "auto"):
        mod = ""
    sid = (cli_session_id or "").strip()
    perm = (permission_mode or "auto").strip().lower()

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
        return _prepare_exec_argv(exe, args), prompt

    if hid == "gemini_cli":
        args = ["--output-format", "stream-json"]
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
        if sid:
            args = ["exec", "resume", sid, "--json"]
        else:
            args = ["exec", "--json", "-s", sandbox]
        if mod:
            args += ["-m", mod]
        args.append("-")  # read prompt cleanly from stdin
        return _prepare_exec_argv(exe, args), prompt

    if hid == "opencode_cli":
        args = ["run", "--format", "json"]
        if sid:
            args += ["-s", sid]
        if mod:
            args += ["-m", mod]
        args.append(prompt)
        return _prepare_exec_argv(exe, args), None

    if hid == "deepseek_cli":
        args = ["run", "--json"]
        if sid:
            args += ["--session", sid]
        if mod:
            args += ["--model", mod]
        args.append(prompt)
        return _prepare_exec_argv(exe, args), None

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

    # ── OpenCode (`opencode run --format json`) & DeepSeek Harness (`dsh run --json`)
    part = obj.get("part") if isinstance(obj.get("part"), dict) else obj
    if etype in ("text", "message", "delta", "content"):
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
                "status": "error" if status == "error" else "done",
                "preview": _short_preview(state.get("output") or state.get("error") or inp, 220),
            })
        else:
            events.append({"type": "tool_start", "tool": tname, "args": inp, "preview": _short_preview(inp, 180)})
    elif etype == "tool_result":
        events.append({
            "type": "tool_done",
            "tool": str(part.get("tool") or part.get("name") or "tool"),
            "status": "error" if part.get("is_error") else "done",
            "preview": _short_preview(part.get("output") or part.get("content"), 220),
        })
    elif etype in ("result", "done", "step_finish"):
        events.append({
            "type": "result",
            "text": str(part.get("result") or part.get("text") or ""),
            "session_id": str(top_sid or ""),
            "usage": part.get("usage") if isinstance(part.get("usage"), dict) else {},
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

    argv, stdin_text = build_cli_command(
        hid,
        exe,
        prompt,
        model=model,
        cli_session_id=saved_cli_sid,
        permission_mode=permission_mode,
        effort=effort,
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
    last_progress = 0.0

    async def _emit_progress(phase: str) -> None:
        nonlocal last_progress
        if bus is None:
            return
        now = time.monotonic()
        if now - last_progress < 0.25 and phase not in ("tool_call", "error"):
            return
        last_progress = now
        try:
            await bus.publish(
                "progress",
                {
                    "persona_id": persona_id,
                    "session_id": blob_session_id or None,
                    "phase": phase,
                    "elapsed_s": round(now - t0, 1),
                    "model": f"{spec['name']}" + (f" · {model}" if model and model not in ("default", "auto") else ""),
                    "effort": effort,
                    "thinking": "".join(thinking_parts)[-2400:],
                },
            )
        except Exception:
            pass

    async def _emit_tool(tool: str, status: str, *, args: dict[str, Any] | None = None, preview: str = "") -> None:
        step_entry = {
            "step": f"{len(steps) + 1}",
            "tool": tool,
            "args": args,
            "status": status,
            "preview": preview[:300],
        }
        if status != "running":
            for i in range(len(steps) - 1, -1, -1):
                if steps[i].get("status") == "running" and (steps[i].get("tool") == tool or tool == "tool"):
                    step_entry["tool"] = steps[i]["tool"]
                    steps[i] = step_entry
                    break
            else:
                steps.append(step_entry)
        else:
            steps.append(step_entry)
        if bus is not None:
            try:
                await bus.publish(
                    "tool_step",
                    {
                        "persona_id": persona_id,
                        "session_id": blob_session_id or None,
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

    stderr_task = asyncio.create_task(_drain_stderr())
    await _emit_progress("thinking")

    try:
        assert proc.stdout is not None
        async def _read_stdout() -> None:
            nonlocal result_text, cli_sid, usage, streamed_any
            while True:
                raw_b = await proc.stdout.readline()
                if not raw_b:
                    break
                line = raw_b.decode("utf-8", errors="replace")
                for ev in parse_cli_stream_line(hid, line):
                    et = ev.get("type")
                    if et == "session" and ev.get("session_id"):
                        cli_sid = str(ev["session_id"])
                    elif et == "delta" and ev.get("text"):
                        chunk_txt = str(ev["text"])
                        delta_parts.append(chunk_txt)
                        streamed_any = True
                        if stream_callback:
                            await stream_callback(chunk_txt)
                        await _emit_progress("generating")
                    elif et == "text" and ev.get("text"):
                        full_text_parts.append(str(ev["text"]))
                        await _emit_progress("generating")
                    elif et == "thinking" and ev.get("text"):
                        thinking_parts.append(str(ev["text"]))
                        await _emit_progress("thinking")
                    elif et == "tool_start":
                        await _emit_tool(
                            str(ev.get("tool") or "tool"),
                            "running",
                            args=ev.get("args") if isinstance(ev.get("args"), dict) else None,
                            preview=str(ev.get("preview") or ""),
                        )
                        await _emit_progress("tool_call")
                    elif et == "tool_done":
                        await _emit_tool(
                            str(ev.get("tool") or "tool"),
                            str(ev.get("status") or "done"),
                            preview=str(ev.get("preview") or ""),
                        )
                    elif et == "result":
                        if ev.get("text"):
                            result_text = str(ev["text"])
                        if ev.get("session_id"):
                            cli_sid = str(ev["session_id"])
                        if isinstance(ev.get("usage"), dict) and ev["usage"]:
                            usage = ev["usage"]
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
        stderr_task.cancel()
        raise
    except asyncio.TimeoutError:
        if proc.pid:
            from core.lifecycle import terminate_tree

            await asyncio.to_thread(terminate_tree, proc.pid, timeout=4.0)
        stderr_task.cancel()
        return ToolResult(
            text=f"### ⏱️ {spec['name']} timed out after {int(timeout_s)}s",
            kind="error",
        )
    finally:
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
        "thinking": "".join(thinking_parts)[-4800:],
        "usage": usage,
    }
    return ToolResult(text=final_text, kind="text", meta=meta)
