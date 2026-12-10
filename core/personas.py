"""
Blob Assistant — Isolated Personas Manager.

Built-in personas ship in `config/personas/<id>.yaml` (Assistant `/ass`, Agent `/age`).
Personal personas and personal changes live outside the program folder in
`~/.my_assistant/personas/<id>.yaml`:
  * a file with a new id adds a private persona (never shipped with the program),
  * a file with a built-in id overrides only the fields it contains.
Edits made in the UI are saved there too, as the difference from the built-in version.
Personas never share memory, conversation history, or awareness of each other.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from config.settings import PERSONAS_DIR, USER_PERSONAS_DIR
from core.models import PersonaConfig

log = logging.getLogger("my_assistant.personas")

DEFAULT_PERSONA_ID = "ass"
PERSONA_ORDER = ("ass", "age")


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        log.error("Failed to read persona file %s: %s", path, exc)
        return {}


class PersonaManager:
    def __init__(self, personas_dir: Path | None = None, user_dir: Path | None = None) -> None:
        self.personas_dir = personas_dir or PERSONAS_DIR
        self.user_dir = user_dir or USER_PERSONAS_DIR
        self._personas: dict[str, PersonaConfig] = {}
        self._base_raw: dict[str, dict[str, Any]] = {}
        self._alias_map: dict[str, str] = {}
        self.reload()

    def reload(self) -> None:
        self._personas.clear()
        self._alias_map.clear()
        self._base_raw.clear()
        merged: dict[str, dict[str, Any]] = {}
        for path in sorted(self.personas_dir.glob("*.yaml")):
            raw = _read_yaml(path)
            pid = str(raw.get("id") or path.stem).lower()
            self._base_raw[pid] = dict(raw)
            merged[pid] = dict(raw)
        if self.user_dir and Path(self.user_dir).is_dir():
            for path in sorted(Path(self.user_dir).glob("*.yaml")):
                raw = _read_yaml(path)
                pid = str(raw.get("id") or path.stem).lower()
                merged[pid] = {**merged.get(pid, {}), **raw}
        for pid, raw in merged.items():
            try:
                cfg = PersonaConfig(
                    id=pid,
                    command=raw.get("command", f"/{pid}"),
                    aliases=list(raw.get("aliases", [])),
                    name=raw.get("name", pid.title()),
                    emoji=raw.get("emoji", "🤖"),
                    accent_color=raw.get("accent_color", "#38bdf8"),
                    admin_only=bool(raw.get("admin_only", pid != "ass")),
                    pin_protected=bool(raw.get("pin_protected", False)),
                    isolated_memory=bool(raw.get("isolated_memory", True)),
                    can_access_contacts=bool(raw.get("can_access_contacts", pid == "ass")),
                    can_access_owner_profile=bool(raw.get("can_access_owner_profile", pid in ("ass", "age"))),
                    backend=str(raw.get("backend", "ollama")),
                    model=str(raw.get("model", "auto")),
                    temperature=float(raw.get("temperature", 0.6)),
                    max_tool_calls=int(raw.get("max_tool_calls", 0)),
                    tts_engine=str(raw.get("tts_engine", "auto")),
                    tts_voice=str(raw.get("tts_voice", "")),
                    tool_groups=list(raw.get("tool_groups", [])),
                    system_prompt=str(raw.get("system_prompt", "")),
                )
            except Exception as exc:
                log.error("Failed to load persona %s: %s", pid, exc)
                continue
            self._personas[pid] = cfg
            self._alias_map[pid] = pid
            self._alias_map[cfg.command.lower().lstrip("/@")] = pid
            for alias in cfg.aliases:
                self._alias_map[alias.lower().lstrip("/@")] = pid

    def get(self, persona_id: str) -> PersonaConfig:
        pid = self.resolve_id(persona_id) or DEFAULT_PERSONA_ID
        return self._personas.get(pid) or self._personas[DEFAULT_PERSONA_ID]

    def resolve_id(self, token: str) -> str | None:
        if not token:
            return None
        clean = token.strip().lower().lstrip("/@")
        return self._alias_map.get(clean)

    def list_personas(self, is_admin: bool = True) -> list[PersonaConfig]:
        ordered: list[PersonaConfig] = []
        for pid in PERSONA_ORDER:
            if pid in self._personas:
                p = self._personas[pid]
                if is_admin or not p.admin_only:
                    ordered.append(p)
        for pid, p in self._personas.items():
            if pid not in PERSONA_ORDER and (is_admin or not p.admin_only):
                ordered.append(p)
        return ordered

    def is_builtin(self, persona_id: str) -> bool:
        return (self.resolve_id(persona_id) or "") in self._base_raw

    def update(self, persona_id: str, patch: dict[str, Any]) -> PersonaConfig:
        """Save UI customizations to the user's persona folder (never into the program folder)."""
        pid = self.resolve_id(persona_id)
        if not pid or pid not in self._personas:
            raise KeyError(f"Unknown persona: {persona_id}")
        current = self._personas[pid].to_dict()
        editable_fields = {
            "name",
            "emoji",
            "accent_color",
            "pin_protected",
            "backend",
            "model",
            "temperature",
            "max_tool_calls",
            "tts_engine",
            "tts_voice",
            "tool_groups",
            "system_prompt",
            "can_access_contacts",
            "can_access_owner_profile",
        }
        for key, val in patch.items():
            if key in editable_fields and val is not None:
                current[key] = val

        base = self._base_raw.get(pid)
        if base is not None:
            # Built-in persona: store only what differs from the shipped version
            to_write = {"id": pid}
            for key, val in current.items():
                if key in ("id",):
                    continue
                if base.get(key) != val:
                    to_write[key] = val
        else:
            to_write = current
        target_dir = Path(self.user_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / f"{pid}.yaml").write_text(
            yaml.safe_dump(to_write, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        self.reload()
        log.info("Updated persona '%s' (model=%s, backend=%s)", pid, current["model"], current["backend"])
        return self.get(pid)
