"""
Blob Assistant — Hermetically Isolated Agentic Orchestrator.

Key guarantees:
  1. STRICT 4-PERSONA ISOLATION:
     - every persona (`/ass`, `/age`, and any private personas) lives in its own `persona:<id>` partition
     - Every prompt, recent history, and memory query is strictly locked to `persona:<id>`.
     - personas without tool groups get ZERO tools; owner profile / contacts only where allowed.
  2. EXTERNAL CONTACT ISOLATION:
     - Replying to a Signal/WhatsApp/Telegram contact ONLY reads `contact:<id>` messages,
       that contact's dossier, and the owner's learned style for THAT contact.
  3. MULTI-STEP TOOL LOOP + INTERACTIVE RISK APPROVAL GATE:
     - Dangerous shell commands pause and emit an `approval_required` event to WebApp/Telegram.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

from capabilities.registry import ToolContext, registry, tool_requires_approval
from capabilities.system_tools import is_dangerous_shell_command
from config.settings import PROJECT_ROOT, settings
from core.bus import EventBus
from core.llm.factory import LLMFactory
from core.llm.model_profiles import context_window_for, is_local_backend, tool_output_budget_chars
from core.llm.ollama import estimate_messages_tokens, estimate_text_tokens
from core.models import PersonaConfig, ToolResult
from core.personas import PersonaManager
from core.router import select_freehand_tools, select_tools_for_turn
from core.vram import VRAMOrchestrator
from memory.db import MemoryDB
from voice.language import build_language_directive, detect_language

log = logging.getLogger("my_assistant.orchestrator")


def resolve_effective_harness(harness_mode: str | None, backend_name: str | None) -> str:
    """
    Resolve the effective agent harness strategy:
      - 'freehand' : Minimalist ~200-word descriptive prompt + lean core tools + live [METER]
                     (inspired by Microsoft FreeHand arXiv:2612.02442 — best on frontier remote models).
      - 'guided'   : Structured step-by-step prompt + focused task-aware tools + auto-recovery
                     (best on local Ollama models like gemma4:26b / qwen3.8:27b).
      - 'auto'     : Automatically selects 'freehand' for remote frontier APIs and 'guided' for local Ollama.
    """
    hm = (harness_mode or "auto").strip().lower()
    if hm in ("freehand", "guided"):
        return hm
    bk = (backend_name or "ollama").strip().lower()
    return "freehand" if bk != "ollama" else "guided"


def _clean_reply(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<\s*think\s*>.*?<\s*/\s*think\s*>", "", text, flags=re.I | re.S)
    cleaned = re.sub(r"<\|?tool_(?:call|response)\|?>", "", cleaned)
    return cleaned.strip()


def _notice(text: str) -> dict[str, Any]:
    """
    Runtime harness notice sent as a user-role message.
    Using `system` mid-conversation breaks prompt caching (Anthropic hoists every system message into
    the top-level system prompt) and many local chat templates render late system messages poorly.
    """
    return {"role": "user", "content": f"[SYSTEM NOTICE] {text}"}


def _fit_tool_output(text: str, cap: int) -> str:
    """Trim a tool result to `cap` chars keeping head + tail with an explicit marker — never a silent cut."""
    if not text or len(text) <= cap:
        return text
    head = int(cap * 0.7)
    tail = max(0, cap - head - 220)
    omitted = len(text) - head - tail
    return (
        text[:head]
        + f"\n\n[... OUTPUT TRIMMED: {omitted} of {len(text)} characters omitted from the middle. "
        "Re-run with a narrower range or filter (read_file start_line/end_line, grep, head/tail) to see that part ...]\n\n"
        + (text[-tail:] if tail else "")
    )


_PRUNED_MARK = "[pruned to save context"


def _prune_inflight_messages(
    messages: list[dict[str, Any]],
    budget_tokens: int,
    *,
    keep_recent_tool_results: int = 4,
    force: bool = False,
) -> int:
    """
    Keep the in-turn message list under `budget_tokens` by replacing OLD tool results, old screenshots
    and old bulky tool-call arguments with short stubs. The system prompt, the user request and the most
    recent tool results are never touched. Returns how many items were pruned.
    """
    if not force and estimate_messages_tokens(messages) <= budget_tokens:
        return 0

    # Hysteresis target: reclaim ~28% headroom in one batch so local KV prefix caches
    # (llama.cpp / Ollama) stay warm across the next ~10-15 tool steps instead of being
    # invalidated on every single step by 1-item trimming.
    target_tokens = min(budget_tokens, max(2048, int(budget_tokens * 0.72)))

    def _ok() -> bool:
        return (not force) and estimate_messages_tokens(messages) <= target_tokens

    pruned = 0
    tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    protected = set(tool_idx[-keep_recent_tool_results:]) if keep_recent_tool_results > 0 else set()

    # 1. Older images (each costs ~800+ tokens); keep only the newest one
    img_idx = [i for i, m in enumerate(messages) if m.get("images")]
    for i in img_idx[:-1]:
        m = messages[i]
        n = len(m.get("images") or [])
        m.pop("images", None)
        m["content"] = f"{m.get('content') or ''}\n[{n} older image(s) removed to save context]"
        pruned += 1
        if _ok():
            return pruned

    # 2. Older tool results, oldest first
    for i in tool_idx:
        if i in protected:
            continue
        m = messages[i]
        c = str(m.get("content") or "")
        if c.startswith(_PRUNED_MARK) or len(c) < 400:
            continue
        first = c[:240].replace("\n", " ")
        m["content"] = (
            f"{_PRUNED_MARK}: {m.get('name') or 'tool'} output, {len(c)} chars] {first} … "
            "(call the tool again if you need the full output)"
        )
        pruned += 1
        if _ok():
            return pruned

    # 3. Bulky arguments of older tool calls (e.g. long code strings already executed)
    for i, m in enumerate(messages):
        if m.get("role") != "assistant" or not m.get("tool_calls") or i >= len(messages) - 6:
            continue
        for tc in m["tool_calls"]:
            args = (tc.get("function") or {}).get("arguments")
            if isinstance(args, dict):
                for k, v in list(args.items()):
                    if isinstance(v, str) and len(v) > 600:
                        args[k] = v[:200] + f"...[{len(v)} chars pruned]"
                        pruned += 1
        if _ok():
            return pruned
    return pruned


_DEFERRED_NARRATION_RE = re.compile(
    r"(?:"
    r"lütfen bekle|bir saniye|hemen kontrol ediyorum|hemen bakıyorum|hemen deniyorum|hemen yapıyorum|"
    r"şu an .{0,60}(?:tarıyorum|kontrol ediyorum|gönderiyorum|çalıştırıyorum|inceliyorum|sorguluyorum|hazırlıyorum)|"
    r"şu adımları izliyorum|işlem adımları|doğrudan kaynağa bakarak ilerleyeceğim|sorgulayacağım|çalıştıracağım|kontrol edeceğim|"
    r"(?:şimdi|hemen)\s+.{0,55}(?:bölüyorum|parçalıyorum|oluşturuyorum|ekliyorum|kaldırıyorum|siliyorum|taşıyorum|başlatıyorum|temizliyorum|hazırlıyorum|aktif ediyorum|hazır hale getiriyorum|uyguluyorum|düzenliyorum|kaydediyorum|render ediyorum|yazıyorum|yazacağım|yapacağım|oluşturacağım|düzelteceğim|güncelleyeceğim|ekleyeceğim|kuracağım)|"
    r"please wait|checking now|let me check|running now|sending .{0,30} to blender|i will now (?:write|create|build|update|fix)"
    r")",
    re.I,
)

_FAKE_COMPLETION_RE = re.compile(
    r"(?:"
    r"ekranını kontrol et|seni bekliyor|hazır durumda|göreceksin|başarıyla (?:tamamlandı|tamamladım|kurdum|parçaladım|oluşturdum|böldüm)|"
    r"(?:parçalanmış|bölünmüş) (?:halde|olarak)\s+(?:hazır|bekliyor)|"
    r"successfully created|completed successfully"
    r")",
    re.I,
)

# Explicit "just answer / don't run code or tools" requests from the user
_EXPLICIT_NO_EXEC_RE = re.compile(
    r"(?:"
    r"kod\s+yazma|bir\s*şey\s+yapma|bi\s*şey\s+yapma|hiçbir\s*şey\s+yapma|çalıştırma|calistirma|dokunma|"
    r"sadece\s+(?:cevap|cevpa|açıkla|acikla|anlat|konuş|konus|söyle|soyle)|"
    r"(?:cevap|cevpa)\s+ver\s+bana|don'?t\s+(?:run|execute|write\s+code)|just\s+(?:answer|explain)"
    r")",
    re.I,
)

# Pure conversational observations, critiques, or questions — NEVER hijack with auto_trigger!
_CONVERSATIONAL_USER_RE = re.compile(
    r"(?:"
    r"sanırım|sanirim|galiba|herhalde|demek\s*ki|bence|anladım|anladim|"
    r"\b(?:neden|niye|niçin|nicin|ne\s+oldu|oldu\s*mu|çalışıyor\s*mu|calisiyor\s*mu|var\s*mı|var\s*mi|yok\s*mu|ne\s+diyorsun|nasıl\s+çalışıyor|nasil\s+calisiyor)\b|"
    r"\byok\s*[.?!]?$|\bvar\s*[.?!]?$"
    r")",
    re.I,
)


def _is_explicit_no_exec(user_text: str) -> bool:
    return bool(user_text and _EXPLICIT_NO_EXEC_RE.search(user_text))


def _is_non_action_user_turn(user_text: str) -> bool:
    if not user_text:
        return False
    txt = user_text.strip()
    if _EXPLICIT_NO_EXEC_RE.search(txt):
        return True
    if txt.endswith("?"):
        return True
    if _CONVERSATIONAL_USER_RE.search(txt):
        return True
    return False


_CLARIFICATION_REPLY_RE = re.compile(
    r"(?:"
    r"detay verebilir misin|söyler misin|belirtirsen|lütfen bana|hangisini|hangi işlemi|neyi düzeltmem|"
    r"could you clarify|please specify|which one|what would you like"
    r")",
    re.I,
)


def _looks_like_stalled_narration(
    text: str,
    tool_names: set[str],
    called_any_tool: bool,
    *,
    persona_id: str = "age",
    user_text: str = "",
    only_readonly_tools: bool = False,
) -> bool:
    """
    Detect when a local LLM narrates or roleplays executing a PC/Blender action WITHOUT calling a real tool
    (e.g. "küreyi 1000 parçaya bölüyorum... Blender ekranını kontrol et, seni bekliyor!" with tool_calls=0,
    OR calls read_file and then promises "Şimdi gerçekten çalışan bir sürüm yazacağım..." without calling write_file!).
    NEVER triggers on conversational questions, clarification questions, observations, or explicit "kod yazma / cevap ver" turns!
    """
    if not text or not tool_names:
        return False
    # Never hijack conversational turns, critiques, questions, or "kod yazma / cevap ver" messages!
    if _is_non_action_user_turn(user_text):
        return False
    # Never block genuine clarification questions asked by the assistant!
    if _CLARIFICATION_REPLY_RE.search(text) or text.strip().endswith("?"):
        return False
    low = text.lower()
    # 1. Direct fake Blender code block without calling any tool
    if not called_any_tool and "blender_exec_python" in tool_names and "import bpy" in text and "```" in text:
        return True
    # 2. Present-continuous or future-promise deferred execution ("şimdi bölüyorum", "şimdi ... yazacağım")
    has_deferred_phrase = bool(_DEFERRED_NARRATION_RE.search(text))
    mentions_tool = any((f"`{t}`" in text or t in low) for t in tool_names)
    if has_deferred_phrase and (not called_any_tool or only_readonly_tools or mentions_tool):
        return True
    # 3. Past-tense fake completion WITH ZERO TOOLS CALLED ("ekranını kontrol et", "başarıyla parçaladım", "seni bekliyor")
    if not called_any_tool and _FAKE_COMPLETION_RE.search(text):
        return True
    if not called_any_tool and mentions_tool and any(
        w in low for w in ("kullanarak şimdi", "çağırarak şimdi", "ile şimdi", "hemen çalıştır", "hemen kontrol")
    ):
        return True
    return False


def _trim_transcript(transcript: list[dict[str, Any]], max_entries: int = 60, max_chars: int = 80_000) -> list[dict[str, Any]]:
    """Keep the newest part of a turn transcript, cutting only at assistant tool-call boundaries."""
    if not transcript:
        return []
    out = list(transcript)
    def _size(items: list[dict[str, Any]]) -> int:
        return sum(len(json.dumps(it, ensure_ascii=False)) for it in items)
    while out and (len(out) > max_entries or _size(out) > max_chars):
        # drop the oldest assistant entry together with its tool results
        out.pop(0)
        while out and out[0].get("role") == "tool":
            out.pop(0)
    return out


_LANG_NAMES = {
    "tr": "Turkish", "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian",
    "ru": "Russian", "ar": "Arabic", "fa": "Persian", "ku": "Kurdish", "nl": "Dutch", "pt": "Portuguese",
    "ja": "Japanese", "zh": "Chinese", "ko": "Korean",
}


def _language_name(code: str) -> str:
    return _LANG_NAMES.get((code or "").strip().lower()[:2], (code or "the user's language").upper())


def _os_note() -> str:
    """One line about the operating system so shell commands fit it."""
    if sys.platform == "win32":
        return "Windows (run_shell uses cmd.exe; use `powershell -NoProfile -Command \"...\"` for PowerShell)"
    if sys.platform == "darwin":
        return "macOS (zsh/bash, BSD tools)"
    return "Linux (bash)"


def _local_guided_prompt(owner: str, today: str, lang: str, model_name: str = "") -> str:
    """
    Compact system prompt for local models: numbered imperative rules + one worked example.
    Written in English (what models are tool-trained on); the reply language is stated explicitly.
    """
    from capabilities.advisor_tools import advisor_available

    lookup = "blender_api_docs, web_search" + (", ask_advisor" if advisor_available("ollama") else "")
    rules = (
        f"You are {owner}'s software and desktop agent, running on their computer with real tools. Date: {today}. "
        f"Operating system: {_os_note()}.\n"
        f"Always reply to the user in {_language_name(lang)}.\n\n"
        "RULES\n"
        "1. Act with tool calls, not descriptions. When the user asks you to do something, do it with tools in this turn. "
        "Never say you are doing it or that it is done without a real tool result.\n"
        "2. Look before you change: use read_file, grep_code or glob_files before editing. If the user only asks a "
        "question, answer it without changing anything.\n"
        "3. Before using a desktop program or local API, call get_app_playbook (or discover_app_api) and follow its steps. "
        "Never invent tool, operator or parameter names. If a tool you need is not in your list, call load_tools.\n"
        "4. For work with 3 or more steps, first create a manage_tasks list, keep it updated, and continue until every "
        "step is done or truly blocked.\n"
        "5. When a tool fails, read the error, fix the cause and try a different approach. If the same error comes twice, "
        f"look it up first ({lookup}) instead of retrying.\n"
        "6. Check results with a real test (verify_code, running the code, a screenshot, scene info) before you report success.\n"
        "7. If the target, path or decision is unclear, ask with ask_user (A/B/Other/Skip). To wait for the user (close an "
        "app, save a file) use wait_for_condition.\n"
        "8. Do not reopen a program that is already open, and do not close programs unless the user asks.\n"
        "9. Finish with a short, honest report: what you did, what you verified, what is left.\n\n"
        "EXAMPLE\n"
        "User: Fix the error in app.py.\n"
        "You: grep_code(pattern=\"def \", root=\"app.py\") -> read_file(path=\"app.py\", start_line=40, end_line=90) -> "
        "patch_file(path=\"app.py\", target=\"<exact old lines>\", replacement=\"<new lines>\") -> "
        "verify_code(path=\"app.py\") -> short report."
    )
    low = (model_name or "").lower()
    notes: list[str] = []
    if "gemma" in low or "qwen" in low or "llama" in low or "mistral" in low:
        notes.append(
            "Tool arguments must be valid JSON. Put code only inside tool arguments (write_file, patch_file, "
            "blender_exec_python), never as a code block in your reply. Large files: write ~150 lines per call."
        )
    if "qwen" in low or "deepseek" in low:
        notes.append("Keep your thinking short and act; do not plan the whole task in your head before the first tool call.")
    if notes:
        rules += "\n\nMODEL NOTES\n- " + "\n- ".join(notes)
    return rules


def _args_similarity(a: Any, b: Any) -> float:
    """0..1 similarity of two tool-argument dicts (used to detect a near-identical retry of a failing call)."""
    import difflib

    try:
        sa = json.dumps(a or {}, sort_keys=True, ensure_ascii=False)
        sb = json.dumps(b or {}, sort_keys=True, ensure_ascii=False)
    except Exception:
        return 0.0
    if sa == sb:
        return 1.0
    return difflib.SequenceMatcher(None, sa[:6000], sb[:6000]).ratio()


def _trace_paths(persona_id: str, session_id: str | None = None) -> tuple[Path, Path]:
    import os

    override = os.environ.get("MY_ASSISTANT_LOG_DIR", "").strip()
    log_dir = Path(override) if override else settings.data_path("logs")
    sess_dir = log_dir / "sessions"
    sess_dir.mkdir(parents=True, exist_ok=True)
    skey = re.sub(r"[^a-zA-Z0-9_-]+", "_", (session_id or "default").strip() or "default")
    return log_dir / "agent_trace.jsonl", sess_dir / f"{persona_id}_{skey}.jsonl"


def append_trace_log(
    *,
    persona_id: str,
    session_id: str | None,
    workspace_dir: str,
    event: dict[str, Any],
) -> None:
    """Persist structured agent tool & turn logs to data disk (and optional project `agent_log.txt`)."""
    record = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "persona_id": persona_id,
        "session_id": session_id or "default",
        **event,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    global_path, sess_path = _trace_paths(persona_id, session_id)
    for p in (global_path, sess_path):
        try:
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass
    # Note: Never drop untracked `agent_log.txt` inside user Git repos or existing external projects!
    # All structured session traces are safely persisted on the data disk at `global_path` & `sess_path`.


def read_recent_trace_logs(
    persona_id: str = "age",
    session_id: str | None = None,
    limit: int = 120,
) -> list[dict[str, Any]]:
    _, sess_path = _trace_paths(persona_id, session_id)
    if not sess_path.exists():
        return []
    try:
        lines = sess_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for ln in lines[-max(1, int(limit)) :]:
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                out.append(obj)
        except Exception:
            continue
    return out


class ApprovalGate:
    """Manages interactive user approvals for dangerous Agent PC commands."""

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self._pending: dict[str, dict[str, Any]] = {}

    def list_pending(self) -> list[dict[str, Any]]:
        return [
            {
                "id": aid,
                "persona_id": item["persona_id"],
                "tool_name": item["tool_name"],
                "args": item["args"],
                "reason": item["reason"],
                "created_at": item["created_at"],
            }
            for aid, item in self._pending.items()
        ]

    async def request_approval(
        self, persona_id: str, tool_name: str, args: dict[str, Any], reason: str, timeout: float = 120.0
    ) -> bool:
        aid = f"apr_{uuid.uuid4().hex[:10]}"
        evt = asyncio.Event()
        entry = {
            "id": aid,
            "persona_id": persona_id,
            "tool_name": tool_name,
            "args": args,
            "reason": reason,
            "created_at": time.time(),
            "approved": False,
            "event": evt,
        }
        self._pending[aid] = entry
        await self.bus.publish(
            "approval_required",
            {
                "id": aid,
                "persona_id": persona_id,
                "tool_name": tool_name,
                "args": args,
                "reason": reason,
            },
        )
        try:
            await asyncio.wait_for(evt.wait(), timeout=timeout)
            return bool(entry["approved"])
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending.pop(aid, None)
            await self.bus.publish("approval_resolved", {"id": aid, "approved": bool(entry["approved"])})

    def resolve(self, approval_id: str, approved: bool) -> bool:
        entry = self._pending.get(approval_id)
        if not entry:
            return False
        entry["approved"] = approved
        entry["event"].set()
        return True


def make_short_chat_title(text: str, max_words: int = 4, max_chars: int = 28) -> str:
    """Turn any messy user prompt into a crisp, clean 2–4 word sidebar chat title."""
    raw = re.sub(r"https?://\S+", "", (text or "").strip())
    raw = re.sub(r"[/\\`*_#>\[\]()\"']+", " ", raw)
    tokens = [w for w in re.split(r"\s+", raw) if w]
    stop = {
        "bir", "ve", "ile", "da", "de", "bu", "su", "şu", "o", "icin", "için", "gibi", "ya", "mi", "mı",
        "mu", "mü", "lutfen", "lütfen", "bana", "ben", "sen", "sana", "daha", "once", "önce", "istedigim",
        "istediğim", "seyi", "şeyi", "tekrar", "dene", "dogru", "doğru", "sekilde", "şekilde", "olan",
        "kullanarak", "kullnarak", "yap", "et", "olsun", "olsunlar", "her", "tane", "the", "a", "an",
        "please", "can", "you", "me", "for", "with", "in", "on", "to", "and", "or", "of", "that", "this",
    }
    picked: list[str] = []
    for tok in tokens:
        low = tok.lower().strip(".,:;!?")
        if not low or low in stop:
            continue
        if len(low) == 1 and not low.isdigit():
            continue
        picked.append(tok.strip(".,:;!?"))
        if len(picked) >= max_words:
            break
    if not picked:
        picked = [t.strip(".,:;!?") for t in tokens[:3] if t.strip(".,:;!?")] or ["New Chat"]
    title = " ".join(picked)
    # Clean title capitalization without breaking acronyms/camelCase
    titled_words = []
    for w in title.split():
        if w.isupper() or any(c.isupper() for c in w[1:]):
            titled_words.append(w)
        else:
            titled_words.append(w[:1].upper() + w[1:])
    res = " ".join(titled_words).strip()
    if len(res) > max_chars:
        res = res[:max_chars].rsplit(" ", 1)[0].strip() or res[:max_chars].strip()
    return res or "New Chat"


class Orchestrator:
    def __init__(
        self,
        *,
        db: MemoryDB,
        personas: PersonaManager,
        llm_factory: LLMFactory,
        vram: VRAMOrchestrator,
        bus: EventBus,
        profiler=None,
        tts=None,
    ) -> None:
        self.db = db
        self.personas = personas
        self.llm_factory = llm_factory
        self.vram = vram
        self.bus = bus
        self.profiler = profiler
        self.tts = tts
        self.channel_manager: Any = None
        self.approvals = ApprovalGate(bus)
        self._last_lang: dict[str, str] = {}
        # Live progress of running turns (scope -> tool digest/steps) so a cancelled or crashed
        # turn can still be remembered by the next turn.
        self._partial_turns: dict[str, dict[str, Any]] = {}

    def _build_persona_system_prompt(
        self,
        persona: PersonaConfig,
        user_text: str,
        *,
        target_lang: str | None = None,
        lang_locked: bool = False,
        workspace_dir: str = "",
        scope: str = "",
        is_local: bool = False,
        recent_text: str = "",
        harness_mode: str = "guided",
        model_name: str = "",
    ) -> str:
        owner = settings.get("app.owner_name", "User")
        # Date only: a minute-level clock here would change the prompt prefix every minute and defeat
        # prompt caching. The current time is sent with the user's message instead.
        today = datetime.now().strftime("%d %B %Y")
        eff_harness = (harness_mode or "guided").strip().lower()

        # LAYER 1: Adaptive Harness core prompt
        #   - Freehand (~200 words, purely descriptive, zero rigid behavioral cage — frontier models)
        #   - Guided Local (crisp structured rules + example — local Ollama models)
        #   - Guided Remote (persona.yaml guided prompt + environment block)
        if persona.id == "age" and eff_harness == "freehand":
            lang_lbl = _language_name(target_lang or "en")
            base = (
                f"You are an autonomous software, research, and desktop agent working for {owner}. "
                f"Date: {today}. Reply in {lang_lbl} (always match the user's language).\n\n"
                "ENVIRONMENT\n"
                f"- You have full shell (`run_shell`), code/file tools, git, web/browser, subagents (`spawn_subagent`), "
                f"and app discovery (`discover_app_api`, `get_app_playbook`, `save_app_playbook`). If a capability is "
                "missing from your tool list, call `load_tools`.\n"
                f"- Operating system: {_os_note()}. Blob Assistant source: `{PROJECT_ROOT}`.\n"
                "- When a target app, API, path, or design decision is missing or ambiguous, use `ask_user` to show an inline "
                "A / B / Other / Skip card instead of guessing.\n"
                "- When you need the user to close/open an app, save a file, open a port, or confirm a checkpoint before you continue, "
                "call `wait_for_condition` — it detects the OS change automatically and resumes you.\n"
                "- Never ask for passwords, sudo, or API keys in plain chat; use `request_secret_input`.\n"
                "- Use `render_ui_widget` for clean tables/charts/metrics when helpful, and `prune_context` if your `[METER]` shows "
                "high context usage during long sessions.\n\n"
                "WORKING CONVENTIONS\n"
                "- Read before you edit; change files with patch_file/multi_edit_file rather than rewriting them; follow the "
                "project's existing style and instructions files.\n"
                "- Track multi-step work with `manage_tasks` and keep going until every step is done or genuinely blocked.\n"
                "- Verify with real checks (tests, `verify_code`, running the app, screenshots) before claiming success.\n"
                "- Never run destructive or irreversible commands (deleting data, force-push, resets) unless the user asked for it.\n"
                "You own your plan, verification, and `PROJECT.md` notes — finish with a clear, honest report."
            )
            sections = [base]
        elif persona.id == "age" and is_local:
            sections = [_local_guided_prompt(owner, today, target_lang or "tr", model_name)]
        else:
            base = persona.system_prompt.replace("{owner}", owner).replace("{today}", today).strip()
            sections = [base]
            if persona.id == "age":
                sections.append(
                    "[ENVIRONMENT]\n"
                    f"- Today's real date: {today}. For current web data use `web_search` or the live browser (`browser_*`).\n"
                    f"- Operating system: {_os_note()}. Blob Assistant source code: `{PROJECT_ROOT}` (`core/`, `capabilities/`, `web/`, `config/`).\n"
                    f"- Reply in {_language_name(target_lang or 'tr')} (match the user's language).\n"
                    "- For unclear or missing information use `ask_user` (A/B/Other/Skip); to wait for a program to close/open or a file event use `wait_for_condition`.\n"
                    "- For rich tables/charts use `render_ui_widget` (`table`, `chart`, `metrics`, `cards`, `steps`, `kv`, `callout`) or GFM Markdown tables instead of raw HTML/SVG.\n"
                    "- If a needed tool is not in your list, call `load_tools`. Long sessions are compacted automatically; key project facts are kept in `PROJECT.md`."
                )

        # Optional Personal User Rules outside the public repo (`~/.my_assistant/USER.md`)
        if persona.can_access_owner_profile or persona.id == "age":
            try:
                from core.playbooks import read_user_prompt

                user_md = read_user_prompt(max_chars=1200 if is_local else 2600)
                if user_md:
                    sections.append(f"[USER CUSTOM INSTRUCTIONS — ~/.my_assistant/USER.md]\n{user_md}")
            except Exception:
                pass

        # LAYER 2: Active project / workspace, Git, README/CLAUDE.md, PROJECT.md
        if workspace_dir:
            from core.project_memory import discover_workspace_docs_and_git, ensure_project_md, read_project_md

            pm_path = ensure_project_md(workspace_dir, project_name=Path(workspace_dir).name)
            proj_md = read_project_md(workspace_dir, max_chars=2400 if is_local else 4500)
            ws_info = discover_workspace_docs_and_git(workspace_dir, max_total_chars=2500 if is_local else 6000)
            ws_block = (
                f"[ACTIVE PROJECT / WORKSPACE]\n"
                f"Folder: `{workspace_dir}`\n"
                f"Session memory file: `{pm_path or (Path(workspace_dir) / 'PROJECT.md')}`\n"
                "Operate directly inside this workspace; `run_shell`, `git_tool`, and `git_write` default to this folder. "
                "Respect existing `.md` instructions, architecture conventions, and Git history."
            )
            sections.append(ws_block)
            if ws_info.get("git_summary"):
                sections.append(ws_info["git_summary"])
            if ws_info.get("docs_prompt_block"):
                sections.append(ws_info["docs_prompt_block"])
            try:
                from capabilities.app_discovery import quick_workspace_api_hint

                api_hint = quick_workspace_api_hint(workspace_dir)
                if api_hint:
                    sections.append(api_hint)
            except Exception:
                pass
            if proj_md:
                sections.append(
                    f"[SESSION MEMORY — PROJECT.md]\n{proj_md}"
                )

        # LAYER 3: On-demand App Playbooks (SINGLE SOURCE OF TRUTH: `config/app_playbooks/*.yaml`)
        # Only attached when this turn or workspace genuinely targets that app (zero false triggers!).
        if persona.id == "age":
            try:
                from core.playbooks import format_playbook_for_prompt, match_playbooks

                matched_pbs = match_playbooks(
                    user_text,
                    workspace_dir=workspace_dir,
                    recent_text=recent_text,
                    check_live=True,
                )
                for pb in matched_pbs[:2]:
                    sections.append(format_playbook_for_prompt(pb, compact=is_local))
            except Exception as exc_pb:
                log.debug("Playbook matching skipped: %s", exc_pb)

        # Agent Skills (SKILL.md): names + descriptions only; `load_skill` reads one when a task matches
        if persona.max_tool_calls > 0 and "files" in (persona.tool_groups or []):
            try:
                from core.skills import prompt_section as _skills_section

                sk_sec = _skills_section(workspace_dir, is_local=is_local)
                if sk_sec:
                    sections.append(sk_sec)
            except Exception as exc_sk:
                log.debug("Skills section skipped: %s", exc_sk)

        # Active Task List reminder (so the agent ALWAYS updates `manage_tasks` steps as it completes them!)
        if persona.id == "age" and scope:
            try:
                from capabilities.task_tools import get_session_tasks

                cur_tasks = get_session_tasks(self.db, scope)
                if cur_tasks:
                    open_cnt = sum(1 for t in cur_tasks if t.get("status") != "done")
                    t_lines = [
                        f"  - [{t.get('id')}] ({t.get('status', 'pending')}) {t.get('title')}"
                        for t in cur_tasks[:15]
                    ]
                    sections.append(
                        f"[ACTIVE SESSION TASK LIST ({len(cur_tasks) - open_cnt}/{len(cur_tasks)} done)]\n"
                        + "\n".join(t_lines)
                        + "\nUpdate task statuses with `manage_tasks(action='update', task_id=..., status='done'|'in_progress')` "
                        "as you finish steps, or call `manage_tasks(action='clear')` when switching to an unrelated topic."
                    )
            except Exception:
                pass

        # 1. Strictly scoped facts ONLY from this persona's isolated partition
        scope = self.db.persona_scope(persona.id)
        facts = self.db.search_facts(scope, user_text, top_k=int(settings.get("memory.max_retrieved_memories", 8)))
        if facts:
            fact_lines = "\n".join(f"- [{f['category']}] {f['content']}" for f in facts)
            sections.append(f"[MEMORY FOR THIS PERSONA]\n{fact_lines}")

        # 2. General owner work/daily profile ONLY when the persona is allowed to see it
        if persona.can_access_owner_profile:
            oprof = self.db.get_owner_profile()
            notes = oprof.get("notes") or []
            if notes:
                sections.append(f"[{owner.upper()} GENERAL PREFERENCES]\n" + "\n".join(f"- {n}" for n in notes[-8:]))

        # 3. Hard final-position language rule so local LLMs immediately switch TR <-> EN <-> DE etc.
        if target_lang:
            sections.append(build_language_directive(target_lang, locked=lang_locked))

        return "\n\n".join(s for s in sections if s)

    async def clear_session_with_memory(
        self,
        *,
        persona_id: str,
        session_id: str | None = None,
        use_llm: bool = True,
    ) -> dict[str, Any]:
        """
        Save/consolidate key project facts & latest completed work into `<workspace>/PROJECT.md`,
        then clear chat message history so the next turn starts with a clean, lightweight context
        while ALWAYS keeping full project memory!
        """
        from core.project_memory import project_md_path, update_project_md

        persona = self.personas.get(persona_id)
        sid = (session_id or "").strip() or None
        scope = self.db.persona_scope(persona.id, sid)
        recent = self.db.get_recent_messages(scope, limit=40)

        workspace_dir = ""
        project_name = ""
        if sid:
            sess_row = self.db.get_session(sid)
            if sess_row:
                workspace_dir = sess_row.get("workspace_dir") or ""
                if sess_row.get("project_id"):
                    proj = self.db.get_project(sess_row["project_id"])
                    if proj:
                        project_name = proj.get("name") or ""
                if not project_name:
                    project_name = Path(workspace_dir).name if workspace_dir else (sess_row.get("title") or "Project")
        elif persona.id == "age":
            workspace_dir = self.db.get_last_workspace("age")
            project_name = Path(workspace_dir).name if workspace_dir else ""

        md_saved = ""
        md_file = ""
        if workspace_dir and recent:
            llm_backend = None
            if use_llm:
                try:
                    _eb, _em = self._resolve_session_model(persona, sid)
                    llm_backend = self.llm_factory.get(_eb, model=_em)
                except Exception:
                    llm_backend = None
            md_saved = await update_project_md(
                workspace_dir=workspace_dir,
                project_name=project_name,
                recent_messages=recent,
                llm_backend=llm_backend,
                use_llm=use_llm,
            )
            p = project_md_path(workspace_dir)
            md_file = str(p) if p else ""
        elif workspace_dir:
            p = project_md_path(workspace_dir)
            md_file = str(p) if p else ""

        deleted = self.db.clear_scope_messages(scope)
        return {
            "ok": True,
            "deleted": deleted,
            "workspace_dir": workspace_dir,
            "project_md_path": md_file,
            "project_md_updated": bool(md_saved),
            "context": self.get_context_stats(persona.id, sid),
        }

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return estimate_text_tokens(text)

    @staticmethod
    def _replay_transcript(transcript: list[dict[str, Any]], *, result_cap: int) -> list[dict[str, Any]]:
        """Turn a stored turn transcript back into real assistant tool_calls + tool result messages."""
        out: list[dict[str, Any]] = []
        for tm in transcript:
            if not isinstance(tm, dict):
                continue
            role = tm.get("role")
            if role == "assistant" and tm.get("tool_calls"):
                out.append(
                    {
                        "role": "assistant",
                        "content": str(tm.get("content") or ""),
                        "tool_calls": json.loads(json.dumps(tm["tool_calls"], ensure_ascii=False)),
                    }
                )
            elif role == "tool":
                c = str(tm.get("content") or "")
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": tm.get("tool_call_id"),
                        "name": tm.get("name") or "tool",
                        "content": _fit_tool_output(c, result_cap),
                    }
                )
        return out

    @classmethod
    def _history_message_tokens(cls, m: dict[str, Any], *, expand_transcript: bool = False) -> int:
        meta_m = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        tok = cls._estimate_tokens(str(m.get("content") or ""))
        if expand_transcript and m.get("_transcript"):
            tok += estimate_messages_tokens(m["_transcript"])
        elif meta_m.get("tool_digest"):
            tok += cls._estimate_tokens(str(meta_m["tool_digest"]))
        return tok

    def _attach_transcripts(self, scope: str, msgs: list[dict[str, Any]]) -> None:
        """Load encrypted turn transcripts for assistant messages into the local `_transcript` key."""
        ids = [m["id"] for m in msgs if m.get("sender_role") != "user" and m.get("id")]
        if not ids:
            return
        try:
            found = self.db.get_turn_transcripts(scope, ids)
        except Exception:
            found = {}
        for m in msgs:
            tr = found.get(m.get("id"))
            if tr:
                m["_transcript"] = tr

    def _resolve_session_workspace(self, persona_id: str, session_id: str | None) -> tuple[str, str]:
        sid = (session_id or "").strip() or None
        workspace_dir = ""
        project_name = ""
        if sid:
            sess_row = self.db.get_session(sid)
            if sess_row:
                workspace_dir = sess_row.get("workspace_dir") or ""
                if sess_row.get("project_id"):
                    proj = self.db.get_project(sess_row["project_id"])
                    if proj:
                        project_name = proj.get("name") or ""
                if not project_name:
                    project_name = Path(workspace_dir).name if workspace_dir else (sess_row.get("title") or "Project")
        elif persona_id == "age":
            workspace_dir = self.db.get_last_workspace("age")
            project_name = Path(workspace_dir).name if workspace_dir else ""
        return workspace_dir, project_name

    async def ensure_auto_model(self, persona: PersonaConfig) -> None:
        """A persona still on model "auto" (Ollama was not running at start, or no model yet) gets the best
        installed local model now. Re-checked at most every 15 s."""
        if (persona.backend or "ollama").strip().lower() != "ollama" or (persona.model or "").strip() not in ("", "auto"):
            return
        now = time.time()
        if now - getattr(self, "_auto_model_checked", 0.0) < 15.0:
            return
        self._auto_model_checked = now
        try:
            from core.local_models import bind_auto_personas

            res = await bind_auto_personas(self.personas, self.vram)
            if res.get("rebound"):
                log.info("Bound personas to local model %s", res.get("best"))
        except Exception as exc:
            log.debug("Auto model binding skipped: %s", exc)

    def _resolve_session_model(self, persona: PersonaConfig, session_id: str | None) -> tuple[str, str]:
        """Resolve per-chat (backend, model) override, falling back to persona defaults."""
        backend, model = self._resolve_session_model_raw(persona, session_id)
        from core import contact_wall

        # Contacts wall: a persona that can reach contacts runs on a local model, whatever the config or chat says
        if contact_wall.persona_reaches_contacts(persona) and not contact_wall.is_local_backend(backend):
            local = contact_wall.local_model_for(persona, self.personas)
            log.warning("Contacts wall: %s is set to %s/%s; using the local model %r instead", persona.id, backend, model, local)
            return "ollama", local
        return backend, model

    def _resolve_session_model_raw(self, persona: PersonaConfig, session_id: str | None) -> tuple[str, str]:
        sid = (session_id or "").strip()
        if sid and sid != "default":
            srow = self.db.get_session(sid)
            if srow:
                s_model = (srow.get("model") or "").strip()
                s_backend = (srow.get("backend") or "").strip()
                # "auto" in a chat means: whatever the persona is bound to (the best installed local model)
                if s_model and not (s_model == "auto" and (s_backend or persona.backend) == persona.backend):
                    return (s_backend or persona.backend), s_model
        return persona.backend, persona.model

    def get_context_stats(self, persona_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Compute live token budget usage of the active persona/session context window."""
        persona = self.personas.get(persona_id)
        sid = (session_id or "").strip() or None
        scope = self.db.persona_scope(persona.id, sid)
        workspace_dir, _ = self._resolve_session_workspace(persona.id, sid)
        eff_backend, eff_model = self._resolve_session_model(persona, sid)

        sys_prompt = self._build_persona_system_prompt(
            persona,
            "",
            target_lang="en",
            lang_locked=False,
            workspace_dir=workspace_dir,
            scope=scope,
            is_local=(eff_backend == "ollama"),
            model_name=eff_model,
        )
        system_tokens = self._estimate_tokens(sys_prompt)

        is_remote = eff_backend != "ollama"
        max_ctx_msgs = 80 if is_remote else max(24, int(settings.get("memory.max_context_messages", 40)))
        recent = self.db.get_recent_messages(scope, limit=max_ctx_msgs)
        self._attach_transcripts(scope, recent)
        total_msgs = self.db.count_scope_messages(scope)
        history_tokens = 0
        for m in recent:
            history_tokens += self._history_message_tokens(m, expand_transcript=True) + 8
        compacted_count = sum(1 for m in recent if (m.get("meta") or {}).get("compacted"))

        max_tokens = context_window_for(eff_backend, eff_model)

        est_used = system_tokens + history_tokens
        # Prefer real API-reported token count if recorded on the latest turn for this session
        saved_usage = self.db.get_kv(f"usage:{scope}", None)
        measured = False
        used_tokens = est_used
        if isinstance(saved_usage, dict) and int(saved_usage.get("msg_count") or 0) == total_msgs:
            real_tok = int(saved_usage.get("input_tokens") or 0) + int(saved_usage.get("output_tokens") or 0)
            if real_tok > 0:
                used_tokens = real_tok
                measured = True
        used_pct = round(min(100.0, (used_tokens / max(1, max_tokens)) * 100.0), 1)
        return {
            "persona_id": persona.id,
            "session_id": sid or "default",
            "backend": eff_backend,
            "model": eff_model,
            "system_tokens": system_tokens,
            "history_tokens": history_tokens,
            "used_tokens": used_tokens,
            "max_tokens": max_tokens,
            "used_pct": used_pct,
            "measured": measured,
            "message_count": total_msgs,
            "window_messages": len(recent),
            "max_window_messages": max_ctx_msgs,
            "compacted_count": compacted_count,
        }

    async def compact_session(
        self,
        *,
        persona_id: str,
        session_id: str | None = None,
        focus: str = "",
        use_llm: bool = True,
        keep_tail: int = 0,
    ) -> dict[str, Any]:
        """
        Summarize & compact the conversation history (`/compact`) so context window usage drops sharply
        while preserving goals, key decisions, file paths and tool findings.
        `keep_tail` keeps the newest N messages verbatim after the summary (used by auto-compaction).
        """
        persona = self.personas.get(persona_id)
        sid = (session_id or "").strip() or None
        scope = self.db.persona_scope(persona.id, sid)
        workspace_dir, project_name = self._resolve_session_workspace(persona.id, sid)

        before_stats = self.get_context_stats(persona.id, sid)
        all_msgs = self.db.get_recent_messages(scope, limit=120)
        keep_tail = max(0, int(keep_tail or 0))
        if len(all_msgs) <= 1 + keep_tail:
            return {
                "ok": True,
                "compacted": False,
                "reason": "Too few messages to compact.",
                "before_tokens": before_stats["used_tokens"],
                "after_tokens": before_stats["used_tokens"],
                "saved_tokens": 0,
                "messages_before": len(all_msgs),
                "messages_after": len(all_msgs),
                "summary": "",
                "context": before_stats,
            }

        to_summarize = all_msgs[:-keep_tail] if keep_tail else all_msgs
        tail_msgs = all_msgs[-keep_tail:] if keep_tail else []

        transcript_lines = []
        for m in to_summarize[-50:]:
            who = "USER" if m["sender_role"] == "user" else "ASSISTANT"
            txt = str(m.get("content") or "").strip()
            meta_m = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            digest = str(meta_m.get("tool_digest") or "").strip()
            if not txt and not digest:
                continue
            line = f"{who}: {txt[:900]}"
            if digest:
                line += f"\n  [tools used: {digest[:700]}]"
            transcript_lines.append(line)
        transcript = "\n".join(transcript_lines)

        summary_body = ""
        if use_llm and transcript:
            try:
                from core.cli_harnesses import is_cli_harness

                _cb, _cm = self._resolve_session_model(persona, sid)
                if is_cli_harness(_cb):
                    raise RuntimeError("CLI harness sessions use deterministic local compaction")
                backend = self.llm_factory.get(_cb, model=_cm)
                focus_note = f"\nPriority focus requested by user: {focus.strip()}" if focus.strip() else ""
                prompt = [
                    {
                        "role": "system",
                        "content": (
                            "You are compacting an active AI conversation to free context window tokens without losing important details.\n"
                            "Produce a concise, structured Markdown summary with these exact sections:\n"
                            "- **Goals & Requirements**: what the user asked for (preserve exact numbers, names, constraints)\n"
                            "- **Completed Actions & Decisions**: files edited, commands/tools run, Blender/scene objects created, settings chosen\n"
                            "- **Current State & Open Items**: what works, what failed or still needs attention\n"
                            "Rules: Be crisp and information-dense (under 320 words). Keep exact file paths. Use the user's primary language. "
                            "No filler or preamble."
                            + focus_note
                        ),
                    },
                    {"role": "user", "content": transcript[:16000]},
                ]
                resp = await backend.chat(prompt, tools=None, temperature=0.2)
                summary_body = _clean_reply(resp.content).strip()
            except Exception as exc:
                log.warning("LLM compact failed, using deterministic compact fallback: %s", exc)

        if not summary_body:
            # Fast zero-LLM deterministic fallback
            bullets: list[str] = []
            user_pts = [re.sub(r"\s+", " ", str(m.get("content") or "")).strip()[:220] for m in to_summarize if m["sender_role"] == "user"]
            asst_pts = [re.sub(r"\s+", " ", str(m.get("content") or "")).strip()[:240] for m in to_summarize if m["sender_role"] != "user"]
            if user_pts:
                bullets.append("**Goals & Requests:**")
                for u in user_pts[-4:]:
                    if u:
                        bullets.append(f"- {u}")
            if asst_pts:
                bullets.append("\n**Latest Outcomes:**")
                for a in asst_pts[-3:]:
                    if a:
                        bullets.append(f"- {a}")
            if focus.strip():
                bullets.append(f"\n**Focus:** {focus.strip()}")
            summary_body = "\n".join(bullets) or "- Previous messages compacted."

        # Also refresh PROJECT.md if this is an Agent project
        if persona.id == "age" and workspace_dir:
            try:
                from core.project_memory import update_project_md

                await update_project_md(
                    workspace_dir=workspace_dir,
                    project_name=project_name,
                    recent_messages=all_msgs[-12:],
                    use_llm=False,
                )
            except Exception:
                pass

        # Replace the summarized messages with 1 summary card placed right before the kept tail
        summary_ts = (float(tail_msgs[0]["created_ts"]) - 0.001) if tail_msgs else None
        if tail_msgs:
            self.db.delete_messages_by_ids(scope, [m["id"] for m in to_summarize])
        else:
            self.db.clear_scope_messages(scope)
        tmp_header = f"### 🗜️ Compacted Context ({len(to_summarize)} messages → 1 summary)\n\n"
        tmp_row = self.db.add_message(
            scope=scope,
            channel="web",
            sender_role="assistant",
            sender_name=persona.name,
            content=tmp_header + summary_body,
            meta={"compacted": True, "messages_compacted": len(to_summarize)},
            created_ts=summary_ts,
        )

        after_stats = self.get_context_stats(persona.id, sid)
        saved = max(0, before_stats["used_tokens"] - after_stats["used_tokens"])
        # Stamp exact token savings into the compacted summary header so user sees instant proof!
        final_header = (
            f"### 🗜️ Compacted Context ({len(to_summarize)} messages → 1 summary • "
            f"~{before_stats['used_tokens']:,} → ~{after_stats['used_tokens']:,} tokens, saved ~{saved:,})\n\n"
        )
        self.db.delete_messages_by_ids(scope, [tmp_row["id"]])
        self.db.add_message(
            scope=scope,
            channel="web",
            sender_role="assistant",
            sender_name=persona.name,
            content=final_header + summary_body,
            meta={"compacted": True, "messages_compacted": len(to_summarize), "saved_tokens": saved},
            created_ts=summary_ts,
        )
        after_stats = self.get_context_stats(persona.id, sid)
        return {
            "ok": True,
            "compacted": True,
            "before_tokens": before_stats["used_tokens"],
            "after_tokens": after_stats["used_tokens"],
            "saved_tokens": saved,
            "messages_before": len(all_msgs),
            "messages_after": 1 + len(tail_msgs),
            "summary": summary_body,
            "context": after_stats,
        }

    async def chat_persona(
        self,
        *,
        persona_id: str,
        user_text: str,
        channel: str = "web",
        image_path: Path | None = None,
        image_paths: list[Path] | None = None,
        file_path: Path | None = None,
        file_paths: list[tuple[Path, str]] | None = None,
        file_name: str | None = None,
        stream_callback=None,
        language: str | None = None,
        stt_lang: str | None = None,
        session_id: str | None = None,
        effort: str = "medium",
        permission_mode: str = "auto",
        harness_mode: str | None = None,
        sender_name: str | None = None,
        user_meta: dict[str, Any] | None = None,
    ) -> ToolResult:
        """
        Process an owner message strictly inside the isolated `persona:<persona_id>` (or `:s:<session_id>`) partition.
        `sender_name` / `user_meta` mark messages that did not come from the owner (e.g. another agent).
        """
        persona = self.personas.get(persona_id)
        await self.ensure_auto_model(persona)
        sid = (session_id or "").strip() or None

        # Handle `/clear` command natively: fast PROJECT.md sync + instant clear!
        clean_cmd = (user_text or "").strip()
        if clean_cmd.lower() in ("/clear", "/reset"):
            info = await self.clear_session_with_memory(persona_id=persona.id, session_id=sid, use_llm=False)
            if info.get("project_md_path"):
                reply_txt = (
                    "### 🧹 Context Cleared — Project Memory Preserved\n\n"
                    f"- Cleared **{info['deleted']}** chat messages from this session.\n"
                    f"- Saved project fundamentals & latest progress to **`{info['project_md_path']}`**.\n"
                    "- Your next message starts with a fresh, fast context while still remembering the project!"
                )
            else:
                reply_txt = f"### 🧹 Context Cleared\n\n- Cleared **{info['deleted']}** messages. Ready for a fresh start."
            if stream_callback:
                await stream_callback(reply_txt)
            return ToolResult(text=reply_txt, meta={"cleared": True, **info})

        # `/undo`: put the project's files back to how they were before the last Agent turn
        if clean_cmd.lower() in ("/undo", "/geri", "/geri-al"):
            try:
                info = await self.undo_last_turn(persona_id=persona.id, session_id=sid)
                reply_txt = self._restore_reply(info)
            except Exception as exc_u:
                reply_txt = f"### ↶ Undo\n\n- {exc_u}"
            if stream_callback:
                await stream_callback(reply_txt)
            return ToolResult(text=reply_txt, meta={"undo": True})

        # Handle `/compact [optional focus]` natively: summarize history & shrink token budget!
        if clean_cmd.lower() == "/compact" or clean_cmd.lower().startswith("/compact "):
            focus = clean_cmd[8:].strip()
            info = await self.compact_session(persona_id=persona.id, session_id=sid, focus=focus, use_llm=True)
            if info.get("compacted"):
                reply_txt = (
                    "### 🗜️ Context Compacted\n\n"
                    f"- Compressed **{info['messages_before']} → {info['messages_after']}** messages.\n"
                    f"- Token usage: **~{info['before_tokens']} → ~{info['after_tokens']}** (saved **~{info['saved_tokens']}** tokens).\n\n"
                    f"{info['summary']}"
                )
            else:
                reply_txt = f"### 🗜️ Context Compact\n\n- {info.get('reason', 'Nothing to compact yet.')}"
            if stream_callback:
                await stream_callback(reply_txt)
            return ToolResult(text=reply_txt, meta={"compacted": True, **info})

        workspace_dir = ""
        project_name = ""

        # Resolve / auto-name session workspace on first user turn (e.g. <projects_dir>/2026-12-09_...)
        if sid:
            sess_row = self.db.get_session(sid)
            if sess_row:
                workspace_dir = sess_row.get("workspace_dir") or ""
                if sess_row.get("project_id"):
                    proj = self.db.get_project(sess_row["project_id"])
                    if proj:
                        project_name = proj.get("name") or ""
                need_title = sess_row.get("title") in ("", "Yeni Sohbet", "New Chat")
                need_auto_ws = bool(sess_row.get("auto_workspace")) and not workspace_dir
                if (need_title or need_auto_ws) and (user_text or file_name):
                    seed_txt = (user_text or file_name or "Project").strip()
                    new_title = make_short_chat_title(seed_txt) if need_title else None
                    new_ws = None
                    if need_auto_ws:
                        proj_root = self.db.default_projects_root()
                        slug = self.db.slugify_project_name(seed_txt)
                        cand = proj_root / slug
                        n = 2
                        while cand.exists():
                            cand = proj_root / f"{slug}_{n}"
                            n += 1
                        cand.mkdir(parents=True, exist_ok=True)
                        new_ws = str(cand)
                        workspace_dir = new_ws
                    updated_sess = self.db.update_session(
                        sid,
                        title=new_title,
                        workspace_dir=new_ws,
                        auto_workspace=False if new_ws else None,
                    )
                    if updated_sess:
                        if updated_sess.get("project_id"):
                            proj = self.db.get_project(updated_sess["project_id"])
                            if proj:
                                project_name = proj.get("name") or ""
                        await self.bus.publish("session_updated", {"persona_id": persona.id, "session": updated_sess})
                else:
                    self.db.touch_session(sid)
        elif persona.id == "age":
            workspace_dir = self.db.get_last_workspace("age")
        if workspace_dir and not project_name:
            project_name = Path(workspace_dir).name
        if workspace_dir:
            proj_obj = self.db.get_project_by_workspace(workspace_dir)
            if proj_obj:
                self.db.backfill_project_md_if_empty(proj_obj["id"])

        scope = self.db.persona_scope(persona.id, sid)
        self._partial_turns.pop(scope, None)
        # Side chat: a read-only conversation next to a main chat that can see (not change) the main chat
        side_parent_id = ""
        if sid:
            _kind_row = self.db.get_session(sid) or {}
            if _kind_row.get("kind") == "side":
                side_parent_id = str(_kind_row.get("parent_session_id") or "")
        lang_locked = bool(language and language.strip().lower() not in ("", "auto", "default"))
        prev_lang = self._last_lang.get(scope, "tr")
        target_lang = detect_language(user_text, explicit_lang=language, stt_lang=stt_lang, fallback=prev_lang)
        self._last_lang[scope] = target_lang
        log.info("Persona '%s' (sid=%s) turn language=%s (locked=%s, prev=%s)", persona.id, sid or "default", target_lang, lang_locked, prev_lang)

        # Normalize single or multi-attachments cleanly
        all_images: list[Path] = []
        if image_paths:
            for ip in image_paths:
                if ip and ip.exists():
                    all_images.append(ip)
        if image_path and image_path.exists() and image_path not in all_images:
            all_images.insert(0, image_path)

        all_files: list[tuple[Path, str]] = []
        if file_paths:
            for fp, fn in file_paths:
                if fp and fp.exists():
                    all_files.append((fp, fn or fp.name))
        if file_path and file_path.exists() and all(fp != file_path for fp, _ in all_files):
            all_files.insert(0, (file_path, file_name or file_path.name))

        # Auto-resolve cross-project share links (`mya-media://m_xxxxxxxx/...`) pasted in chat!
        if user_text and "mya-media://" in user_text:
            for sid_hit in re.findall(r"mya-media://(m_[a-f0-9]+)", user_text):
                sh = self.db.get_media_share(sid_hit)
                if not sh:
                    continue
                sp = Path(sh["path"]).expanduser()
                if not sp.is_file():
                    continue
                if sh.get("kind") == "image":
                    if sp not in all_images:
                        all_images.append(sp)
                elif all(fp != sp for fp, _ in all_files):
                    all_files.append((sp, sh.get("filename") or sp.name))

        # Build LLM-facing context block for ALL uploaded non-image files (code, text, JSON, blend, pdf, etc.)
        file_blocks: list[str] = []
        text_exts = {
            ".txt", ".md", ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".yaml", ".yml",
            ".toml", ".ini", ".cfg", ".conf", ".csv", ".tsv", ".xml", ".html", ".css",
            ".sh", ".bash", ".sql", ".log", ".c", ".cpp", ".h", ".rs", ".go", ".java",
        }
        for fp, fn in all_files:
            display_name = (fn or fp.name).strip()
            size_kb = max(1, fp.stat().st_size // 1024)
            blk = f"\n\n[EK DOSYA: {display_name} | Boyut: {size_kb} KB | Tam Yol: {fp}]"
            if fp.suffix.lower() in text_exts and fp.stat().st_size <= 512_000:
                try:
                    raw_txt = fp.read_text(encoding="utf-8", errors="replace")
                    preview = raw_txt[:3500]
                    if len(raw_txt) > 3500:
                        preview += f"\n... (toplam {len(raw_txt)} karakter — tamamı için read_file kullan)"
                    blk += f"\n--- DOSYA İÇERİĞİ ({display_name}) ---\n{preview}\n--- SON ---"
                except Exception:
                    pass
            file_blocks.append(blk)
        file_context = "".join(file_blocks)

        att_path = all_images[0] if all_images else (all_files[0][0] if all_files else None)
        att_kind = "image" if all_images else ("file" if all_files else None)
        att_meta_list = [
            {"url": f"/api/media/{p.parent.name}/{p.name}", "kind": "image", "name": p.name}
            for p in all_images
        ] + [
            {"url": f"/api/media/{fp.parent.name}/{fp.name}", "kind": "file", "name": fn}
            for fp, fn in all_files
        ]
        stored_text = user_text or (f"📎 {', '.join(a['name'] for a in att_meta_list)}" if att_meta_list else "")

        # Compute optional embedding (non-blocking fallback if no embedding model installed)
        emb = None
        try:
            emb = await self.llm_factory.get("ollama").embed(stored_text)
        except Exception:
            pass

        # Save user message strictly into `persona:<id>`
        user_msg = self.db.add_message(
            scope=scope,
            channel=channel,
            sender_role="user",
            sender_name=sender_name or settings.get("app.owner_name", "User"),
            content=stored_text,
            attachment_path=str(att_path) if att_path else None,
            attachment_kind=att_kind,
            embedding=emb,
            meta={**({"attachments": att_meta_list} if len(att_meta_list) > 1 else {}), **(user_meta or {})},
        )
        await self.bus.publish("persona_message", {"persona_id": persona.id, "message": user_msg})

        if all_images:
            from capabilities.comfyui_studio import register_incoming_image

            register_incoming_image(scope, all_images[-1])

        eff_backend, eff_model = self._resolve_session_model(persona, sid)
        is_remote_model = eff_backend != "ollama"
        if not is_remote_model and (eff_model or "").strip() in ("", "auto"):
            no_model = (
                "No local model is available yet. Start Ollama and pick or download a model in "
                "**Settings → Add-ons & Models**, or add an API key under **Settings → Providers & Keys** "
                "and choose a remote model for this chat."
            )
            if stream_callback:
                await stream_callback(no_model)
            return ToolResult(text=no_model, kind="text")
        req_harness = (harness_mode or "").strip().lower()
        if not req_harness and sid:
            srow_h = self.db.get_session(sid)
            if srow_h:
                req_harness = str(srow_h.get("harness_mode") or "auto").strip().lower()
        eff_harness = resolve_effective_harness(req_harness or "auto", eff_backend)

        # Automatic context compaction BEFORE overflow (keeps the latest messages verbatim)
        try:
            _pre_ctx = self.get_context_stats(persona.id, sid)
            if (_pre_ctx["used_pct"] >= 80.0 and _pre_ctx["message_count"] >= 8) or (
                _pre_ctx["message_count"] >= (90 if is_remote_model else 50)
            ):
                log.info(
                    "Auto-compacting context for %s/%s (used_pct=%.1f%%, msgs=%d)",
                    persona.id, sid or "default", _pre_ctx["used_pct"], _pre_ctx["message_count"],
                )
                comp_res = await self.compact_session(
                    persona_id=persona.id,
                    session_id=sid,
                    focus="Preserve architecture, file paths, parameter decisions, and latest unfinished goals",
                    use_llm=True,
                    keep_tail=4,
                )
                await self.bus.publish(
                    "context_auto_compacted",
                    {
                        "persona_id": persona.id,
                        "session_id": sid or "default",
                        "saved_tokens": comp_res.get("saved_tokens", 0),
                        "context": comp_res.get("context"),
                    },
                )
        except Exception as exc_ac:
            log.debug("Auto-compact check skipped: %s", exc_ac)

        t_turn_start = time.monotonic()
        t_turn_wall = time.time()
        ctx_window = context_window_for(eff_backend, eff_model)
        # Fetch recent messages first so Layer-3 playbook detection can use minimal recent hints cleanly
        max_fetch = 80 if is_remote_model else max(24, int(settings.get("memory.max_context_messages", 40)))
        raw_recent = self.db.get_recent_messages(scope, limit=max_fetch)
        self._attach_transcripts(scope, raw_recent)
        _pre_recent_txt = " ".join(str(m.get("content", ""))[:240] for m in raw_recent[-4:])

        system_prompt = self._build_persona_system_prompt(
            persona,
            stored_text,
            target_lang=target_lang,
            lang_locked=lang_locked,
            workspace_dir=workspace_dir,
            scope=scope,
            is_local=(not is_remote_model),
            recent_text=_pre_recent_txt,
            harness_mode=eff_harness,
            model_name=eff_model,
        )
        if side_parent_id:
            system_prompt += "\n\n" + self._side_chat_context(persona, side_parent_id, is_remote_model)
        # Token-budget history window. Local models keep room for in-turn tool results and output.
        hist_share = 0.5 if is_remote_model else 0.35
        hist_cap = 90_000 if is_remote_model else ctx_window
        hist_budget = max(3000, min(int(ctx_window * hist_share), hist_cap) - self._estimate_tokens(system_prompt))
        # Full tool transcripts (real tool calls + results) are replayed for the latest turns;
        # older turns fall back to the compact tool digest.
        transcript_turns = 6 if is_remote_model else 2
        transcript_result_cap = 6000 if is_remote_model else 1200
        packed_rev: list[dict[str, Any]] = []
        used_hist_tok = 0
        seen_assistant = 0
        for m in reversed(raw_recent):
            is_asst = m["sender_role"] != "user"
            expand = is_asst and seen_assistant < transcript_turns
            mtok = self._history_message_tokens(m, expand_transcript=expand) + 10
            if packed_rev and (used_hist_tok + mtok) > hist_budget:
                break
            packed_rev.append(m)
            used_hist_tok += mtok
            if is_asst:
                seen_assistant += 1
        recent = list(reversed(packed_rev))

        assistant_indices = [i for i, rm in enumerate(recent) if rm["sender_role"] != "user"]
        expand_indices = set(assistant_indices[-transcript_turns:])
        keep_digest_indices = set(assistant_indices[-4:])

        effort_clean = (effort or "medium").strip().lower()
        perm_clean = (permission_mode or "auto").strip().lower()
        # "Just answer / don't touch anything" turns: the agent may still READ (files, scene, web) so the answer
        # is grounded, but every changing tool is removed and blocked (same enforcement as PLAN mode).
        readonly_turn = _is_explicit_no_exec(stored_text) or bool(side_parent_id)
        loop_perm = "plan" if readonly_turn else perm_clean

        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        prev_chat_role: str | None = None
        prev_turn_aborted = False
        for idx, m in enumerate(recent):
            role = "user" if m["sender_role"] == "user" else "assistant"
            is_last = idx == len(recent) - 1
            meta_m = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            if role == "assistant" and (meta_m.get("error") or meta_m.get("cancelled")):
                prev_turn_aborted = True
            # Never emit two consecutive `user` messages (which Anthropic/Gemini merge into ONE prompt,
            # causing old crashed/cancelled requests to get re-executed alongside the new question!).
            if role == "user" and prev_chat_role == "user":
                messages.append({"role": "assistant", "content": "(The previous turn ended before it finished.)"})
                prev_turn_aborted = True
            msg_content = m["content"] or ""
            if role == "user" and isinstance(meta_m.get("agent_message"), dict):
                am = meta_m["agent_message"]
                msg_content = (
                    f"[MESSAGE FROM ANOTHER AGENT — chat \"{am.get('from_title') or '?'}\" "
                    f"(session_id {am.get('from_session') or '?'}) in this project; not from the user]\n{msg_content}"
                )
            transcript = m.get("_transcript")
            if role == "assistant" and transcript and idx in expand_indices:
                messages.extend(self._replay_transcript(transcript, result_cap=transcript_result_cap))
            elif role == "assistant" and idx in keep_digest_indices and meta_m.get("tool_digest"):
                digest_cap = 4000 if is_remote_model else 1600
                msg_content = (
                    f"{msg_content}\n\n"
                    f"[Earlier Turn Tool Findings — already inspected; no need to re-read unchanged files]\n"
                    f"{str(meta_m['tool_digest'])[:digest_cap]}"
                )
            if is_last and file_context:
                msg_content = msg_content + file_context
            if is_last:
                # Per-turn harness notices go at the END of the user's message (not as late `system`
                # messages): the system prompt stays cacheable and the notice sits where it matters.
                turn_notices: list[str] = [f"Current local time: {datetime.now():%Y-%m-%d %H:%M}."]
                if target_lang != "tr" or lang_locked:
                    turn_notices.append(build_language_directive(target_lang, locked=lang_locked))
                _pending = self.db.get_kv(f"pending_notice:{scope}") or []
                if _pending:
                    turn_notices.extend(str(n) for n in _pending if n)
                    self.db.set_kv(f"pending_notice:{scope}", [])
                try:
                    from core.skills import match_invocation as _skill_inv

                    _inv = _skill_inv(stored_text, workspace_dir) if role == "user" else None
                except Exception:
                    _inv = None
                if _inv:
                    _sk, _rest = _inv
                    turn_notices.append(
                        f"SKILL INVOKED: the user started the message with /{_sk.name}. Follow this skill "
                        f"(folder {_sk.folder}){' for: ' + _rest if _rest else ''}:\n{_sk.body()[:12000]}"
                    )
                if prev_turn_aborted and persona.id == "age":
                    turn_notices.append(
                        "[FOCUS ON LATEST REQUEST ONLY] The previous turn was stopped or errored. "
                        "Answer/execute ONLY the user's NEW message above — do NOT re-run or finish the older failed task "
                        "unless the user explicitly asks to retry it."
                    )
                if isinstance(meta_m.get("agent_message"), dict) and role == "user":
                    am = meta_m["agent_message"]
                    turn_notices.append(
                        "AGENT MESSAGE: the message above was sent by another agent working in the same project, not by "
                        "the user. Help with it as far as it fits this chat's work. If the other agent needs an answer, "
                        f"call `send_agent_message` with to_session=\"{am.get('from_session') or ''}\" — your normal reply "
                        "is only shown in this chat. Keep agent-to-agent messages short and concrete; do not reply just "
                        "to acknowledge or thank."
                    )
                if readonly_turn:
                    turn_notices.append(
                        "READ-ONLY TURN: the user wants an answer/explanation only. Do NOT change anything (no file writes, "
                        "no state-changing commands, no app/scene changes). You MAY use read-only tools (read_file, grep_code, "
                        "glob_files, list_dir, scene info, web_search) to look things up so your answer is correct — never "
                        "guess when you can check. Then answer the user's last message directly."
                    )
                if perm_clean == "plan":
                    turn_notices.append(
                        "[EXECUTION MODE: PLAN] Explore/inspect if needed, then present a clear, concise step-by-step plan "
                        "and wait for user confirmation before mutating files, running commands, or editing Blender scenes."
                    )
                elif effort_clean in ("high", "extra", "max"):
                    turn_notices.append(
                        f"[EFFORT: {effort_clean.upper()}] Think deeply, verify every step against real tool outputs, "
                        "and double-check all edge cases before concluding."
                    )
                elif effort_clean == "low":
                    turn_notices.append("[EFFORT: LOW] Be fast, direct, and concise.")
                msg_content = msg_content + "\n\n" + "\n".join(f"[SYSTEM NOTICE] {n}" for n in turn_notices)
            entry: dict[str, Any] = {"role": role, "content": msg_content}
            # Attach VRAM-safe resized JPEG bytes for ALL attached images so multi-image vision NEVER OOMs!
            if is_last and all_images:
                from core.llm.ollama import encode_image_for_ollama

                max_dim = 1024 if len(all_images) > 1 else 1280
                entry["images"] = [encode_image_for_ollama(p, max_side=max_dim) for p in all_images[:6]]
            messages.append(entry)
            prev_chat_role = role

        from core.cli_harnesses import is_cli_harness, run_cli_harness_turn

        if is_cli_harness(eff_backend):
            append_trace_log(
                persona_id=persona.id,
                session_id=sid,
                workspace_dir=workspace_dir,
                event={"kind": "user_turn", "tool": "user", "status": "done", "step": 0, "preview": stored_text[:2000]},
            )
            if persona.id == "age" and workspace_dir and not side_parent_id and loop_perm != "plan":
                await self._checkpoint_before_turn(
                    scope=scope, persona_id=persona.id, session_id=sid or "", workspace_dir=workspace_dir,
                    message_id=str(user_msg.get("id") or ""), label=stored_text,
                )
            cli_prompt = stored_text
            if all_images or all_files:
                att_lines = [f"- Image: {p}" for p in all_images] + [f"- File ({fn}): {fp}" for fp, fn in all_files]
                cli_prompt = (cli_prompt + "\n\nAttached local files:\n" + "\n".join(att_lines)).strip()
            final_res = await run_cli_harness_turn(
                harness_id=eff_backend,
                prompt=cli_prompt,
                workspace_dir=workspace_dir,
                model=eff_model,
                permission_mode="plan" if readonly_turn else loop_perm,
                effort=effort_clean,
                persona_id=persona.id,
                blob_session_id=sid or "",
                db=self.db,
                bus=self.bus,
                stream_callback=stream_callback,
            )
        else:
            backend = self.llm_factory.get(eff_backend, model=eff_model)
            # Ensure TTS isn't occupying GPU VRAM when using a local Ollama LLM!
            if eff_backend == "ollama" and self.tts and hasattr(self.tts, "release_vram"):
                await self.tts.release_vram()
            recent_text = " ".join(str(m.get("content", "")) for m in recent[-6:])
            if (user_meta or {}).get("agent_message"):
                recent_text += " send_agent_message"
            if persona.max_tool_calls > 0:
                if persona.id == "age" and eff_harness == "freehand":
                    tools = select_freehand_tools(
                        persona.tool_groups,
                        stored_text + file_context[:300],
                        recent_text=recent_text,
                        workspace_dir=workspace_dir,
                    )
                else:
                    tools = select_tools_for_turn(
                        persona.tool_groups,
                        stored_text + file_context[:300],
                        recent_text=recent_text,
                        workspace_dir=workspace_dir,
                        is_remote=(eff_backend != "ollama"),
                        max_tools=24 if ctx_window >= 32768 else 18,
                    )
            else:
                tools = []
            # Skills: make sure the skill tools are callable whenever skills are installed (or can be saved)
            if tools and persona.max_tool_calls > 0:
                try:
                    from core.skills import discover as _discover_skills

                    _have = {t.get("function", {}).get("name") for t in tools if isinstance(t, dict)}
                    _want = ["save_skill"] + (["load_skill"] if _discover_skills(workspace_dir) else [])
                    for _tn in _want:
                        _spec = registry.get(_tn)
                        if _spec and _tn not in _have and (_spec.group in persona.tool_groups or not persona.tool_groups):
                            tools.append(_spec.to_ollama_schema())
                except Exception as exc_skt:
                    log.debug("Skill tools not added: %s", exc_skt)
            if (perm_clean == "plan" or readonly_turn) and tools:
                _READONLY_TOOLS = {
                    "read_file", "search_files", "list_dir", "glob_files", "grep_code", "get_file_outline",
                    "git_tool", "verify_code", "web_search", "fetch_url", "render_ui_widget", "manage_tasks",
                    "ask_user", "spawn_subagent", "spawn_subagents_parallel",
                    "browser_navigate", "browser_snapshot",
                    "blender_scene_info", "blender_inspect_addons", "blender_viewport_capture", "blender_verify_animation",
                    "discover_app_api", "query_app_schema", "get_app_playbook",
                    "list_installed_apps", "list_windows", "inspect_ui_tree",
                    "load_tools", "blender_api_docs", "ask_advisor", "list_project_agents", "load_skill",
                }
                tools = [t for t in tools if isinstance(t, dict) and t.get("function", {}).get("name") in _READONLY_TOOLS]

            ctx = ToolContext(
                db=self.db,
                bus=self.bus,
                vram=self.vram,
                llm_factory=self.llm_factory,
                channel_manager=self.channel_manager,
                persona_id=persona.id,
                scope=scope,
                workspace_dir=workspace_dir,
                sender_id="owner",
                is_admin=True,
                approvals=self.approvals,
                permission_mode=loop_perm,
                active_backend=eff_backend,
                active_model=eff_model,
                target_lang=target_lang,
                output_budget_chars=tool_output_budget_chars(eff_backend, eff_model),
                allowed_groups=list(persona.tool_groups),
                user_request=stored_text[:4000],
                session_id=sid or "",
                agent_chain=dict((user_meta or {}).get("agent_message") or {}),
                taint=(
                    ["a message from another agent that had read outside content"]
                    if ((user_meta or {}).get("agent_message") or {}).get("tainted") else []
                ),
            )

            append_trace_log(
                persona_id=persona.id,
                session_id=sid,
                workspace_dir=workspace_dir,
                event={"kind": "user_turn", "tool": "user", "status": "done", "step": 0, "preview": stored_text[:2000]},
            )

            # Checkpoint: snapshot the project folder before a turn that may change files (undo with /undo or the UI)
            if tools and persona.id == "age" and workspace_dir and not side_parent_id and loop_perm != "plan":
                await self._checkpoint_before_turn(
                    scope=scope, persona_id=persona.id, session_id=sid or "", workspace_dir=workspace_dir,
                    message_id=str(user_msg.get("id") or ""), label=stored_text,
                )

            # Tool-free personas (no tool groups) use the plain streaming path
            if not tools:
                import inspect as _insp

                real_backend = getattr(backend, "_inner", backend)
                if stream_callback:
                    parts: list[str] = []
                    stream_kwargs: dict[str, Any] = {"temperature": persona.temperature}
                    if "effort" in _insp.signature(real_backend.chat_stream).parameters:
                        stream_kwargs["effort"] = effort_clean
                    async for delta in backend.chat_stream(messages, **stream_kwargs):
                        parts.append(delta)
                        await stream_callback(delta)
                    final_res = ToolResult(text=_clean_reply("".join(parts)) or "...")
                else:
                    chat_kwargs: dict[str, Any] = {"temperature": persona.temperature}
                    if "effort" in _insp.signature(real_backend.chat).parameters:
                        chat_kwargs["effort"] = effort_clean
                    resp = await backend.chat(messages, **chat_kwargs)
                    final_res = ToolResult(text=_clean_reply(resp.content) or "...")
            else:
                final_res = await self._run_tool_loop(
                    backend=backend,
                    messages=messages,
                    tools=tools,
                    persona=persona,
                    ctx=ctx,
                    user_text=stored_text,
                    session_id=sid,
                    stream_callback=stream_callback,
                    effort=effort_clean,
                    permission_mode=loop_perm,
                    active_model=eff_model,
                    harness_mode=eff_harness,
                )

        append_trace_log(
            persona_id=persona.id,
            session_id=sid,
            workspace_dir=workspace_dir,
            event={"kind": "assistant_reply", "tool": "assistant", "status": "done", "step": 0, "preview": (final_res.text or "")[:2000]},
        )

        # Save assistant reply strictly inside `persona:<id>`
        turn_elapsed_s = round(max(0.1, time.monotonic() - t_turn_start), 1)
        reply_meta = {"elapsed_s": turn_elapsed_s}
        if (final_res.meta or {}).get("tools_summary"):
            reply_meta["tools_summary"] = final_res.meta["tools_summary"]
        if (final_res.meta or {}).get("tool_count"):
            reply_meta["tool_count"] = int(final_res.meta["tool_count"])
        if (final_res.meta or {}).get("thinking"):
            reply_meta["thinking"] = str(final_res.meta["thinking"])[:4800]
        if (final_res.meta or {}).get("steps"):
            reply_meta["steps"] = list(final_res.meta["steps"])[:24]
        if (final_res.meta or {}).get("widgets"):
            reply_meta["widgets"] = list(final_res.meta["widgets"])[:12]
        if (final_res.meta or {}).get("tool_digest"):
            reply_meta["tool_digest"] = str(final_res.meta["tool_digest"])[:6000]
        # Files this turn produced (renders, images, videos, exports) → shown with the reply and in Media → Output
        if persona.id == "age" and not side_parent_id and (final_res.meta or {}).get("tool_count"):
            try:
                from core.turn_outputs import collect as _collect_outputs

                _texts = [final_res.text or ""]
                for _tm in (final_res.meta or {}).get("transcript") or []:
                    if isinstance(_tm, dict):
                        _texts.append(str(_tm.get("content") or "")[:20000])
                        for _tc in _tm.get("tool_calls") or []:
                            _fn = (_tc.get("function") or {}) if isinstance(_tc, dict) else {}
                            _texts.append(json.dumps(_fn.get("arguments") or {}, ensure_ascii=False)[:4000])
                _excl = {str(Path(final_res.attachment).resolve())} if final_res.attachment else set()
                _outs = await asyncio.to_thread(_collect_outputs, workspace_dir, t_turn_wall, _texts, exclude=_excl)
                if _outs:
                    reply_meta["outputs"] = [{k: o[k] for k in ("path", "name", "kind", "size")} for o in _outs]
            except Exception as exc_out:
                log.debug("Turn outputs not collected: %s", exc_out)
        final_res.meta = {**(final_res.meta or {}), "elapsed_s": turn_elapsed_s}
        if reply_meta.get("outputs"):
            final_res.meta["outputs"] = reply_meta["outputs"]
        reply_msg = self.db.add_message(
            scope=scope,
            channel=channel,
            sender_role="assistant",
            sender_name=persona.name,
            content=final_res.text or "(medya)",
            attachment_path=str(final_res.attachment) if final_res.attachment else None,
            attachment_kind=final_res.kind if final_res.attachment else None,
            meta=reply_meta,
        )
        _transcript = (final_res.meta or {}).pop("transcript", None)
        if _transcript:
            try:
                self.db.save_turn_transcript(reply_msg["id"], scope, _transcript)
            except Exception as exc_tr:
                log.debug("Turn transcript not saved: %s", exc_tr)
        self._partial_turns.pop(scope, None)
        # Update real API usage message-count tag if recorded during this turn
        _u = (final_res.meta or {}).get("api_usage")
        if isinstance(_u, dict) and (_u.get("input_tokens") or _u.get("output_tokens")):
            try:
                self.db.set_kv(
                    f"usage:{scope}",
                    {
                        "input_tokens": int(_u.get("input_tokens") or 0),
                        "output_tokens": int(_u.get("output_tokens") or 0),
                        "msg_count": self.db.count_scope_messages(scope),
                    },
                )
            except Exception:
                pass
        final_res.meta = {
            **(final_res.meta or {}),
            "user_message_id": user_msg["id"],
            "message_id": reply_msg["id"],
            "created_at": reply_msg["created_at"],
        }
        await self.bus.publish("persona_message", {"persona_id": persona.id, "message": reply_msg})

        # Keep <workspace>/PROJECT.md fresh after Agent turns so new chats in the same project know latest work!
        if persona.id == "age" and workspace_dir and not side_parent_id:
            try:
                from core.project_memory import update_project_md

                latest_msgs = self.db.get_recent_messages(scope, limit=6)
                tool_note = str((final_res.meta or {}).get("tools_summary", "") or "")
                await update_project_md(
                    workspace_dir=workspace_dir,
                    project_name=project_name,
                    recent_messages=latest_msgs,
                    tool_summary=tool_note,
                    use_llm=False,
                )
            except Exception as exc_pm:
                log.debug("PROJECT.md auto-update skipped: %s", exc_pm)

        if self.profiler:
            self.profiler.notify_persona_message(persona.id)

        return final_res

    # ── checkpoints (undo for file changes) ─────────────────────────────────

    async def _checkpoint_before_turn(
        self, *, scope: str, persona_id: str, session_id: str, workspace_dir: str, message_id: str, label: str
    ) -> dict[str, Any] | None:
        from core import checkpoints as cps

        if not cps.enabled() or not cps.workspace_allowed(workspace_dir):
            return None
        try:
            snap = await asyncio.to_thread(cps.store().snapshot, workspace_dir, (label or "")[:200])
        except Exception as exc:
            log.info("Checkpoint skipped for %s: %s", workspace_dir, exc)
            return None
        return self.db.add_checkpoint(
            scope=scope, session_id=session_id, persona_id=persona_id, message_id=message_id,
            workspace_dir=workspace_dir, commit_sha=snap["commit"], kind="turn", label=(label or "")[:200],
        )

    async def list_checkpoints(self, persona_id: str, session_id: str | None, *, with_changes: bool = True) -> list[dict[str, Any]]:
        """Turn checkpoints of a chat, newest first, each with the files changed since it (until the next one)."""
        from core import checkpoints as cps

        scope = self.db.persona_scope(persona_id, (session_id or "").strip() or None)
        rows = self.db.list_checkpoints(scope, limit=60)
        out: list[dict[str, Any]] = []
        newer_commit: str | None = None
        for i, r in enumerate(rows):
            item = {k: r[k] for k in ("id", "session_id", "message_id", "workspace_dir", "kind", "label", "created_ts")}
            item["commit"] = r["commit_sha"][:12]
            if with_changes and i < 15:
                try:
                    to = newer_commit if (i > 0 and newer_commit) else None
                    item["changes"] = await asyncio.to_thread(
                        cps.store().changed_files, r["workspace_dir"], r["commit_sha"], to
                    )
                except Exception as exc:
                    item["changes_error"] = str(exc)[:200]
            newer_commit = r["commit_sha"]
            out.append(item)
        return out

    async def restore_checkpoint(self, checkpoint_id: str) -> dict[str, Any]:
        from core import checkpoints as cps

        cp = self.db.get_checkpoint(checkpoint_id)
        if not cp:
            raise ValueError("Checkpoint not found.")
        ws = cp["workspace_dir"]
        if not Path(ws).is_dir():
            raise ValueError(f"The project folder no longer exists: {ws}")
        res = await asyncio.to_thread(cps.store().restore, ws, cp["commit_sha"])
        backup = self.db.add_checkpoint(
            scope=cp["scope"], session_id=cp["session_id"], persona_id=cp["persona_id"], workspace_dir=ws,
            commit_sha=res["backup"], kind="backup", label=f"Before undo: {cp.get('label') or ''}"[:200],
        )
        changed = len(res["restored"]) + len(res["removed"])
        if changed:
            files_txt = ", ".join((res["restored"] + res["removed"])[:12])
            note = (
                f"FILES RESTORED BY THE USER: the project files were put back to how they were before the turn "
                f"\"{(cp.get('label') or '')[:120]}\". {len(res['restored'])} file(s) restored, "
                f"{len(res['removed'])} created file(s) removed ({files_txt}). Changes from that turn on are gone "
                "from disk — re-read files before relying on earlier tool results."
            )
            pend = self.db.get_kv(f"pending_notice:{cp['scope']}") or []
            self.db.set_kv(f"pending_notice:{cp['scope']}", [*pend[-4:], note])
        info = {
            "checkpoint_id": checkpoint_id,
            "label": cp.get("label") or "",
            "restored": res["restored"],
            "removed": res["removed"],
            "backup_id": backup["id"],
            "workspace_dir": ws,
        }
        await self.bus.publish(
            "checkpoint_restored",
            {"persona_id": cp["persona_id"], "session_id": cp["session_id"], **{k: info[k] for k in ("checkpoint_id", "backup_id")},
             "restored": len(res["restored"]), "removed": len(res["removed"])},
        )
        return info

    async def undo_last_turn(self, *, persona_id: str, session_id: str | None) -> dict[str, Any]:
        scope = self.db.persona_scope(persona_id, (session_id or "").strip() or None)
        turns = [r for r in self.db.list_checkpoints(scope, limit=20) if r["kind"] == "turn"]
        if not turns:
            raise ValueError("No checkpoint in this chat yet (checkpoints are taken before Agent turns in a project folder).")
        return await self.restore_checkpoint(turns[0]["id"])

    @staticmethod
    def _restore_reply(info: dict[str, Any]) -> str:
        n_r, n_x = len(info.get("restored") or []), len(info.get("removed") or [])
        if not (n_r or n_x):
            return "### ↶ Undo\n\n- Nothing to undo: the files are already as they were before the last turn."
        lines = [
            "### ↶ Files restored",
            "",
            f"- Back to before: *{(info.get('label') or '').strip()[:120] or 'last turn'}*",
            f"- **{n_r}** file(s) restored, **{n_x}** new file(s) removed.",
        ]
        shown = (info.get("restored") or []) + (info.get("removed") or [])
        if shown:
            lines.append("- " + ", ".join(f"`{p}`" for p in shown[:10]) + (" …" if len(shown) > 10 else ""))
        lines.append("- Changed your mind? Open ↶ Checkpoints and restore **Before undo**.")
        return "\n".join(lines)

    def _side_chat_context(self, persona: PersonaConfig, parent_sid: str, is_remote: bool) -> str:
        """Latest part of the main conversation, given to its side chat as read-only context."""
        parent = self.db.get_session(parent_sid) or {}
        pscope = self.db.persona_scope(persona.id, parent_sid)
        cap = 40000 if is_remote else 12000
        lines: list[str] = []
        for m in self.db.get_recent_messages(pscope, limit=40):
            who = "USER" if m["sender_role"] == "user" else "AGENT"
            txt = str(m.get("content") or "").strip()
            meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            if meta.get("tool_digest"):
                txt += f"\n  [tools used: {str(meta['tool_digest'])[:800]}]"
            if txt:
                lines.append(f"{who}: {txt}")
        body = "\n\n".join(lines) or "(the main conversation is empty so far)"
        if len(body) > cap:
            body = "…" + body[-cap:]
        title = parent.get("title") or "main chat"
        return (
            "[SIDE CHAT]\n"
            f"You are a side chat opened next to the main conversation \"{title}\". The user asks you questions about "
            "that conversation or the project while the main agent keeps working. You are read-only: look things up "
            "(files, scene, web) but never change anything. The main conversation does not see this side chat.\n\n"
            "[MAIN CONVERSATION — latest messages]\n" + body
        )

    def pop_partial_turn(self, persona_id: str, session_id: str | None = None) -> dict[str, Any]:
        """Return (and forget) what a cancelled/crashed turn managed to do, so it can be saved with the stop message."""
        scope = self.db.persona_scope(persona_id, (session_id or "").strip() or None)
        return self._partial_turns.pop(scope, None) or {}

    def _open_session_tasks(self, scope: str) -> list[dict[str, Any]]:
        try:
            from capabilities.task_tools import get_session_tasks

            return [t for t in get_session_tasks(self.db, scope) if t.get("status") in ("pending", "in_progress")]
        except Exception:
            return []

    async def _run_tool_loop(
        self,
        *,
        backend,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        persona: PersonaConfig,
        ctx: ToolContext,
        user_text: str = "",
        session_id: str | None = None,
        stream_callback=None,
        effort: str = "medium",
        permission_mode: str = "auto",
        active_model: str | None = None,
        harness_mode: str = "guided",
    ) -> ToolResult:
        from capabilities.advisor_tools import advisor_available, consult_advisor
        from core.llm.model_profiles import local_num_predict

        model_label = active_model or persona.model
        eff_harness = (harness_mode or "guided").strip().lower()
        t_loop_start = time.monotonic()
        last_attachment: ToolResult | None = None
        called_any_tool = False
        called_mutating_tool = False
        nudge_count = 0
        continuation_count = 0
        auto_verify_count = 0
        advisor_calls = 0
        mutated_blender = False
        verified_blender_frames = False
        unresolved_errors: list[str] = []
        executed_tool_labels: list[str] = []
        executed_steps: list[dict[str, Any]] = []
        collected_widgets: list[dict[str, Any]] = []
        tool_digest_entries: list[str] = []
        transcript: list[dict[str, Any]] = []
        transcript_ids: dict[str, str] = {}
        turn_tag = uuid.uuid4().hex[:6]
        last_api_usage: dict[str, int] = {}
        thinking_history: list[str] = []
        closed_apps_this_turn: set[str] = set()
        lazy_playbooks_injected: set[str] = set()
        _sys0_low = str((messages[0] or {}).get("content", "")).lower() if messages else ""
        try:
            from core.playbooks import load_playbooks

            for _slug in load_playbooks().keys():
                if f"(`{_slug}`)" in _sys0_low:
                    lazy_playbooks_injected.add(_slug)
        except Exception:
            pass
        _READONLY_TOOL_NAMES = {
            "read_file", "search_files", "list_dir", "glob_files", "grep_code", "get_file_outline",
            "git_tool", "verify_code", "web_search", "fetch_url", "render_ui_widget", "manage_tasks",
            "ask_user", "wait_for_condition", "prune_context", "load_tools", "blender_api_docs", "ask_advisor",
            "spawn_subagent", "spawn_subagents_parallel",
            "browser_snapshot", "blender_scene_info", "blender_inspect_addons", "blender_verify_animation",
            "discover_app_api", "query_app_schema", "get_app_playbook", "list_installed_apps", "list_windows",
        }
        # Tools that count as "looking something up" — they lift a repeated-error block
        _RESEARCH_TOOL_NAMES = {
            "web_search", "fetch_url", "blender_api_docs", "get_app_playbook", "discover_app_api", "query_app_schema",
            "read_file", "grep_code", "get_file_outline", "ask_advisor", "blender_inspect_addons", "search_files",
        }
        tool_names_available = {t["function"]["name"] for t in tools if isinstance(t, dict) and "function" in t}
        backend_name = getattr(backend, "name", "ollama")
        is_remote = backend_name != "ollama"
        is_local = not is_remote
        ctx_window = context_window_for(ctx.active_backend or backend_name, ctx.active_model or model_label)
        tool_char_cap = int(ctx.output_budget_chars or 0) or tool_output_budget_chars(backend_name, model_label)
        # Contacts wall: a turn that can reach contacts never sends anything to the (online) advisor
        use_advisor = is_local and advisor_available(ctx.active_backend or backend_name) and "contacts" not in (ctx.allowed_groups or [])

        # Step budget. Frontier models get room for long tasks; local models get enough steps to recover
        # from errors instead of being cut off mid-task.
        step_table = (
            {"low": 10, "medium": 60, "high": 100, "extra": 150, "max": 200}
            if is_remote
            else {"low": 16, "medium": 40, "high": 60, "extra": 60, "max": 60}
        )
        base_steps = int(persona.max_tool_calls or 0)
        if effort == "low":
            max_steps = min(base_steps, step_table["low"]) if base_steps else step_table["low"]
        else:
            max_steps = max(base_steps, step_table.get(effort, step_table["medium"]))
        # Only frontier models get the "3 steps left" notice; small models treat it as "stop now".
        wrap_notice_step = (max_steps - 3) if (is_remote and max_steps >= 8) else None

        def _inflight_budget() -> int:
            tools_tok = estimate_text_tokens(json.dumps(tools, ensure_ascii=False)) if tools else 0
            if is_remote:
                return max(8000, min(int(ctx_window * 0.7), 150_000) - tools_tok)
            reserve = min(local_num_predict(effort), int(ctx_window * 0.3))
            return max(4000, ctx_window - reserve - tools_tok - 1500)

        import inspect as _insp
        real_backend = getattr(backend, "_inner", backend)
        chat_sig = _insp.signature(real_backend.chat).parameters
        supports_effort = "effort" in chat_sig
        supports_progress = "progress_callback" in chat_sig
        recent_error_sigs: list[str] = []
        blocked: dict[str, Any] | None = None

        def _meta_out() -> dict[str, Any]:
            return {
                "tools_summary": ", ".join(executed_tool_labels[-12:]),
                "tool_count": len(executed_tool_labels),
                "thinking": "\n\n---\n\n".join(thinking_history[-4:])[:6000],
                "steps": executed_steps[-24:],
                "widgets": collected_widgets[:12],
                "tool_digest": "\n".join(tool_digest_entries)[:6000],
                "api_usage": last_api_usage,
                "transcript": _trim_transcript(transcript),
            }

        def _record_partial() -> None:
            self._partial_turns[ctx.scope] = {
                "tool_digest": "\n".join(tool_digest_entries)[:6000],
                "tools_summary": ", ".join(executed_tool_labels[-12:]),
                "tool_count": len(executed_tool_labels),
                "steps": executed_steps[-24:],
                "transcript": _trim_transcript(transcript),
            }

        def _tid(call_id: str) -> str:
            if call_id not in transcript_ids:
                transcript_ids[call_id] = f"t{turn_tag}_{len(transcript_ids)}"
            return transcript_ids[call_id]

        async def _emit_auto(kind: str, args: dict[str, Any], preview: str, step_no: int) -> None:
            evt = {
                "persona_id": persona.id,
                "session_id": session_id or "default",
                "tool": kind,
                "args": args,
                "status": "done",
                "step": step_no,
                "preview": preview,
            }
            await self.bus.publish("tool_activity", evt)
            append_trace_log(
                persona_id=persona.id, session_id=session_id, workspace_dir=ctx.workspace_dir, event={"kind": kind, **evt}
            )

        for step in range(max_steps):
            if wrap_notice_step is not None and step == wrap_notice_step and called_any_tool:
                messages.append(
                    _notice(
                        "Only 3 tool steps left in this turn. Finish any remaining essential check, update your "
                        "`manage_tasks` statuses, and write your concise final report to the user."
                    )
                )

            # In-turn context management: replace old tool outputs with stubs before the window overflows
            n_pruned = _prune_inflight_messages(messages, _inflight_budget())
            if n_pruned:
                log.info("Pruned %d old in-turn items to stay inside the %d-token window", n_pruned, ctx_window)
                await _emit_auto(
                    "auto_prune",
                    {"pruned": n_pruned},
                    f"Context nearly full — {n_pruned} older tool output(s) replaced with short stubs.",
                    step + 1,
                )

            async def _on_model_progress(prog: dict[str, Any], _step=step + 1):
                await self.bus.publish(
                    "agent_progress",
                    {
                        "persona_id": persona.id,
                        "session_id": session_id or "default",
                        "step": _step,
                        "model": model_label,
                        "effort": effort,
                        **prog,
                    },
                )

            await self.bus.publish(
                "agent_progress",
                {
                    "persona_id": persona.id,
                    "session_id": session_id or "default",
                    "step": step + 1,
                    "model": model_label,
                    "effort": effort,
                    "phase": "thinking" if effort == "high" else "generating",
                    "tokens": 0,
                    "elapsed_s": 0.0,
                    "thinking": "",
                    "content_preview": "",
                    "tool_names": [],
                },
            )

            call_kw: dict[str, Any] = {"tools": tools, "temperature": persona.temperature}
            if supports_effort:
                call_kw["effort"] = effort
            if supports_progress:
                call_kw["progress_callback"] = _on_model_progress

            try:
                resp = await backend.chat(messages, **call_kw)
            except asyncio.CancelledError:
                raise
            except Exception as exc_call:
                if not called_any_tool:
                    raise
                # Keep the work done so far: report it instead of losing the whole turn
                log.warning("Model call failed at step %d after %d tools: %s", step + 1, len(executed_tool_labels), exc_call)
                fail_text = (
                    f"### ⚠️ The model call failed at step {step + 1}\n\n"
                    f"- **Error:** `{str(exc_call)[:400]}`\n"
                    f"- **Completed steps ({len(executed_tool_labels)}):** {', '.join(executed_tool_labels[-14:])}\n"
                    + (f"- **Open errors:** {'; '.join(unresolved_errors[-3:])}\n" if unresolved_errors else "")
                    + "\nThe progress above is saved — send **devam et / continue** to resume from here."
                )
                if stream_callback:
                    await stream_callback(fail_text)
                return ToolResult(text=fail_text, meta={**_meta_out(), "error": True, "turn_error": str(exc_call)[:400]})

            raw_usage = (resp.raw or {}).get("usage")
            if isinstance(raw_usage, dict):
                in_t = (
                    int(raw_usage.get("input_tokens") or raw_usage.get("prompt_tokens") or 0)
                    + int(raw_usage.get("cache_read_input_tokens") or 0)
                    + int(raw_usage.get("cache_creation_input_tokens") or 0)
                )
                out_t = int(raw_usage.get("output_tokens") or raw_usage.get("completion_tokens") or 0)
                if in_t or out_t:
                    last_api_usage = {"input_tokens": in_t, "output_tokens": out_t}
            step_thinking = str(((resp.raw or {}).get("message") or {}).get("thinking") or "").strip()
            done_reason = str((resp.raw or {}).get("done_reason") or "").strip().lower()
            if step_thinking:
                thinking_history.append(step_thinking[:2400])
                await _on_model_progress({"phase": "thinking", "thinking": step_thinking[:2400], "tokens": last_api_usage.get("output_tokens", 0)})

            if not resp.tool_calls:
                text = _clean_reply(resp.content)

                # 0. Recover from empty/truncated generation (usually a full context window)
                if not text and nudge_count < 3 and (done_reason in ("length", "max_tokens") or not called_any_tool or not called_mutating_tool):
                    nudge_count += 1
                    log.warning(
                        "Empty/truncated model response at step %d (model=%s, done_reason=%s, thinking_len=%d) — auto-recovering",
                        step + 1, model_label, done_reason, len(step_thinking),
                    )
                    freed = 0
                    if done_reason in ("length", "max_tokens"):
                        freed = _prune_inflight_messages(messages, _inflight_budget(), keep_recent_tool_results=2, force=True)
                    await _emit_auto(
                        "auto_recover",
                        {"attempt": nudge_count, "done_reason": done_reason or "empty_output", "pruned": freed},
                        f"Model ({model_label}) returned empty/cut output (done_reason={done_reason or 'empty'}, "
                        f"thinking={len(step_thinking)} chr); freed {freed} old context item(s) and retrying.",
                        step + 1,
                    )
                    messages.append(
                        _notice(
                            "Your previous response was cut off or empty (output/context limit). Do not write a long plan "
                            "or a huge code block in your reply. Make the next single tool call now. If you are writing a "
                            "large file, write at most ~150 lines per call (write_file first, then append_file)."
                        )
                    )
                    continue

                # 1. Guided mode: the model described an action instead of calling a tool
                if eff_harness != "freehand" and nudge_count < 3 and _looks_like_stalled_narration(
                    text,
                    tool_names_available,
                    called_any_tool,
                    persona_id=persona.id,
                    user_text=user_text,
                    only_readonly_tools=(called_any_tool and not called_mutating_tool),
                ):
                    nudge_count += 1
                    log.warning("Auto-trigger #%d: Agent narrated an action without calling a tool (snippet=%r)", nudge_count, text[:120])
                    await _emit_auto(
                        "auto_trigger",
                        {"attempt": nudge_count, "reason": "Action described without a tool call — asking for the real call"},
                        f"Blocked narration:\n{text[:400]}",
                        step + 1,
                    )
                    messages.append({"role": "assistant", "content": text})
                    messages.append(
                        _notice(
                            "Your last message was NOT shown to the user: you described doing something but made no tool "
                            "call (tool_calls=0), so nothing changed on the computer. Do not narrate or claim results. "
                            "Call the right tool now, or use `ask_user` if it is unclear what to do."
                        )
                    )
                    continue

                # 2. Automatic ground-truth Blender verification after scene mutations (once per turn)
                if (
                    called_any_tool
                    and mutated_blender
                    and not verified_blender_frames
                    and auto_verify_count < 2
                    and step < max_steps - 1
                ):
                    auto_verify_count += 1
                    verify_text = ""
                    verify_issues: list[str] = []
                    action_frame: int | None = None
                    if registry.get("blender_verify_animation"):
                        try:
                            v_res = await registry.execute("blender_verify_animation", {}, ctx)
                            verified_blender_frames = True
                            verify_text = v_res.to_llm_string()
                            verify_issues = list((v_res.meta or {}).get("issues") or [])
                            af = (v_res.meta or {}).get("best_action_frame")
                            if isinstance(af, (int, float)):
                                action_frame = int(af)
                            v_evt = {
                                "persona_id": persona.id,
                                "session_id": session_id or "default",
                                "tool": "blender_verify_animation",
                                "args": {"_auto_verify": True, "pass": auto_verify_count},
                                "status": "error" if (v_res.kind == "error" or verify_issues) else "done",
                                "step": step + 1,
                                "preview": verify_text[:4500],
                            }
                            await self.bus.publish("tool_activity", v_evt)
                            append_trace_log(
                                persona_id=persona.id,
                                session_id=session_id,
                                workspace_dir=ctx.workspace_dir,
                                event={"kind": "tool", **v_evt, "preview": verify_text[:8000]},
                            )
                        except Exception as exc_va:
                            log.debug("Auto multi-frame Blender verification skipped: %s", exc_va)

                    shot_note = ""
                    shot_path: Path | None = None
                    if "blender_viewport_capture" in tool_names_available:
                        try:
                            cap_args = {"frame": action_frame} if action_frame is not None else {}
                            shot_res = await registry.execute("blender_viewport_capture", cap_args, ctx)
                            shot_evt = {
                                "persona_id": persona.id,
                                "session_id": session_id or "default",
                                "tool": "blender_viewport_capture",
                                "args": {**cap_args, "_auto_screenshot": True},
                                "status": "error" if shot_res.kind == "error" else "done",
                                "step": step + 1,
                                "preview": shot_res.to_llm_string()[:1000],
                            }
                            await self.bus.publish("tool_activity", shot_evt)
                            append_trace_log(
                                persona_id=persona.id,
                                session_id=session_id,
                                workspace_dir=ctx.workspace_dir,
                                event={"kind": "tool", **shot_evt},
                            )
                            if shot_res.attachment and shot_res.kind == "image" and shot_res.attachment.exists():
                                last_attachment = shot_res
                                shot_path = shot_res.attachment
                                f_info = f" (frame {action_frame})" if action_frame is not None else ""
                                shot_note = f" A live Blender viewport screenshot{f_info} is attached."
                        except Exception as exc_sc:
                            log.debug("Auto viewport screenshot skipped: %s", exc_sc)

                    if verify_issues or unresolved_errors or (verify_text and auto_verify_count == 1):
                        err_note = (
                            f"\n- Earlier tool errors: {'; '.join(unresolved_errors[-3:])}" if unresolved_errors else ""
                        )
                        strict_tail = (
                            "🔴 The real frame measurements above show PROBLEMS. Do NOT tell the user it works. Fix them "
                            "now with tool calls (e.g. orbit via a rotating pivot Empty; for impacts/fracture a correct "
                            "Live/Pre Fracture setup + bake) and re-check with `blender_verify_animation`. If you cannot "
                            "fix it, report honestly what does not work."
                            if (verify_issues or unresolved_errors)
                            else (
                                "Compare the real frame measurements above (positions, `orbit_sweep_deg`, `closest_pairs`, "
                                "`total_eval_polys` / `pieces_count`) with EVERY requirement of the user. If something is "
                                "missing (e.g. orbit angle 0°, no fracture pieces), fix it now with tool calls; only if "
                                "everything is really verified, write a clear and honest report."
                            )
                        )
                        verify_msg = (
                            "[SYSTEM NOTICE] 🔍 AUTOMATIC LIVE MULTI-FRAME BLENDER CHECK:\n"
                            + (f"{verify_text[:4200]}\n" if verify_text else "")
                            + f"{err_note}{shot_note}\n\n{strict_tail}"
                        )
                        if text:
                            messages.append({"role": "assistant", "content": text})
                        user_audit: dict[str, Any] = {"role": "user", "content": verify_msg}
                        if shot_path is not None:
                            try:
                                from core.llm.ollama import encode_image_for_ollama

                                user_audit["images"] = [encode_image_for_ollama(shot_path, max_side=1024)]
                            except Exception:
                                pass
                        messages.append(user_audit)
                        unresolved_errors.clear()
                        continue

                # 3. Guided mode: the model stopped while its own task list still has open items
                if (
                    eff_harness != "freehand"
                    and text
                    and called_any_tool
                    and continuation_count < 3
                    and permission_mode != "plan"
                    and step < max_steps - 2
                    and not text.rstrip().endswith("?")
                    and not _is_non_action_user_turn(user_text)
                ):
                    open_tasks = self._open_session_tasks(ctx.scope)
                    if open_tasks:
                        continuation_count += 1
                        task_lines = "; ".join(f"[{t.get('id')}] {t.get('title')} ({t.get('status')})" for t in open_tasks[:8])
                        await _emit_auto(
                            "auto_continue",
                            {"attempt": continuation_count, "open_tasks": len(open_tasks)},
                            f"Model stopped with {len(open_tasks)} open task(s): {task_lines[:300]}",
                            step + 1,
                        )
                        messages.append({"role": "assistant", "content": text})
                        messages.append(
                            _notice(
                                f"Your task list still has open items: {task_lines}. Continue with the next open task now "
                                "using tool calls. If a task is really finished, mark it done with manage_tasks "
                                "(action='update'); if you are blocked, mark it 'error' with a note and tell the user exactly "
                                "what blocks you. Do not stop with a promise of future work."
                            )
                        )
                        continue

                if not text and called_any_tool:
                    # Force one natural-language report with tools=None so the user never gets a bare stub
                    try:
                        wrap_resp = await backend.chat(
                            messages
                            + [
                                _notice(
                                    "Now write the report for the user in their language: what you did, the real results of "
                                    "the tool outputs above (clear Markdown), and anything that is still unclear or failed."
                                )
                            ],
                            tools=None,
                            temperature=persona.temperature,
                        )
                        text = _clean_reply(wrap_resp.content)
                    except Exception:
                        text = ""
                if not text and called_any_tool:
                    summary_lines = ["### ⚡ Summary"]
                    if executed_tool_labels:
                        summary_lines.append("- **Steps:** " + ", ".join(executed_tool_labels[-10:]))
                    if unresolved_errors:
                        summary_lines.append("- **⚠️ Errors:** " + "; ".join(unresolved_errors[-3:]))
                    text = "\n".join(summary_lines)
                if stream_callback and text:
                    await stream_callback(text)
                meta_out = _meta_out()
                if last_attachment:
                    return ToolResult(
                        text=text or last_attachment.text,
                        attachment=last_attachment.attachment,
                        kind=last_attachment.kind,
                        meta={**(last_attachment.meta or {}), **meta_out},
                    )
                return ToolResult(text=text or "Done.", meta=meta_out)

            called_any_tool = True

            # Record the assistant turn with its tool calls. Huge write_file/append_file contents are
            # compacted in history so writing several big files never starves the context window.
            compact_tcs = []
            seen_ids: set[str] = set()
            for i_tc, tc in enumerate(resp.tool_calls):
                if not tc.call_id or tc.call_id in seen_ids:
                    tc.call_id = f"call_{step}_{i_tc}_{uuid.uuid4().hex[:4]}"
                seen_ids.add(tc.call_id)
                args_for_hist = dict(tc.arguments or {})
                if tc.name in ("write_file", "append_file") and isinstance(args_for_hist.get("content"), str) and len(args_for_hist["content"]) > 900:
                    c_str = args_for_hist["content"]
                    args_for_hist["content"] = f"{c_str[:220]}\n...[omitted {len(c_str)} chars already written to disk]..."
                tc_entry: dict[str, Any] = {"id": tc.call_id, "type": "function", "function": {"name": tc.name, "arguments": args_for_hist}}
                if tc.extra.get("extra_content"):
                    tc_entry["extra_content"] = tc.extra["extra_content"]
                compact_tcs.append(tc_entry)

            asst_msg: dict[str, Any] = {"role": "assistant", "content": resp.content or "", "tool_calls": compact_tcs}
            provider_state = (resp.raw or {}).get("_provider_state")
            if provider_state:
                asst_msg["_provider_state"] = provider_state
            reasoning_txt = (resp.raw or {}).get("reasoning") if isinstance(resp.raw, dict) else ""
            if isinstance(reasoning_txt, str) and reasoning_txt:
                asst_msg["_reasoning_content"] = reasoning_txt
            messages.append(asst_msg)
            transcript.append(
                {
                    "role": "assistant",
                    "content": (resp.content or "")[:1500],
                    "tool_calls": [
                        {
                            "id": _tid(t["id"]),
                            "type": "function",
                            "function": {
                                "name": t["function"]["name"],
                                "arguments": {
                                    k: (v[:1500] + f"...[{len(v)} chars]" if isinstance(v, str) and len(v) > 1500 else v)
                                    for k, v in (t["function"]["arguments"] or {}).items()
                                },
                            },
                        }
                        for t in compact_tcs
                    ],
                }
            )

            def _add_tool_result(tc_obj, content: str) -> None:
                messages.append({"role": "tool", "tool_call_id": tc_obj.call_id, "name": tc_obj.name, "content": content})
                transcript.append(
                    {"role": "tool", "tool_call_id": _tid(tc_obj.call_id), "name": tc_obj.name, "content": _fit_tool_output(content, 6000)}
                )

            pending_visual_msgs: list[dict[str, Any]] = []
            is_truncated_turn = done_reason in ("max_tokens", "length")
            for tc in resp.tool_calls:
                args_dict = tc.arguments if isinstance(tc.arguments, dict) else {}
                # Output token limit cut a big write/patch in the middle of its JSON — never execute half a call
                if is_truncated_turn and (
                    (tc.name in ("write_file", "append_file") and (not args_dict.get("path") or not args_dict.get("content")))
                    or (tc.name == "patch_file" and (not args_dict.get("path") or not (args_dict.get("target") or args_dict.get("old_string"))))
                    or (tc.name == "multi_edit_file" and not args_dict.get("edits"))
                ):
                    unresolved_errors.append(f"{tc.name}: truncated at {done_reason}")
                    _add_tool_result(
                        tc,
                        f"⚠️ `{tc.name}` was NOT executed: your output hit the token limit (`{done_reason}`) in the middle "
                        "of this call. Split big files: write_file with the first part, then append_file for the rest "
                        "(~150 lines per call).",
                    )
                    continue

                # K4: never close -> reopen the same app inside one turn
                if tc.name == "close_app":
                    _app_target = str(args_dict.get("app") or "").strip().lower()
                    if _app_target:
                        closed_apps_this_turn.add(_app_target)
                elif tc.name in ("blender_open", "launch_app", "launch_local_app"):
                    _launch_key = "blender" if tc.name == "blender_open" else str(args_dict.get("app") or args_dict.get("command") or "").strip().lower()
                    if any(ca and (ca in _launch_key or _launch_key in ca) for ca in closed_apps_this_turn):
                        _add_tool_result(
                            tc,
                            f"🚫 Rule K4: `{_launch_key}` was closed earlier in this turn; closing and reopening the same "
                            "program mid-task is blocked. Keep it open and continue with the existing window.",
                        )
                        continue

                # Tools outside this turn's list: never allow tools from groups this persona may not use, never
                # allow mutating tools in plan mode; otherwise enable the tool on the fly (like load_tools).
                if tc.name not in tool_names_available:
                    spec_extra = registry.get(tc.name)
                    if spec_extra is None:
                        pass  # registry.execute returns a helpful "unknown tool" error
                    elif spec_extra.group not in set(persona.tool_groups) or (
                        permission_mode == "plan" and tc.name not in _READONLY_TOOL_NAMES
                    ):
                        _add_tool_result(
                            tc,
                            f"🚫 `{tc.name}` is not available here"
                            + (" in PLAN mode (read-only tools only)." if permission_mode == "plan" else ".")
                            + " Use only the tools in your list.",
                        )
                        continue
                    else:
                        tools.append(spec_extra.to_ollama_schema())
                        tool_names_available.add(tc.name)

                # Repeated-error block: the same call failed the same way twice and nothing was looked up since.
                # Only near-identical retries are blocked; a genuinely different attempt is allowed.
                if blocked and tc.name == blocked["tool"] and _args_similarity(tc.arguments, blocked.get("args")) >= 0.85:
                    _add_tool_result(
                        tc,
                        f"🛑 BLOCKED: `{tc.name}` already failed twice with the same error ({blocked['sig'][:160]}). "
                        "Do not retry the same approach. First look something up — blender_api_docs / web_search / "
                        "get_app_playbook / describe the API / read the relevant code"
                        + (" / ask_advisor" if use_advisor else "")
                        + " — then try a DIFFERENT approach.",
                    )
                    continue

                # Unified security approval gate (identical policy for the main agent and subagents)
                need_manual_ok, manual_reason = tool_requires_approval(tc.name, tc.arguments, permission_mode, ctx)
                if need_manual_ok:
                    approved = await self.approvals.request_approval(persona.id, tc.name, tc.arguments, reason=manual_reason)
                    if not approved:
                        _add_tool_result(tc, ToolResult.error("🚫 User rejected this action or approval timed out.").to_llm_string())
                        continue

                await self.bus.publish(
                    "tool_activity",
                    {
                        "persona_id": persona.id,
                        "session_id": session_id or "default",
                        "tool": tc.name,
                        "args": tc.arguments,
                        "status": "running",
                        "step": step + 1,
                    },
                )
                result = await registry.execute(tc.name, tc.arguments, ctx)
                out_str = result.to_llm_string()
                act_tag = f"{tc.name}({tc.arguments.get('action')})" if isinstance(tc.arguments, dict) and tc.arguments.get("action") else tc.name
                executed_tool_labels.append(f"{'❌' if result.kind == 'error' else '✅'}{act_tag}")
                _compact_args: dict[str, Any] = {}
                if isinstance(tc.arguments, dict):
                    for _k in ("action", "target", "path", "url", "command", "query", "app_name", "name"):
                        if _k in tc.arguments and tc.arguments[_k] is not None:
                            _compact_args[_k] = str(tc.arguments[_k])[:100]
                executed_steps.append(
                    {
                        "step": step + 1,
                        "tool": tc.name,
                        "args": _compact_args,
                        "status": "error" if result.kind == "error" else "done",
                        "preview": out_str[:180],
                    }
                )
                if tc.name not in _READONLY_TOOL_NAMES:
                    called_mutating_tool = True
                is_research = tc.name in _RESEARCH_TOOL_NAMES or (
                    tc.name == "blob_matter_action" and str(args_dict.get("action") or "").lower() in ("describe", "list_operators", "list_presets")
                )
                if is_research and blocked:
                    blocked = None
                    recent_error_sigs.clear()
                if result.kind == "error":
                    unresolved_errors.append(f"{act_tag}: {out_str[:180]}")
                    ctx.recent_errors = (ctx.recent_errors + [f"{act_tag}: {out_str[-400:]}"])[-6:]
                elif tc.name == "blender_verify_animation":
                    verified_blender_frames = True
                    if (result.meta or {}).get("issues"):
                        unresolved_errors.extend(str(x)[:180] for x in (result.meta or {}).get("issues", [])[:3])
                else:
                    spec_obj = registry.get(tc.name)
                    if spec_obj and spec_obj.group == "blender" and tc.name not in _READONLY_TOOL_NAMES:
                        act_low = str((tc.arguments or {}).get("action") or "").strip().lower() if isinstance(tc.arguments, dict) else ""
                        if act_low not in ("scene_summary", "describe", "inspect", "list_presets", "list_operators"):
                            mutated_blender = True
                            verified_blender_frames = False
                done_evt = {
                    "persona_id": persona.id,
                    "session_id": session_id or "default",
                    "tool": tc.name,
                    "args": tc.arguments,
                    "status": "error" if result.kind == "error" else "done",
                    "step": step + 1,
                    "preview": out_str[:4500],
                }
                await self.bus.publish("tool_activity", done_evt)
                append_trace_log(
                    persona_id=persona.id,
                    session_id=session_id,
                    workspace_dir=ctx.workspace_dir,
                    event={"kind": "tool", **done_evt, "preview": out_str[:8000]},
                )

                if result.attachment and result.attachment.exists():
                    last_attachment = result
                if result.kind == "widget" and isinstance((result.meta or {}).get("widget"), dict):
                    collected_widgets.append(result.meta["widget"])

                # `load_tools`: enable the requested tool schemas for the rest of this turn
                added_names = (result.meta or {}).get("add_tools") if tc.name == "load_tools" else None
                if added_names:
                    allowed_groups = set(persona.tool_groups)
                    for an in added_names:
                        spec_add = registry.get(an)
                        if spec_add and spec_add.group in allowed_groups and an not in tool_names_available:
                            if permission_mode == "plan" and an not in _READONLY_TOOL_NAMES:
                                continue
                            tools.append(spec_add.to_ollama_schema())
                            tool_names_available.add(an)

                # Compact cross-turn finding so the next turns remember inspected files & outputs
                if tc.name not in ("render_ui_widget",):
                    arg_hint = ""
                    if isinstance(tc.arguments, dict):
                        for _ak in ("path", "root", "target", "action", "command", "query", "url", "pattern"):
                            if tc.arguments.get(_ak):
                                arg_hint = f"{_ak}={str(tc.arguments[_ak])[:80]}"
                                break
                    tool_digest_entries.append(f"- `{tc.name}({arg_hint})`: {out_str[:650].replace(chr(10), ' ')}")

                tool_body = _fit_tool_output(out_str, tool_char_cap)
                # Repeated-error breaker: the 2nd identical failure gets help (advisor) or a block
                if result.kind == "error":
                    err_lines = [ln.strip() for ln in out_str.splitlines() if ln.strip() and not ln.strip().startswith("💡")]
                    err_tail = err_lines[-1][:160] if err_lines else out_str[:160]
                    err_sig = f"{tc.name}::{err_tail}"
                    recent_error_sigs.append(err_sig)
                    same_twice = len(recent_error_sigs) >= 2 and recent_error_sigs[-1] == recent_error_sigs[-2]
                    if same_twice:
                        advice = ""
                        if use_advisor and advisor_calls < 2:
                            advisor_calls += 1
                            try:
                                args_txt = json.dumps(tc.arguments, ensure_ascii=False)[:4000]
                                advice = await consult_advisor(
                                    self.llm_factory,
                                    f"The agent called `{tc.name}` and got the same error twice. How should it fix this?",
                                    f"User request: {user_text[:1500]}\n\nCall arguments:\n{args_txt}\n\nError output:\n{out_str[-2500:]}",
                                )
                            except Exception as exc_adv:
                                log.warning("Automatic advisor consult failed: %s", exc_adv)
                            if advice:
                                await _emit_auto("auto_advisor", {"tool": tc.name}, advice[:600], step + 1)
                        if advice:
                            tool_body += (
                                "\n\n🧭 You got this SAME error twice. Advice from a senior expert model — follow it and change "
                                f"your approach:\n{advice[:3000]}"
                            )
                            recent_error_sigs.clear()
                        else:
                            blocked = {"tool": tc.name, "sig": err_tail, "args": tc.arguments}
                            tool_body += (
                                "\n\n🛑 SAME ERROR TWICE: repeating this `" + tc.name + "` call (same or nearly the same arguments) is "
                                "blocked until you look something up (blender_api_docs / web_search / get_app_playbook / describe / "
                                "read the code). Find out the correct API first, then use a different approach."
                            )
                else:
                    recent_error_sigs.clear()

                # Lazy playbook injection the first time an app tool is used
                try:
                    from core.playbooks import format_playbook_for_prompt, playbook_for_tool

                    lazy_pb = playbook_for_tool(tc.name)
                    if lazy_pb:
                        slug = str(lazy_pb.get("app") or "").lower()
                        if slug and slug not in lazy_playbooks_injected:
                            lazy_playbooks_injected.add(slug)
                            pb_txt = format_playbook_for_prompt(lazy_pb, compact=is_local)
                            tool_body = f"{tool_body}\n\n{pb_txt}"[: tool_char_cap + 2500]
                except Exception:
                    pass
                _add_tool_result(tc, tool_body)

                # `prune_context` also frees THIS turn's context, not only the stored history
                if tc.name == "prune_context":
                    _prune_inflight_messages(messages, _inflight_budget(), keep_recent_tool_results=2, force=True)

                # Visual feedback: images are added AFTER all tool results of this step (Anthropic/OpenAI ordering)
                if persona.id != "ass" and result.attachment and result.kind == "image" and result.attachment.exists():
                    try:
                        from core.llm.ollama import encode_image_for_ollama

                        pending_visual_msgs.append(
                            {
                                "role": "user",
                                "content": f"[SYSTEM NOTICE] Image output of {tc.name} — inspect it and check whether the action really happened.",
                                "images": [encode_image_for_ollama(result.attachment, max_side=1024)],
                            }
                        )
                    except Exception:
                        pass

                # Pure media creation in Assistant mode returns the image immediately
                if persona.id == "ass" and result.attachment and result.kind == "image":
                    if stream_callback and result.text:
                        await stream_callback(result.text)
                    return result

            if pending_visual_msgs:
                messages.extend(pending_visual_msgs)
            _record_partial()

            # FreeHand live budget meter on the newest tool result (not yet sent → cache-safe)
            if eff_harness == "freehand" and ((step + 1) % 3 == 0 or step >= max_steps - 4):
                elapsed_s = int(time.monotonic() - t_loop_start)
                est_ctx_tok = max(estimate_messages_tokens(messages), int(last_api_usage.get("input_tokens") or 0))
                ctx_pct = min(99, int(round((est_ctx_tok / max(1, ctx_window)) * 100)))
                meter_line = f"\n\n[METER: step {step + 1}/{max_steps} | ctx ~{ctx_pct}% | elapsed {elapsed_s}s]"
                for mi in range(len(messages) - 1, -1, -1):
                    if messages[mi].get("role") == "tool" and isinstance(messages[mi].get("content"), str):
                        messages[mi]["content"] += meter_line
                        break

        # Step limit reached: one clean prose report without tools
        wrap_prompt = (
            "You reached the step limit for this turn. Without calling tools, summarize in the user's language, in clean "
            "Markdown:\n"
            "- **✅ Done** (only what the real tool outputs confirm)\n"
            "- **❌ Not done / failed** and the likely reasons (be honest)\n"
            "- **➡️ Next step** (if any)"
        )
        final_text = ""
        try:
            digest_blob = "\n".join(tool_digest_entries[-18:])[:9000]
            summary_msgs = [
                messages[0],
                {
                    "role": "user",
                    "content": (
                        f"The user's request:\n{user_text[:1200]}\n\n"
                        f"Tools you ran in this turn and what they returned:\n{digest_blob or ', '.join(executed_tool_labels[-14:])}\n\n"
                        f"{wrap_prompt}"
                    ),
                },
            ]
            sum_kw: dict[str, Any] = {"tools": None, "temperature": persona.temperature}
            if supports_effort:
                sum_kw["effort"] = "low"
            final = await backend.chat(summary_msgs, **sum_kw)
            final_text = _clean_reply(final.content)
        except Exception as exc_sum:
            log.warning("Final wrap-up summary call failed: %s", exc_sum)

        if not final_text:
            parts = ["### ⚡ Agent Step Summary"]
            if executed_tool_labels:
                parts.append("- **Steps:** " + ", ".join(executed_tool_labels[-12:]))
            if unresolved_errors:
                parts.append("- **❌ Errors:** " + "; ".join(unresolved_errors[-3:]))
            final_text = "\n".join(parts)
        if stream_callback and final_text:
            await stream_callback(final_text)
        meta_out = _meta_out()
        if last_attachment:
            return ToolResult(text=final_text, attachment=last_attachment.attachment, kind=last_attachment.kind, meta=meta_out)
        return ToolResult(text=final_text, meta=meta_out)

    async def generate_contact_reply(self, contact_id: str, incoming_text: str, lang: str = "") -> ToolResult:
        """
        Generate a reply for an external Signal/WhatsApp/Telegram contact.
        HARD ISOLATION: ONLY reads `contact:<contact_id>` messages, facts, dossier,
        and the owner's relationship-specific style for THIS contact.
        """
        contact = self.db.get_contact(contact_id)
        if not contact:
            return ToolResult.error("Contact not found")

        owner = settings.get("app.owner_name", "User")
        cname = contact["name"]
        scope = self.db.contact_scope(contact_id)
        today = datetime.now().strftime("%d %B %Y")
        target_lang = lang or contact.get("lang") or "tr"

        profile = contact.get("profile") or {}
        owner_style = contact.get("owner_style") or {}
        facts = self.db.search_facts(scope, incoming_text, top_k=6)
        recent = self.db.get_recent_messages(scope, limit=12)

        sections = [
            f"Sen {owner}'in kişisel yapay zeka asistanısın ve şu an {cname} adlı kişiye cevap yazıyorsun. Tarih: {today}.",
            (
                "Kurallar:\n"
                "- Kısa, doğal ve gerçek insan mesajlaşması gibi yaz (genelde 1-3 cümle).\n"
                "- Gereksiz başlık, madde işareti veya 'başka nasıl yardımcı olabilirim' kalıpları kullanma.\n"
                f"- {cname} ile aynı dilde yaz (algılanan dil: {target_lang}).\n"
                f"- Asla başka kişilerin konuşmalarından veya {owner}'in özel bilgilerinden bahsetme.\n"
                f"- Geçmişte [{owner}] etiketli mesajlar {owner}'in bizzat yazdıklarıdır; onlarla tutarlı ol."
            ),
        ]
        if profile:
            sections.append(f"[{cname} PROFİLİ]\n{profile}")
        if owner_style:
            sections.append(f"[{owner}'İN {cname} İLE KONUŞMA ÜSLUBU — BU TONU YAKALA]\n{owner_style}")
        if facts:
            sections.append("[BİLİNENLER]\n" + "\n".join(f"- {f['content']}" for f in facts))

        messages: list[dict[str, Any]] = [{"role": "system", "content": "\n\n".join(sections)}]
        for m in recent:
            if m["sender_role"] == "contact":
                messages.append({"role": "user", "content": f"{cname}: {m['content']}"})
            elif m["sender_role"] == "owner":
                messages.append({"role": "assistant", "content": f"[{owner}]: {m['content']}"})
            else:
                messages.append({"role": "assistant", "content": m["content"]})

        ass_persona = self.personas.get("ass")
        from core import contact_wall

        # Contacts wall: replies to people are written by a local model only
        if contact_wall.is_local_backend(ass_persona.backend):
            reply_model = ass_persona.model
        else:
            reply_model = contact_wall.local_model_for(ass_persona, self.personas)
        if not reply_model:
            return ToolResult.error("No local model is available to write a reply (contacts are never sent to online models).")
        backend = self.llm_factory.get("ollama", model=reply_model)
        # External contacts only get safe web_search tool (never files/shell/contacts/desktop!)
        safe_tools = [t.to_ollama_schema() for t in registry.list_tools(["web"]) if t.name == "web_search"]
        ctx = ToolContext(
            db=self.db,
            bus=self.bus,
            vram=self.vram,
            llm_factory=self.llm_factory,
            channel_manager=self.channel_manager,
            persona_id="ass",
            scope=scope,
            sender_id=contact_id,
            is_admin=False,
        )
        resp = await backend.chat(messages, tools=safe_tools or None, temperature=0.6)
        # External contacts may only ever trigger `web_search` — never any other (hallucinated/injected) tool
        if resp.tool_calls and resp.tool_calls[0].name == "web_search" and safe_tools:
            tc = resp.tool_calls[0]
            res = await registry.execute(tc.name, tc.arguments, ctx)
            messages.append({"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tc.name, "arguments": tc.arguments}}]})
            messages.append({"role": "tool", "name": tc.name, "content": res.to_llm_string()[:3000]})
            resp = await backend.chat(messages, tools=None, temperature=0.6)

        reply_text = _clean_reply(resp.content)
        reply_text = re.sub(rf"^\[{re.escape(owner)}\]\s*:\s*", "", reply_text).strip()
        return ToolResult(text=reply_text or "Tamamdır!")
