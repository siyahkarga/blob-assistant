#!/usr/bin/env python3
"""
Persistent warm Qwen3-TTS Turkish worker (`erkamk/qwen3-tts-tiny-tr`, Apache 2.0, 199M RL).

Communicates via JSONL over stdin/stdout (same protocol as `fish_worker.py` & `piper_worker.py`).
Supports:
  - Lazy load on RTX 4090 CUDA (~0.84 GB VRAM, bfloat16) with CPU float32 fallback
  - Zero-shot voice cloning from ANY clean 5-15s clip in `voice.voice_samples_dir`
    with in-memory `voice_clone_prompt` caching per speaker file
  - Turkish number-to-words conversion + `İ->i` / `I->ı` normalization (per model card)
  - Sentence-by-sentence generation with 0.22s natural breath pause (prevents long-text cutoff)
  - `{"cmd": "unload"}` for instant 0-VRAM release when LLM needs full GPU
"""

from __future__ import annotations

import gc
import json
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any


_ONES = ["", "bir", "iki", "üç", "dört", "beş", "altı", "yedi", "sekiz", "dokuz"]
_TENS = ["", "on", "yirmi", "otuz", "kırk", "elli", "altmış", "yetmiş", "seksen", "doksan"]


def _int_to_turkish(n: int) -> str:
    if n == 0:
        return "sıfır"
    if n < 0:
        return "eksi " + _int_to_turkish(-n)
    parts: list[str] = []

    def _below_1000(x: int) -> str:
        p: list[str] = []
        h = x // 100
        if h == 1:
            p.append("yüz")
        elif h > 1:
            p.append(f"{_ONES[h]} yüz")
        rem = x % 100
        t = rem // 10
        o = rem % 10
        if t:
            p.append(_TENS[t])
        if o:
            p.append(_ONES[o])
        return " ".join(p)

    billions = n // 1_000_000_000
    n %= 1_000_000_000
    millions = n // 1_000_000
    n %= 1_000_000
    thousands = n // 1_000
    n %= 1_000

    if billions:
        parts.append(f"{_below_1000(billions)} milyar")
    if millions:
        parts.append(f"{_below_1000(millions)} milyon")
    if thousands == 1:
        parts.append("bin")
    elif thousands > 1:
        parts.append(f"{_below_1000(thousands)} bin")
    if n:
        parts.append(_below_1000(n))
    return " ".join(parts)


def _prepare_turkish_text(text: str) -> str:
    """Convert raw digits/times/percents to Turkish words and normalize İ/I per erkamk/qwen3-tts-tiny-tr card."""
    s = (text or "").strip()
    # Times like 14:30 -> on dört otuz
    def _time_sub(m: re.Match[str]) -> str:
        hh, mm = int(m.group(1)), int(m.group(2))
        if mm == 0:
            return _int_to_turkish(hh)
        return f"{_int_to_turkish(hh)} {_int_to_turkish(mm)}"

    s = re.sub(r"\b(\d{1,2}):(\d{2})\b", _time_sub, s)
    # Percentages like %98 or 98% -> yüzde doksan sekiz
    s = re.sub(r"%\s*(\d{1,6})\b", lambda m: f"yüzde {_int_to_turkish(int(m.group(1)))}", s)
    s = re.sub(r"\b(\d{1,6})\s*%", lambda m: f"yüzde {_int_to_turkish(int(m.group(1)))}", s)
    # Decimals like 3.5 or 3,5 -> üç virgül beş
    s = re.sub(
        r"\b(\d{1,6})[.,](\d{1,3})\b",
        lambda m: f"{_int_to_turkish(int(m.group(1)))} virgül {_int_to_turkish(int(m.group(2)))}",
        s,
    )
    # Standalone integers up to 9 digits
    s = re.sub(
        r"\b(\d{1,9})\b",
        lambda m: _int_to_turkish(int(m.group(1))),
        s,
    )
    # Model card requirement: training text had no capital İ or I
    s = s.replace("İ", "i").replace("I", "ı")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _split_chunks(text: str, max_len: int = 165) -> list[str]:
    sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if s.strip()]
    chunks: list[str] = []
    for s in sents:
        if chunks and len(s) <= 20 and len(chunks[-1]) + len(s) + 1 <= max_len:
            chunks[-1] = f"{chunks[-1]} {s}"
        elif len(s) > max_len:
            parts = [p.strip() for p in re.split(r"(?<=,)\s+", s) if p.strip()]
            buf = ""
            for p in parts:
                if buf and len(buf) + len(p) + 1 > max_len:
                    chunks.append(buf)
                    buf = p
                else:
                    buf = f"{buf} {p}".strip()
            if buf:
                chunks.append(buf)
        else:
            chunks.append(s)
    return chunks or [text]


def _load_ref_audio_tuple(ref_path: str) -> tuple[Any, int]:
    """Load reference clip (mp3/wav/ogg/flac) trimmed cleanly to max 12s for crisp x-vector speaker embedding."""
    import librosa
    import numpy as np

    wav, sr = librosa.load(ref_path, sr=24000, mono=True, duration=12.0)
    wav = np.asarray(wav, dtype=np.float32)
    return wav, int(sr)


def main() -> None:
    # Keep stdout strictly clean for JSONL protocol lines (library warnings from qwen_tts/sox go to stderr!)
    real_stdout = sys.stdout
    sys.stdout = sys.stderr

    def _emit(obj: dict[str, Any]) -> None:
        real_stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        real_stdout.flush()

    if len(sys.argv) < 2:
        _emit({"ready": False, "error": "usage: qwen_tts_worker.py <model_dir>"})
        sys.exit(1)

    model_dir = sys.argv[1]
    state: dict[str, Any] = {
        "model": None,
        "device": "cpu",
        "voice_cache": {},  # (ref_path, mtime) -> voice_clone_prompt
    }

    def _ensure_loaded() -> Any:
        if state["model"] is not None:
            return state["model"]
        import torch
        from qwen_tts import Qwen3TTSModel

        os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        use_cuda = torch.cuda.is_available()
        device = "cuda:0" if use_cuda else "cpu"
        dtype = torch.bfloat16 if use_cuda else torch.float32
        model = Qwen3TTSModel.from_pretrained(model_dir, device_map=device, dtype=dtype)
        state["model"] = model
        state["device"] = device
        state["voice_cache"].clear()
        return model

    def _unload() -> None:
        import torch

        state["model"] = None
        state["voice_cache"].clear()
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def _get_voice_prompt(model: Any, ref_audio: str) -> Any:
        p = Path(ref_audio)
        key = (str(p), p.stat().st_mtime if p.exists() else 0.0)
        cached = state["voice_cache"].get(key)
        if cached is not None:
            return cached
        wav_tuple = _load_ref_audio_tuple(str(p))
        prompt = model.create_voice_clone_prompt(ref_audio=wav_tuple, x_vector_only_mode=True)
        # Cap cache size to 16 voices
        if len(state["voice_cache"]) >= 16:
            state["voice_cache"].clear()
        state["voice_cache"][key] = prompt
        return prompt

    _emit({"ready": True, "model_dir": model_dir})

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except Exception as exc:
            _emit({"ok": False, "error": f"bad json: {exc}"})
            continue

        cmd = req.get("cmd")
        if cmd == "quit":
            _unload()
            _emit({"ok": True})
            break
        if cmd == "unload":
            _unload()
            _emit({"ok": True})
            continue
        if cmd == "synth":
            try:
                import numpy as np
                import soundfile as sf

                text = str(req.get("text", "")).strip()
                out_wav = str(req.get("out_wav", ""))
                ref_audio = str(req.get("ref_audio", "")).strip()
                if not text:
                    raise ValueError("Boş metin")
                if not ref_audio or not Path(ref_audio).exists():
                    raise ValueError(f"Referans ses bulunamadı: {ref_audio}")

                model = _ensure_loaded()
                voice_prompt = _get_voice_prompt(model, ref_audio)
                norm = _prepare_turkish_text(text)
                chunks = _split_chunks(norm, max_len=165)

                audio_parts: list[Any] = []
                sr_out = 24000
                for ch in chunks:
                    max_tok = max(48, min(320, 25 + 2 * len(ch)))
                    wavs, rate = model.generate_voice_clone(
                        text=ch,
                        language="Auto",
                        voice_clone_prompt=voice_prompt,
                        non_streaming_mode=True,
                        max_new_tokens=max_tok,
                        temperature=0.7,
                        subtalker_temperature=0.6,
                        repetition_penalty=1.0,
                    )
                    sr_out = int(rate)
                    audio_parts.append(np.asarray(wavs[0], dtype=np.float32))

                if len(audio_parts) == 1:
                    final = audio_parts[0]
                else:
                    sil = np.zeros(int(sr_out * 0.22), dtype=np.float32)
                    merged = []
                    for i, part in enumerate(audio_parts):
                        merged.append(part)
                        if i < len(audio_parts) - 1:
                            merged.append(sil)
                    final = np.concatenate(merged)

                sf.write(out_wav, final, sr_out)
                _emit(
                    {
                        "ok": True,
                        "out_wav": out_wav,
                        "sr": sr_out,
                        "duration_sec": round(len(final) / float(sr_out), 2),
                        "device": state["device"],
                    }
                )
            except Exception as exc:
                tb = traceback.format_exc()[-1000:]
                _emit({"ok": False, "error": f"{exc}\n{tb}"})
        else:
            _emit({"ok": False, "error": f"unknown cmd: {cmd}"})


if __name__ == "__main__":
    main()
