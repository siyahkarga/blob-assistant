"""
Blob Assistant — RTX 4090 (24 GB VRAM) Smart VRAM Orchestrator.

Monitors real GPU usage via nvidia-smi and coordinates clean handoffs between:
  - Always-resident LLM (Ollama)
  - Heavy GPU workloads (ComfyUI image generation, Blender Cycles render, Fish Speech S2 Pro)
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from typing import Any

import httpx

from config.settings import settings

log = logging.getLogger("my_assistant.vram")


class VRAMOrchestrator:
    """Arbitrates GPU memory so heavy jobs never OOM against loaded LLMs."""

    def __init__(self, event_bus=None) -> None:
        self.bus = event_bus
        self._heavy_lock = asyncio.Lock()
        self._active_heavy_task: str | None = None

    def get_gpu_stats(self) -> dict[str, Any]:
        """Query live NVIDIA GPU memory & utilization."""
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=3,
            ).strip()
            if out:
                parts = [p.strip() for p in out.splitlines()[0].split(",")]
                total = int(parts[1])
                used = int(parts[2])
                free = int(parts[3])
                return {
                    "available": True,
                    "gpu_name": parts[0],
                    "total_mb": total,
                    "used_mb": used,
                    "free_mb": free,
                    "used_pct": round(used / max(total, 1) * 100, 1),
                    "util_pct": int(parts[4]),
                    "temp_c": int(parts[5]),
                    "active_heavy_task": self._active_heavy_task,
                }
        except Exception as exc:
            log.debug("nvidia-smi unavailable: %s", exc)
        return {
            "available": False,
            "gpu_name": "N/A",
            "total_mb": settings.get("vram.total_mb", 24564),
            "used_mb": 0,
            "free_mb": 0,
            "used_pct": 0.0,
            "util_pct": 0,
            "temp_c": 0,
            "active_heavy_task": self._active_heavy_task,
        }

    async def list_loaded_ollama_models(self) -> list[dict[str, Any]]:
        url = settings.get("llm.ollama_url", "http://127.0.0.1:11434").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"{url}/api/ps")
                if r.status_code == 200:
                    return r.json().get("models", [])
        except Exception:
            pass
        return []

    async def unload_ollama_models(self) -> list[str]:
        """Gracefully evict currently loaded Ollama models from VRAM (keep_alive=0)."""
        url = settings.get("llm.ollama_url", "http://127.0.0.1:11434").rstrip("/")
        loaded = await self.list_loaded_ollama_models()
        unloaded: list[str] = []
        if not loaded:
            return unloaded
        async with httpx.AsyncClient(timeout=15) as client:
            for item in loaded:
                name = item.get("name") or item.get("model")
                if not name:
                    continue
                try:
                    await client.post(
                        f"{url}/api/generate",
                        json={"model": name, "keep_alive": 0},
                    )
                    unloaded.append(name)
                except Exception as exc:
                    log.warning("Failed to unload %s: %s", name, exc)
        if unloaded:
            log.info("VRAM yield: unloaded Ollama models %s", unloaded)
            if self.bus:
                await self.bus.publish("vram_status", self.get_gpu_stats())
        return unloaded

    async def evict_all_vram(self, *, tts=None, stt=None) -> dict[str, Any]:
        """
        Full VRAM Evacuation (Power OFF / Standby / Emergency Stop):
        Unloads ALL Ollama LLMs, local GPU TTS models, local Whisper STT, and ComfyUI,
        then flushes PyTorch CUDA caches so the GPU returns to idle (~0 MB AI VRAM).
        """
        import gc

        gpu_before = self.get_gpu_stats()
        unloaded_ollama = await self.unload_ollama_models()
        tts_released = False
        stt_released = False
        if tts is not None and hasattr(tts, "release_vram"):
            try:
                await tts.release_vram()
                tts_released = True
            except Exception as exc:
                log.warning("TTS VRAM release warning: %s", exc)
        if stt is not None and hasattr(stt, "release_vram"):
            try:
                stt_released = bool(stt.release_vram())
            except Exception as exc:
                log.warning("STT VRAM release warning: %s", exc)
        comfy_freed = await self.free_comfyui_vram()
        try:
            from capabilities.comfyui_studio import shutdown_comfy

            shutdown_comfy()
        except Exception:
            pass
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                if hasattr(torch.cuda, "ipc_collect"):
                    torch.cuda.ipc_collect()
        except Exception:
            pass
        # Give Ollama a brief moment to release CUDA context, then verify
        await asyncio.sleep(0.35)
        still_loaded = await self.list_loaded_ollama_models()
        if still_loaded:
            unloaded_ollama.extend(await self.unload_ollama_models())
            await asyncio.sleep(0.35)
        gpu_after = self.get_gpu_stats()
        if self.bus:
            await self.bus.publish("vram_status", gpu_after)
        return {
            "unloaded_ollama": list(dict.fromkeys(unloaded_ollama)),
            "tts_released": tts_released,
            "stt_released": stt_released,
            "comfy_freed": comfy_freed,
            "gpu_before": gpu_before,
            "gpu_after": gpu_after,
        }

    async def free_comfyui_vram(self) -> bool:
        comfy_url = settings.get("capabilities.comfyui_url", "http://127.0.0.1:8188").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.post(
                    f"{comfy_url}/free",
                    json={"unload_models": True, "free_memory": True},
                )
                return r.status_code == 200
        except Exception:
            return False

    async def acquire_heavy_gpu(self, task_name: str, yield_llm: bool | None = None) -> None:
        """Prepare GPU for ComfyUI / Blender Cycles / heavy TTS by yielding LLM VRAM."""
        await self._heavy_lock.acquire()
        self._active_heavy_task = task_name
        should_yield = (
            settings.get("vram.auto_yield_llm_for_heavy_gpu", True)
            if yield_llm is None
            else yield_llm
        )
        if should_yield:
            await self.unload_ollama_models()
        if self.bus:
            await self.bus.publish("vram_status", self.get_gpu_stats())

    async def release_heavy_gpu(self, free_comfy: bool = False) -> None:
        try:
            if free_comfy:
                await self.free_comfyui_vram()
            self._active_heavy_task = None
            if self.bus:
                await self.bus.publish("vram_status", self.get_gpu_stats())
        finally:
            if self._heavy_lock.locked():
                self._heavy_lock.release()
