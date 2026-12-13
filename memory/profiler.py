"""
Blob Assistant — Real-Time Incremental Background Profiler.

Continuously analyzes conversations to build:
  1. Per-Contact Dossiers (relationship, traits, topics, open commitments, language)
  2. Relationship-Specific Owner Style (how the owner talks to THIS specific person)
  3. Owner Profile (the owner's preferences, projects, habits — only for personas allowed to see it)
  4. Isolated Persona Memories (each persona remembers things ONLY inside its own `persona:<id>`)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from config.settings import settings
from memory.db import MemoryDB

log = logging.getLogger("my_assistant.profiler")


def _extract_json(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    cleaned = re.sub(r"<\s*think\s*>.*?<\s*/\s*think\s*>", "", raw, flags=re.I | re.S).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.M).strip()
    m = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


class BackgroundProfiler:
    """Runs periodically in the background without blocking live chats."""

    def __init__(self, db: MemoryDB, llm_factory) -> None:
        self.db = db
        self.llm_factory = llm_factory
        self._task: asyncio.Task | None = None
        self._persona_msg_counts: dict[str, int] = {}

    def start(self, interval_seconds: int = 45) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop(interval_seconds))

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def notify_persona_message(self, persona_id: str) -> None:
        self._persona_msg_counts[persona_id] = self._persona_msg_counts.get(persona_id, 0) + 1

    async def _loop(self, interval: int) -> None:
        while True:
            try:
                await asyncio.sleep(interval)
                await self.run_once()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning("Background profiler tick error: %s", exc)

    async def run_once(self) -> dict[str, int]:
        burst = int(settings.get("memory.profile_burst_messages", 8))
        idle = int(settings.get("memory.profile_idle_seconds", 180))
        updated_contacts = 0
        updated_personas = 0

        # 1. Update dirty contacts
        dirty = self.db.get_contacts_needing_profile(burst_threshold=burst, idle_seconds=idle)
        for contact in dirty:
            try:
                ok = await self.profile_contact(contact["id"])
                if ok:
                    updated_contacts += 1
            except Exception as exc:
                log.warning("Contact profile failed (%s): %s", contact["name"], exc)

        # 2. Extract isolated facts for any persona that had a conversation burst
        for pid, count in list(self._persona_msg_counts.items()):
            if count >= burst:
                self._persona_msg_counts[pid] = 0
                try:
                    ok = await self.extract_persona_facts(pid)
                    if ok:
                        updated_personas += 1
                except Exception as exc:
                    log.warning("Persona fact extraction failed (%s): %s", pid, exc)

        return {"contacts": updated_contacts, "personas": updated_personas}

    async def _resolve_background_model(self) -> str | None:
        raw = str(settings.get("llm.background_model", "auto") or "auto").strip()
        ollama = self.llm_factory.get("ollama")
        if raw and raw.lower() != "auto" and raw not in getattr(self, "_missing_bg_models", set()):
            return raw
        # Prefer a chat model ALREADY loaded in VRAM so background profiling never evicts the user's active model!
        try:
            r = await ollama._client.get(f"{ollama.base_url}/api/ps", timeout=3.0)
            if r.status_code == 200:
                for m in r.json().get("models") or []:
                    nm = str(m.get("name") or "")
                    low = nm.lower()
                    if nm and "embed" not in low and "bge-" not in low:
                        return nm
        except Exception:
            pass
        # Otherwise pick the smallest installed non-embedding model
        try:
            models = await ollama.list_models()
        except Exception:
            models = []
        candidates = [
            m for m in models
            if m.get("name") and "embed" not in str(m.get("name", "")).lower() and "bge-" not in str(m.get("name", "")).lower()
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda m: float(m.get("size_gb") or 999.0))
        return str(candidates[0]["name"])

    async def _chat_background(self, system: str, prompt: str) -> str:
        bg_model = await self._resolve_background_model()
        if not bg_model:
            return ""
        backend = self.llm_factory.get("ollama", model=bg_model)
        try:
            resp = await backend.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
                effort="low",
            )
            return resp.content or ""
        except Exception as exc:
            if "404" in str(exc) or "not found" in str(exc).lower():
                if not hasattr(self, "_missing_bg_models"):
                    self._missing_bg_models = set()
                self._missing_bg_models.add(bg_model)
                fallback = await self._resolve_background_model()
                if fallback and fallback != bg_model:
                    log.info("Background model %s unavailable; falling back to %s", bg_model, fallback)
                    resp = await self.llm_factory.get("ollama", model=fallback).chat(
                        [
                            {"role": "system", "content": system},
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.2,
                        effort="low",
                    )
                    return resp.content or ""
                return ""
            raise

    async def profile_contact(self, contact_id: str) -> bool:
        contact = self.db.get_contact(contact_id)
        if not contact:
            return False
        scope = self.db.contact_scope(contact_id)
        msgs = self.db.get_recent_messages(scope, limit=40)
        # A handful of messages says nothing reliable about a person: wait for a real conversation
        if not msgs or len(msgs) < int(settings.get("memory.profile_min_messages", 10)):
            return False

        owner = settings.get("app.owner_name", "User")
        cname = contact["name"]
        transcript_lines = []
        for m in msgs:
            who = owner if m["sender_role"] == "owner" else (cname if m["sender_role"] == "contact" else "Asistan")
            transcript_lines.append(f"[{m['channel']}] {who}: {m['content'][:300]}")
        transcript = "\n".join(transcript_lines)

        system = (
            f"You analyze conversations between {owner} and {cname}. "
            "Extract accurate, grounded insights ONLY from the messages provided; leave a field empty rather than guess. "
            f"Write every text value in the language {owner} writes in these messages. "
            "Return STRICT valid JSON only, no markdown."
        )
        prompt = f"""Existing contact profile:
{json.dumps(contact.get("profile", {}), ensure_ascii=False)}

Existing owner communication style with {cname}:
{json.dumps(contact.get("owner_style", {}), ensure_ascii=False)}

Recent messages:
{transcript}

Return ONLY this JSON object:
{{
  "profile": {{
    "summary": "3-5 sentence summary of {cname} and relationship with {owner}",
    "relationship": "friend / family / colleague / partner / acquaintance / client",
    "communication_style": "how {cname} writes (length, tone, emoji, humor)",
    "topics": ["topic1", "topic2"],
    "traits": ["trait1", "trait2"],
    "commitments": ["any pending promises, plans, dates"],
    "language": "tr / en / de / etc."
  }},
  "owner_style": {{
    "tone": "how {owner} talks specifically to {cname} (casual/formal/playful/warm/brief)",
    "typical_length": "short / medium / long",
    "patterns": "notable phrases, greetings, or emoji habits {owner} uses with {cname}"
  }},
  "facts": [
    {{"category": "bio|work|preference|plan|relationship", "content": "atomic fact about {cname}"}}
  ]
}}"""
        raw = await self._chat_background(system, prompt)
        parsed = _extract_json(raw)
        if not parsed:
            return False

        profile = parsed.get("profile") if isinstance(parsed.get("profile"), dict) else None
        owner_style = parsed.get("owner_style") if isinstance(parsed.get("owner_style"), dict) else None
        lang = (profile or {}).get("language") or contact.get("lang") or ""

        self.db.update_contact(
            contact_id,
            profile=profile,
            owner_style=owner_style,
            lang=lang,
            reset_dirty=True,
        )

        for fact in parsed.get("facts") or []:
            if isinstance(fact, dict) and fact.get("content"):
                self.db.add_fact(
                    scope=scope,
                    category=str(fact.get("category", "general"))[:32],
                    content=str(fact["content"])[:300],
                )

        log.info("Updated dossier & style for contact %s", cname)
        return True

    async def extract_persona_facts(self, persona_id: str) -> bool:
        """
        Extracts durable memories strictly INSIDE `persona:<persona_id>`.
        For `ass` and `age`, may also update general work/daily `owner_profile`.
        For `par` and `sex`, NEVER touches `owner_profile` (100% hermetically isolated!).
        """
        scope = self.db.persona_scope(persona_id)
        msgs = self.db.get_recent_messages(scope, limit=24)
        if not msgs:
            return False

        owner = settings.get("app.owner_name", "User")
        transcript = "\n".join(
            f"{owner if m['sender_role'] == 'user' else 'Persona'}: {m['content'][:300]}"
            for m in msgs
        )
        system = (
            "Extract durable facts, preferences, active projects, or personal memories from this conversation. "
            "Return STRICT valid JSON only, no markdown."
        )
        prompt = f"""Conversation:
{transcript}

Return ONLY:
{{
  "facts": [
    {{"category": "preference|project|personal|goal|memory", "content": "concise factual memory"}}
  ],
  "owner_summary_update": "optional 1-2 sentence general preference/project note or empty string"
}}"""
        raw = await self._chat_background(system, prompt)
        parsed = _extract_json(raw)
        if not parsed:
            return False

        for fact in parsed.get("facts") or []:
            if isinstance(fact, dict) and fact.get("content"):
                self.db.add_fact(
                    scope=scope,
                    category=str(fact.get("category", "memory"))[:32],
                    content=str(fact["content"])[:300],
                )

        # Only ass/age update general owner_profile; par & sex remain 100% sealed!
        if persona_id in ("ass", "age") and parsed.get("owner_summary_update"):
            prof = self.db.get_owner_profile()
            notes = list(prof.get("notes", []))
            note = str(parsed["owner_summary_update"]).strip()
            if note and note not in notes:
                notes.append(note)
                prof["notes"] = notes[-20:]
                self.db.update_owner_profile(prof)

        return True
