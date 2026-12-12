"""
Blob Assistant — Pluggable Multi-Engine Text-to-Speech (TTS) Router with Zero-OOM VRAM Handoff.

Engines supported (100% LOCAL — ZERO cloud TTS calls!):
  1. `chatterbox` — In-process ChatterboxMultilingualTTS (23 langs + /sounds voice cloning, VRAM-safe!)
  2. `qwen3_tts`  — Local Qwen3-TTS Turkish (`erkamk/qwen3-tts-tiny-tr`, 199M RL, 0.84GB VRAM, /sounds voice cloning)
  3. `piper`      — Local Piper CPU ONNX (0 MB VRAM, ~0.2s per sentence). Installed by default; the voice for a
                   language is downloaded the first time it is needed (~60 MB, `voice.piper_auto_download`).
  4. `fish_s1`    — Local OpenAudio S1-mini (44.1kHz, /sounds cloning + native seeds)
  5. `fish_15`    — Local Fish Speech 1.5 (lightweight 1.6GB VRAM, EN/DE/multilingual)
"""

from __future__ import annotations

import asyncio
import gc
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from config.settings import settings
from voice.normalizer import normalize_for_tts

log = logging.getLogger("my_assistant.voice.tts")

FISH_REPO_V2 = Path(settings.get("app.cache_dir")) / "fish-speech"
FISH_REPO_V15 = Path(settings.get("app.cache_dir")) / "fish-speech-15"


def _venv_python(name: str) -> Path:
    """Interpreter of an optional engine venv in the cache folder (bin/python, or Scripts\\python.exe on Windows)."""
    base = Path(settings.get("app.cache_dir")) / name
    win = base / "Scripts" / "python.exe"
    return win if os.name == "nt" or (win.exists() and not (base / "bin" / "python").exists()) else base / "bin" / "python"


FISH_VENV_PY = _venv_python("fish_venv")
PIPER_VENV_PY = _venv_python("piper_venv")
PIPER_VOICES_DIR = Path(settings.get("app.cache_dir")) / "piper_voices"
QWEN_TTS_VENV_PY = _venv_python("qwen_tts_venv")

# Default Piper voice per language (rhasspy/piper-voices on Hugging Face), downloaded on first use
PIPER_DEFAULT_VOICES = {
    "en": "en/en_US/amy/medium/en_US-amy-medium",
    "tr": "tr/tr_TR/dfki/medium/tr_TR-dfki-medium",
    "de": "de/de_DE/thorsten/medium/de_DE-thorsten-medium",
    "fr": "fr/fr_FR/siwis/medium/fr_FR-siwis-medium",
    "es": "es/es_ES/davefx/medium/es_ES-davefx-medium",
    "it": "it/it_IT/paola/medium/it_IT-paola-medium",
    "pt": "pt/pt_BR/faber/medium/pt_BR-faber-medium",
    "ru": "ru/ru_RU/irina/medium/ru_RU-irina-medium",
    "nl": "nl/nl_NL/mls/medium/nl_NL-mls-medium",
    "zh": "zh/zh_CN/huayan/medium/zh_CN-huayan-medium",
    "ar": "ar/ar_JO/kareem/medium/ar_JO-kareem-medium",
    "pl": "pl/pl_PL/gosia/medium/pl_PL-gosia-medium",
    "uk": "uk/uk_UA/ukrainian_tts/medium/uk_UA-ukrainian_tts-medium",
}
PIPER_VOICES_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


def piper_python() -> str | None:
    """Python that can run the Piper worker: a dedicated piper venv if present, else this interpreter."""
    if PIPER_VENV_PY.exists():
        return str(PIPER_VENV_PY)
    import importlib.util

    for mod in ("piper_tts", "piper"):
        try:
            if importlib.util.find_spec(mod) is not None:
                return sys.executable
        except (ImportError, ValueError):
            continue
    return None
QWEN_TTS_MODEL_DIR = Path(settings.get("app.cache_dir")) / "qwen3_tts" / "tiny_tr"

# Verified transcripts for bundled voice_samples so Fish Speech S1-mini uses a consistent cloned voice
KNOWN_SAMPLE_TRANSCRIPTS = {
    "woman_tr.mp3": (
        "Dayımın evine gittim. Yengem önüme üç tabak pilav ve yarım kilo et koydu. "
        "Dedim ki, teyze valla tokum, karnım patlayacak. Ama o zorla dördüncü tabağı da doldurdu "
        "ve dedi ki, bunu da ye, bu benim başımın hatırı içindir. Şimdi hastanedeyim. "
        "Doktor diyor ki, karnında su için bile yer kalmamış."
    ),
}


def _find_fish_s1_checkpoint() -> Path | None:
    ckpt_root = FISH_REPO_V2 / "checkpoints"
    for name in ("openaudio-s1-mini", "s1-mini"):
        d = ckpt_root / name
        m_pth = d / "model.pth"
        c_pth = d / "codec.pth"
        if m_pth.exists() and m_pth.stat().st_size > 100_000_000 and c_pth.exists() and c_pth.stat().st_size > 10_000_000:
            return d
    return None


def _find_fish_15_checkpoint() -> Path | None:
    d15 = FISH_REPO_V2 / "checkpoints" / "fish-speech-1.5"
    m15 = d15 / "model.pth"
    if m15.exists() and m15.stat().st_size > 100_000_000:
        return d15
    return None


def _find_fish_checkpoint() -> tuple[Path | None, str]:
    """Backwards-compatible helper: prefers OpenAudio S1-mini, else Fish Speech 1.5."""
    s1 = _find_fish_s1_checkpoint()
    if s1:
        return s1, s1.name
    f15 = _find_fish_15_checkpoint()
    if f15:
        return f15, "fish-speech-1.5"
    return None, ""


class TTSEngine:
    def __init__(self, vram=None) -> None:
        self.vram = vram
        self._chatterbox_model: Any = None
        self._chatterbox_on_cuda: bool = False
        self._fish_proc: asyncio.subprocess.Process | None = None
        self._fish_stderr_fh: Any = None
        self._fish_mode: str = ""
        self._fish_loaded_gpu: bool = False
        self._piper_proc: asyncio.subprocess.Process | None = None
        self._piper_lock = asyncio.Lock()
        self._qwen_proc: asyncio.subprocess.Process | None = None
        self._qwen_stderr_fh: Any = None
        self._qwen_loaded_gpu: bool = False
        self._idle_release_task: asyncio.Task | None = None
        self._tts_lock = asyncio.Lock()
        self._ffmpeg = shutil.which("ffmpeg")
        self._output_dir = settings.data_path("audio")
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._probe_cache: tuple[float, dict[str, dict[str, Any]]] | None = None

    def _schedule_idle_release(self, delay_sec: float = 18.0) -> None:
        if self._idle_release_task and not self._idle_release_task.done():
            self._idle_release_task.cancel()

        async def _later() -> None:
            try:
                await asyncio.sleep(delay_sec)
                await self.release_vram()
            except asyncio.CancelledError:
                pass

        try:
            self._idle_release_task = asyncio.create_task(_later())
        except RuntimeError:
            pass

    async def release_vram(self) -> None:
        """Instantly release any GPU VRAM held by Chatterbox, Qwen3-TTS, or warm Fish worker so LLM gets 100% RTX 4090."""
        if not self._chatterbox_on_cuda and not self._fish_loaded_gpu and not self._qwen_loaded_gpu:
            return
        async with self._tts_lock:
            if self._chatterbox_on_cuda and self._chatterbox_model is not None:
                loop = asyncio.get_running_loop()

                def _offload() -> None:
                    import torch

                    self._move_chatterbox("cpu")
                    gc.collect()
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()

                await loop.run_in_executor(None, _offload)
                self._chatterbox_on_cuda = False
                log.info("Released Chatterbox CUDA VRAM -> 100% GPU free for LLM")

            if self._fish_loaded_gpu and self._fish_proc and self._fish_proc.returncode is None:
                try:
                    await self._fish_rpc({"cmd": "unload"})
                except Exception:
                    pass
                self._fish_loaded_gpu = False
                log.info("Released Fish Speech CUDA VRAM -> 100% GPU free for LLM")

            if self._qwen_loaded_gpu and self._qwen_proc and self._qwen_proc.returncode is None:
                try:
                    await self._qwen_rpc({"cmd": "unload"})
                except Exception:
                    pass
                self._qwen_loaded_gpu = False
                log.info("Released Qwen3-TTS CUDA VRAM -> 100% GPU free for LLM")

    async def close(self) -> None:
        if self._idle_release_task and not self._idle_release_task.done():
            self._idle_release_task.cancel()
        if self._fish_proc and self._fish_proc.returncode is None:
            try:
                await self._fish_rpc({"cmd": "quit"})
            except Exception:
                self._fish_proc.terminate()
        self._fish_proc = None
        if self._fish_stderr_fh:
            try:
                self._fish_stderr_fh.close()
            except Exception:
                pass
            self._fish_stderr_fh = None
        if self._qwen_proc and self._qwen_proc.returncode is None:
            try:
                await self._qwen_rpc({"cmd": "quit"})
            except Exception:
                self._qwen_proc.terminate()
        self._qwen_proc = None
        if self._qwen_stderr_fh:
            try:
                self._qwen_stderr_fh.close()
            except Exception:
                pass
            self._qwen_stderr_fh = None
        if self._piper_proc and self._piper_proc.returncode is None:
            try:
                await self._piper_rpc({"cmd": "quit"})
            except Exception:
                self._piper_proc.terminate()
        self._piper_proc = None

    def detect_language(self, text: str, fallback: str = "tr") -> str:
        from voice.language import detect_language as _detect_lang

        return _detect_lang(text, fallback=fallback)

    @property
    def sounds_dir(self) -> Path:
        return Path(settings.get("voice.voice_samples_dir", "~/.my_assistant/sounds")).expanduser()

    def list_voice_profiles(self) -> dict[str, Any]:
        """Dynamically scan `voice.voice_samples_dir` for single-file and multi-lang folder voice profiles."""
        audio_exts = {".mp3", ".wav", ".ogg", ".flac", ".m4a"}
        vdir = self.sounds_dir
        local_profiles: list[dict[str, Any]] = []

        if vdir.exists():
            # 1. Subfolder multi-language voice profiles (e.g. sounds/woman/woman_tr.mp3, woman_en.mp3, ...)
            for sub in sorted(p for p in vdir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                audio_files = sorted(
                    f for f in sub.iterdir() if f.is_file() and f.suffix.lower() in audio_exts
                )
                if not audio_files:
                    continue
                langs: list[str] = []
                preview = audio_files[0]
                for f in audio_files:
                    stem = f.stem.lower()
                    m = re.search(r"(?:^|_)([a-z]{2})$", stem)
                    if m:
                        code = m.group(1)
                        if code not in langs:
                            langs.append(code)
                        if code == "tr":
                            preview = f
                lang_str = ", ".join(sorted(langs)) if langs else "multi"
                pretty = sub.name.replace("_", " ").title()
                local_profiles.append(
                    {
                        "id": sub.name,
                        "pretty": pretty,
                        "file_count": len(audio_files),
                        "label": f"{pretty} ({len(audio_files)} langs: {lang_str})",
                        "kind": "folder",
                        "languages": sorted(langs) or ["all"],
                        "preview_file": str(preview.relative_to(vdir)),
                        "has_transcript": preview.with_suffix(".txt").exists(),
                    }
                )

            # 2. Single-file cross-lingual voice profiles (e.g. sounds/narrator.mp3 -> works across ALL 23 langs!)
            for f in sorted(vdir.iterdir()):
                if not f.is_file() or f.suffix.lower() not in audio_exts:
                    continue
                pretty = f.stem.replace("_", " ").replace("+", " ").strip()
                local_profiles.append(
                    {
                        "id": f.stem,
                        "pretty": pretty,
                        "file_count": 1,
                        "label": f"{pretty} (Single clip · 23 languages)",
                        "kind": "file",
                        "languages": ["all"],
                        "preview_file": f.name,
                        "has_transcript": f.with_suffix(".txt").exists(),
                    }
                )

        piper_profiles: list[dict[str, Any]] = []
        if PIPER_VOICES_DIR.exists():
            for onnx in sorted(PIPER_VOICES_DIR.glob("*.onnx")):
                stem = onnx.stem
                lang_code = stem.split("_", 1)[0].lower() if "_" in stem else "multi"
                piper_profiles.append(
                    {
                        "id": f"piper:{stem}",
                        "label": f"{stem} (Piper • 0 VRAM)",
                        "lang": lang_code,
                    }
                )

        return {
            "sounds_dir": str(vdir),
            "local": local_profiles,
            "piper": piper_profiles,
            "edge": [],
        }

    def _resolve_voice_sample(self, lang: str, voice: str | None = None) -> Path | None:
        """
        Resolve a reference audio sample from `voice.voice_samples_dir`.
        Supports:
          - Folder profiles (e.g. `speaker` -> `sounds/speaker/speaker_{lang}.mp3`, fallback `tr`/`en`/first file)
          - Single-file profiles (e.g. `narrator` -> cross-lingual cloning!)
          - Optional `clone:` prefix
        """
        vdir = self.sounds_dir
        if not vdir.exists():
            return None
        audio_exts = ("mp3", "wav", "ogg", "flac", "m4a")

        v = (voice or "").strip()
        if v.lower().startswith("clone:"):
            v = v.split(":", 1)[1].strip()

        def _pick_in_folder(folder: Path) -> Path | None:
            for code in (lang, "tr", "en"):
                for ext in audio_exts:
                    for cand in (folder / f"{folder.name}_{code}.{ext}", folder / f"{code}.{ext}"):
                        if cand.exists():
                            return cand
            for f in sorted(folder.iterdir()):
                if f.is_file() and f.suffix.lower().lstrip(".") in audio_exts:
                    return f
            return None

        # 1. Explicit local profile match (skip Edge `*Neural`, `native`, `seed:*`, `auto`)
        if v and not v.endswith("Neural") and not v.lower().startswith(("seed:", "native", "auto")):
            # Direct path relative to sounds_dir
            direct = vdir / v
            if direct.is_dir():
                found = _pick_in_folder(direct)
                if found:
                    return found
            if direct.is_file() and direct.suffix.lower().lstrip(".") in audio_exts:
                return direct
            # Match by stem (case-insensitive)
            v_low = v.lower()
            for item in sorted(vdir.iterdir()):
                if item.is_dir() and item.name.lower() == v_low:
                    found = _pick_in_folder(item)
                    if found:
                        return found
                elif item.is_file() and item.suffix.lower().lstrip(".") in audio_exts:
                    if item.stem.lower() == v_low or item.name.lower() == v_low:
                        return item

        # 2. Default fallback: `sounds/woman/` -> flat `woman_{lang}.*` -> first audio file in `sounds/`
        if (vdir / "woman").is_dir():
            found = _pick_in_folder(vdir / "woman")
            if found:
                return found
        for code in (lang, "tr", "en"):
            for ext in audio_exts:
                p = vdir / f"woman_{code}.{ext}"
                if p.exists():
                    return p
        for f in sorted(vdir.iterdir()):
            if f.is_file() and f.suffix.lower().lstrip(".") in audio_exts:
                return f
        return None

    async def probe_engines(self, force: bool = False) -> dict[str, dict[str, Any]]:
        if not force and self._probe_cache and (time.time() - self._probe_cache[0]) < 15.0:
            return self._probe_cache[1]

        status: dict[str, dict[str, Any]] = {}

        # 1. Chatterbox Multilingual (in-process local CUDA)
        cb_ok = False
        try:
            import chatterbox.mtl_tts  # noqa: F401

            cb_ok = True
        except ImportError:
            pass
        status["chatterbox"] = {
            "available": cb_ok and bool(settings.get("voice.chatterbox_in_process", True)),
            "best_for": "23 dil (TR/EN/DE) ses klonlama — mevcut voice_samples + doğal tonlama",
        }

        # 2. OpenAudio S1-mini (local 44.1kHz native voice + optional cloning)
        s1_ckpt = _find_fish_s1_checkpoint()
        s1_ok = bool(s1_ckpt and FISH_VENV_PY.exists())
        status["fish_s1"] = {
            "available": s1_ok,
            "model": s1_ckpt.name if s1_ckpt else "",
            "best_for": "OpenAudio S1-mini (44.1kHz) — kendi doğal sesi + duygu vurgusu (TR/EN/DE)",
        }

        # 3. Fish Speech 1.5 (local lightweight 1.4GB checkpoint — ~1.9GB VRAM, fast EN/DE)
        f15_ckpt = _find_fish_15_checkpoint()
        f15_ok = bool(f15_ckpt and FISH_VENV_PY.exists() and FISH_REPO_V15.exists())
        status["fish_15"] = {
            "available": f15_ok,
            "model": "fish-speech-1.5" if f15_ok else "",
            "best_for": "Fish Speech 1.5 (hafif, 1.9GB VRAM) — hızlı İngilizce/Almanca/çok dilli",
        }

        # 4. Qwen3-TTS Turkish (`erkamk/qwen3-tts-tiny-tr`, 199M RL, ~0.84 GB VRAM, /sounds voice cloning!)
        qwen_ok = bool(QWEN_TTS_VENV_PY.exists() and (QWEN_TTS_MODEL_DIR / "model.safetensors").exists())
        status["qwen3_tts"] = {
            "available": qwen_ok,
            "model": "qwen3-tts-tiny-tr" if qwen_ok else "",
            "best_for": "Qwen3-TTS Türkçe (199M RL, 0.84GB VRAM, %1.28 WER + /sounds ses klonlama)",
        }

        # 5. Piper TTS (100% local CPU ONNX, ZERO GPU VRAM, ~0.1-0.2s per sentence!)
        has_voices = PIPER_VOICES_DIR.exists() and any(PIPER_VOICES_DIR.glob("*.onnx"))
        piper_ok = bool(piper_python() and (has_voices or settings.get("voice.piper_auto_download", True)))
        status["piper"] = {
            "available": piper_ok,
            "model": "piper-onnx",
            "best_for": "Piper TTS (local CPU, 0 VRAM, ~0.2 s per sentence; voices download on first use)",
        }

        self._probe_cache = (time.time(), status)
        return status

    async def synthesize(
        self,
        text: str,
        *,
        lang: str | None = None,
        engine: str = "auto",
        voice: str | None = None,
        output_format: str = "mp3",
    ) -> tuple[Path | None, str]:
        """
        100% Local speech synthesis to `<data_dir>/audio/`.
        Zero cloud TTS calls — VRAM is cleanly coordinated on RTX 4090!
        """
        clean_lang = None if (not lang or lang.strip().lower() in ("auto", "default", "")) else lang.strip().lower().split("-")[0]
        detected_lang = clean_lang or self.detect_language(text)
        clean = normalize_for_tts(text, lang=detected_lang)
        if not clean or len(clean) < 2:
            return None, "none"

        explicit = bool(engine and engine != "auto")
        candidates = await self._pick_engine_order(detected_lang, engine)
        ts = int(time.time() * 1000)
        last_exc: Exception | None = None

        for eng in candidates:
            try:
                raw_path = await self._run_engine(eng, clean, detected_lang, voice, ts)
                if raw_path and raw_path.exists() and raw_path.stat().st_size > 256:
                    final = await self._convert(raw_path, output_format, ts)
                    return final, eng
            except Exception as exc:
                log.warning("TTS engine '%s' failed: %s", eng, exc)
                last_exc = exc
                continue

        if explicit and last_exc is not None:
            raise RuntimeError(f"{candidates[-1]} error: {last_exc}") from last_exc
        return None, "failed"

    async def _pick_engine_order(self, lang: str, requested: str) -> list[str]:
        probes = await self.probe_engines()
        if requested and requested != "auto":
            req = requested
            if req == "edge_tts":
                req = "chatterbox"
            elif req == "fish_speech":
                req = "fish_s1" if _find_fish_s1_checkpoint() else "fish_15"
            if probes.get(req, {}).get("available"):
                return [req]
            # Requested engine is not installed in this environment: fall back cleanly to an installed local engine
            fallbacks = [
                n for n in ("piper", "chatterbox", "qwen3_tts", "fish_s1", "fish_15")
                if n != req and probes.get(n, {}).get("available")
            ]
            if fallbacks:
                log.info("TTS engine '%s' is not installed; falling back to '%s'", req, fallbacks[0])
                return fallbacks
            return [req]
        pref = settings.get("voice.tts_turkish_engine" if lang == "tr" else "voice.tts_multilingual_engine", "auto")
        if pref == "fish_speech":
            pref = "fish_s1"
        if pref == "edge_tts":
            pref = "chatterbox"
        base_list = ["chatterbox", "qwen3_tts", "piper", "fish_s1", "fish_15"]
        if pref != "auto" and pref in base_list:
            base_list.remove(pref)
            base_list.insert(0, pref)
        return [n for n in base_list if probes.get(n, {}).get("available")] or ["piper"]

    async def _run_engine(
        self, engine: str, text: str, lang: str, voice: str | None, ts: int
    ) -> Path | None:
        if engine == "chatterbox":
            return await self._synth_chatterbox(text, lang, voice, ts)
        if engine == "qwen3_tts":
            return await self._synth_qwen3_tts(text, lang, voice, ts)
        if engine == "piper":
            return await self._synth_piper(text, lang, voice, ts)
        if engine == "fish_s1":
            return await self._synth_fish(text, lang, voice, ts, variant="s1")
        if engine == "fish_15":
            return await self._synth_fish(text, lang, voice, ts, variant="15")
        if engine == "fish_speech":
            return await self._synth_fish(text, lang, voice, ts, variant="auto")
        return None

    async def _ensure_vram_for_tts(self, needed_mb: int) -> None:
        """Ensure sufficient free GPU VRAM for CUDA TTS by cleanly yielding Ollama LLM if needed."""
        if not self.vram:
            return
        gpu = self.vram.get_gpu_stats()
        if gpu.get("available") and int(gpu.get("free_mb", 0)) < needed_mb:
            log.info(
                "TTS VRAM coordination: free=%d MB < needed=%d MB -> unloading Ollama LLM cleanly",
                gpu.get("free_mb", 0),
                needed_mb,
            )
            await self.vram.unload_ollama_models()
            await asyncio.sleep(0.4)

    async def _synth_chatterbox(self, text: str, lang: str, voice: str | None, ts: int) -> Path:
        async with self._tts_lock:
            # Release Fish / Qwen workers if they were holding GPU
            if self._fish_loaded_gpu and self._fish_proc and self._fish_proc.returncode is None:
                try:
                    await self._fish_rpc({"cmd": "unload"})
                except Exception:
                    pass
                self._fish_loaded_gpu = False
            if self._qwen_loaded_gpu and self._qwen_proc and self._qwen_proc.returncode is None:
                try:
                    await self._qwen_rpc({"cmd": "unload"})
                except Exception:
                    pass
                self._qwen_loaded_gpu = False

            if not self._chatterbox_on_cuda:
                await self._ensure_vram_for_tts(needed_mb=4600)

            out_wav = self._output_dir / f"chatterbox_{ts}.wav"
            sample = self._resolve_voice_sample(lang, voice)
            log.info("Chatterbox TTS: lang=%s voice=%s sample=%s", lang, voice, sample.name if sample else None)
            exag = float(settings.get("voice.chatterbox_exaggeration", 0.5))
            cfg = float(settings.get("voice.chatterbox_cfg_weight", 0.5))
            temp = float(settings.get("voice.chatterbox_temperature", 0.75))
            loop = asyncio.get_running_loop()

            def _gen() -> Path:
                import torch
                import torchaudio
                from chatterbox.mtl_tts import ChatterboxMultilingualTTS

                os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
                dev = "cuda" if torch.cuda.is_available() else "cpu"

                # Keep warm on CUDA across streamed sentences; idle timer / LLM chat releases automatically!
                if self._chatterbox_model is None:
                    self._chatterbox_model = ChatterboxMultilingualTTS.from_pretrained(device=dev)
                elif not self._chatterbox_on_cuda:
                    self._move_chatterbox(dev)
                self._chatterbox_on_cuda = (dev == "cuda")

                # Split per sentence so EVERY period / question / exclamation gets natural intonation & breath pause!
                sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]
                chunks: list[str] = []
                for s in sents:
                    # Merge only tiny <= 18 char fragments (e.g. "Tamam.", "Evet!") with neighbor
                    if chunks and len(s) <= 18 and len(chunks[-1]) + len(s) + 1 <= 160:
                        chunks[-1] = f"{chunks[-1]} {s}"
                    elif len(s) > 220:
                        # Sub-split very long sentences at commas
                        sub_parts = [p.strip() for p in re.split(r"(?<=,)\s+", s) if p.strip()]
                        buf = ""
                        for p in sub_parts:
                            if buf and len(buf) + len(p) + 1 > 190:
                                chunks.append(buf)
                                buf = p
                            else:
                                buf = f"{buf} {p}".strip()
                        if buf:
                            chunks.append(buf)
                    else:
                        chunks.append(s)
                if not chunks:
                    chunks = [text]

                # Prepare voice conditionals ONCE per request (always fresh for selected voice, faster across sentences!)
                if sample:
                    self._chatterbox_model.prepare_conditionals(str(sample), exaggeration=exag)

                kwargs: dict[str, Any] = {
                    "language_id": lang,
                    "exaggeration": exag,
                    "cfg_weight": cfg,
                    "temperature": temp,
                }

                parts = [self._chatterbox_model.generate(ch, **kwargs) for ch in chunks]
                if len(parts) == 1:
                    final = parts[0]
                else:
                    # Natural 0.24s breath pause between sentences
                    sil = torch.zeros(1, int(self._chatterbox_model.sr * 0.24))
                    merged = []
                    for i, p in enumerate(parts):
                        merged.append(p)
                        if i < len(parts) - 1:
                            merged.append(sil)
                    final = torch.cat(merged, dim=1)
                torchaudio.save(str(out_wav), final, self._chatterbox_model.sr)
                return out_wav

            res = await loop.run_in_executor(None, _gen)
            self._schedule_idle_release(18.0)
            return res

    def _move_chatterbox(self, target_device: str) -> None:
        m = self._chatterbox_model
        if m is None:
            return
        m.device = target_device
        for attr in ("t3", "s3gen", "ve"):
            sub = getattr(m, attr, None)
            if sub is not None and hasattr(sub, "to"):
                sub.to(target_device)
        conds = getattr(m, "conds", None)
        if conds is not None and hasattr(conds, "to"):
            conds.to(target_device)

    async def _synth_fish(
        self, text: str, lang: str, voice: str | None, ts: int, variant: str = "auto"
    ) -> Path:
        if variant == "s1":
            ckpt_dir = _find_fish_s1_checkpoint()
            ckpt_name = ckpt_dir.name if ckpt_dir else ""
        elif variant == "15":
            ckpt_dir = _find_fish_15_checkpoint()
            ckpt_name = "fish-speech-1.5" if ckpt_dir else ""
        else:
            ckpt_dir, ckpt_name = _find_fish_checkpoint()

        if ckpt_dir and FISH_VENV_PY.exists():
            return await self._synth_fish_local(ckpt_dir, ckpt_name, text, lang, voice, ts)

        if variant in ("s1", "15"):
            raise RuntimeError(f"Fish Speech ({variant}) modeli diskte bulunamadı")

        # Fallback: external HTTP Fish Speech server
        url = settings.get("voice.fish_speech_url", "http://127.0.0.1:8780").rstrip("/")
        payload: dict[str, Any] = {"text": text, "format": "wav"}
        if voice and not voice.endswith("Neural"):
            payload["reference_id"] = voice
        async with httpx.AsyncClient(timeout=120.0) as client:
            r = await client.post(f"{url}/v1/tts", json=payload)
            r.raise_for_status()
            out = self._output_dir / f"fish_{ts}.wav"
            out.write_bytes(r.content)
            return out

    async def _ensure_fish_worker(self, repo_dir: Path, ckpt_dir: Path, mode: str) -> None:
        if self._fish_proc and self._fish_proc.returncode is None and self._fish_mode == mode:
            return
        if self._fish_proc and self._fish_proc.returncode is None:
            try:
                await self._fish_rpc({"cmd": "quit"}, timeout=10.0)
            except Exception:
                self._fish_proc.terminate()
            try:
                await asyncio.wait_for(self._fish_proc.wait(), timeout=8.0)
            except Exception:
                self._fish_proc.kill()
            self._fish_loaded_gpu = False
        worker_py = Path(__file__).resolve().parent / "fish_worker.py"
        env = os.environ.copy()
        env["TMPDIR"] = settings.get("app.tmp_dir")
        log_dir = settings.data_path("logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        if self._fish_stderr_fh:
            try:
                self._fish_stderr_fh.close()
            except Exception:
                pass
        self._fish_stderr_fh = open(log_dir / "fish_worker.log", "a", encoding="utf-8")
        self._fish_proc = await asyncio.create_subprocess_exec(
            str(FISH_VENV_PY),
            str(worker_py),
            str(repo_dir),
            str(ckpt_dir),
            mode,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=self._fish_stderr_fh,
            env=env,
        )
        assert self._fish_proc.stdout is not None
        ready_line = await asyncio.wait_for(self._fish_proc.stdout.readline(), timeout=30.0)
        info = json.loads(ready_line.decode("utf-8", errors="replace"))
        if not info.get("ready"):
            raise RuntimeError(f"Fish worker başlatılamadı: {info}")
        self._fish_mode = mode

    def _resolve_fish_reference(self, lang: str, voice: str | None = None) -> tuple[str | None, str | None, int]:
        """
        Resolve reference clip + transcript for OpenAudio S1-mini:
          - `seed:<N>` -> native Fish voice with fixed seed (no cloning)
          - `native` / Edge `*Neural` / blank -> native Fish voice (seed=42)
          - Local profile name from `sounds/` (e.g. `narrator`, `speaker_a`, or `clone:<name>`)
            WITH a `.txt` sidecar -> consistent cloned voice!
        """
        seed = 42
        v = (voice or "").strip()
        if v.lower().startswith("seed:"):
            try:
                seed = int(v.split(":", 1)[1].strip())
            except ValueError:
                pass
            return None, None, seed

        if not v or v.lower() in ("native", "auto", "default") or v.endswith("Neural"):
            return None, None, seed

        sample = self._resolve_voice_sample(lang, v)
        if not sample or not sample.exists():
            return None, None, seed

        # Skip huge >500KB samples (~30s+) that exceed S1-mini prompt sweet spot
        if sample.stat().st_size > 550_000:
            return None, None, seed

        txt_sidecar = sample.with_suffix(".txt")
        if txt_sidecar.exists():
            t = txt_sidecar.read_text(encoding="utf-8").strip()
            if t:
                return str(sample), t, seed
        if sample.name in KNOWN_SAMPLE_TRANSCRIPTS:
            return str(sample), KNOWN_SAMPLE_TRANSCRIPTS[sample.name], seed
        return None, None, seed

    async def _fish_rpc(self, payload: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
        if not self._fish_proc or not self._fish_proc.stdin or not self._fish_proc.stdout:
            raise RuntimeError("Fish worker bağlı değil")
        self._fish_proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await self._fish_proc.stdin.drain()
        raw = await asyncio.wait_for(self._fish_proc.stdout.readline(), timeout=timeout)
        if not raw:
            raise RuntimeError("Fish worker kapandı")
        return json.loads(raw.decode("utf-8", errors="replace"))

    async def _synth_fish_local(
        self, ckpt_dir: Path, ckpt_name: str, text: str, lang: str, voice: str | None, ts: int
    ) -> Path:
        """
        Synthesize via warm persistent Fish Speech worker (S1-mini or 1.5)
        using Fish's OWN native voice by default (or explicit `clone` / `seed:<N>`),
        with automatic VRAM handoff and idle cleanup.
        """
        async with self._tts_lock:
            # Release Chatterbox / Qwen3-TTS if holding CUDA
            if self._chatterbox_on_cuda and self._chatterbox_model is not None:
                import torch

                self._move_chatterbox("cpu")
                self._chatterbox_on_cuda = False
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            if self._qwen_loaded_gpu and self._qwen_proc and self._qwen_proc.returncode is None:
                try:
                    await self._qwen_rpc({"cmd": "unload"})
                except Exception:
                    pass
                self._qwen_loaded_gpu = False

            is_v2 = "s1" in ckpt_name or (ckpt_dir / "codec.pth").exists()
            mode = "v2" if is_v2 else "v15"
            if not self._fish_loaded_gpu or self._fish_mode != mode:
                await self._ensure_vram_for_tts(needed_mb=6200 if is_v2 else 2600)

            repo_dir = FISH_REPO_V2 if is_v2 else FISH_REPO_V15
            await self._ensure_fish_worker(repo_dir, ckpt_dir, mode)

            out_wav = self._output_dir / f"fish_{ts}.wav"
            ref_audio, ref_text, seed = self._resolve_fish_reference(lang, voice)
            rpc_payload: dict[str, Any] = {
                "cmd": "synth",
                "text": text,
                "out_wav": str(out_wav),
                "seed": seed,
            }
            if is_v2 and ref_audio and ref_text:
                rpc_payload["ref_audio"] = ref_audio
                rpc_payload["ref_text"] = ref_text

            resp = await self._fish_rpc(rpc_payload)
            if not resp.get("ok") or not out_wav.exists():
                raise RuntimeError(resp.get("error", "Fish Speech sentez hatası"))
            self._fish_loaded_gpu = True
            self._schedule_idle_release(18.0)
            return out_wav

    async def _download_piper_voice(self, lang: str) -> Path | None:
        """Fetch the default Piper voice for `lang` (or English) once; returns the .onnx path."""
        if not settings.get("voice.piper_auto_download", True):
            return None
        rel = PIPER_DEFAULT_VOICES.get(lang) or PIPER_DEFAULT_VOICES["en"]
        name = rel.rsplit("/", 1)[-1]
        target = PIPER_VOICES_DIR / f"{name}.onnx"
        if target.exists():
            return target
        PIPER_VOICES_DIR.mkdir(parents=True, exist_ok=True)
        log.info("Downloading Piper voice %s (first use)…", name)
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True) as client:
            for suffix in (".onnx.json", ".onnx"):
                dst = PIPER_VOICES_DIR / f"{name}{suffix}"
                tmp = dst.with_name(dst.name + ".part")
                async with client.stream("GET", f"{PIPER_VOICES_URL}/{rel}{suffix}") as resp:
                    resp.raise_for_status()
                    with open(tmp, "wb") as fh:
                        async for chunk in resp.aiter_bytes(1 << 16):
                            fh.write(chunk)
                os.replace(tmp, dst)
        return target

    def _resolve_piper_model(self, lang: str, voice: str | None = None) -> Path:
        if not PIPER_VOICES_DIR.exists():
            raise RuntimeError("No Piper voices installed")
        v = (voice or "").strip()
        if v.startswith("piper:"):
            stem = v.split(":", 1)[1].strip()
            cand = PIPER_VOICES_DIR / f"{stem}.onnx"
            if cand.exists():
                return cand
        # Auto-pick best installed ONNX model for detected language
        pref_by_lang = {
            "tr": ["tr_TR-fahrettin-medium.onnx", "tr_TR-dfki-medium.onnx"],
            "en": ["en_US-amy-medium.onnx"],
            "de": ["de_DE-thorsten-medium.onnx", "de_DE-kerstin-low.onnx"],
        }
        for fname in pref_by_lang.get(lang, []):
            p = PIPER_VOICES_DIR / fname
            if p.exists():
                return p
        # Prefix scan by language code
        for p in sorted(PIPER_VOICES_DIR.glob(f"{lang}_*.onnx")):
            return p
        if lang in PIPER_DEFAULT_VOICES and settings.get("voice.piper_auto_download", True):
            raise FileNotFoundError(lang)  # caller downloads the voice for this language
        # Fallback to Turkish or first installed ONNX voice
        for fname in ("tr_TR-fahrettin-medium.onnx", "tr_TR-dfki-medium.onnx", "en_US-amy-medium.onnx"):
            p = PIPER_VOICES_DIR / fname
            if p.exists():
                return p
        any_onnx = next(iter(sorted(PIPER_VOICES_DIR.glob("*.onnx"))), None)
        if not any_onnx:
            raise RuntimeError("Hiç Piper .onnx modeli kurulu değil")
        return any_onnx

    async def _ensure_piper_worker(self) -> None:
        if self._piper_proc and self._piper_proc.returncode is None:
            return
        py = piper_python()
        if not py:
            raise RuntimeError("Piper is not installed (pip install piper-tts)")
        worker_py = Path(__file__).resolve().parent / "piper_worker.py"
        env = os.environ.copy()
        env["TMPDIR"] = settings.get("app.tmp_dir")
        env["PYTHONUTF8"] = "1"
        self._piper_proc = await asyncio.create_subprocess_exec(
            py,
            str(worker_py),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
        assert self._piper_proc.stdout is not None
        ready_line = await asyncio.wait_for(self._piper_proc.stdout.readline(), timeout=20.0)
        info = json.loads(ready_line.decode("utf-8", errors="replace"))
        if not info.get("ready"):
            raise RuntimeError(f"Piper worker başlatılamadı: {info}")

    async def _piper_rpc(self, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        if not self._piper_proc or not self._piper_proc.stdin or not self._piper_proc.stdout:
            raise RuntimeError("Piper worker bağlı değil")
        self._piper_proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await self._piper_proc.stdin.drain()
        raw = await asyncio.wait_for(self._piper_proc.stdout.readline(), timeout=timeout)
        if not raw:
            raise RuntimeError("Piper worker kapandı")
        return json.loads(raw.decode("utf-8", errors="replace"))

    async def _synth_piper(self, text: str, lang: str, voice: str | None, ts: int) -> Path:
        """100% local CPU ONNX synthesis via warm persistent worker (~0.1-0.2s, 0 MB VRAM!)."""
        async with self._piper_lock:
            try:
                model_path = self._resolve_piper_model(lang, voice)
            except (FileNotFoundError, RuntimeError):
                model_path = await self._download_piper_voice(lang)
                if model_path is None:
                    raise RuntimeError("No Piper voice installed for this language") from None
            log.info("Piper TTS (CPU, 0 VRAM): lang=%s model=%s chars=%d", lang, model_path.name, len(text))
            await self._ensure_piper_worker()
            out_wav = self._output_dir / f"piper_{ts}.wav"
            resp = await self._piper_rpc({"cmd": "synth", "text": text, "model": str(model_path), "out_wav": str(out_wav)})
            if not resp.get("ok") or not out_wav.exists():
                raise RuntimeError(resp.get("error", "Piper sentez hatası"))
            return out_wav

    async def _ensure_qwen_worker(self) -> None:
        if self._qwen_proc and self._qwen_proc.returncode is None:
            return
        if not QWEN_TTS_VENV_PY.exists() or not (QWEN_TTS_MODEL_DIR / "model.safetensors").exists():
            raise RuntimeError("Qwen3-TTS Türkçe modeli kurulu değil")
        worker_py = Path(__file__).resolve().parent / "qwen_tts_worker.py"
        env = os.environ.copy()
        env["TMPDIR"] = settings.get("app.tmp_dir")
        env["HF_HOME"] = str(Path(settings.get("app.cache_dir")) / "hf")
        log_dir = settings.data_path("logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        if self._qwen_stderr_fh:
            try:
                self._qwen_stderr_fh.close()
            except Exception:
                pass
        self._qwen_stderr_fh = open(log_dir / "qwen_tts_worker.log", "a", encoding="utf-8")
        self._qwen_proc = await asyncio.create_subprocess_exec(
            str(QWEN_TTS_VENV_PY),
            str(worker_py),
            str(QWEN_TTS_MODEL_DIR),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=self._qwen_stderr_fh,
            env=env,
        )
        assert self._qwen_proc.stdout is not None
        ready_line = await asyncio.wait_for(self._qwen_proc.stdout.readline(), timeout=30.0)
        info = json.loads(ready_line.decode("utf-8", errors="replace"))
        if not info.get("ready"):
            raise RuntimeError(f"Qwen3-TTS worker başlatılamadı: {info}")

    async def _qwen_rpc(self, payload: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
        if not self._qwen_proc or not self._qwen_proc.stdin or not self._qwen_proc.stdout:
            raise RuntimeError("Qwen3-TTS worker bağlı değil")
        self._qwen_proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await self._qwen_proc.stdin.drain()
        raw = await asyncio.wait_for(self._qwen_proc.stdout.readline(), timeout=timeout)
        if not raw:
            raise RuntimeError("Qwen3-TTS worker kapandı")
        return json.loads(raw.decode("utf-8", errors="replace"))

    async def _synth_qwen3_tts(self, text: str, lang: str, voice: str | None, ts: int) -> Path:
        """
        100% local Qwen3-TTS Turkish (`erkamk/qwen3-tts-tiny-tr`, 199M RL, ~0.84 GB VRAM)
        with zero-shot voice cloning across all `/sounds/` profiles and clean VRAM handoff.
        """
        async with self._tts_lock:
            # Release heavy GPU TTS if active
            if self._chatterbox_on_cuda and self._chatterbox_model is not None:
                import torch

                self._move_chatterbox("cpu")
                self._chatterbox_on_cuda = False
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            if self._fish_loaded_gpu and self._fish_proc and self._fish_proc.returncode is None:
                try:
                    await self._fish_rpc({"cmd": "unload"})
                except Exception:
                    pass
                self._fish_loaded_gpu = False

            if not self._qwen_loaded_gpu:
                # Only needs ~1.6 GB VRAM headroom (often fits right alongside gemma4:26b!)
                await self._ensure_vram_for_tts(needed_mb=1800)

            await self._ensure_qwen_worker()
            sample = self._resolve_voice_sample(lang, voice)
            if not sample or not sample.exists():
                raise RuntimeError("Qwen3-TTS klonlama için `/sounds` içinde referans ses bulunamadı")

            out_wav = self._output_dir / f"qwen3_{ts}.wav"
            log.info("Qwen3-TTS TR: lang=%s voice=%s sample=%s chars=%d", lang, voice, sample.name, len(text))
            resp = await self._qwen_rpc(
                {
                    "cmd": "synth",
                    "text": text,
                    "ref_audio": str(sample),
                    "out_wav": str(out_wav),
                }
            )
            if not resp.get("ok") or not out_wav.exists():
                raise RuntimeError(resp.get("error", "Qwen3-TTS sentez hatası"))
            self._qwen_loaded_gpu = resp.get("device", "").startswith("cuda")
            self._schedule_idle_release(18.0)
            return out_wav

    async def _convert(self, src: Path, target_format: str, ts: int) -> Path:
        """Convert & apply broadcast loudness normalization (-16 LUFS) so Fish/Chatterbox/Edge all sound loud & clear!"""
        fmt = target_format.lower().lstrip(".")
        if not self._ffmpeg:
            return src
        dst = self._output_dir / f"voice_{ts}.{fmt}"
        loudnorm = "loudnorm=I=-16:TP=-1.5:LRA=11"
        if fmt == "m4a":
            cmd = [
                self._ffmpeg, "-y", "-i", str(src), "-af", loudnorm,
                "-c:a", "aac", "-b:a", "96k", "-ar", "24000", "-ac", "1",
                "-movflags", "+faststart", str(dst),
            ]
        elif fmt == "ogg":
            cmd = [
                self._ffmpeg, "-y", "-i", str(src), "-af", loudnorm,
                "-c:a", "libopus", "-b:a", "48k", "-ar", "24000", "-ac", "1", str(dst),
            ]
        elif fmt == "mp3":
            cmd = [
                self._ffmpeg, "-y", "-i", str(src), "-af", loudnorm,
                "-c:a", "libmp3lame", "-b:a", "128k", str(dst),
            ]
        else:
            cmd = [self._ffmpeg, "-y", "-i", str(src), "-af", loudnorm, str(dst)]

        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        await proc.communicate()
        if dst.exists() and dst.stat().st_size > 256:
            if src != dst:
                src.unlink(missing_ok=True)
            return dst
        return src
