"""
Blob Assistant — ComfyUI Studio Engine (Dynamic Workflows + VRAM Coordination + Live Progress).

Automatically coordinates with VRAMOrchestrator on RTX 4090 so ComfyUI never OOMs against Ollama,
starts ComfyUI on-demand if stopped, parses any workflow dynamically, and saves all outputs
to `<data_dir>/images/`.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import random
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

from capabilities.registry import ToolContext, tool
from config.settings import settings
from core.models import ToolResult

log = logging.getLogger("my_assistant.comfyui")

_comfy_proc: subprocess.Popen | None = None
_last_images: dict[str, dict[str, Any]] = {}  # scope -> {path, prompt, seed}

ORIENTATIONS = {
    "portrait": (768, 1280),
    "landscape": (1280, 768),
    "square": (1024, 1024),
    "hd": (1080, 1920),
    "fullhd": (1920, 1080),
}
QUALITIES = {"fast": 4, "good": 8, "best": 16}


def _comfy_url() -> str:
    return settings.get("capabilities.comfyui_url", "http://127.0.0.1:8188").rstrip("/")


async def _is_comfy_up() -> bool:
    try:
        async with httpx.AsyncClient(timeout=2.5) as c:
            return (await c.get(f"{_comfy_url()}/system_stats")).status_code == 200
    except Exception:
        return False


async def ensure_comfy_running(wait_sec: int = 90) -> bool:
    global _comfy_proc
    if await _is_comfy_up():
        return True
    if not settings.get("capabilities.comfyui_autostart", True):
        return False
    cdir = Path(str(settings.get("capabilities.comfyui_dir", "") or "")).expanduser()
    if not str(settings.get("capabilities.comfyui_dir", "") or "").strip():
        log.warning("ComfyUI auto-start skipped: set capabilities.comfyui_dir in your config")
        return False
    main_py = cdir / "main.py"
    pybin = cdir / "venv" / "bin" / "python"
    if not main_py.exists() or not pybin.exists():
        log.warning("ComfyUI not found at %s", cdir)
        return False
    port = _comfy_url().rsplit(":", 1)[-1]
    log.info("Starting ComfyUI on-demand (port %s)...", port)
    _comfy_proc = subprocess.Popen(
        [str(pybin), str(main_py), "--listen", "127.0.0.1", "--port", port],
        cwd=str(cdir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        from core.lifecycle import track

        track(_comfy_proc.pid, kind="service", label="ComfyUI")
    except Exception:
        pass
    deadline = time.time() + wait_sec
    while time.time() < deadline:
        if await _is_comfy_up():
            return True
        await asyncio.sleep(2.0)
    return False


def shutdown_comfy() -> None:
    global _comfy_proc
    if _comfy_proc and _comfy_proc.poll() is None:
        _comfy_proc.terminate()
        try:
            _comfy_proc.wait(timeout=8)
        except Exception:
            _comfy_proc.kill()
        _comfy_proc = None


def _load_workflow(filename_candidates: list[str]) -> dict[str, Any] | None:
    wf_dir = Path(settings.get("capabilities.workflows_dir", "")).expanduser()
    for name in filename_candidates:
        p = wf_dir / name
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    return None


def _patch_workflow(
    wf: dict[str, Any],
    *,
    prompt: str,
    seed: int,
    steps: int | None = None,
    width: int | None = None,
    height: int | None = None,
    uploaded_image: str | None = None,
) -> dict[str, Any]:
    wf = copy.deepcopy(wf)
    # 1. Patch positive CLIPTextEncode (first non-empty or non-negative encode)
    prompt_patched = False
    for nid, node in wf.items():
        if node.get("class_type") == "CLIPTextEncode":
            title = str(node.get("_meta", {}).get("title", "")).lower()
            if "negative" in title:
                continue
            node.setdefault("inputs", {})["text"] = prompt
            prompt_patched = True
            break
    if not prompt_patched:
        for node in wf.values():
            if node.get("class_type") == "CLIPTextEncode":
                node.setdefault("inputs", {})["text"] = prompt
                break

    # 2. Patch seed, steps, latent size, LoadImage dynamically
    for node in wf.values():
        ct = node.get("class_type", "")
        inp = node.setdefault("inputs", {})
        if "KSampler" in ct and "Select" not in ct:
            if "seed" in inp:
                inp["seed"] = seed
            if steps and "steps" in inp:
                inp["steps"] = steps
        elif ct == "RandomNoise" and "noise_seed" in inp:
            inp["noise_seed"] = seed
        elif "Scheduler" in ct and steps and "steps" in inp:
            inp["steps"] = steps
        elif "Empty" in ct and "Latent" in ct:
            if width and "width" in inp:
                inp["width"] = width
            if height and "height" in inp:
                inp["height"] = height
        elif ct == "LoadImage" and uploaded_image:
            inp["image"] = uploaded_image

    return wf


async def _run_comfy_workflow(wf: dict[str, Any], bus=None) -> Path | None:
    client_id = uuid.uuid4().hex
    url = _comfy_url()
    async with httpx.AsyncClient(timeout=180.0) as client:
        r = await client.post(f"{url}/prompt", json={"prompt": wf, "client_id": client_id})
        r.raise_for_status()
        prompt_id = r.json()["prompt_id"]

        if bus:
            await bus.publish("comfy_progress", {"status": "queued", "prompt_id": prompt_id})

        deadline = time.time() + 240.0
        while time.time() < deadline:
            await asyncio.sleep(1.0)
            hist_r = await client.get(f"{url}/history/{prompt_id}")
            if hist_r.status_code != 200:
                continue
            hist = hist_r.json().get(prompt_id)
            if not hist:
                continue
            outputs = hist.get("outputs", {})
            for node_out in outputs.values():
                images = node_out.get("images") or []
                if images:
                    info = images[0]
                    img_r = await client.get(
                        f"{url}/view",
                        params={
                            "filename": info["filename"],
                            "subfolder": info.get("subfolder", ""),
                            "type": info.get("type", "output"),
                        },
                    )
                    img_r.raise_for_status()
                    out_path = settings.data_path("images", f"gen_{int(time.time()*1000)}.png")
                    out_path.write_bytes(img_r.content)
                    if bus:
                        await bus.publish("comfy_progress", {"status": "done", "file": out_path.name})
                    return out_path
    return None


@tool(
    name="generate_image",
    description="ComfyUI kullanarak metinden yeni görsel üretir. Prompt İngilizce ve betimleyici olmalıdır.",
    group="image",
    timeout=300,
    parameters={
        "prompt": {"type": "string", "description": "Detaylı İngilizce görsel promptu", "required": True},
        "orientation": {"type": "string", "enum": ["portrait", "landscape", "square", "hd", "fullhd"]},
        "quality": {"type": "string", "enum": ["fast", "good", "best"]},
        "same_seed": {"type": "boolean", "description": "True ise önceki görselin seed'ini korur"},
    },
    keywords=["resim", "görsel", "çiz", "fotoğraf", "image", "draw", "render", "portre"],
)
async def generate_image(
    prompt: str,
    orientation: str = "square",
    quality: str = "good",
    same_seed: bool = False,
    ctx: ToolContext | None = None,
) -> ToolResult:
    wf = _load_workflow(["generate_image.json", "generrate_image.json"])
    if not wf:
        return ToolResult.error("❌ ComfyUI görsel üretim workflow dosyası bulunamadı.")

    if ctx and ctx.vram:
        await ctx.vram.acquire_heavy_gpu("comfyui_generate")

    try:
        if not await ensure_comfy_running():
            return ToolResult.error("❌ ComfyUI başlatılamadı veya erişilemiyor.")
        scope = ctx.scope if ctx else "default"
        prev = _last_images.get(scope, {})
        seed = prev.get("seed", random.randint(1, 2**31 - 1)) if same_seed else random.randint(1, 2**31 - 1)
        w, h = ORIENTATIONS.get(orientation, (1024, 1024))
        steps = QUALITIES.get(quality, 8)
        patched = _patch_workflow(wf, prompt=prompt, seed=seed, steps=steps, width=w, height=h)
        out_path = await _run_comfy_workflow(patched, bus=ctx.bus if ctx else None)
        if not out_path:
            return ToolResult.error("❌ Görsel üretilemedi (zaman aşımı).")
        _last_images[scope] = {"path": str(out_path), "prompt": prompt, "seed": seed}
        return ToolResult(text="🎨 Görsel üretildi.", attachment=out_path, kind="image", meta={"seed": seed})
    finally:
        if ctx and ctx.vram:
            await ctx.vram.release_heavy_gpu(free_comfy=True)


@tool(
    name="edit_image",
    description="Son üretilen veya gönderilen görseli ComfyUI edit workflow'u ile değiştirir/düzenler.",
    group="image",
    timeout=300,
    parameters={
        "prompt": {"type": "string", "description": "İstenen yeni görselin tam İngilizce açıklaması", "required": True},
        "source_image_path": {"type": "string", "description": "Opsiyonel kaynak görsel dosya yolu (boşsa son görsel)"},
    },
    keywords=["düzenle", "değiştir", "ekle", "edit", "resmi"],
)
async def edit_image(prompt: str, source_image_path: str = "", ctx: ToolContext | None = None) -> ToolResult:
    wf = _load_workflow(["edit_image.json"])
    if not wf:
        return ToolResult.error("❌ ComfyUI edit_image.json workflow dosyası bulunamadı.")

    scope = ctx.scope if ctx else "default"
    src = Path(source_image_path) if source_image_path else Path(_last_images.get(scope, {}).get("path", ""))
    if not src.exists():
        return ToolResult.error("⚠️ Düzenlenecek kaynak görsel bulunamadı. Önce bir görsel üretin veya gönderin.")

    if ctx and ctx.vram:
        await ctx.vram.acquire_heavy_gpu("comfyui_edit")

    try:
        if not await ensure_comfy_running():
            return ToolResult.error("❌ ComfyUI başlatılamadı.")
        # Upload image to ComfyUI input folder
        async with httpx.AsyncClient(timeout=30.0) as client:
            with src.open("rb") as f:
                up = await client.post(
                    f"{_comfy_url()}/upload/image",
                    files={"image": (src.name, f, "image/png")},
                    data={"overwrite": "true"},
                )
            up.raise_for_status()
            uploaded_name = up.json().get("name", src.name)

        seed = random.randint(1, 2**31 - 1)
        patched = _patch_workflow(wf, prompt=prompt, seed=seed, uploaded_image=uploaded_name)
        out_path = await _run_comfy_workflow(patched, bus=ctx.bus if ctx else None)
        if not out_path:
            return ToolResult.error("❌ Görsel düzenlenemedi.")
        _last_images[scope] = {"path": str(out_path), "prompt": prompt, "seed": seed}
        return ToolResult(text="🎨 Görsel düzenlendi.", attachment=out_path, kind="image", meta={"seed": seed})
    finally:
        if ctx and ctx.vram:
            await ctx.vram.release_heavy_gpu(free_comfy=True)


def register_incoming_image(scope: str, path: Path) -> None:
    _last_images[scope] = {"path": str(path), "prompt": "", "seed": random.randint(1, 2**31 - 1)}
