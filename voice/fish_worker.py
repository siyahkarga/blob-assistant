"""
Blob Assistant — Persistent Warm Fish Speech Worker (runs inside fish_venv).

Keeps Fish Speech 1.5 (or OpenAudio S1-mini) loaded ONCE so sentence-by-sentence
streaming synthesis takes ~1-2s per sentence instead of 14s cold-start per call!
Protocol: line-delimited JSON on stdin/stdout:
  -> {"cmd": "synth", "text": "...", "out_wav": "/path/out.wav"}
  <- {"ok": true, "out_wav": "/path/out.wav", "sec": 1.24}
  -> {"cmd": "unload"}
  <- {"ok": true}
"""

from __future__ import annotations

import gc
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch


class WarmFish15:
    def __init__(self, repo_dir: Path, ckpt_dir: Path) -> None:
        if str(repo_dir) not in sys.path:
            sys.path.insert(0, str(repo_dir))
        self.repo_dir = repo_dir
        self.ckpt_dir = ckpt_dir
        self.vq_ckpt = ckpt_dir / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"
        self.llama_model = None
        self.decode_one_token = None
        self.vq_model = None
        self.generate_long = None

    def ensure_loaded(self) -> None:
        if self.llama_model is not None and self.vq_model is not None:
            return
        from fish_speech.models.text2semantic.inference import generate_long, load_model as load_llama
        from fish_speech.models.vqgan.inference import load_model as load_vq

        self.generate_long = generate_long
        device = "cuda" if torch.cuda.is_available() else "cpu"
        precision = torch.half if device == "cuda" else torch.float32

        self.llama_model, self.decode_one_token = load_llama(
            self.ckpt_dir, device, precision, compile=False
        )
        with torch.device(device):
            self.llama_model.setup_caches(
                max_batch_size=1,
                max_seq_len=min(1024, self.llama_model.config.max_seq_len),
                dtype=next(self.llama_model.parameters()).dtype,
            )
        self.vq_model = load_vq("firefly_gan_vq", str(self.vq_ckpt), device=device)

    @torch.inference_mode()
    def synthesize(
        self,
        text: str,
        out_wav: Path,
        seed: int = 42,
        ref_audio: str | None = None,
        ref_text: str | None = None,
    ) -> float:
        t0 = time.perf_counter()
        self.ensure_loaded()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        torch.manual_seed(seed)
        if device == "cuda":
            torch.cuda.manual_seed(seed)

        # Cap max_new_tokens cleanly proportional to text length (21Hz semantic tokens -> ~3 tokens/char max)
        max_tok = max(80, min(420, int(len(text) * 2.5) + 40))

        codes_list = []
        gen = self.generate_long(
            model=self.llama_model,
            device=device,
            decode_one_token=self.decode_one_token,
            text=text,
            num_samples=1,
            max_new_tokens=max_tok,
            top_p=0.7,
            repetition_penalty=1.2,
            temperature=0.7,
            compile=False,
            iterative_prompt=True,
            chunk_length=120,
            prompt_text=None,
            prompt_tokens=None,
        )
        for resp in gen:
            if resp.action == "sample":
                codes_list.append(resp.codes)
            elif resp.action == "next":
                break

        if not codes_list:
            raise RuntimeError("Fish Speech no semantic codes generated")

        indices = torch.cat(codes_list, dim=1).to(device).long()
        if indices.ndim == 2:
            indices = indices[None]
        lengths = torch.tensor([indices.shape[2]], device=device, dtype=torch.long)
        fake_audios, _ = self.vq_model.decode(indices=indices, feature_lengths=lengths)
        audio = fake_audios[0, 0].float().cpu().numpy()
        sf.write(str(out_wav), audio, self.vq_model.spec_transform.sample_rate)
        return time.perf_counter() - t0

    def unload(self) -> None:
        self.llama_model = None
        self.decode_one_token = None
        self.vq_model = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


class WarmFishV2:
    """Supports OpenAudio S1-mini (DualARTransformer + modded_dac_vq DAC codec) with cached voice cloning."""

    def __init__(self, repo_dir: Path, ckpt_dir: Path) -> None:
        if str(repo_dir) not in sys.path:
            sys.path.insert(0, str(repo_dir))
        self.repo_dir = repo_dir
        self.ckpt_dir = ckpt_dir
        self.model = None
        self.decode_one_token = None
        self.codec = None
        self.generate_long = None
        self._ref_cache: dict[str, torch.Tensor] = {}

    def ensure_loaded(self) -> None:
        if self.model is not None and self.codec is not None:
            return
        import types

        # Lightweight stub so audiotools (imported by modded_dac) doesn't need 100MB tensorboard
        if "torch.utils.tensorboard" not in sys.modules:
            tb_mod = types.ModuleType("torch.utils.tensorboard")
            tb_mod.SummaryWriter = object
            sys.modules["torch.utils.tensorboard"] = tb_mod

        from fish_speech.models.dac.inference import load_model as load_dac
        from fish_speech.models.text2semantic.inference import generate_long, init_model

        self.generate_long = generate_long
        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cuda":
            precision = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.half
        else:
            precision = torch.float32

        self.model, self.decode_one_token = init_model(str(self.ckpt_dir), device, precision, compile=False)
        self.codec = load_dac("modded_dac_vq", str(self.ckpt_dir / "codec.pth"), device=device)

    @torch.inference_mode()
    def _encode_ref(self, ref_audio: str, device: str) -> torch.Tensor | None:
        if not ref_audio or not Path(ref_audio).exists():
            return None
        if ref_audio in self._ref_cache:
            return self._ref_cache[ref_audio]
        import torchaudio

        audio, sr = torchaudio.load(ref_audio)
        if audio.shape[0] > 1:
            audio = audio.mean(0, keepdim=True)
        audio = torchaudio.functional.resample(audio, sr, self.codec.sample_rate)
        audios = audio[None].to(device)
        audio_lengths = torch.tensor([audios.shape[2]], device=device, dtype=torch.long)
        indices, _ = self.codec.encode(audios, audio_lengths)
        if indices.ndim == 3:
            indices = indices[0]
        ref_codes = indices.detach().cpu()
        self._ref_cache[ref_audio] = ref_codes
        return ref_codes

    @torch.inference_mode()
    def synthesize(
        self,
        text: str,
        out_wav: Path,
        seed: int = 42,
        ref_audio: str | None = None,
        ref_text: str | None = None,
    ) -> float:
        t0 = time.perf_counter()
        self.ensure_loaded()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        torch.manual_seed(seed)
        if device == "cuda":
            torch.cuda.manual_seed(seed)

        prompt_tokens = None
        prompt_text = None
        if ref_audio and ref_text:
            prompt_tokens = self._encode_ref(ref_audio, device)
            if prompt_tokens is not None:
                prompt_text = ref_text

        max_tok = max(80, min(420, int(len(text) * 2.5) + 40))

        codes_list = []
        gen = self.generate_long(
            model=self.model,
            device=device,
            decode_one_token=self.decode_one_token,
            text=text,
            num_samples=1,
            max_new_tokens=max_tok,
            top_p=0.8,
            repetition_penalty=1.1,
            temperature=0.75,
            compile=False,
            iterative_prompt=True,
            chunk_length=200,
            prompt_text=prompt_text,
            prompt_tokens=prompt_tokens,
        )
        for resp in gen:
            if resp.action == "sample":
                codes_list.append(resp.codes)
            elif resp.action == "next":
                break
        if not codes_list:
            raise RuntimeError("OpenAudio S1-mini no semantic codes generated")

        indices = torch.cat(codes_list, dim=1).to(device).long()
        if indices.ndim == 3:
            indices = indices[0]
        indices_lens = torch.tensor([indices.shape[1]], device=device, dtype=torch.long)
        fake_audios, _ = self.codec.decode(indices, indices_lens)
        audio = fake_audios[0, 0].detach().float().cpu().numpy()
        sf.write(str(out_wav), audio, self.codec.sample_rate)
        return time.perf_counter() - t0

    def unload(self) -> None:
        self.model = None
        self.decode_one_token = None
        self.codec = None
        self._ref_cache.clear()
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def main() -> None:
    repo_dir = Path(sys.argv[1])
    ckpt_dir = Path(sys.argv[2])
    mode = sys.argv[3]  # v15 | v2

    # Redirect noisy library prints to stderr so stdout stays pure JSON protocol
    real_stdout = sys.stdout
    sys.stdout = sys.stderr

    worker = WarmFishV2(repo_dir, ckpt_dir) if mode == "v2" else WarmFish15(repo_dir, ckpt_dir)

    def send(obj: dict) -> None:
        real_stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        real_stdout.flush()

    send({"ready": True, "mode": mode})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            cmd = req.get("cmd")
            if cmd == "synth":
                dt = worker.synthesize(
                    req["text"],
                    Path(req["out_wav"]),
                    seed=int(req.get("seed", 42)),
                    ref_audio=req.get("ref_audio"),
                    ref_text=req.get("ref_text"),
                )
                send({"ok": True, "out_wav": req["out_wav"], "sec": round(dt, 3)})
            elif cmd == "unload":
                worker.unload()
                send({"ok": True})
            elif cmd == "quit":
                worker.unload()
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
