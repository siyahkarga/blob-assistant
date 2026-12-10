"""
Blob Assistant — Universal Local App / API Auto-Discovery & Generic IPC/API Caller.

Instead of hardcoding bespoke wrappers for every external program (game engines, Godot,
Houdini, Unreal, ComfyUI, custom local daemons, MCP servers, etc.), this module
gives the Agent 4 composable, zero-hardcoding tools:

  1. `discover_app_api`  — Inspects a project/app folder (CLAUDE.md, AGENTS.md,
     README, OpenAPI, .mcp.json, binaries `--help` + `--dump-api`/`--schema`,
     helper scripts, documented Unix sockets & local TCP/HTTP ports) and returns
     a concise, actionable API & launch guide.
  2. `query_app_schema`  — Searches a discovered app's schema (from binary
     `--dump-api`, OpenAPI file, or live socket `{"cmd":"api"}`) by keyword or
     exact command name without flooding the context window.
  3. `launch_local_app`  — Cleanly starts any local GUI/CLI program in the
     background (preserving DISPLAY/WAYLAND_DISPLAY, logging to data_dir) and
     waits for its Unix socket, TCP port, or HTTP endpoint to become ready.
  4. `call_local_api`    — Speaks `unix_json` (NDJSON Unix socket), `tcp_json`
     (loopback NDJSON/JSON), `http` (loopback REST/JSON-RPC), `cli_json`
     (headless CLI `--exec` / stdin), or `mcp_stdio` (JSON-RPC 2.0 MCP).
     Automatically attaches rendered/generated local image paths to ToolResult
     so the chat UI displays previews and triggers visual verification!
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shlex
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from capabilities.registry import ToolContext, tool
from capabilities.system_tools import is_dangerous_shell_command
from config.settings import settings
from core.models import ToolResult

log = logging.getLogger("my_assistant.app_discovery")

# Cache parsed binary schemas in RAM keyed by (binary_path, mtime_ns)
_SCHEMA_CACHE: dict[tuple[str, int], dict[str, Any]] = {}

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_DOC_CANDIDATES = (
    "CLAUDE.md",
    "AGENTS.md",
    "API.md",
    "tools/README.md",
    "docs/API.md",
    "docs/api.md",
    "README.md",
)
_SCHEMA_FILES = (
    "api_schema.json",
    "schema.json",
    "openapi.json",
    "swagger.json",
    ".mcp.json",
    "mcp.json",
)
_SCHEMA_FLAGS = (
    "--dump-api",
    "--api-schema",
    "--dump-schema",
    "--schema",
    "--openapi",
    "--list-commands",
)
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _data_app_logs_dir() -> Path:
    d = Path(settings.get("app.data_dir", "~/.my_assistant/data")).expanduser() / "app_logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_workspace(target_dir: str, ctx: ToolContext | None) -> Path | None:
    raw = (target_dir or "").strip() or (ctx.workspace_dir if ctx else "").strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    try:
        p = p.resolve()
    except Exception:
        pass
    return p if p.exists() and p.is_dir() else None


def _is_runnable_binary(p: Path) -> bool:
    if not p.is_file():
        return False
    if p.suffix.lower() in {".so", ".dylib", ".dll", ".a", ".rlib", ".rmeta", ".d", ".o", ".py", ".sh", ".json", ".toml", ".md", ".txt"}:
        return False
    return os.access(p, os.X_OK)


def _detect_primary_binaries(ws: Path) -> list[Path]:
    """Find likely main executable binaries built in a workspace (Rust/C++/Go/generic)."""
    preferred_names: list[str] = []
    # Check Cargo.toml for binary/package name
    cargo = ws / "Cargo.toml"
    if cargo.is_file():
        try:
            txt = cargo.read_text(encoding="utf-8", errors="replace")[:4000]
            for m in re.finditer(r'^\s*name\s*=\s*"([^"]+)"', txt, flags=re.M):
                preferred_names.append(m.group(1))
        except Exception:
            pass
    preferred_names.append(ws.name)

    found: list[Path] = []
    search_dirs = [
        ws / "target" / "release",
        ws / "target" / "debug",
        ws / "bin",
        ws / "build" / "Release",
        ws / "build",
        ws / "dist",
    ]
    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        try:
            for item in sorted(sdir.iterdir(), key=lambda x: x.name):
                if _is_runnable_binary(item):
                    found.append(item)
        except Exception:
            continue

    def _rank(p: Path) -> tuple[int, int, str]:
        is_pref = 0 if p.name in preferred_names else 1
        is_rel = 0 if "release" in str(p).lower() else 1
        return (is_pref, is_rel, p.name)

    found.sort(key=_rank)
    return found[:6]


def _detect_helper_scripts(ws: Path) -> list[Path]:
    """Find helper API/IPC/MCP/client scripts inside workspace or tools/."""
    hits: list[Path] = []
    patterns = ("send", "client", "bridge", "mcp", "api", "rpc", "cli", "sock", "ipc")
    for base in (ws, ws / "tools", ws / "scripts"):
        if not base.is_dir():
            continue
        try:
            for item in sorted(base.iterdir(), key=lambda x: x.name):
                if not item.is_file():
                    continue
                if item.suffix.lower() not in {".py", ".sh", ".mjs", ".js"}:
                    continue
                low = item.name.lower()
                if any(tok in low for tok in patterns):
                    hits.append(item)
        except Exception:
            continue
    return hits[:10]


def quick_workspace_api_hint(workspace_dir: str) -> str:
    """
    Ultra-fast (<5ms, zero subprocess) workspace probe for Orchestrator system prompt.
    Surfaces a 2-line discovery hint when the active project contains local app/API artifacts.
    """
    raw = (workspace_dir or "").strip()
    if not raw:
        return ""
    ws = Path(raw).expanduser()
    if not ws.is_dir():
        return ""

    signals: list[str] = []
    for rel in ("CLAUDE.md", "AGENTS.md", "API.md", "tools/README.md", ".mcp.json", "mcp.json", "openapi.json"):
        if (ws / rel).is_file():
            signals.append(rel)
    bins = _detect_primary_binaries(ws)
    for b in bins[:2]:
        try:
            signals.append(str(b.relative_to(ws)))
        except ValueError:
            signals.append(str(b))
    helpers = _detect_helper_scripts(ws)
    for h in helpers[:2]:
        try:
            signals.append(str(h.relative_to(ws)))
        except ValueError:
            signals.append(str(h))

    if not signals:
        return ""
    return (
        "[DETECTED LOCAL APP / API IN WORKSPACE]\n"
        f"Artifacts found in `{ws}`: {', '.join(signals[:8])}.\n"
        "IMPORTANT: Call `discover_app_api()` BEFORE guessing how to launch or control this app — "
        "it automatically reads docs, CLI `--help`, machine-readable API schemas, sockets, and ports, "
        "and then you can drive it via `launch_local_app` + `call_local_api`."
    )


def _run_quick_cli(argv: list[str], cwd: Path | None = None, timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env={**os.environ, "NO_COLOR": "1"},
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "", f"timeout after {timeout}s"
    except Exception as exc:
        return -1, "", str(exc)


def _is_unix_socket_live(sock_path: str, timeout: float = 0.6) -> bool:
    if not sock_path or not os.path.exists(sock_path):
        return False
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _is_tcp_port_live(host: str, port: int, timeout: float = 0.5) -> bool:
    if host not in _LOOPBACK_HOSTS or port <= 0 or port > 65535:
        return False
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _extract_relevant_doc_snippets(ws: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Read key docs/helper scripts and extract API-relevant paragraphs, sockets, ports, env vars, and launch hints."""
    snippets: list[dict[str, str]] = []
    endpoints: dict[str, Any] = {
        "unix_sockets": [],
        "tcp_endpoints": [],
        "http_urls": [],
        "env_vars": [],
        "launch_examples": [],
    }
    kw_re = re.compile(
        r"\b(api|schema|socket|listen|mcp|rpc|json|cmd|vsend|exec|serve|http|port|bridge|llm|command|endpoint)\b",
        flags=re.IGNORECASE,
    )

    files_to_scan: list[tuple[str, Path, int]] = []
    for rel in _DOC_CANDIDATES:
        p = ws / rel
        if p.is_file():
            files_to_scan.append((rel, p, 12000))
    for h in _detect_helper_scripts(ws)[:4]:
        try:
            rel = str(h.relative_to(ws))
        except ValueError:
            rel = h.name
        files_to_scan.append((rel, h, 4000))
    # Also scan lightweight socket/listener source file if present
    for rel in ("src/listen.rs", "src/server.rs", "src/mcp.rs", "server.py", "mcp_server.py"):
        p = ws / rel
        if p.is_file():
            files_to_scan.append((rel, p, 4000))

    seen_unix: set[str] = set()
    seen_tcp: set[str] = set()
    seen_http: set[str] = set()
    seen_env: set[str] = set()
    seen_launch: set[str] = set()

    for rel, path, max_bytes in files_to_scan:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:max_bytes]
        except Exception:
            continue

        # Extract Unix socket paths like /tmp/<app>.sock or /run/.../*.sock
        for m in re.finditer(r"(/[A-Za-z0-9_./-]+\.sock)\b", text):
            sp = m.group(1)
            if sp not in seen_unix:
                seen_unix.add(sp)
                endpoints["unix_sockets"].append({"path": sp, "live": _is_unix_socket_live(sp)})

        # Extract loopback HTTP URLs
        for m in re.finditer(r"https?://(?:127\.0\.0\.1|localhost):(\d{2,5})(/[A-Za-z0-9_./-]*)?", text):
            url = m.group(0)
            port = int(m.group(1))
            if url not in seen_http:
                seen_http.add(url)
                endpoints["http_urls"].append({"url": url, "live": _is_tcp_port_live("127.0.0.1", port)})

        # Extract loopback host:port pairs (not already captured as http)
        for m in re.finditer(r"(?:127\.0\.0\.1|localhost):(\d{2,5})\b", text):
            ep = m.group(0)
            port = int(m.group(1))
            if ep not in seen_tcp and not any(ep in u["url"] for u in endpoints["http_urls"]):
                seen_tcp.add(ep)
                endpoints["tcp_endpoints"].append({"target": ep, "live": _is_tcp_port_live("127.0.0.1", port)})

        # Extract documented *_LISTEN / *_PORT / *_URL / *_NO_LAUNCHER env vars
        for m in re.finditer(r"\b([A-Z][A-Z0-9_]{2,32}(?:LISTEN|PORT|SOCKET|HOST|URL|API|LAUNCHER))\s*=\s*([^\s'\"`)]+)", text):
            pair = f"{m.group(1)}={m.group(2)}"
            if pair not in seen_env:
                seen_env.add(pair)
                endpoints["env_vars"].append(pair)

        # Extract fenced bash/shell launch snippets from README/tools docs
        for m in re.finditer(r"```(?:bash|sh|shell)?\n(.*?)```", text, flags=re.S):
            blk = m.group(1).strip()
            if blk and len(blk) <= 600 and kw_re.search(blk):
                if blk not in seen_launch:
                    seen_launch.add(blk)
                    endpoints["launch_examples"].append({"source": rel, "snippet": blk})

        # Keep concise API-relevant paragraphs from markdown docs
        if path.suffix.lower() == ".md":
            paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
            picked: list[str] = []
            for para in paras:
                if kw_re.search(para):
                    picked.append(para[:500])
                if sum(len(x) for x in picked) > 1100:
                    break
            if picked:
                snippets.append({"file": rel, "excerpt": "\n\n".join(picked)[:1200]})
        elif path.suffix.lower() in {".py", ".sh"} and len(text) <= 2200:
            snippets.append({"file": rel, "excerpt": text.strip()[:1200]})

    return snippets[:6], endpoints


def _load_schema_for_workspace(ws: Path) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """
    Attempt to load a machine-readable API schema from:
      1. Static schema files in workspace (`api_schema.json`, `openapi.json`, `.mcp.json`, ...)
      2. Primary executable binary's `--help` + schema dump flag (`--dump-api`, `--schema`, ...)
    Returns `(schema_dict_or_none, metadata_dict)`.
    """
    meta: dict[str, Any] = {"binaries": [], "schema_source": "", "cli_help": "", "mcp_servers": {}}

    # 1. Check static schema / MCP config files
    for name in _SCHEMA_FILES:
        p = ws / name
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                if name in (".mcp.json", "mcp.json") and isinstance(data, dict):
                    meta["mcp_servers"] = data.get("mcpServers") or data.get("servers") or data
                elif isinstance(data, dict) and any(k in data for k in ("commands", "paths", "tools", "actions")):
                    meta["schema_source"] = str(p)
                    return data, meta
            except Exception:
                pass

    # 2. Probe primary built executables via `--help`
    bins = _detect_primary_binaries(ws)
    for b in bins:
        info: dict[str, Any] = {"path": str(b), "flags": []}
        rc, out, err = _run_quick_cli([str(b), "--help"], cwd=ws, timeout=4.0)
        help_txt = (out or err or "").strip()
        if help_txt:
            info["help_preview"] = help_txt[:900]
            flags = sorted(set(re.findall(r"--[a-zA-Z0-9][a-zA-Z0-9_-]*", help_txt)))
            info["flags"] = flags
            if not meta["cli_help"]:
                meta["cli_help"] = help_txt[:1200]
        meta["binaries"].append(info)

        # Look for a machine-readable schema dump flag advertised in `--help`
        dump_flag = next((f for f in _SCHEMA_FLAGS if f in info.get("flags", [])), None)
        if dump_flag:
            try:
                mtime = b.stat().st_mtime_ns
            except Exception:
                mtime = 0
            cache_key = (str(b), mtime)
            if cache_key in _SCHEMA_CACHE:
                meta["schema_source"] = f"{b} {dump_flag}"
                return _SCHEMA_CACHE[cache_key], meta
            rc2, out2, _err2 = _run_quick_cli([str(b), dump_flag], cwd=ws, timeout=8.0)
            if rc2 == 0 and out2.strip().startswith("{"):
                try:
                    parsed = json.loads(out2)
                    if isinstance(parsed, dict):
                        _SCHEMA_CACHE[cache_key] = parsed
                        meta["schema_source"] = f"{b} {dump_flag}"
                        return parsed, meta
                except Exception as exc:
                    log.debug("Schema parse failed for %s %s: %s", b, dump_flag, exc)

    return None, meta


def _summarize_schema(schema: dict[str, Any], query: str = "", exact_cmd: str = "", limit: int = 16) -> dict[str, Any]:
    """Produce a compact namespace summary + filtered matching commands from any JSON API schema."""
    out: dict[str, Any] = {}
    for k in ("program", "protocol", "version", "usage", "result"):
        if k in schema and not isinstance(schema[k], (list, dict)):
            out[k] = str(schema[k])[:300]
        elif k in ("protocol", "result") and isinstance(schema.get(k), dict):
            out[k] = schema[k]

    # Normalize commands list from a JSON command API (`commands: [{cmd, args, ...}]`), OpenAPI (`paths`), or MCP (`tools`)
    entries: list[dict[str, Any]] = []
    if isinstance(schema.get("commands"), list):
        for c in schema["commands"]:
            if isinstance(c, dict):
                entries.append(
                    {
                        "name": str(c.get("cmd") or c.get("name") or ""),
                        "args": c.get("args", {}),
                        "returns": c.get("returns", ""),
                        "note": c.get("note") or c.get("description") or "",
                    }
                )
    elif isinstance(schema.get("actions"), dict):
        for aname, adef in schema["actions"].items():
            if isinstance(adef, dict):
                entries.append(
                    {
                        "name": aname,
                        "args": adef.get("params", adef.get("args", {})),
                        "returns": adef.get("returns", ""),
                        "note": adef.get("description") or adef.get("note") or "",
                    }
                )
    elif isinstance(schema.get("tools"), list):
        for t in schema["tools"]:
            if isinstance(t, dict):
                entries.append(
                    {
                        "name": str(t.get("name") or ""),
                        "args": t.get("inputSchema", {}),
                        "returns": "",
                        "note": str(t.get("description") or ""),
                    }
                )
    elif isinstance(schema.get("paths"), dict):
        for path_str, methods in schema["paths"].items():
            if not isinstance(methods, dict):
                continue
            for mname, mdef in methods.items():
                if isinstance(mdef, dict):
                    entries.append(
                        {
                            "name": f"{mname.upper()} {path_str}",
                            "args": mdef.get("parameters", mdef.get("requestBody", {})),
                            "returns": "",
                            "note": str(mdef.get("summary") or mdef.get("description") or ""),
                        }
                    )

    out["total_commands"] = len(entries)

    # Group names by prefix (e.g. scene.*, node.*, vehicle.*, render.*)
    groups: dict[str, list[str]] = {}
    for e in entries:
        nm = e["name"]
        prefix = nm.split(".", 1)[0] if "." in nm else (nm.split(" ", 1)[0] if " " in nm else "general")
        groups.setdefault(prefix, []).append(nm)

    if isinstance(schema.get("params"), list):
        out["total_param_paths"] = len(schema["params"])

    # Exact lookup or keyword search
    q_clean = (query or "").strip().lower()
    exact_clean = (exact_cmd or "").strip().lower()
    if exact_clean:
        matches = [e for e in entries if e["name"].lower() == exact_clean]
        if not matches:
            matches = [e for e in entries if exact_clean in e["name"].lower()]
        out["matched_commands"] = matches[:limit]
    elif q_clean:
        tokens = [tok for tok in re.split(r"[\s,;|/]+", q_clean) if len(tok) >= 2]
        scored: list[tuple[int, dict[str, Any]]] = []
        for e in entries:
            nm = e["name"].lower()
            blob = f"{nm} {json.dumps(e.get('args', {}), ensure_ascii=False).lower()} {str(e.get('note', '')).lower()}"
            sc = 0
            for tok in tokens:
                if tok == nm or nm.startswith(tok + ".") or nm.endswith("." + tok):
                    sc += 20
                elif tok in nm:
                    sc += 10
                elif tok in blob:
                    sc += 3
            if sc > 0:
                scored.append((sc, e))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        out["matched_commands"] = [
            {
                "name": e["name"],
                "args": e["args"],
                "returns": str(e.get("returns", ""))[:320],
                "note": str(e.get("note", ""))[:420],
            }
            for _, e in scored[:limit]
        ]

        # Also search param paths if present
        if isinstance(schema.get("params"), list):
            p_hits = [
                p for p in schema["params"]
                if any(tok in json.dumps(p, ensure_ascii=False).lower() for tok in tokens)
            ]
            if p_hits:
                out["matched_params"] = p_hits[:12]

    # Compact namespace overview (full compact list when browsing, short summary when querying)
    if not exact_clean and not q_clean:
        out["namespaces"] = [f"{g}({len(lst)}: {', '.join(lst[:3])})" for g, lst in sorted(groups.items())]
    else:
        out["namespace_index"] = ", ".join(f"{g}({len(lst)})" for g, lst in sorted(groups.items()))

    return out


def _find_image_path_in_obj(obj: Any) -> Path | None:
    """Recursively look for an existing local image path inside a JSON API response."""
    if isinstance(obj, str):
        s = obj.strip()
        if s and len(s) < 512 and any(s.lower().endswith(ext) for ext in _IMAGE_EXTS):
            p = Path(s).expanduser()
            if p.is_file():
                return p
        return None
    if isinstance(obj, dict):
        # Prioritize canonical image/output keys first
        for key in ("image_path", "screenshot", "path", "file", "output", "image"):
            if key in obj:
                hit = _find_image_path_in_obj(obj[key])
                if hit:
                    return hit
        for v in obj.values():
            hit = _find_image_path_in_obj(v)
            if hit:
                return hit
    elif isinstance(obj, list):
        for item in obj:
            hit = _find_image_path_in_obj(item)
            if hit:
                return hit
    return None


def _response_has_error(obj: Any) -> str:
    """Detect structured failure inside JSON replies (e.g. `ok: false`, `error: "..."`)."""
    if isinstance(obj, dict):
        if obj.get("ok") is False:
            return str(obj.get("message") or obj.get("error") or obj.get("code") or "ok=false")
        if obj.get("error") and isinstance(obj.get("error"), (str, dict)):
            return str(obj["error"])
    elif isinstance(obj, list):
        errs = [_response_has_error(item) for item in obj]
        errs = [e for e in errs if e]
        if errs:
            return "; ".join(errs[:3])
    return ""


def _parse_payload(payload: Any) -> Any:
    if payload is None or payload == "":
        return None
    if isinstance(payload, (dict, list)):
        return payload
    if isinstance(payload, str):
        s = payload.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except Exception:
            return s
    return payload


def _send_ndjson_socket(sock: socket.socket, payload_obj: Any) -> list[Any]:
    """Send 1 JSON object (or list of JSON objects) as NDJSON lines and read 1 JSON answer per line."""
    items = payload_obj if isinstance(payload_obj, list) else [payload_obj]
    f_rw = sock.makefile("rw", encoding="utf-8", errors="replace", newline="\n")
    results: list[Any] = []
    try:
        for item in items:
            line = json.dumps(item, ensure_ascii=False, separators=(",", ":")) if not isinstance(item, str) else item.strip()
            f_rw.write(line + "\n")
            f_rw.flush()
            reply = f_rw.readline()
            if not reply:
                # Some TCP servers (like raw JSON RPC) send without trailing newline before close
                rest = f_rw.read()
                reply = rest
            reply = (reply or "").strip()
            if not reply:
                results.append({"ok": False, "error": "Empty reply (connection closed)"})
                break
            try:
                results.append(json.loads(reply))
            except Exception:
                results.append(reply)
    finally:
        try:
            f_rw.close()
        except Exception:
            pass
    return results


def _call_unix_json(sock_path: str, payload_obj: Any, timeout: float) -> Any:
    p = Path(sock_path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"Unix socket not found: {p}")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(p))
        results = _send_ndjson_socket(s, payload_obj)
        return results[0] if len(results) == 1 and not isinstance(payload_obj, list) else results
    finally:
        try:
            s.close()
        except Exception:
            pass


def _call_tcp_json(target: str, payload_obj: Any, timeout: float) -> Any:
    raw = target.strip()
    if raw.isdigit():
        host, port = "127.0.0.1", int(raw)
    else:
        host, sep, port_str = raw.rpartition(":")
        if not sep or not port_str.isdigit():
            raise ValueError(f"Invalid TCP target '{target}' — expected '127.0.0.1:<port>' or '<port>'")
        host = host.strip("[]") or "127.0.0.1"
        port = int(port_str)
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(f"Security restriction: TCP API calls only allow loopback ({_LOOPBACK_HOSTS}), got '{host}'")

    s = socket.create_connection((host, port), timeout=timeout)
    s.settimeout(timeout)
    try:
        results = _send_ndjson_socket(s, payload_obj)
        return results[0] if len(results) == 1 and not isinstance(payload_obj, list) else results
    finally:
        try:
            s.close()
        except Exception:
            pass


async def _call_http_local(
    url: str,
    payload_obj: Any,
    method: str,
    headers: dict[str, str] | None,
    timeout: float,
) -> Any:
    u = url.strip()
    if not re.match(r"^https?://", u, flags=re.I):
        u = "http://" + u
    parsed = urlparse(u)
    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(f"Security restriction: HTTP local API calls only allow loopback ({_LOOPBACK_HOSTS}), got '{host}'")
    verb = (method or "POST").upper()
    if verb not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        verb = "POST"
    async with httpx.AsyncClient(timeout=timeout) as client:
        req_kwargs: dict[str, Any] = {"headers": headers or {}}
        if payload_obj is not None and verb != "GET":
            if isinstance(payload_obj, (dict, list)):
                req_kwargs["json"] = payload_obj
            else:
                req_kwargs["content"] = str(payload_obj).encode("utf-8")
        elif isinstance(payload_obj, dict) and verb == "GET":
            req_kwargs["params"] = payload_obj
        resp = await client.request(verb, u, **req_kwargs)
        try:
            body: Any = resp.json()
        except Exception:
            body = resp.text[:4000]
        if resp.status_code >= 400:
            return {"ok": False, "status": resp.status_code, "error": body}
        return body


def _call_cli_json(target: str, payload_obj: Any, cwd: Path | None, timeout: float) -> Any:
    argv = shlex.split(target)
    if not argv:
        raise ValueError("Empty CLI target command")
    if is_dangerous_shell_command(target):
        raise ValueError("Blocked dangerous command in cli_json")

    stdin_text: str | None = None
    if payload_obj is not None:
        if isinstance(payload_obj, list):
            if "--serve" in argv or (argv and argv[-1] == "-"):
                stdin_text = "\n".join(json.dumps(x, ensure_ascii=False) for x in payload_obj) + "\n"
            else:
                argv.append(json.dumps(payload_obj, ensure_ascii=False))
        elif isinstance(payload_obj, dict):
            if "--serve" in argv or (argv and argv[-1] == "-"):
                stdin_text = json.dumps(payload_obj, ensure_ascii=False) + "\n"
            else:
                argv.append(json.dumps(payload_obj, ensure_ascii=False))
        else:
            if "--serve" in argv or (argv and argv[-1] == "-"):
                stdin_text = str(payload_obj) + "\n"
            else:
                argv.append(str(payload_obj))

    proc = subprocess.run(
        argv,
        input=stdin_text,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    raw_out = (proc.stdout or "").strip()
    raw_err = (proc.stderr or "").strip()
    if proc.returncode != 0 and not raw_out:
        return {"ok": False, "returncode": proc.returncode, "error": raw_err or "CLI exited with non-zero status"}
    lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
    if len(lines) == 1:
        try:
            return json.loads(lines[0])
        except Exception:
            return {"ok": proc.returncode == 0, "stdout": raw_out[:4000], "stderr": raw_err[:1000]}
    if lines:
        parsed_lines = []
        all_json = True
        for ln in lines:
            try:
                parsed_lines.append(json.loads(ln))
            except Exception:
                all_json = False
                break
        if all_json:
            return parsed_lines
    return {"ok": proc.returncode == 0, "stdout": raw_out[:4000], "stderr": raw_err[:1000]}


def _call_mcp_stdio(target: str, payload_obj: Any, cwd: Path | None, timeout: float) -> Any:
    """Speak minimal MCP JSON-RPC 2.0 over stdio (`initialize` -> `tools/list` or `tools/call`)."""
    argv = shlex.split(target)
    if not argv:
        raise ValueError("Empty MCP stdio command")
    if is_dangerous_shell_command(target):
        raise ValueError("Blocked dangerous command in mcp_stdio")

    req_list: list[dict[str, Any]] = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "my-assistant", "version": "1.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
    ]
    p = payload_obj if isinstance(payload_obj, dict) else {}
    if not p or p.get("method") == "tools/list":
        req_list.append({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    elif "method" in p:
        req_list.append({"jsonrpc": "2.0", "id": 2, "method": p["method"], "params": p.get("params", {})})
    else:
        req_list.append(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": p.get("name", ""), "arguments": p.get("arguments", {})},
            }
        )

    proc = subprocess.Popen(
        argv,
        cwd=str(cwd) if cwd else None,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        for r in req_list:
            proc.stdin.write(json.dumps(r, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        proc.stdin.close()
        out, err = proc.communicate(timeout=timeout)
        last_reply: Any = None
        for ln in (out or "").splitlines():
            ln = ln.strip()
            if not ln.startswith("{"):
                continue
            try:
                obj = json.loads(ln)
                if obj.get("id") == 2:
                    return obj.get("result", obj)
                last_reply = obj
            except Exception:
                continue
        return last_reply or {"ok": False, "error": (err or out or "No MCP JSON-RPC reply")[:1500]}
    finally:
        try:
            proc.kill()
        except Exception:
            pass


def _auto_locate_app_workspace(search_terms: str, ctx: ToolContext | None = None) -> tuple[Path | None, list[str]]:
    """
    Generic zero-hardcoding local app/engine finder!
    When the active workspace (e.g. an empty new project folder) doesn't contain the target
    program itself, shallowly scans local project roots (`~/Works`, `~/Projects`, `/media/<user>/*`, `~`)
    for directories matching `search_terms` that contain built binaries, API schemas, or agent docs.
    """
    raw = (search_terms or "").strip().lower()
    stop = {"the", "app", "program", "engine", "motor", "3d", "local", "api", "open", "run", "projects", "project", "bir", "ile"}
    tokens = [t for t in re.split(r"[^a-z0-9]+", raw) if len(t) >= 3 and t not in stop]
    if not tokens:
        return None, []

    # 1. Check persisted auto-discovered app cache first
    if ctx and getattr(ctx, "db", None):
        try:
            cache = ctx.db.get_kv("discovered_apps", {}) or {}
            if isinstance(cache, dict):
                for tok in tokens:
                    hit_path = cache.get(tok)
                    if hit_path and Path(hit_path).is_dir() and _detect_primary_binaries(Path(hit_path)):
                        return Path(hit_path).resolve(), [str(Path(hit_path).resolve())]
        except Exception:
            pass

    home = Path.home().resolve()
    user_name = os.environ.get("USER") or home.name
    scan_roots: list[tuple[Path, int]] = []
    for base, depth in (
        (home / "Works", 2),
        (home / "Projects", 2),
        (home, 1),
    ):
        if base.is_dir():
            scan_roots.append((base, depth))

    media_user = Path("/media") / user_name
    if media_user.is_dir():
        try:
            for drv in sorted(media_user.iterdir(), key=lambda x: x.name.lower()):
                if drv.is_dir() and os.path.ismount(str(drv)):
                    scan_roots.append((drv, 2))
        except Exception:
            pass

    candidates: list[tuple[float, Path]] = []
    seen: set[str] = set()
    skip_dirs = {".git", "node_modules", "target", "venv", "env", ".venv", "__pycache__", ".cache", "lost+found", ".Trash-1000"}

    def _consider(d: Path) -> None:
        try:
            rp = str(d.resolve())
        except Exception:
            return
        if rp in seen:
            return
        seen.add(rp)
        name_low = d.name.lower()
        name_parts = set(re.split(r"[^a-z0-9]+", name_low))
        matched_toks = [t for t in tokens if t in name_parts or t in name_low]
        if not matched_toks:
            return
        bins = _detect_primary_binaries(d)
        has_docs = any((d / rel).is_file() for rel in ("CLAUDE.md", "AGENTS.md", "tools/README.md", "API.md", ".mcp.json", "openapi.json"))
        has_src_api = any((d / rel).is_file() for rel in ("src/listen.rs", "src/server.rs", "Cargo.toml", "package.json", "pyproject.toml"))
        if not bins and not has_docs:
            return
        score = 0.0
        for t in matched_toks:
            score += 20.0 if t in name_parts else 10.0
        if bins:
            score += 45.0
            # Strongly prefer the newest compiled release binary over old stale checkouts!
            try:
                newest_mtime = max(b.stat().st_mtime for b in bins)
                score += min(25.0, newest_mtime / 1e8)
            except Exception:
                pass
            if any(b.name.lower() in tokens for b in bins):
                score += 30.0
        if has_docs:
            score += 30.0
        if (d / "tools" / "README.md").is_file() or (d / "src" / "listen.rs").is_file():
            score += 25.0
        if has_src_api:
            score += 10.0
        candidates.append((score, d.resolve()))

    for root, max_depth in scan_roots:
        try:
            for c1 in root.iterdir():
                if not c1.is_dir() or c1.name.startswith(".") or c1.name in skip_dirs:
                    continue
                _consider(c1)
                if max_depth >= 2:
                    try:
                        for c2 in c1.iterdir():
                            if not c2.is_dir() or c2.name.startswith(".") or c2.name in skip_dirs:
                                continue
                            _consider(c2)
                    except Exception:
                        continue
        except Exception:
            continue

    if not candidates:
        return None, []
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    best = candidates[0][1]
    all_paths = [str(p) for _, p in candidates[:5]]

    # Remember discovered app in kv_state so next lookup is instant!
    if ctx and getattr(ctx, "db", None):
        try:
            cache = ctx.db.get_kv("discovered_apps", {}) or {}
            if not isinstance(cache, dict):
                cache = {}
            for tok in tokens[:2]:
                cache[tok] = str(best)
            ctx.db.set_kv("discovered_apps", cache)
        except Exception:
            pass
    return best, all_paths


# ── Registered Tools ──────────────────────────────────────────────────────────


@tool(
    name="discover_app_api",
    description=(
        "Herhangi bir yerel programın / 3D oyun motorunun (örn. Godot, ComfyUI, özel oyun motorları, özel sunucular, MCP araçları) "
        "kurulu/derli klasörünü, API'sini, dokümantasyonunu (CLAUDE.md, tools/README.md), CLI `--help` ve `--dump-api` şemasını, "
        "canlı Unix socket / TCP / HTTP bağlantı noktalarını ve başlatma komutunu otomatik keşfeder. "
        "Aktif proje klasörü boş olsa bile `app_name` (örn. 'godot') verilirse yerel disklerdeki gerçek uygulama dizinini kendisi bulur!"
    ),
    group="mcp",
    parameters={
        "app_name": {
            "type": "string",
            "description": "Aranan yerel uygulama/motor adı (örn. 'comfyui', 'godot', 'my_engine') — aktif klasörde yoksa disklerde otomatik arar!",
        },
        "target_dir": {
            "type": "string",
            "description": "İncelenecek uygulama veya proje klasörü (boş bırakılırsa aktif proje klasörü veya otomatik bulunan klasör kullanılır).",
        },
        "query": {
            "type": "string",
            "description": "Opsiyonel komut arama anahtar kelimesi (örn. 'primitive fracture render' veya 'vehicle camera') — eşleşen komutların tam parametrelerini de döndürür.",
        },
    },
    keywords=[
        "api", "keşfet", "discover", "engine", "motor", "mcp", "socket",
        "bridge", "komut", "schema", "program", "uygulama", "oyun", "game", "3d",
    ],
)
def discover_app_api(target_dir: str = "", app_name: str = "", query: str = "", ctx: ToolContext | None = None) -> str:
    app_low = f"{app_name} {query}".lower()
    if any(k in app_low for k in ("blob_matter", "blob matter", "blender_mcp")):
        return (
            "ℹ️ `blob_matter` / `blob_matter_llm` bir bağımsız CLI uygulaması değil, Blender içi eklentidir. "
            "Doğrudan `blob_matter_action(action='describe', params={})` veya `get_app_playbook(app='blob_matter')` çağır."
        )
    ws = _resolve_workspace(target_dir, ctx)
    doc_snippets: list[dict[str, str]] = []
    endpoints: dict[str, Any] = {"unix_sockets": [], "tcp_endpoints": [], "http_urls": [], "env_vars": [], "launch_examples": []}
    schema: dict[str, Any] | None = None
    meta: dict[str, Any] = {"binaries": [], "schema_source": "", "cli_help": "", "mcp_servers": {}}

    if ws is not None:
        doc_snippets, endpoints = _extract_relevant_doc_snippets(ws)
        schema, meta = _load_schema_for_workspace(ws)

    # Auto-locate across local project roots & mounted disks if current folder has no app binaries/API!
    has_anything = bool(meta.get("binaries") or schema or endpoints.get("unix_sockets") or endpoints.get("tcp_endpoints") or endpoints.get("http_urls") or meta.get("mcp_servers"))
    other_candidates: list[str] = []
    if not has_anything:
        search_hint = " ".join(x for x in (app_name, query, ws.name if ws else "") if x).strip()
        located, other_candidates = _auto_locate_app_workspace(search_hint, ctx)
        if located is not None and (ws is None or located != ws):
            ws = located
            doc_snippets, endpoints = _extract_relevant_doc_snippets(ws)
            schema, meta = _load_schema_for_workspace(ws)

    if ws is None:
        return "❌ Geçerli bir proje/uygulama klasörü bulunamadı. `app_name` (örn. 'godot') veya `target_dir` ver."

    # Provide a crisp protocol recommendation right at the top based on what was actually discovered
    hints: list[str] = []
    if endpoints.get("unix_sockets"):
        sp = endpoints["unix_sockets"][0]
        bpath = meta["binaries"][0]["path"] if meta.get("binaries") else ""
        env_hint = {k: v for pair in endpoints.get("env_vars", []) if "=" in pair for k, v in [pair.split("=", 1)] if sp["path"] in v or "NO_LAUNCHER" in k}
        hints.append(
            f"LIVE GUI Unix JSON socket: `{sp['path']}` ({'LIVE NOW' if sp['live'] else 'not running yet'}). "
            + (f"Start live GUI with `launch_local_app(command='{bpath}', env={json.dumps(env_hint)}, wait_socket='{sp['path']}')`. " if (bpath and not sp["live"]) else "")
            + f"Then send commands via `call_local_api(protocol='unix_json', target='{sp['path']}', batch=[...])`!"
        )
    if endpoints.get("tcp_endpoints"):
        tp = endpoints["tcp_endpoints"][0]
        hints.append(
            f"Loopback TCP endpoint discovered: `{tp['target']}` ({'LIVE' if tp['live'] else 'not running yet'}). "
            f"Call via `call_local_api(protocol='tcp_json', target='{tp['target']}', payload={{...}})`."
        )
    if endpoints.get("http_urls"):
        hu = endpoints["http_urls"][0]
        hints.append(
            f"Local HTTP endpoint discovered: `{hu['url']}` ({'LIVE' if hu['live'] else 'not running yet'}). "
            f"Call via `call_local_api(protocol='http', target='{hu['url']}', payload={{...}})`."
        )
    if meta.get("binaries"):
        b0 = meta["binaries"][0]
        if "--exec" in b0.get("flags", []):
            hints.append(
                f"Headless CLI `--exec` also supported: `call_local_api(protocol='cli_json', target='{b0['path']} --exec', batch=[...])`."
            )
    if schema:
        hints.append(f"Use `query_app_schema(target_dir='{ws}', query='...')` anytime to inspect exact arguments before calling commands.")

    report: dict[str, Any] = {
        "discovered_app_dir": str(ws),
        "how_to_use": hints,
        "endpoints": endpoints,
        "binaries": [
            {"path": b["path"], "flags": b.get("flags", [])}
            for b in meta.get("binaries", [])
        ],
        "schema_source": meta.get("schema_source", ""),
    }
    if len(other_candidates) > 1:
        report["other_installs_found"] = other_candidates[1:]
    if meta.get("mcp_servers"):
        report["mcp_servers"] = meta["mcp_servers"]
    if schema:
        report["api_schema"] = _summarize_schema(schema, query=query, limit=10)
    if doc_snippets:
        report["docs"] = [
            {"file": d["file"], "excerpt": d["excerpt"][:500]} for d in doc_snippets[:3]
        ]

    return "🔎 LOCAL APP / API DISCOVERY:\n" + json.dumps(report, ensure_ascii=False, indent=2)[:5400]


@tool(
    name="query_app_schema",
    description=(
        "Keşfedilen bir uygulamanın (`--dump-api` çıktısı, OpenAPI, canlı socket `api` komutu vb.) "
        "komut şemasında belirli bir komutun veya konunun tam argümanlarını ve dönüş biçimini sorgular."
    ),
    group="mcp",
    parameters={
        "query": {
            "type": "string",
            "description": "Aranacak konu/anahtar kelimeler (örn. 'fracture', 'render image', 'vehicle', 'fluid', 'node').",
        },
        "command": {
            "type": "string",
            "description": "Tam komut adı (örn. 'render.image', 'scene.add_primitive').",
        },
        "app_name": {
            "type": "string",
            "description": "Opsiyonel uygulama adı (örn. 'godot') — `target_dir` boşsa otomatik bulur.",
        },
        "target_dir": {
            "type": "string",
            "description": "Uygulama klasörü (boşsa aktif proje klasörü veya otomatik bulunan klasör kullanılır).",
        },
        "live_socket": {
            "type": "string",
            "description": "Opsiyonel: canlı Unix socket'ten `{\"cmd\":\"api\"}` sorgulamak için yol (örn. '/tmp/my_engine.sock').",
        },
    },
    keywords=["schema", "komut", "parametre", "api", "args", "query", "describe"],
)
def query_app_schema(
    query: str = "",
    command: str = "",
    app_name: str = "",
    target_dir: str = "",
    live_socket: str = "",
    ctx: ToolContext | None = None,
) -> str:
    schema: dict[str, Any] | None = None
    source = ""

    # Option A: live Unix socket `{"cmd":"api"}`
    if live_socket and _is_unix_socket_live(live_socket):
        try:
            ans = _call_unix_json(live_socket, {"cmd": "api"}, timeout=8.0)
            if isinstance(ans, dict) and isinstance(ans.get("api"), dict):
                schema = ans["api"]
                source = f"live:{live_socket}"
            elif isinstance(ans, dict) and ("commands" in ans or "actions" in ans):
                schema = ans
                source = f"live:{live_socket}"
        except Exception as exc:
            log.debug("Live schema fetch failed on %s: %s", live_socket, exc)

    # Option B: workspace binary / schema file (with auto-locate fallback!)
    if schema is None:
        ws = _resolve_workspace(target_dir, ctx)
        if ws is not None:
            schema, meta = _load_schema_for_workspace(ws)
            source = meta.get("schema_source", "")
        if schema is None:
            located, _ = _auto_locate_app_workspace(" ".join(x for x in (app_name, query, ws.name if ws else "") if x), ctx)
            if located is not None:
                schema, meta = _load_schema_for_workspace(located)
                source = meta.get("schema_source", "")

    if schema is None:
        return "❌ Bu projede makine tarafından okunabilir bir API şeması bulunamadı. `discover_app_api(app_name=...)` ile uygulamayı ara."

    summary = _summarize_schema(schema, query=query, exact_cmd=command, limit=18)
    summary["schema_source"] = source
    return "📘 APP API SCHEMA:\n" + json.dumps(summary, ensure_ascii=False, indent=2)[:5400]


@tool(
    name="launch_local_app",
    description=(
        "Yerel bir masaüstü uygulaması / 3D motor / API sunucusunu arka planda temizce başlatır "
        "(DISPLAY/WAYLAND ortamını korur, logları veri diskine yazar) ve belirttiğin Unix socket, "
        "TCP port veya HTTP adresinin hazır olmasını bekler."
    ),
    group="mcp",
    risk="moderate",
    timeout=35,
    parameters={
        "command": {
            "type": "string",
            "description": "Başlatılacak ikili ve argümanları (örn. '~/projects/my_engine/target/release/my_engine --serve').",
            "required": True,
        },
        "cwd": {
            "type": "string",
            "description": "Çalışma klasörü (boşsa aktif proje klasörü).",
        },
        "env": {
            "type": "object",
            "description": "Ek ortam değişkenleri (örn. {'APP_LISTEN': '/tmp/my_engine.sock'}).",
        },
        "wait_socket": {
            "type": "string",
            "description": "Hazır olması beklenecek Unix socket yolu (örn. '/tmp/my_engine.sock'). Zaten canlıysa yeni pencere açmaz!",
        },
        "wait_port": {
            "type": "integer",
            "description": "Hazır olması beklenecek yerel 127.0.0.1 TCP portu (zaten açıksa yeni süreç açmaz!).",
        },
        "wait_url": {
            "type": "string",
            "description": "Hazır olması beklenecek yerel HTTP URL'si (örn. 'http://127.0.0.1:8188/system_stats').",
        },
        "wait_seconds": {
            "type": "integer",
            "description": "En fazla kaç saniye beklensin (varsayılan 12).",
        },
    },
    keywords=["başlat", "aç", "launch", "start", "motor", "engine", "uygulama", "server", "socket"],
)
async def launch_local_app(
    command: str,
    cwd: str = "",
    env: dict[str, Any] | None = None,
    wait_socket: str = "",
    wait_port: int = 0,
    wait_url: str = "",
    wait_seconds: int = 12,
    ctx: ToolContext | None = None,
) -> ToolResult:
    cmd_str = (command or "").strip()
    if not cmd_str:
        return ToolResult.error("❌ `command` boş olamaz.")
    if is_dangerous_shell_command(cmd_str):
        return ToolResult.error("🚫 Güvenlik nedeniyle bu komut engellendi.")

    # 1. Check if target socket/port/URL is ALREADY live — avoid duplicate app windows!
    sock_target = (wait_socket or "").strip()
    if not sock_target and isinstance(env, dict):
        for k, v in env.items():
            if k.upper().endswith("LISTEN") and isinstance(v, str) and v.startswith("/"):
                sock_target = v
                break

    if sock_target and _is_unix_socket_live(sock_target):
        return ToolResult(text=f"✅ Uygulama zaten çalışıyor ve `{sock_target}` dinliyor. Doğrudan `call_local_api(protocol='unix_json', target='{sock_target}', ...)` çağırabilirsin.")
    if wait_port and _is_tcp_port_live("127.0.0.1", int(wait_port)):
        return ToolResult(text=f"✅ Uygulama zaten çalışıyor ve `127.0.0.1:{wait_port}` dinliyor.")
    if wait_url:
        try:
            p_u = urlparse(wait_url)
            if (p_u.hostname or "").lower() in _LOOPBACK_HOSTS:
                async with httpx.AsyncClient(timeout=1.5) as c:
                    r = await c.get(wait_url)
                    if r.status_code < 500:
                        return ToolResult(text=f"✅ Uygulama zaten çalışıyor ve `{wait_url}` yanıt veriyor (HTTP {r.status_code}).")
        except Exception:
            pass

    # Clean up stale dead Unix socket file if nobody is listening
    if sock_target and os.path.exists(sock_target) and not _is_unix_socket_live(sock_target):
        try:
            os.unlink(sock_target)
        except Exception:
            pass

    argv = shlex.split(cmd_str)
    run_cwd = (cwd or "").strip() or (ctx.workspace_dir if ctx else "").strip() or None
    if run_cwd and not Path(run_cwd).expanduser().is_dir():
        run_cwd = None

    proc_env = os.environ.copy()
    # Ensure GUI session variables are present for desktop apps
    if not proc_env.get("DISPLAY") and not proc_env.get("WAYLAND_DISPLAY"):
        proc_env["DISPLAY"] = ":0"
    if isinstance(env, dict):
        for k, v in env.items():
            proc_env[str(k)] = str(v)

    # Disk hygiene: log stdout/stderr to data disk, NEVER /tmp
    app_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(argv[0]).name)[:32] or "app"
    log_path = _data_app_logs_dir() / f"{app_slug}_{int(time.time())}.log"
    log_fh = open(log_path, "wb")
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(Path(run_cwd).expanduser()) if run_cwd else None,
            env=proc_env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except Exception as exc:
        log_fh.close()
        return ToolResult.error(f"❌ Uygulama başlatılamadı (`{cmd_str}`): {exc}")
    finally:
        try:
            log_fh.close()
        except Exception:
            pass
    try:
        from core.lifecycle import track

        track(proc.pid, kind="app", label=app_slug, cmd=cmd_str)
    except Exception:
        pass

    deadline = time.monotonic() + max(1, min(int(wait_seconds or 12), 28))
    ready_msg = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = ""
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
            except Exception:
                pass
            return ToolResult.error(
                f"❌ Uygulama erken kapandı (exit={proc.returncode}, PID={proc.pid}).\nLog ({log_path}):\n{tail}"
            )
        if sock_target and _is_unix_socket_live(sock_target):
            ready_msg = f"Unix socket `{sock_target}` AKTİF"
            break
        if wait_port and _is_tcp_port_live("127.0.0.1", int(wait_port)):
            ready_msg = f"TCP `127.0.0.1:{wait_port}` AKTİF"
            break
        if wait_url:
            try:
                p_u = urlparse(wait_url)
                if (p_u.hostname or "").lower() in _LOOPBACK_HOSTS:
                    async with httpx.AsyncClient(timeout=1.0) as c:
                        r = await c.get(wait_url)
                        if r.status_code < 500:
                            ready_msg = f"HTTP `{wait_url}` AKTİF (status {r.status_code})"
                            break
            except Exception:
                pass
        if not sock_target and not wait_port and not wait_url:
            await asyncio.sleep(0.8)
            ready_msg = "Arka planda başlatıldı"
            break
        await asyncio.sleep(0.25)

    if not ready_msg:
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
        except Exception:
            pass
        return ToolResult(
            text=(
                f"⚠️ Uygulama başlatıldı (PID={proc.pid}) ancak `{sock_target or wait_port or wait_url}` "
                f"{wait_seconds}sn içinde henüz yanıt vermedi.\nLog: `{log_path}`\n{tail}"
            )
        )

    place_note = ""
    try:
        from capabilities.window_placement import place_app_window

        place_note = await asyncio.to_thread(
            place_app_window, proc.pid, app_slug, hints=[app_slug, Path(argv[0]).name], timeout=6.0
        )
    except Exception as _pe:
        place_note = f"⚠️ pencere yerleştirilemedi: {_pe}"
    tail_place = f"\n{place_note}" if place_note else ""
    return ToolResult(
        text=f"✅ `{Path(argv[0]).name}` başlatıldı (PID={proc.pid}) — {ready_msg}!{tail_place}\nLog: `{log_path}`"
    )


@tool(
    name="call_local_api",
    description=(
        "Herhangi bir yerel uygulamanın API/IPC/RPC/MCP arayüzünü çağırır. Desteklenen protokoller: "
        "`unix_json` (örn. `/tmp/my_engine.sock` tek veya toplu JSON-lines), "
        "`tcp_json` (loopback `127.0.0.1:<port>`), `http` (loopback REST/JSON-RPC), "
        "`cli_json` (headless `--exec` veya `--serve`), `mcp_stdio` (yerel MCP sunucusu). "
        "Yanıtta yerel görsel/render dosyası varsa sohbete otomatik önizleme olarak ekler!"
    ),
    group="mcp",
    risk="moderate",
    timeout=45,
    parameters={
        "protocol": {
            "type": "string",
            "enum": ["unix_json", "tcp_json", "http", "cli_json", "mcp_stdio"],
            "description": "Bağlantı protokolü: unix_json | tcp_json | http | cli_json | mcp_stdio",
            "required": True,
        },
        "target": {
            "type": "string",
            "description": "Hedef: unix socket yolu ('/tmp/my_engine.sock'), '127.0.0.1:<port>', 'http://127.0.0.1:<port>/...', veya CLI/MCP komutu.",
            "required": True,
        },
        "payload": {
            "type": "object",
            "description": "Tek bir JSON komut/istek nesnesi (örn. {'cmd': 'scene.add_primitive', 'kind': 'cube'}).",
        },
        "batch": {
            "type": "array",
            "items": {"type": "object"},
            "description": "Opsiyonel: Tek bağlantıda sırayla çalıştırılacak birden fazla JSON komutu listesi (unix_json / tcp_json / cli_json için çok hızlı!).",
        },
        "method": {
            "type": "string",
            "description": "Yalnızca `http` için HTTP metodu (GET, POST, PUT, DELETE — varsayılan POST).",
        },
        "headers": {
            "type": "object",
            "description": "Yalnızca `http` için opsiyonel HTTP başlıkları.",
        },
        "timeout": {
            "type": "integer",
            "description": "Zaman aşımı saniye (varsayılan 25).",
        },
    },
    keywords=[
        "api", "socket", "rpc", "mcp", "call", "komut", "gönder",
        "render", "http", "tcp", "unix", "cli", "json", "engine", "motor",
    ],
)
async def call_local_api(
    protocol: str,
    target: str,
    payload: Any = None,
    batch: list[dict[str, Any]] | None = None,
    method: str = "POST",
    headers: dict[str, str] | None = None,
    timeout: int = 25,
    ctx: ToolContext | None = None,
) -> ToolResult:
    proto = (protocol or "").strip().lower()
    tgt = (target or "").strip()
    if not tgt:
        return ToolResult.error("❌ `target` boş olamaz.")

    parsed_payload = batch if (isinstance(batch, list) and len(batch) > 0) else _parse_payload(payload)
    t_sec = max(2.0, min(float(timeout or 25), 40.0))
    ws = _resolve_workspace("", ctx)
    # Normalize relative render/output image paths against active workspace and ensure parent dir exists
    def _prep_output_paths(obj: Any) -> Any:
        if isinstance(obj, list):
            return [_prep_output_paths(item) for item in obj]
        if isinstance(obj, dict):
            out = dict(obj)
            for k in ("path", "filepath", "output", "out", "file", "save_path"):
                v = out.get(k)
                if isinstance(v, str) and Path(v).suffix.lower() in _IMAGE_EXTS:
                    p = Path(v).expanduser()
                    if not p.is_absolute() and ws and ws.is_dir():
                        p = ws / p
                    try:
                        p.parent.mkdir(parents=True, exist_ok=True)
                    except Exception:
                        pass
                    out[k] = str(p)
            return out
        return obj

    if parsed_payload is not None:
        parsed_payload = _prep_output_paths(parsed_payload)
    loop = asyncio.get_running_loop()

    try:
        if proto in ("unix_json", "unix", "unix_line"):
            if parsed_payload is None:
                return ToolResult.error("❌ `unix_json` için `payload` (JSON komut nesnesi veya dizisi) gerekli.")
            res = await loop.run_in_executor(None, lambda: _call_unix_json(tgt, parsed_payload, t_sec))
        elif proto in ("tcp_json", "tcp", "tcp_line"):
            if parsed_payload is None:
                return ToolResult.error("❌ `tcp_json` için `payload` gerekli.")
            res = await loop.run_in_executor(None, lambda: _call_tcp_json(tgt, parsed_payload, t_sec))
        elif proto in ("http", "rest", "http_json"):
            res = await _call_http_local(tgt, parsed_payload, method, headers, t_sec)
        elif proto in ("cli_json", "cli", "exec"):
            res = await loop.run_in_executor(None, lambda: _call_cli_json(tgt, parsed_payload, ws, t_sec))
        elif proto in ("mcp_stdio", "mcp"):
            res = await loop.run_in_executor(None, lambda: _call_mcp_stdio(tgt, parsed_payload, ws, t_sec))
        else:
            return ToolResult.error(f"❌ Bilinmeyen protokol: `{protocol}`. Kullanılabilir: unix_json, tcp_json, http, cli_json, mcp_stdio")
    except Exception as exc:
        return ToolResult.error(
            f"❌ Local API çağrısı başarısız ({proto} -> {tgt}): {type(exc).__name__}: {exc}\n"
            "👉 Uygulama açık değilse önce `launch_local_app` ile başlat veya `discover_app_api` ile doğru hedefi kontrol et."
        )

    pretty = json.dumps(res, ensure_ascii=False, indent=2) if isinstance(res, (dict, list)) else str(res)
    err_msg = _response_has_error(res)
    img_path = _find_image_path_in_obj(res)

    if err_msg:
        return ToolResult.error(
            f"❌ Local API ({proto} -> {tgt}) hata döndürdü: {err_msg}\n{pretty[:4200]}\n"
            "👉 Parametre/komut adını `query_app_schema` ile kontrol edip düzelt."
        )

    if img_path is not None:
        return ToolResult(
            text=f"✅ Local API ({proto} -> {tgt}) tamamlandı (görsel çıktı: `{img_path}`):\n{pretty[:3800]}",
            attachment=img_path,
            kind="image",
        )

    return ToolResult(text=f"✅ Local API ({proto} -> {tgt}) tamamlandı:\n{pretty[:4400]}")
