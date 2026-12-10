"""
Blob Assistant — Voice Lab A/B Benchmark Runner.
Synthesizes the same test phrase across every available TTS engine and reports latency & audio paths.
"""

from __future__ import annotations

import time
from typing import Any

from voice.tts import TTSEngine

DEFAULT_TEST_TEXTS = {
    "tr": "Merhaba, saat 14:30 toplantını hatırlatıyorum. Sistem yüzde 98 hazır, nasıl yardımcı olabilirim?",
    "en": "Hey there, your local assistant is online and ready. Let's build something awesome today.",
    "de": "Hallo, dein lokaler Assistent ist bereit. Wie kann ich dir heute helfen?",
}


async def run_voice_benchmark(
    tts: TTSEngine, text: str | None = None, lang: str = "tr"
) -> list[dict[str, Any]]:
    sample = (text or DEFAULT_TEST_TEXTS.get(lang, DEFAULT_TEST_TEXTS["tr"])).strip()
    probes = await tts.probe_engines()
    results: list[dict[str, Any]] = []
    for name, info in probes.items():
        if not info.get("available"):
            results.append(
                {
                    "engine": name,
                    "available": False,
                    "best_for": info.get("best_for", ""),
                    "install_hint": info.get("install_hint", ""),
                }
            )
            continue
        t0 = time.perf_counter()
        try:
            path, used = await tts.synthesize(sample, lang=lang, engine=name, output_format="mp3")
            dt = round(time.perf_counter() - t0, 3)
            results.append(
                {
                    "engine": name,
                    "available": True,
                    "ok": bool(path and used == name),
                    "latency_sec": dt,
                    "audio_file": path.name if path else None,
                    "best_for": info.get("best_for", ""),
                }
            )
        except Exception as exc:
            dt = round(time.perf_counter() - t0, 3)
            results.append(
                {
                    "engine": name,
                    "available": True,
                    "ok": False,
                    "latency_sec": dt,
                    "error": str(exc)[:180],
                    "best_for": info.get("best_for", ""),
                }
            )
    return results
