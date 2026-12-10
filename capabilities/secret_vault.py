"""
Blob Assistant — Zero-Knowledge Blind Secret Prompt & Vault.

Security guarantees:
- When the Agent/LLM needs a password, sudo pass, token, or third-party API key to execute a
  terminal command or configure a tool, it calls `request_secret_input(env_var=..., prompt=...)`.
- The UI pops up a dedicated masked input modal (`class="secret-mask"` so Chrome Password Manager
  never intercepts it).
- The secret value is stored ONLY in process RAM (and optionally Fernet AES-128-CBC + HMAC-SHA256
  encrypted in SQLite `kv_state["blind_secrets"]` if the user explicitly opts in).
- The LLM, chat history, tool outputs, and trace logs NEVER receive the plaintext secret!
- `run_shell` injects the secret strictly as `$ENV_VAR` into the child subprocess environment and
  automatically scrubs any occurrence of every secret value from stdout/stderr (`[REDACTED_SECRET]`).
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from typing import Any

from capabilities.registry import ToolContext, tool

log = logging.getLogger("my_assistant.secret_vault")

_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


class SecretVaultManager:
    """In-memory + optional Fernet-encrypted blind secret store & async UI prompt broker."""

    def __init__(self) -> None:
        self._session_secrets: dict[str, str] = {}
        self._pending: dict[str, dict[str, Any]] = {}
        self._futures: dict[str, asyncio.Future] = {}
        self._db = None
        self._bus = None

    def attach(self, *, db=None, bus=None) -> None:
        if db is not None:
            self._db = db
        if bus is not None:
            self._bus = bus

    @staticmethod
    def sanitize_env_name(raw: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (raw or "").strip()).upper().strip("_")
        if not cleaned or not cleaned[0].isalpha():
            cleaned = "MYA_SECRET_" + (cleaned or "TOKEN")
        return cleaned[:64]

    def _load_persisted(self, db=None) -> dict[str, str]:
        target_db = db or self._db
        if target_db is None:
            return {}
        try:
            raw = target_db.get_kv("blind_secrets", default={})
            if isinstance(raw, dict):
                return {str(k): str(v) for k, v in raw.items() if k and isinstance(v, str) and v}
        except Exception as exc:
            log.debug("Could not load persisted blind secrets: %s", exc)
        return {}

    def _save_persisted(self, env_var: str, value: str, db=None) -> None:
        target_db = db or self._db
        if target_db is None:
            return
        cur = self._load_persisted(target_db)
        cur[env_var] = value
        # Always Fernet-encrypted at rest!
        target_db.set_kv("blind_secrets", cur, encrypt=True)

    def delete_secret(self, env_var: str, db=None) -> bool:
        key = self.sanitize_env_name(env_var)
        removed = self._session_secrets.pop(key, None) is not None
        target_db = db or self._db
        if target_db is not None:
            cur = self._load_persisted(target_db)
            if key in cur:
                cur.pop(key, None)
                target_db.set_kv("blind_secrets", cur, encrypt=True)
                removed = True
        return removed

    def set_secret(self, env_var: str, value: str, *, persist: bool = False, db=None) -> str:
        key = self.sanitize_env_name(env_var)
        self._session_secrets[key] = value
        if persist:
            self._save_persisted(key, value, db=db)
        return key

    def list_secret_names(self, db=None) -> list[dict[str, Any]]:
        persisted = self._load_persisted(db)
        names = sorted(set(self._session_secrets.keys()) | set(persisted.keys()))
        return [
            {
                "env_var": name,
                "in_session": name in self._session_secrets,
                "persisted": name in persisted,
            }
            for name in names
        ]

    def get_secret_env_map(self, db=None) -> dict[str, str]:
        merged = self._load_persisted(db)
        merged.update(self._session_secrets)
        return merged

    def redact_secrets(self, text: str, db=None) -> str:
        if not text:
            return text
        secrets_map = self.get_secret_env_map(db)
        if not secrets_map:
            return text
        out = text
        # Replace longest secrets first so substrings can't leave partial fragments
        for val in sorted(set(secrets_map.values()), key=len, reverse=True):
            if val and len(val) >= 4 and val in out:
                out = out.replace(val, "[REDACTED_SECRET]")
        return out

    def list_pending(self) -> list[dict[str, Any]]:
        return list(self._pending.values())

    async def request_from_user(
        self,
        *,
        env_var: str,
        prompt: str,
        command_preview: str = "",
        persona_id: str = "age",
        allow_persist: bool = True,
        timeout: float = 300.0,
        bus=None,
        db=None,
    ) -> tuple[bool, str]:
        """Pause and ask the user for a secret via the WebApp modal. Never returns the value."""
        key = self.sanitize_env_name(env_var)
        # If already loaded in memory or encrypted vault, don't annoy the user again!
        existing = self.get_secret_env_map(db)
        if key in existing and existing[key]:
            return True, key

        req_id = f"sec_{uuid.uuid4().hex[:10]}"
        record = {
            "id": req_id,
            "persona_id": persona_id,
            "env_var": key,
            "prompt": (prompt or f"Enter secret for ${key}").strip()[:400],
            "command_preview": (command_preview or "").strip()[:400],
            "allow_persist": bool(allow_persist),
        }
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending[req_id] = record
        self._futures[req_id] = fut

        target_bus = bus or self._bus
        if target_bus is not None:
            await target_bus.publish("secret_required", record)

        try:
            ok = bool(await asyncio.wait_for(fut, timeout=timeout))
            return ok, key
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            self._futures.pop(req_id, None)
            if target_bus is not None:
                await target_bus.publish("secret_resolved", {"id": req_id, "ok": False, "env_var": key})
            return False, key

    def resolve(
        self,
        req_id: str,
        *,
        value: str | None = None,
        cancelled: bool = False,
        persist: bool = False,
        db=None,
    ) -> dict[str, Any]:
        rec = self._pending.pop(req_id, None)
        fut = self._futures.pop(req_id, None)
        if not rec:
            return {"ok": False, "error": "Secret request not found or already expired."}
        key = rec["env_var"]
        if cancelled or not value:
            if fut and not fut.done():
                fut.set_result(False)
            return {"ok": True, "cancelled": True, "env_var": key}
        self.set_secret(key, value, persist=bool(persist), db=db or self._db)
        if fut and not fut.done():
            fut.set_result(True)
        return {"ok": True, "cancelled": False, "env_var": key, "persisted": bool(persist)}


secret_vault = SecretVaultManager()


@tool(
    name="request_secret_input",
    description=(
        "Opens a secure zero-knowledge password/API-key prompt in the user's UI. "
        "The user's secret is NEVER revealed to the LLM, chat history, or logs — it is stored in a blind vault "
        "and injected directly as `$ENV_VAR` into subsequent `run_shell` commands (with automatic output redaction). "
        "Use this whenever a task needs a password, sudo password, token, or third-party API key."
    ),
    group="shell",
    risk="moderate",
    timeout=310,
    parameters={
        "env_var": {
            "type": "string",
            "description": "Environment variable name to bind (e.g. HF_TOKEN, GITHUB_TOKEN, SUDO_PASS, OPENAI_API_KEY)",
            "required": True,
        },
        "prompt": {
            "type": "string",
            "description": "Clear explanation shown to the user explaining why this secret is needed",
            "required": True,
        },
        "command_preview": {
            "type": "string",
            "description": "Optional preview of the command that will use `$ENV_VAR` (never include real secrets)",
        },
    },
    keywords=["secret", "şifre", "password", "api key", "token", "sudo", "anahtar", "login", "auth"],
)
async def request_secret_input(
    env_var: str,
    prompt: str,
    command_preview: str = "",
    ctx: ToolContext | None = None,
) -> str:
    if ctx:
        secret_vault.attach(db=ctx.db, bus=ctx.bus)
    ok, key = await secret_vault.request_from_user(
        env_var=env_var,
        prompt=prompt,
        command_preview=command_preview,
        persona_id=ctx.persona_id if ctx else "age",
        bus=ctx.bus if ctx else None,
        db=ctx.db if ctx else None,
    )
    if not ok:
        return (
            f"🚫 User cancelled or timed out entering `${key}`. "
            "Do NOT ask the user to paste secrets into plain chat text — either offer a copyable terminal command "
            "for the user to run themselves, or proceed without this credential."
        )
    return (
        f"🔐 Secret `${key}` has been securely saved into the blind vault (value is hidden from LLM, chat, and logs). "
        f"You can now run `run_shell` referencing `${key}` (e.g. `echo \"${key}\" | sudo -S ...` or `curl -H \"Authorization: Bearer ${key}\" ...`). "
        "All outputs are automatically redacted if the secret is echoed."
    )
