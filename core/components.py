"""
Blob Assistant — Optional components (installed on request from Settings, never by the installer).

The base install is small. Larger features are listed in Settings → Add-ons with their size and an Install
button; they are installed into the app's own Python environment. Anything the user already has (for example
faster-whisper or Chatterbox installed by hand) is detected and used automatically.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import logging
import subprocess
import sys
from typing import Any

log = logging.getLogger("my_assistant.components")

COMPONENTS: dict[str, dict[str, Any]] = {
    "browser": {
        "label": "Browser tools",
        "description": "Lets the agent open and use web pages. Uses your installed Chrome or Edge.",
        "pip": ["playwright>=1.45.0"],
        "modules": ["playwright"],
        "size_mb": 55,
    },
    "voice_out": {
        "label": "Spoken replies (Piper)",
        "description": "Small text-to-speech that runs on the CPU. The voice for a language (~60 MB) downloads the first time a reply is spoken.",
        "pip": ["piper-tts>=1.3.0"],
        "modules": ["piper_tts", "piper"],
        "size_mb": 50,
    },
    "voice_in": {
        "label": "Voice input (faster-whisper)",
        "description": "Speech-to-text for the microphone button. The speech model downloads the first time you speak.",
        "pip": ["faster-whisper>=1.0.3"],
        "modules": ["faster_whisper"],
        "size_mb": 90,
    },
}

_jobs: dict[str, dict[str, Any]] = {}


def is_installed(cid: str) -> bool:
    comp = COMPONENTS.get(cid)
    if not comp:
        return False
    if cid == "voice_out":
        try:
            from voice.tts import PIPER_VENV_PY

            if PIPER_VENV_PY.exists():  # a separate Piper environment set up by hand
                return True
        except Exception:
            pass
    importlib.invalidate_caches()
    for mod in comp["modules"]:
        try:
            if importlib.util.find_spec(mod) is not None:
                return True
        except (ImportError, ValueError):
            continue
    return False


_avail_cache: dict[str, tuple[float, bool]] = {}


def available(cid: str, max_age: float = 30.0) -> bool:
    """Cheap, cached check used on every turn (tool selection)."""
    import time

    hit = _avail_cache.get(cid)
    if hit and time.time() - hit[0] < max_age:
        return hit[1]
    ok = is_installed(cid)
    _avail_cache[cid] = (time.time(), ok)
    return ok


def status() -> list[dict[str, Any]]:
    out = []
    for cid, comp in COMPONENTS.items():
        job = _jobs.get(cid) or {}
        out.append(
            {
                "id": cid,
                "label": comp["label"],
                "description": comp["description"],
                "size_mb": comp["size_mb"],
                "installed": is_installed(cid),
                "installing": job.get("state") == "running",
                "error": job.get("error", "") if job.get("state") == "error" else "",
            }
        )
    return out


def _system_browser() -> str | None:
    try:
        from capabilities.browser_controller import _find_chrome_executable

        return _find_chrome_executable()
    except Exception:
        return None


async def install(cid: str, publish=None) -> dict[str, Any]:
    comp = COMPONENTS.get(cid)
    if not comp:
        return {"ok": False, "error": "unknown component"}
    if _jobs.get(cid, {}).get("state") == "running":
        return {"ok": True, "started": False, "message": "already installing"}
    _jobs[cid] = {"state": "running"}

    async def _say(step: str, **kw) -> None:
        if publish:
            try:
                await publish("component_progress", {"id": cid, "step": step, **kw})
            except Exception:
                pass

    async def _run() -> None:
        try:
            await _say(f"Installing {comp['label']} (~{comp['size_mb']} MB)…")
            cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", *comp["pip"]]
            r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True, timeout=1800)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout or "pip failed")[-600:])
            if cid == "browser" and not _system_browser():
                await _say("No Chrome or Edge found — downloading Chromium for the agent (~150 MB)…")
                r2 = await asyncio.to_thread(
                    subprocess.run, [sys.executable, "-m", "playwright", "install", "chromium"],
                    capture_output=True, text=True, timeout=1800,
                )
                if r2.returncode != 0:
                    raise RuntimeError((r2.stderr or r2.stdout or "playwright install failed")[-600:])
            importlib.invalidate_caches()
            _avail_cache.pop(cid, None)
            _jobs[cid] = {"state": "done"}
            await _say("Installed.", done=True, installed=True)
        except Exception as exc:
            log.warning("Installing component %s failed: %s", cid, exc)
            _jobs[cid] = {"state": "error", "error": str(exc)[:600]}
            await _say(f"Install failed: {str(exc)[:300]}", done=True, error=True)

    asyncio.create_task(_run())
    return {"ok": True, "started": True}
