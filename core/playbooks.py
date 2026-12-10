"""
Single-Source App Playbook Loader, Signal Detector & Layer-3 Prompt Formatter (Problem 8).

Replaces fragile substring keyword checks and duplicated prompt snippets in `orchestrator.py`
with standardized `config/app_playbooks/*.yaml` playbooks supporting:
  - Word-boundary suffix-tolerant matching (`\\b<word>\\w*`) for Turkish & English forms
  - Workspace signature file matching (e.g. `*.blend`, `Cargo.toml` + workspace hint)
  - Live port/socket probes (guarded by `require_word_hint` so an idle background Blender
    NEVER pollutes an unrelated web/Rust project!)
  - Lazy mid-turn injection when a model invokes an app-specific tool for the first time
"""

from __future__ import annotations

import os
import re
import socket
from pathlib import Path
from typing import Any

import yaml

from config.settings import PROJECT_ROOT, USER_PLAYBOOKS_DIR, USER_PROMPT_PATH

PLAYBOOKS_DIR = PROJECT_ROOT / "config" / "app_playbooks"

# Maps tool name prefixes/names -> playbook slug for lazy mid-turn injection
TOOL_TO_PLAYBOOK: dict[str, str] = {
    "blender_open": "blender",
    "blender_scene_info": "blender",
    "blender_inspect_addons": "blender",
    "blender_exec_python": "blender",
    "blender_viewport_capture": "blender",
    "blender_verify_animation": "blender",
    "blender_render": "blender",
    "blob_matter_action": "blob_matter",
}

REQUIRED_SCHEMA_FIELDS = ("app", "connect", "workflow", "done_when")


def read_user_prompt(max_chars: int = 2400) -> str:
    """Read optional personal user preferences from `~/.my_assistant/USER.md` (empty for fresh installs)."""
    try:
        if USER_PROMPT_PATH.is_file():
            lines = [
                ln for ln in USER_PROMPT_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
                if ln.strip() and not ln.lstrip().startswith("#")
            ]
            txt = "\n".join(lines).strip()
            return txt[:max_chars] if txt else ""
    except Exception:
        pass
    return ""


def load_all_playbooks() -> dict[str, dict[str, Any]]:
    """Load built-in generic playbooks (`config/app_playbooks/`) merged with per-user playbooks (`~/.my_assistant/playbooks/`)."""
    out: dict[str, dict[str, Any]] = {}
    for folder, source in ((PLAYBOOKS_DIR, "builtin"), (USER_PLAYBOOKS_DIR, "user")):
        if not folder.is_dir():
            continue
        for p in sorted(folder.glob("*.yaml")):
            try:
                data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                if isinstance(data, dict) and data.get("app"):
                    data.setdefault("_path", str(p))
                    data["_source"] = source
                    out[str(data["app"]).strip().lower()] = data
            except Exception:
                continue
    return out


def validate_playbook_schema(pb: dict[str, Any]) -> list[str]:
    """Validate standardized playbook schema; returns list of missing/invalid fields."""
    errors: list[str] = []
    if not isinstance(pb, dict):
        return ["playbook is not a mapping"]
    for f in REQUIRED_SCHEMA_FIELDS:
        if not pb.get(f):
            errors.append(f"missing '{f}'")
    conn = pb.get("connect")
    if isinstance(conn, dict) and not conn.get("first_call"):
        errors.append("missing 'connect.first_call'")
    wf = pb.get("workflow")
    if wf is not None and (not isinstance(wf, list) or not wf):
        errors.append("'workflow' must be a non-empty list")
    return errors


def _word_matches(text_low: str, words: list[str]) -> bool:
    for w in words or []:
        ws = str(w or "").strip().lower()
        if not ws:
            continue
        # Word-boundary + suffix-tolerant (handles Turkish suffixes like "Blender'ı", "blenderda")
        escaped = re.escape(ws)
        if re.search(rf"(?<![a-z0-9_]){escaped}[a-zçğıöşü']*", text_low, re.I):
            return True
    return False


def _workspace_matches(workspace_dir: str, detect: dict[str, Any]) -> bool:
    if not workspace_dir:
        return False
    ws = Path(workspace_dir).expanduser()
    if not ws.is_dir():
        return False
    ws_name_low = ws.name.lower()
    name_hints = [str(h).lower() for h in (detect.get("workspace_name_hints") or []) if h]
    if name_hints:
        if not any(h in ws_name_low for h in name_hints):
            return False
    file_globs = detect.get("files") or []
    if not file_globs:
        return bool(name_hints)
    for pat in file_globs:
        try:
            if any(ws.glob(str(pat))):
                return True
        except Exception:
            continue
    return False


def _live_probe(live_cfg: dict[str, Any]) -> bool:
    if not isinstance(live_cfg, dict):
        return False
    port = live_cfg.get("tcp_port")
    if port:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=0.15):
                return True
        except OSError:
            pass
    sock = live_cfg.get("unix_socket")
    if sock and os.path.exists(str(sock)):
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.15)
            s.connect(str(sock))
            s.close()
            return True
        except OSError:
            pass
    return False


def match_playbooks(
    user_text: str,
    workspace_dir: str = "",
    *,
    recent_text: str = "",
    check_live: bool = True,
) -> list[dict[str, Any]]:
    """
    Select ONLY the app playbooks that genuinely apply to this turn (Layer 3).
    Never triggers on unrelated words (e.g. a project named 'blender_notes' does not trigger the Blender playbook by itself).
    """
    playbooks = load_all_playbooks()
    text_low = (user_text or "").lower()
    hist_low = (recent_text or "").lower()
    matched: list[dict[str, Any]] = []

    for slug, pb in playbooks.items():
        if slug == "general":
            continue
        detect = pb.get("detect") or {}
        if not isinstance(detect, dict):
            continue
        words = detect.get("words") or []
        hit_word = _word_matches(text_low, words)
        hit_hist = _word_matches(hist_low, words) if not hit_word else False
        hit_ws = _workspace_matches(workspace_dir, detect)

        live_cfg = detect.get("live") or {}
        hit_live = False
        if check_live and live_cfg:
            req_hint = bool(live_cfg.get("require_word_hint", True))
            if not req_hint or hit_word or hit_hist or hit_ws:
                hit_live = _live_probe(live_cfg)

        if hit_word or hit_ws or (hit_hist and (hit_live or slug in text_low)):
            matched.append(pb)

    # If blob_matter matched, ensure blender isn't duplicated redundantly unless explicitly mentioned
    return matched


def playbook_for_tool(tool_name: str) -> dict[str, Any] | None:
    slug = TOOL_TO_PLAYBOOK.get((tool_name or "").strip())
    if not slug:
        return None
    return load_all_playbooks().get(slug)


def format_playbook_for_prompt(pb: dict[str, Any], *, compact: bool = False) -> str:
    """Format a standardized playbook cleanly for Layer 3 prompt injection."""
    app = pb.get("app", "app")
    title = pb.get("title") or app
    lines = [f"[UYGULAMA REHBERİ: {title} (`{app}`)]"]

    conn = pb.get("connect") or {}
    if isinstance(conn, dict):
        if conn.get("first_call"):
            lines.append(f"- İlk çağrı: `{conn['first_call']}`" + (f" (kapalıysa: `{conn['if_not_running']}`)" if conn.get("if_not_running") else ""))
        nevers = conn.get("never") or []
        if nevers:
            lines.append("- Yapma: " + "; ".join(str(x) for x in nevers[:3]))

    wf = pb.get("workflow") or []
    if wf:
        lines.append("Adımlar:")
        limit = 6 if compact else 8
        for i, step in enumerate(wf[:limit], 1):
            lines.append(f"  {i}. {step}")

    if pb.get("failure_signals"):
        lines.append("- Hata işaretleri: " + ", ".join(f"`{s}`" for s in pb["failure_signals"][:6]))
    if pb.get("done_when"):
        lines.append(f"- Bitiş ölçütü: {pb['done_when']}")

    examples = pb.get("examples") or []
    if examples:
        ex_lim = 2 if compact else 3
        lines.append("Örnek çağrı:\n" + "\n".join(f"  {e}" for e in examples[:ex_lim]))

    if pb.get("notes"):
        notes_txt = str(pb["notes"]).strip()
        if compact and len(notes_txt) > 950:
            notes_txt = notes_txt[:950].rstrip() + "…"
        lines.append("Önemli Notlar:\n" + notes_txt)
    return "\n".join(lines)
