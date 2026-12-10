"""
Blob Assistant — Persistent Warm Piper TTS Worker (100% Local CPU ONNX, ZERO GPU VRAM!).

Keeps loaded Piper ONNX voice models warm in system RAM so every sentence synthesizes
in ~0.08–0.18 seconds without touching RTX 4090 VRAM or unloading the local LLM!
Protocol: line-delimited JSON on stdin/stdout:
  -> {"cmd": "synth", "text": "...", "model": "/path/to/voice.onnx", "out_wav": "/path/out.wav"}
  <- {"ok": true, "out_wav": "/path/out.wav", "sec": 0.112}
"""

from __future__ import annotations

import json
import sys
import time
import wave
from pathlib import Path

try:
    from piper_tts import PiperVoice
except ImportError:  # piper-tts releases before the module rename
    from piper import PiperVoice  # type: ignore[no-redef]


def main() -> None:
    real_stdout = sys.stdout
    sys.stdout = sys.stderr

    cache: dict[str, PiperVoice] = {}

    def send(obj: dict) -> None:
        real_stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        real_stdout.flush()

    send({"ready": True})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd")
            if cmd == "synth":
                t0 = time.perf_counter()
                model_path = str(req["model"])
                voice = cache.get(model_path)
                if voice is None:
                    voice = PiperVoice.load(model_path)
                    cache[model_path] = voice
                out_wav = Path(req["out_wav"])
                with wave.open(str(out_wav), "wb") as wf:
                    voice.synthesize_wav(req["text"], wf)
                send({"ok": True, "out_wav": str(out_wav), "sec": round(time.perf_counter() - t0, 3)})
            elif cmd == "quit":
                send({"ok": True})
                break
            else:
                send({"ok": False, "error": f"Unknown cmd: {cmd}"})
        except Exception as exc:
            import traceback

            traceback.print_exc(file=sys.stderr)
            send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    main()
