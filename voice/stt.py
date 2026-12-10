"""
Blob Assistant — GPU-Accelerated Speech-to-Text (STT).

Primary: faster-whisper `large-v3-turbo` on CUDA (`int8_float16`) + Silero VAD (~0.3s on RTX 4090).
Fallback: CPU `int8` or Parakeet TDT v3 if configured.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from config.settings import settings

log = logging.getLogger("my_assistant.voice.stt")


class STTEngine:
    def __init__(self) -> None:
        self._model: Any = None
        self._lock = threading.Lock()
        self._loaded_name: str = ""
        self._device: str = ""

    def _resolve_device(self) -> tuple[str, str]:
        pref = settings.get("voice.stt_device", "auto").lower()
        compute = settings.get("voice.stt_compute_type", "int8_float16")
        if pref == "cpu":
            return "cpu", "int8"
        try:
            import torch

            if torch.cuda.is_available():
                return "cuda", compute
        except Exception:
            pass
        return "cpu", "int8"

    def _ensure_loaded(self) -> Any:
        with self._lock:
            if self._model is not None:
                return self._model

            # Keep HuggingFace downloads on the data disk!
            cache_dir = Path(settings.get("app.cache_dir")) / "hf"
            cache_dir.mkdir(parents=True, exist_ok=True)
            os.environ.setdefault("HF_HOME", str(cache_dir))

            model_name = settings.get("voice.stt_model", "large-v3-turbo")
            device, compute = self._resolve_device()

            from faster_whisper import WhisperModel

            log.info("Loading faster-whisper '%s' on %s (%s)...", model_name, device, compute)
            t0 = time.perf_counter()
            try:
                self._model = WhisperModel(
                    model_name,
                    device=device,
                    compute_type=compute,
                    download_root=str(cache_dir / "whisper"),
                )
            except Exception as exc:
                log.warning("STT primary load failed (%s); falling back to 'small' on CPU: %s", model_name, exc)
                device, compute = "cpu", "int8"
                model_name = "small"
                self._model = WhisperModel(
                    model_name,
                    device=device,
                    compute_type=compute,
                    download_root=str(cache_dir / "whisper"),
                )
            self._loaded_name = model_name
            self._device = device
            log.info("STT ready: %s on %s [%.2fs]", model_name, device, time.perf_counter() - t0)
            return self._model

    async def transcribe(self, audio_path: Path, language_hint: str | None = None) -> tuple[str, str]:
        """Transcribe an audio file. Returns `(text, detected_language)`."""
        if not audio_path.exists():
            return "", ""

        t0 = time.perf_counter()
        loop = asyncio.get_running_loop()

        def _run() -> tuple[str, str]:
            model = self._ensure_loaded()
            kwargs: dict[str, Any] = {
                "beam_size": 3,
                "vad_filter": True,
                "vad_parameters": {"min_silence_duration_ms": 400},
            }
            if language_hint:
                kwargs["language"] = language_hint
            segments, info = model.transcribe(str(audio_path), **kwargs)
            parts = [seg.text.strip() for seg in segments if seg.text.strip()]
            lang = info.language if getattr(info, "language_probability", 0.0) >= 0.55 else (language_hint or "")
            return " ".join(parts).strip(), lang

        try:
            text, lang = await loop.run_in_executor(None, _run)
            log.info("STT [%.2fs] lang=%s: %s", time.perf_counter() - t0, lang or "?", text[:80])
            return text, lang
        except Exception as exc:
            log.error("STT transcription error: %s", exc)
            return "", ""

    def release_vram(self) -> bool:
        """Unload faster-whisper from GPU/RAM cleanly to reclaim 100% of its VRAM."""
        import gc

        released = False
        with self._lock:
            if self._model is not None:
                self._model = None
                self._loaded_name = ""
                self._device = ""
                released = True
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                if hasattr(torch.cuda, "ipc_collect"):
                    torch.cuda.ipc_collect()
        except Exception:
            pass
        if released:
            log.info("STT model released from VRAM/RAM")
        return released

    def status(self) -> dict[str, Any]:
        return {
            "engine": settings.get("voice.stt_engine", "faster_whisper"),
            "configured_model": settings.get("voice.stt_model", "large-v3-turbo"),
            "loaded": self._model is not None,
            "loaded_model": self._loaded_name,
            "device": self._device,
        }
