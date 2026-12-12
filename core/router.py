"""
Blob Assistant — Command Parser & Focused Skill/Tool Router.

Handles instant switching between the strictly isolated personas (`/ass`, `/age`, private ones),
quick contact controls (`/on`, `/off`, `/draft`), and smart tool subsetting for local LLMs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from capabilities.registry import ToolSpec, registry
from core.personas import PersonaManager


@dataclass
class ParsedCommand:
    kind: str  # switch_persona | contact_mode | voice | status | reset | contacts
    args: dict[str, Any]
    remainder: str = ""


def parse_command(text: str, personas: PersonaManager) -> ParsedCommand | None:
    raw = (text or "").strip()
    if not raw or raw[0] not in "/@":
        return None
    body = raw[1:].strip()
    if not body:
        return None
    parts = body.split(None, 1)
    cmd = parts[0].lower().lstrip("/")
    rest = parts[1].strip() if len(parts) > 1 else ""

    # 1. Persona switching: /ass, /age, any private persona command (and aliases)
    pid = personas.resolve_id(cmd)
    if pid:
        return ParsedCommand(kind="switch_persona", args={"persona_id": pid}, remainder=rest)

    # 2. Quick contact reply controls: /on Kaya [120], /off Kaya, /draft Kaya
    if cmd in ("on", "auto", "off", "draft", "taslak"):
        mode_map = {"on": "auto", "auto": "auto", "off": "off", "draft": "draft", "taslak": "draft"}
        mode = mode_map[cmd]
        if rest:
            m = re.match(r"^(.+?)(?:\s+(\d+))?$", rest)
            if m:
                name = m.group(1).strip()
                dur = int(m.group(2)) if m.group(2) else None
                return ParsedCommand(
                    kind="contact_mode",
                    args={"name": name, "mode": mode, "duration_minutes": dur},
                )

    if cmd in ("contacts", "kisiler", "kişiler"):
        return ParsedCommand(kind="contacts", args={})

    if cmd in ("voice", "ses", "sesli"):
        return ParsedCommand(kind="voice", args={}, remainder=rest)

    if cmd in ("status", "durum", "mod", "mode"):
        return ParsedCommand(kind="status", args={})

    if cmd in ("reset", "sifirla", "sıfırla", "clear"):
        return ParsedCommand(kind="reset", args={})

    return None


def _usable(specs: list[ToolSpec]) -> list[ToolSpec]:
    """Leave out tools whose optional component is not installed (e.g. browser tools without Playwright)."""
    from core.components import available

    if any(s.group == "browser" for s in specs) and not available("browser"):
        specs = [s for s in specs if s.group != "browser"]
    return specs


def select_tools_for_turn(
    allowed_groups: list[str],
    user_text: str,
    recent_text: str = "",
    max_tools: int = 18,
    workspace_dir: str = "",
    is_remote: bool = False,
) -> list[dict[str, Any]]:
    """
    Focused task-aware tool router (Problem 8):
      - Remote frontier API models (Anthropic Claude, Gemini, OpenAI, DeepSeek, xAI, OpenRouter, etc.)
        have 128K-200K+ context windows and receive ALL enabled persona tools so core capabilities
        (`read_file`, `write_file`, `patch_file`, `search_files`, `web_search`, `request_secret_input`, etc.)
        are NEVER hidden from them!
      - Local Ollama models (8K-32K) keep a lean, high-signal subset (up to `max_tools`, ~16-18 tools)
        driven by standardized `config/app_playbooks/*.yaml` signals + word-boundary matching so an
        unrelated word or an idle background app never pollutes a web/code turn.
    """
    if not allowed_groups:
        return []
    specs: list[ToolSpec] = _usable(registry.list_tools(allowed_groups))
    if is_remote:
        # A frontier model does not need a frontier advisor
        return [s.to_ollama_schema() for s in specs if s.name != "ask_advisor"]
    if len(specs) <= max_tools:
        return [s.to_ollama_schema() for s in specs]

    low = (user_text or "").lower()
    hist_low = (recent_text or "").lower()
    combined = f"{low} {hist_low}"

    # Use single-source playbook signals (word-boundary + workspace signature files, zero false triggers!)
    matched_slugs: set[str] = set()
    try:
        from core.playbooks import match_playbooks

        matched_slugs = {
            str(pb.get("app") or "").lower()
            for pb in match_playbooks(user_text, workspace_dir=workspace_dir, recent_text=recent_text, check_live=True)
        }
    except Exception:
        pass

    workspace_has_app_api = False
    if workspace_dir and "mcp" in allowed_groups:
        try:
            from capabilities.app_discovery import quick_workspace_api_hint

            workspace_has_app_api = bool(quick_workspace_api_hint(workspace_dir))
        except Exception:
            workspace_has_app_api = False

    def _wb(words: tuple[str, ...]) -> bool:
        return any(re.search(rf"(?<![a-z0-9_]){re.escape(w)}[a-zçğıöşü']*", combined, re.I) for w in words)

    wants_blender = ("blender" in matched_slugs) or ("blob_matter" in matched_slugs) or _wb(
        ("blender", "blob_matter", "blob matter", "fracture", "bpy", "9876", "viewport")
    )
    wants_browser = _wb(
        (
            "site", "sayfa", "html", "css", "web", "browser", "brwoser", "tarayıcı", "tarayici",
            "http", "url", "tıkla", "tikla", "google", "ui", "frontend",
            "react", "javascript", "sekme", "tab", "haber", "news", "araştır", "arastir", "webgl",
        )
    )
    wants_app_api = bool(matched_slugs - {"blender", "blob_matter", "general"}) or workspace_has_app_api or _wb(
        ("game engine", "oyun motoru", "socket", "bridge", "engine", "motor", "mcp", "rpc", "discover", "schema")
    )
    wants_desktop = _wb(
        ("ekran", "masaüstü", "masaustu", "pencere", "window", "uygulama aç", "desktop", "ses kıs", "ses aç", "pano", "clipboard", "screenshot")
    )
    wants_image = _wb(
        ("comfy", "görsel üret", "gorsel uret", "resim üret", "resim uret", "resim çiz", "resim ciz", "generate image", "edit image")
    )
    wants_web_search = _wb(
        ("araştır", "arastir", "internette", "haber", "news", "güncel", "guncel", "fiyat", "hava durumu", "search", "web", "son dakika")
    )
    wants_secret = _wb(
        ("şifre", "sifre", "password", "passwd", "api key", "apikey", "token", "secret", "sudo", "anahtar", "login", "auth")
    )
    wants_agents = _wb(
        (
            "agent message", "other agent", "other chat", "diğer ajan", "diger ajan", "öteki ajan", "diğer sohbet",
            "diger sohbet", "öbür sohbet", "ajana sor", "ajana yaz", "ajana mesaj", "ajana haber", "send_agent_message",
            "message from another agent",
        )
    )
    wants_subagent = _wb(
        ("alt ajan", "subagent", "sub-agent", "paralel", "parallel", "ajan aç", "ajan ac", "ajanlar", "ekip", "delegate", "delegasyon")
    )
    wants_schedule = _wb(
        (
            "schedule", "zamanla", "zamanlay", "timer", "cron", "hatırlat", "hatirlat", "remind",
            "periyodik", "düzenli", "duzenli", "tekrar", "döngü", "dongu",
            "her gün", "her gun", "her sabah", "her akşam", "her aksam", "her saat", "her dakika", "her saniye", "every",
        )
    ) or bool(
        re.search(
            r"\b(?:her\s+\d+\s*(?:sn|saniye|dk|dakika|saat|gün|gun|s|m|h|d)|"
            r"every\s+\d+\s*(?:s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days))\b",
            combined,
            re.I,
        )
    )

    # Lean core tools for local Ollama models (fits cleanly inside 8k-32k context alongside domain tools!)
    essential_local = {
        "list_dir", "read_file", "write_file", "append_file", "patch_file",
        "grep_code", "glob_files", "run_shell", "verify_code", "manage_tasks",
        "get_app_playbook", "discover_app_api", "web_search", "request_secret_input",
        "ask_user", "wait_for_condition", "prune_context", "load_tools",
    }
    try:
        from capabilities.advisor_tools import advisor_available

        if advisor_available("ollama"):
            essential_local.add("ask_advisor")
    except Exception:
        pass
    secondary_code = {"multi_edit_file", "get_file_outline", "file_ops", "git_tool", "git_write", "process_manager", "render_ui_widget"}

    scored: list[tuple[int, ToolSpec]] = []
    for s in specs:
        if s.name == "ask_advisor" and "ask_advisor" not in essential_local:
            continue
        score = 0
        if s.name in ("list_project_agents", "send_agent_message"):
            score += 48 if wants_agents else 0
        elif s.name in ("spawn_subagent", "spawn_subagents_parallel"):
            score += 52 if wants_subagent else 16
        elif s.name == "request_secret_input":
            score += 42 if wants_secret else 26
        elif s.name in essential_local:
            score += 38
        elif s.name in secondary_code:
            score += 24
        elif s.group in ("files", "shell"):
            score += 14
        elif s.group == "browser":
            score += 34 if wants_browser else 0
        elif s.name == "ask_advisor":
            score += 0
        elif s.group == "blender":
            score += 46 if wants_blender else 0
        elif s.group == "mcp":
            score += 36 if wants_app_api else 0
        elif s.group == "desktop" or s.group == "gui_vision":
            score += 28 if wants_desktop else 0
        elif s.group == "image":
            score += 28 if wants_image else 0
        elif s.group == "web":
            score += 30 if wants_web_search else 0
        elif s.name in ("schedule_task", "schedule_contact_message"):
            score += 50 if wants_schedule else 12
        elif s.group == "contacts":
            score += 12
        elif s.group == "memory":
            score += 10

        for kw in s.keywords:
            if kw in low:
                score += 8
            elif hist_low and kw in hist_low:
                score += 3
        if s.name.replace("_", " ") in low:
            score += 18
        scored.append((score, s))

    eff_cap = max_tools + (4 if (wants_blender or wants_browser) and wants_subagent else (2 if wants_blender or wants_subagent else 0))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    chosen = [s for sc, s in scored[:eff_cap] if sc > 0]
    if not chosen:
        chosen = [s for _, s in scored[:eff_cap]]
    return [s.to_ollama_schema() for s in chosen]


def select_freehand_tools(
    allowed_groups: list[str],
    user_text: str,
    recent_text: str = "",
    workspace_dir: str = "",
) -> list[dict[str, Any]]:
    """
    FreeHand-inspired lean toolset (Microsoft FreeHand arXiv:2612.02442):
    Instead of dumping 50+ specialized tool schemas into every frontier turn, expose a crisp
    high-leverage core (`run_shell`, file editing, search, git, interactive `ask_user`, reactive
    `wait_for_condition`, `prune_context`, `discover_app_api`, `get_app_playbook`, subagents,
    web/browser) PLUS any tools explicitly declared by matched app playbooks for this turn!
    """
    if not allowed_groups:
        return []
    specs: list[ToolSpec] = _usable(registry.list_tools(allowed_groups))

    core_freehand = {
        "run_shell",
        "read_file",
        "write_file",
        "append_file",
        "patch_file",
        "multi_edit_file",
        "list_dir",
        "grep_code",
        "glob_files",
        "get_file_outline",
        "git_tool",
        "git_write",
        "process_manager",
        "verify_code",
        "ask_user",
        "wait_for_condition",
        "prune_context",
        "request_secret_input",
        "manage_tasks",
        "schedule_task",
        "render_ui_widget",
        "spawn_subagent",
        "spawn_subagents_parallel",
        "web_search",
        "fetch_url",
        "discover_app_api",
        "get_app_playbook",
        "save_app_playbook",
        "query_app_schema",
        "call_app_api",
        "load_tools",
    }

    # Dynamically pull in tools for any playbook matched by this turn or workspace (zero hardcoded app names!)
    extra_tools: set[str] = set()
    matched_slugs: set[str] = set()
    try:
        from core.playbooks import TOOL_TO_PLAYBOOK, match_playbooks

        for pb in match_playbooks(user_text, workspace_dir=workspace_dir, recent_text=recent_text, check_live=True):
            slug = str(pb.get("app") or "").lower()
            if slug:
                matched_slugs.add(slug)
            for tn in pb.get("tools") or []:
                extra_tools.add(str(tn))
            for tn, pslug in TOOL_TO_PLAYBOOK.items():
                if pslug == slug:
                    extra_tools.add(tn)
    except Exception:
        pass

    combined = f"{(user_text or '').lower()} {(recent_text or '').lower()}"
    include_blender = bool(matched_slugs & {"blender", "blob_matter"}) or any(
        k in combined for k in ("blender", "bpy", "blob matter", "blob_matter", "fracture", "9876", "viewport")
    )
    include_browser = any(
        k in combined
        for k in ("browser", "tarayıcı", "tarayici", "http://", "https://", "localhost", "site", "web", "ui", "sayfa", "html", "ekran görüntüsü", "screenshot")
    )
    include_desktop = any(
        k in combined
        for k in ("pencere", "window", "masaüstü", "masaustu", "uygulama", "launch", "desktop", "ekran")
    )
    include_image = any(
        k in combined
        for k in ("comfy", "görsel üret", "gorsel uret", "resim üret", "resim çiz", "generate image", "edit image")
    )

    chosen: list[ToolSpec] = []
    for s in specs:
        if s.name in core_freehand or s.name in extra_tools:
            chosen.append(s)
        elif include_blender and s.group == "blender":
            chosen.append(s)
        elif include_browser and s.group == "browser":
            chosen.append(s)
        elif include_desktop and s.group in ("desktop", "gui_vision"):
            chosen.append(s)
        elif include_image and s.group == "image":
            chosen.append(s)
        elif s.group == "contacts":
            chosen.append(s)

    return [s.to_ollama_schema() for s in chosen]
