"""
Blob Assistant — Universal Visual GUI Computer Use Agent (Qwen3-VL + AT-SPI Set-of-Mark + Kill-Switch).

Works with ANY GUI program on Linux when CLI/API/MCP is unavailable:
  1. Captures desktop screenshot + reads GNOME AT-SPI accessibility tree
  2. Overlays numbered Set-of-Mark labels onto screenshot for pixel-accurate grounding
  3. Asks `qwen3-vl:8b` (or configured VLM) for a single structured JSON action
  4. Executes via `ydotool` (Wayland hardware-level) or `xdotool` (XWayland)
  5. Logs every step to the Action Journal and checks the Emergency Kill-Switch!
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from capabilities.desktop_control import _desktop_env, capture_screen_to_file, collect_atspi_elements
from capabilities.registry import ToolContext, tool
from config.settings import settings
from core.models import ToolResult

log = logging.getLogger("my_assistant.gui_agent")

_KILL_EVENT = threading.Event()
_GUI_LOCK = asyncio.Lock()


def trigger_kill_switch() -> None:
    """Immediately halt any running GUI automation loop."""
    _KILL_EVENT.set()
    log.warning("🛑 EMERGENCY KILL-SWITCH TRIGGERED for GUI agent!")


def reset_kill_switch() -> None:
    _KILL_EVENT.clear()


def is_kill_switch_active() -> bool:
    return _KILL_EVENT.is_set()


def _annotate_set_of_mark(img_path: Path, elements: list[dict[str, Any]]) -> Path:
    if not elements:
        return img_path
    out = img_path.with_name(f"som_{img_path.name}")
    try:
        with Image.open(img_path).convert("RGB") as im:
            draw = ImageDraw.Draw(im)
            for el in elements[:60]:
                x, y, w, h = el["bbox"]
                draw.rectangle([x, y, x + w, y + h], outline=(56, 189, 248), width=2)
                tag = f"#{el['id']}"
                draw.rectangle([x, max(0, y - 16), x + 28, y], fill=(15, 23, 42))
                draw.text((x + 2, max(0, y - 14)), tag, fill=(248, 250, 252))
            # Downscale if massive to keep VLM fast
            if im.width > 1600:
                ratio = 1600 / im.width
                im = im.resize((1600, int(im.height * ratio)), Image.Resampling.LANCZOS)
            im.save(out, optimize=True)
        return out
    except Exception:
        return img_path


def _execute_gui_action(action: dict[str, Any], elements_by_id: dict[int, dict[str, Any]]) -> str:
    env = _desktop_env()
    has_ydotool = shutil.which("ydotool") is not None
    has_xdotool = shutil.which("xdotool") is not None
    kind = str(action.get("action", "")).lower().strip()

    # Allow element_id targeting from Set-of-Mark / AT-SPI
    el_id = action.get("element_id")
    x = action.get("x")
    y = action.get("y")
    if el_id is not None and int(el_id) in elements_by_id:
        el = elements_by_id[int(el_id)]
        x, y = el["x"], el["y"]

    if kind in ("click", "double_click", "right_click") and x is not None and y is not None:
        ix, iy = int(x), int(y)
        if has_xdotool:
            btn = "3" if kind == "right_click" else "1"
            subprocess.run(["xdotool", "mousemove", "--sync", str(ix), str(iy)], env=env, timeout=4)
            if kind == "double_click":
                subprocess.run(["xdotool", "click", "--repeat", "2", "--delay", "80", btn], env=env, timeout=4)
            else:
                subprocess.run(["xdotool", "click", btn], env=env, timeout=4)
            return f"{kind} ({ix}, {iy})"
        if has_ydotool:
            subprocess.run(["ydotool", "mousemove", "--absolute", "-x", str(ix), "-y", str(iy)], timeout=4)
            code = "0xC1" if kind == "right_click" else "0xC0"
            subprocess.run(["ydotool", "click", code], timeout=4)
            return f"{kind} ({ix}, {iy}) [ydotool]"
        return "❌ Ne xdotool ne ydotool kurulu."

    if kind == "type":
        text = str(action.get("text", ""))
        if has_xdotool:
            subprocess.run(["xdotool", "type", "--delay", "20", "--", text], env=env, timeout=10)
            return f"type '{text[:40]}'"
        if has_ydotool:
            subprocess.run(["ydotool", "type", text], timeout=10)
            return f"type '{text[:40]}' [ydotool]"
        return "❌ Metin yazma aracı yok."

    if kind == "hotkey":
        keys = str(action.get("keys", "")).strip()
        if has_xdotool and keys:
            subprocess.run(["xdotool", "key", "--clearmodifiers", keys], env=env, timeout=4)
            return f"hotkey '{keys}'"
        return f"⚠️ hotkey çalıştırılamadı: {keys}"

    if kind == "scroll":
        direction = str(action.get("direction", "down")).lower()
        amount = int(action.get("amount", 4))
        btn = "5" if direction == "down" else "4"
        if has_xdotool:
            subprocess.run(["xdotool", "click", "--repeat", str(amount), btn], env=env, timeout=4)
            return f"scroll {direction} x{amount}"
        return "⚠️ scroll desteklenmiyor."

    if kind == "wait":
        sec = min(10.0, float(action.get("seconds", 1.0)))
        time.sleep(sec)
        return f"wait {sec}s"

    return f"ignored action: {kind}"


def _parse_vlm_json(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"<\s*think\s*>.*?<\s*/\s*think\s*>", "", text or "", flags=re.I | re.S)
    m = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not m:
        return {"action": "done", "summary": cleaned.strip()[:300]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"action": "done", "summary": cleaned.strip()[:300]}


@tool(
    name="gui_computer_use",
    description="Herhangi bir görsel masaüstü programını (GIMP, OBS, DAW, video düzenleyici, özel uygulamalar vb.) ekran görüntüsü + AT-SPI + Qwen3-VL görme modeli ile adım adım kontrol eder.",
    group="gui_vision",
    risk="moderate",
    timeout=300,
    parameters={
        "goal": {"type": "string", "description": "Ekranda gerçekleştirilecek hedef görev", "required": True},
        "app_name": {"type": "string", "description": "Opsiyonel hedef uygulama adı (AT-SPI filtresi)"},
        "max_steps": {"type": "integer", "description": "Maksimum adım sayısı (varsayılan 12)"},
    },
    keywords=["tıkla", "ekran", "gui", "fare", "klavye", "programda", "kullan"],
)
async def gui_computer_use(
    goal: str, app_name: str = "", max_steps: int = 12, ctx: ToolContext | None = None
) -> ToolResult:
    if not ctx:
        return ToolResult.error("❌ Context eksik.")

    if _GUI_LOCK.locked():
        return ToolResult.error("⚠️ Başka bir görsel GUI görevi zaten çalışıyor.")

    async with _GUI_LOCK:
        reset_kill_switch()
        steps_limit = min(int(settings.get("capabilities.gui_agent_max_steps", 15)), max(1, int(max_steps)))
        step_delay = float(settings.get("capabilities.gui_agent_step_delay", 1.0))
        vlm_model = settings.get("llm.vision_model", "qwen3-vl:8b")
        vlm = ctx.llm_factory.get("ollama", model=vlm_model)

        history: list[str] = []
        last_shot: Path | None = None

        for step in range(1, steps_limit + 1):
            if is_kill_switch_active():
                return ToolResult(text=f"🛑 Acil durdurma (Kill-Switch) ile adım {step}'de durduruldu.", attachment=last_shot, kind="image" if last_shot else "text")

            shot = capture_screen_to_file()
            if not shot:
                return ToolResult.error("❌ Ekran görüntüsü alınamadı (headless oturum olabilir).")
            last_shot = shot

            elements = collect_atspi_elements(app_filter=app_name, max_nodes=60)
            elements_by_id = {e["id"]: e for e in elements}
            annotated = _annotate_set_of_mark(shot, elements)
            b64 = base64.b64encode(annotated.read_bytes()).decode("ascii")

            el_summary = "\n".join(
                f"#{e['id']} [{e['app']}] ({e['role']}) \"{e['name']}\" @({e['x']},{e['y']})"
                for e in elements[:40]
            )
            prompt = f"""You are a Linux desktop GUI automation agent.
GOAL: {goal}
STEP: {step}/{steps_limit}
PREVIOUS ACTIONS: {history[-5:]}
DETECTED UI ELEMENTS (AT-SPI):
{el_summary or '(none — use raw x,y pixel coordinates)'}

Respond with ONE strict JSON object only:
- Click element: {{"action":"click","element_id":12,"reason":"..."}} or {{"action":"click","x":500,"y":300,"reason":"..."}}
- Double/Right click: {{"action":"double_click"|"right_click","x":...,"y":...,"reason":"..."}}
- Type text: {{"action":"type","text":"hello","reason":"..."}}
- Hotkey: {{"action":"hotkey","keys":"ctrl+s","reason":"..."}}
- Scroll: {{"action":"scroll","direction":"down"|"up","amount":4,"reason":"..."}}
- Wait: {{"action":"wait","seconds":1.5,"reason":"..."}}
- Finish: {{"action":"done","summary":"what was accomplished"}}"""

            resp = await vlm.chat(
                [{"role": "user", "content": prompt, "images": [b64]}],
                temperature=0.1,
            )
            action = _parse_vlm_json(resp.content)
            act_kind = str(action.get("action", "done")).lower()

            if ctx.bus:
                await ctx.bus.publish(
                    "gui_step",
                    {"step": step, "max_steps": steps_limit, "action": action, "screenshot": shot.name},
                )

            if act_kind == "done":
                summary = action.get("summary") or "Görev tamamlandı."
                ctx.db.log_audit(ctx.scope, "gui_agent", f"DONE in {step} steps: {goal[:100]}", {"history": history})
                return ToolResult(text=f"✅ GUI Görevi Tamamlandı ({step} adım):\n{summary}", attachment=shot, kind="image")

            outcome = await asyncio.get_running_loop().run_in_executor(
                None, _execute_gui_action, action, elements_by_id
            )
            history.append(f"Step {step}: {outcome} ({action.get('reason', '')[:60]})")
            await asyncio.sleep(step_delay)

        ctx.db.log_audit(ctx.scope, "gui_agent", f"MAX_STEPS reached: {goal[:100]}", {"history": history})
        return ToolResult(
            text=f"⚠️ Maksimum adıma ({steps_limit}) ulaşıldı.\nAdımlar:\n" + "\n".join(history),
            attachment=last_shot,
            kind="image" if last_shot else "text",
        )
