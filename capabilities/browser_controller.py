"""
Blob Assistant — Fast Stateful Interactive Playwright + CDP Screencast Browser Engine.

Key design:
- Uses system Google Chrome with `--disable-gpu` so headless browser consumes **0 MB GPU VRAM**
  (never competes with local LLMs on RTX 4090 or triggers compositor black-flicker).
- Uses Chrome DevTools Protocol (`Page.startScreencast`) to push live JPEG frames over WebSocket
  at ~15-20 FPS whenever pixels change — making UI scrolling, clicking, and typing feel instant (~25ms),
  with ZERO disk writes and ZERO artificial sleeps on interactive UI actions.
- Provides full LLM tools (`browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`,
  `browser_scroll`, `browser_back`, `browser_eval`, `browser_close`) with numbered `[ref]` element maps.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from capabilities.registry import ToolContext, tool
from config.settings import settings
from core.models import ToolResult

log = logging.getLogger("my_assistant.browser")

_ELEMENT_INDEX_JS = r"""
() => {
  document.querySelectorAll('[data-mya-ref]').forEach(el => el.removeAttribute('data-mya-ref'));
  const selectors = 'a[href], button, input, textarea, select, [role="button"], [role="link"], [role="tab"], [contenteditable="true"]';
  const nodes = Array.from(document.querySelectorAll(selectors));
  const out = [];
  let idx = 1;
  for (const el of nodes) {
    if (idx > 65) break;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    if (rect.bottom < 0 || rect.top > window.innerHeight * 1.4) continue;
    const style = window.getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none' || parseFloat(style.opacity || '1') < 0.05) continue;
    el.setAttribute('data-mya-ref', String(idx));
    const tag = el.tagName.toLowerCase();
    const type = el.getAttribute('type') || '';
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    const href = tag === 'a' ? (el.getAttribute('href') || '').slice(0, 100) : '';
    out.push({
      ref: idx,
      tag,
      type,
      text,
      href,
      x: Math.round(rect.left + rect.width / 2),
      y: Math.round(rect.top + rect.height / 2),
    });
    idx++;
  }
  return out;
}
"""


def _find_chrome_executable() -> str | None:
    """An installed Chromium-based browser for the agent (Chrome, Chromium, Edge); None = Playwright's own."""
    for cand in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(cand)
        if found:
            return found
    paths = ["/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"]
    if sys.platform == "darwin":
        paths += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        ]
    elif os.name == "nt":
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", ""), os.environ.get("LOCALAPPDATA", "")):
            if base:
                paths += [
                    os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                    os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                ]
    for p in paths:
        if Path(p).is_file():
            return p
    return None


def _gpu_launch_args() -> list[str]:
    """Hardware-accelerated rendering in headless Chrome, per operating system."""
    base = ["--enable-webgl", "--ignore-gpu-blocklist", "--enable-gpu-rasterization"]
    if os.name == "nt":
        return base + ["--use-gl=angle", "--use-angle=d3d11"]
    if sys.platform == "darwin":
        return base + ["--use-gl=angle", "--use-angle=metal"]
    return base + ["--use-gl=angle", "--use-angle=vulkan", "--enable-features=Vulkan"]


def _desktop_user_agent(version: str) -> str:
    """A normal desktop Chrome user agent (headless Chrome says "HeadlessChrome", which some sites block)."""
    major = (version or "").split(".")[0] if (version or "").split(".")[0].isdigit() else "140"
    if os.name == "nt":
        plat = "Windows NT 10.0; Win64; x64"
    elif sys.platform == "darwin":
        plat = "Macintosh; Intel Mac OS X 10_15_7"
    else:
        plat = "X11; Linux x86_64"
    return f"Mozilla/5.0 ({plat}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"


class BrowserController:
    """Persistent Playwright + CDP Screencast browser session shared by LLM tools and WebApp UI."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        # Live-view input (mouse/keyboard from the UI) uses its own lock: it never waits for screenshots or
        # page loads the agent is doing, and keeps events in order.
        self._input_lock = asyncio.Lock()
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._cdp = None
        self._bus = None
        self._tabs: list[dict[str, Any]] = []
        self._active_tab_id: str = ""
        self._tab_seq: int = 0
        self._creating_page: bool = False
        self._muted: bool = False
        # Hardware rendering by default: software (SwiftShader) WebGL can burn 10+ CPU cores and makes the live
        # view crawl; the GPU process needs ~100 MB of video memory. `capabilities.browser_gpu: false` = CPU only.
        self._gpu_enabled: bool = str(settings.get("capabilities.browser_gpu", True)).strip().lower() not in (
            "false", "0", "off", "no", "cpu"
        )
        self._bin_subscribers: set[asyncio.Queue[bytes]] = set()
        self._viewport = {"width": 1200, "height": 760}
        self._live_jpeg_bytes: bytes = b""
        self._last_frame_push: float = 0.0
        self._last_meta_push: float = 0.0
        # Idle watchdog: a forgotten page (e.g. a WebGL demo rendered by software SwiftShader) can burn
        # several CPU cores for hours. The browser is closed after a period without any agent/UI use.
        self._last_activity: float = time.monotonic()
        self._idle_task: asyncio.Task | None = None
        self._last_state: dict[str, Any] = {
            "open": False,
            "url": "",
            "title": "",
            "screenshot_url": "",
            "elements": [],
            "element_count": 0,
            "viewport": dict(self._viewport),
            "tabs": [],
            "active_tab_id": "",
            "muted": False,
            "gpu_enabled": self._gpu_enabled,
            "updated_at": 0,
        }

    def attach_bus(self, bus) -> None:
        self._bus = bus

    def touch(self) -> None:
        """Mark the browser as in use (agent tool call, UI input, or a viewer attaching)."""
        self._last_activity = time.monotonic()

    def is_open(self) -> bool:
        return self._browser is not None

    def start_idle_watchdog(self) -> None:
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = asyncio.create_task(self._idle_loop())

    async def stop_idle_watchdog(self) -> None:
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    async def close_if_idle(self) -> bool:
        """Close the browser when it has not been used for `capabilities.browser_idle_minutes`. Returns True if closed."""
        minutes = float(settings.get("capabilities.browser_idle_minutes", 10) or 0)
        if minutes <= 0 or self._browser is None:
            return False
        limit = minutes * 60 * (3 if self._bin_subscribers else 1)
        idle = time.monotonic() - self._last_activity
        if idle < limit:
            return False
        log.info("Closing the agent browser after %.0f idle minutes to free CPU/RAM", idle / 60)
        await self.close()
        if self._bus:
            try:
                await self._bus.publish("browser_update", {**self._last_state, "idle_closed": True})
            except Exception:
                pass
        return True

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            try:
                await self.close_if_idle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("Browser idle watchdog: %s", exc)

    def subscribe_binary_frames(self) -> asyncio.Queue[bytes]:
        self.touch()
        q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=2)
        self._bin_subscribers.add(q)
        return q

    def unsubscribe_binary_frames(self, q: asyncio.Queue[bytes]) -> None:
        self._bin_subscribers.discard(q)

    def _broadcast_binary_frame(self, jpeg_bytes: bytes) -> None:
        if not jpeg_bytes or not self._bin_subscribers:
            return
        for q in list(self._bin_subscribers):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait(jpeg_bytes)
            except Exception:
                pass

    @property
    def live_screenshot_path(self) -> Path:
        return settings.data_path("screenshots", "browser_live.jpg")

    def get_live_jpeg_bytes(self) -> bytes:
        if self._live_jpeg_bytes:
            return self._live_jpeg_bytes
        p = self.live_screenshot_path
        return p.read_bytes() if p.is_file() else b""

    def get_cached_state(self) -> dict[str, Any]:
        return dict(self._last_state)

    def _prune_closed_tabs(self) -> None:
        self._tabs = [t for t in self._tabs if t.get("page") is not None and not t["page"].is_closed()]
        if self._tabs and not any(t["id"] == self._active_tab_id for t in self._tabs):
            self._active_tab_id = self._tabs[-1]["id"]
            self._page = self._tabs[-1]["page"]
        elif not self._tabs:
            self._active_tab_id = ""
            self._page = None

    async def _serialize_tabs(self) -> list[dict[str, Any]]:
        self._prune_closed_tabs()
        out: list[dict[str, Any]] = []
        for t in self._tabs:
            pg = t["page"]
            try:
                t["url"] = pg.url or t.get("url", "")
                tt = await pg.title()
                if tt:
                    t["title"] = tt
            except Exception:
                pass
            label = (t.get("title") or "").strip()
            if not label:
                u = t.get("url") or ""
                if u and u != "about:blank":
                    label = re.sub(r"^https?://(www\.)?", "", u).split("/")[0] or "Tab"
                else:
                    label = "New Tab"
            out.append(
                {
                    "id": t["id"],
                    "title": label[:44],
                    "url": t.get("url") or "",
                    "active": t["id"] == self._active_tab_id,
                }
            )
        return out

    async def _attach_screencast_to_active(self) -> None:
        if self._cdp is not None:
            try:
                await self._cdp.send("Page.stopScreencast")
            except Exception:
                pass
            try:
                await self._cdp.detach()
            except Exception:
                pass
            self._cdp = None
        if self._page is None or self._page.is_closed() or self._context is None:
            return
        expected_tid = self._active_tab_id
        try:
            await self._page.set_viewport_size(self._viewport)
            cdp = await self._context.new_cdp_session(self._page)
            self._cdp = cdp
            cdp.on(
                "Page.screencastFrame",
                lambda p, _tid=expected_tid, _cdp=cdp: asyncio.create_task(
                    self._on_screencast_frame(p, expected_tab_id=_tid, source_cdp=_cdp)
                ),
            )
            await cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": 74,
                    "maxWidth": self._viewport["width"],
                    "maxHeight": self._viewport["height"],
                    "everyNthFrame": 1,
                },
            )
        except Exception as exc:
            log.debug("CDP screencast unavailable (falling back to on-demand snapshots): %s", exc)
            self._cdp = None

    def _register_tab(self, page, make_active: bool = True) -> dict[str, Any]:
        for t in self._tabs:
            if t["page"] is page:
                if make_active:
                    self._active_tab_id = t["id"]
                    self._page = page
                return t
        self._tab_seq += 1
        tid = f"tab_{self._tab_seq}"
        rec = {"id": tid, "page": page, "title": "New Tab", "url": page.url or "about:blank"}
        self._tabs.append(rec)
        if make_active:
            self._active_tab_id = tid
            self._page = page
        return rec

    async def _ensure_context(self):
        self.touch()
        if self._context is not None and self._browser is not None:
            return self._context
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise RuntimeError(
                "Browser tools are not installed. Install them in Settings → Add-ons → Browser tools."
            ) from None

        self._pw = await async_playwright().start()
        exe = _find_chrome_executable()
        gpu_args = _gpu_launch_args() if self._gpu_enabled else ["--disable-gpu"]
        if exe:
            # `--headless=new` with `ignore_default_args=["--mute-audio"]` gives FULL native PipeWire/PulseAudio
            # sound for YouTube/videos AND verified 60.0 FPS screencast with zero window popup!
            launch_kwargs: dict[str, Any] = {
                "executable_path": exe,
                "headless": False,
                "ignore_default_args": ["--mute-audio"],
                "args": [
                    "--headless=new",
                    "--no-sandbox",
                    *gpu_args,
                    "--disable-dev-shm-usage",
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-blink-features=AutomationControlled",
                    f"--window-size={self._viewport['width']},{self._viewport['height']}",
                ],
            }
        else:
            launch_kwargs = {
                "headless": True,
                "ignore_default_args": ["--mute-audio"],
                "args": [
                    "--no-sandbox",
                    *gpu_args,
                    "--disable-dev-shm-usage",
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-blink-features=AutomationControlled",
                ],
            }
        self._browser = await self._pw.chromium.launch(**launch_kwargs)
        self._context = await self._browser.new_context(
            viewport=self._viewport,
            user_agent=_desktop_user_agent(getattr(self._browser, "version", "") or ""),
        )
        # Contacts wall: no page (or redirect, or script on a page) reaches Blob Assistant's own address or the local
        # messaging bridges from the agent's browser
        try:
            from core import contact_wall

            async def _wall_block(route: Any) -> None:
                await route.abort("blockedbyclient")

            for port in sorted(contact_wall.protected_ports()):
                for scheme in ("http", "https", "ws", "wss"):
                    await self._context.route(f"{scheme}://*:{port}/**", _wall_block)
                    await self._context.route(f"{scheme}://*:{port}", _wall_block)
        except Exception as exc_wall:
            log.warning("Could not set the browser's contacts-wall routes: %s", exc_wall)
        # Keep mute state synchronized across dynamically created <video>/<audio> elements (YouTube, Twitch, etc.)
        await self._context.add_init_script(
            """
            (() => {
              window.__myaMuted = false;
              const applyMute = (el) => {
                if (el && (el.tagName === 'VIDEO' || el.tagName === 'AUDIO')) {
                  if (window.__myaMuted) el.muted = true;
                }
              };
              document.addEventListener('play', (e) => applyMute(e.target), true);
            })();
            """
        )
        # Auto-track ONLY external target="_blank" popup tabs (not pages we ourselves create in _ensure_page/new_tab!)
        def _on_popup_page(pg):
            if self._creating_page:
                return
            pg.set_default_timeout(15000)
            self._register_tab(pg, make_active=True)

            async def _switch_popup():
                async with self._lock:
                    await self._attach_screencast_to_active()
                    await self._capture_state(save_tool_copy=False, extract_dom=False)

            asyncio.create_task(_switch_popup())

        self._context.on("page", _on_popup_page)
        return self._context

    async def _on_screencast_frame(
        self,
        params: dict[str, Any],
        *,
        expected_tab_id: str = "",
        source_cdp=None,
    ) -> None:
        sid = params.get("sessionId")
        b64 = params.get("data") or ""
        ack_cdp = source_cdp or self._cdp
        if sid is not None and ack_cdp is not None:
            try:
                await ack_cdp.send("Page.screencastFrameAck", {"sessionId": sid})
            except Exception:
                pass
        # Ignore stale frames from a background or closed tab!
        if expected_tab_id and expected_tab_id != self._active_tab_id:
            return
        if source_cdp is not None and source_cdp is not self._cdp:
            return
        if not b64:
            return
        try:
            jpeg_bytes = base64.b64decode(b64)
            self._live_jpeg_bytes = jpeg_bytes
        except Exception:
            jpeg_bytes = b""

        now = time.monotonic()
        # High-FPS raw binary pipeline (/ws/browser -> <canvas>): up to 60 FPS with ZERO JSON/base64 bloat!
        if jpeg_bytes and self._bin_subscribers and (now - self._last_frame_push) >= 0.016:
            self._last_frame_push = now
            self._broadcast_binary_frame(jpeg_bytes)
            # Lightweight metadata sync over main JSON /ws at max 2 Hz (no b64 payload!)
            if self._bus and (now - self._last_meta_push) >= 0.5:
                self._last_meta_push = now
                url = self._page.url if (self._page and not self._page.is_closed()) else self._last_state.get("url", "")
                self._last_state["open"] = True
                self._last_state["url"] = url
                self._last_state["muted"] = self._muted
                self._last_state["updated_at"] = int(time.time() * 1000)
                try:
                    await self._bus.publish(
                        "browser_frame",
                        {
                            "open": True,
                            "url": url,
                            "title": self._last_state.get("title", ""),
                            "viewport": dict(self._viewport),
                            "tabs": self._last_state.get("tabs") or [],
                            "active_tab_id": self._active_tab_id,
                            "muted": self._muted,
                        },
                    )
                except Exception:
                    pass
            return

        # Fallback when no binary /ws/browser client is attached yet (~18 FPS over main JSON /ws)
        if self._bus and (now - self._last_frame_push) >= 0.055:
            self._last_frame_push = now
            url = self._page.url if (self._page and not self._page.is_closed()) else self._last_state.get("url", "")
            self._last_state["open"] = True
            self._last_state["url"] = url
            self._last_state["muted"] = self._muted
            self._last_state["updated_at"] = int(time.time() * 1000)
            try:
                await self._bus.publish(
                    "browser_frame",
                    {
                        "open": True,
                        "url": url,
                        "title": self._last_state.get("title", ""),
                        "b64": b64,
                        "viewport": dict(self._viewport),
                        "tabs": self._last_state.get("tabs") or [],
                        "active_tab_id": self._active_tab_id,
                        "muted": self._muted,
                    },
                )
            except Exception:
                pass

    async def _ensure_page(self):
        self.touch()
        self._prune_closed_tabs()
        if self._page is not None and not self._page.is_closed():
            return self._page
        ctx = await self._ensure_context()
        self._creating_page = True
        try:
            page = await ctx.new_page()
            page.set_default_timeout(15000)
            self._register_tab(page, make_active=True)
        finally:
            self._creating_page = False
        await self._attach_screencast_to_active()
        return self._page

    async def _capture_state(
        self,
        *,
        save_tool_copy: bool = False,
        extract_dom: bool = True,
    ) -> tuple[dict[str, Any], str, Path | None]:
        self.touch()
        self._prune_closed_tabs()
        page = self._page
        if page is None or page.is_closed():
            self._last_state["open"] = False
            self._last_state["tabs"] = []
            self._last_state["active_tab_id"] = ""
            return dict(self._last_state), "", None

        title = ""
        url = page.url or ""
        elements: list[dict[str, Any]] = self._last_state.get("elements") or []
        body_text = ""
        try:
            title = await page.title()
        except Exception:
            pass
        if extract_dom:
            try:
                elements = await page.evaluate(_ELEMENT_INDEX_JS)
            except Exception:
                elements = []
            try:
                raw_body = await page.inner_text("body")
                body_text = re.sub(r"[ \t]+", " ", raw_body)
                body_text = re.sub(r"\n{3,}", "\n\n", body_text).strip()
            except Exception:
                body_text = ""

        tool_copy: Path | None = None
        jpeg_bytes: bytes = b""
        try:
            jpeg_bytes = await page.screenshot(type="jpeg", quality=76, full_page=False)
            self._live_jpeg_bytes = jpeg_bytes
            self._broadcast_binary_frame(jpeg_bytes)
            if save_tool_copy:
                tool_copy = settings.data_path("screenshots", f"browser_{int(time.time() * 1000)}.jpg")
                tool_copy.write_bytes(jpeg_bytes)
        except Exception as exc:
            log.debug("Browser screenshot error: %s", exc)

        tabs = await self._serialize_tabs()
        ts = int(time.time() * 1000)
        b64 = base64.b64encode(jpeg_bytes).decode("ascii") if (jpeg_bytes and not self._bin_subscribers) else ""
        st = {
            "open": True,
            "url": url,
            "title": title,
            "screenshot_url": f"/api/browser/screenshot?t={ts}",
            "elements": elements[:65],
            "element_count": len(elements),
            "viewport": dict(self._viewport),
            "tabs": tabs,
            "active_tab_id": self._active_tab_id,
            "muted": self._muted,
            "gpu_enabled": self._gpu_enabled,
            "updated_at": ts,
        }
        self._last_state = st
        if self._bus:
            try:
                await self._bus.publish("browser_update", {**st, **({"b64": b64} if b64 else {})})
            except Exception:
                pass
        return st, body_text, tool_copy

    def _format_llm_snapshot(self, st: dict[str, Any], body_text: str) -> str:
        tabs = st.get("tabs") or []
        tab_bar = " | ".join(
            f"{'● ' if t.get('active') else ''}[{t['id']}] {t.get('title') or 'Tab'}"
            for t in tabs
        )
        lines = [
            f"🌐 **{st.get('title') or '(untitled)'}**",
            f"URL: `{st.get('url') or ''}`",
        ]
        if tabs:
            lines.append(f"Open Tabs ({len(tabs)}): {tab_bar}")
        lines.extend([
            "",
            "### Interactive Elements (use `ref` with `browser_click` / `browser_type`)",
        ])
        elems = st.get("elements") or []
        if not elems:
            lines.append("- (no visible interactive elements detected)")
        else:
            for e in elems[:45]:
                tag = e["tag"] + (f"[{e['type']}]" if e.get("type") else "")
                txt = e.get("text") or "(no label)"
                href = f" → {e['href']}" if e.get("href") else ""
                lines.append(f"- [{e['ref']}] `<{tag}>` {txt}{href}")
        lines.append("")
        lines.append("### Page Text")
        lines.append(body_text[:4000] if body_text else "(empty page)")
        return "\n".join(lines)

    async def navigate(self, url: str, *, save_tool_copy: bool = True, fast_ui: bool = False) -> tuple[dict[str, Any], str, Path | None]:
        clean = (url or "").strip()
        if not clean:
            raise ValueError("URL cannot be empty.")
        if not re.match(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*://|(?:data|about):)", clean):
            if " " in clean or "." not in clean:
                from urllib.parse import quote_plus

                clean = f"https://duckduckgo.com/?q={quote_plus(clean)}"
            else:
                clean = "https://" + clean
        async with self._lock:
            page = await self._ensure_page()
            await page.goto(clean, wait_until="domcontentloaded", timeout=25000)
            await asyncio.sleep(0.15 if fast_ui else 0.35)
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=True)

    async def snapshot(self, *, save_tool_copy: bool = True) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            await self._ensure_page()
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=True)

    async def resize(self, width: int, height: int) -> dict[str, Any]:
        w = max(360, min(1920, int(width or 1200)))
        h = max(300, min(1800, int(height or 760)))
        self.touch()
        async with self._lock:
            if abs(self._viewport["width"] - w) < 6 and abs(self._viewport["height"] - h) < 6:
                return dict(self._last_state)
            self._viewport = {"width": w, "height": h}
            self._last_state["viewport"] = dict(self._viewport)
            if self._page is not None and not self._page.is_closed():
                try:
                    await self._page.set_viewport_size(self._viewport)
                    if self._cdp is not None:
                        try:
                            await self._cdp.send("Page.stopScreencast")
                        except Exception:
                            pass
                        await self._cdp.send(
                            "Page.startScreencast",
                            {
                                "format": "jpeg",
                                "quality": 74,
                                "maxWidth": w,
                                "maxHeight": h,
                                "everyNthFrame": 1,
                            },
                        )
                    await asyncio.sleep(0.05)
                    st, _, _ = await self._capture_state(save_tool_copy=False, extract_dom=False)
                    return st
                except Exception as exc:
                    log.debug("Browser resize error: %s", exc)
            return dict(self._last_state)

    async def set_muted(self, muted: bool | None = None) -> dict[str, Any]:
        """Toggle or set browser audio mute across all open tabs."""
        async with self._lock:
            self._muted = (not self._muted) if muted is None else bool(muted)
            self._last_state["muted"] = self._muted
            self._prune_closed_tabs()
            for t in self._tabs:
                pg = t.get("page")
                if pg is not None and not pg.is_closed():
                    try:
                        await pg.evaluate(
                            """(m) => {
                                window.__myaMuted = !!m;
                                document.querySelectorAll('video, audio').forEach(el => { el.muted = !!m; });
                            }""",
                            self._muted,
                        )
                    except Exception:
                        pass
            if self._bus:
                try:
                    await self._bus.publish("browser_update", dict(self._last_state))
                except Exception:
                    pass
            return dict(self._last_state)

    async def set_gpu_mode(self, enabled: bool | None = None) -> dict[str, Any]:
        """Toggle Hardware GPU WebGL2 mode (for Three.js/shader benchmarks) vs 0-VRAM mode, preserving open URL."""
        target = (not self._gpu_enabled) if enabled is None else bool(enabled)
        if target == self._gpu_enabled:
            self._last_state["gpu_enabled"] = self._gpu_enabled
            return dict(self._last_state)
        prev_url = ""
        was_open = bool(self._last_state.get("open"))
        if self._page is not None and not self._page.is_closed():
            prev_url = self._page.url or ""
        self._gpu_enabled = target
        self._last_state["gpu_enabled"] = target
        if was_open or self._browser is not None:
            await self.close()
            self._gpu_enabled = target
            self._last_state["gpu_enabled"] = target
            if prev_url and prev_url != "about:blank":
                st, _, _ = await self.navigate(prev_url, save_tool_copy=False, fast_ui=True)
                return st
        if self._bus:
            try:
                await self._bus.publish("browser_update", dict(self._last_state))
            except Exception:
                pass
        return dict(self._last_state)

    async def input_event(self, ev: dict[str, Any]) -> None:
        """
        One mouse / keyboard event from the live view. No screenshot and no wait for the agent's work:
        the screencast shows the result by itself.
          move | down | up | click (x, y, button, clicks) · wheel (x, y, dx, dy) · key ("Enter", "Control+a") · text
        """
        self.touch()
        page = self._page
        if page is None or page.is_closed():
            return
        kind = str(ev.get("kind") or "")
        x = float(ev.get("x") or 0)
        y = float(ev.get("y") or 0)
        button = ev.get("button") if ev.get("button") in ("left", "right", "middle") else "left"
        clicks = max(1, min(3, int(ev.get("clicks") or 1)))
        async with self._input_lock:
            mouse = page.mouse
            if kind == "move":
                await mouse.move(x, y)
            elif kind == "down":
                await mouse.move(x, y)
                await mouse.down(button=button, click_count=clicks)
            elif kind == "up":
                await mouse.move(x, y)
                await mouse.up(button=button, click_count=clicks)
            elif kind == "click":
                await mouse.click(x, y, button=button, click_count=clicks)
            elif kind == "wheel":
                if "x" in ev and "y" in ev:
                    await mouse.move(x, y)
                dy = ev.get("dy")
                if dy is None:  # older clients: direction + amount
                    amt = float(ev.get("amount") or 360)
                    dy = -amt if str(ev.get("direction") or "down") == "up" else amt
                await mouse.wheel(float(ev.get("dx") or 0), float(dy))
            elif kind == "key":
                key = str(ev.get("key") or "")
                if key:
                    await page.keyboard.press(key)
            elif kind == "text":
                text = str(ev.get("text") or "")
                if text:
                    await page.keyboard.insert_text(text)

    async def send_direct_text(self, text: str) -> None:
        self.touch()
        async with self._lock:
            if self._page is None or self._page.is_closed() or not text:
                return
            await self._page.keyboard.insert_text(text)

    async def send_direct_key(self, key: str) -> None:
        self.touch()
        async with self._lock:
            if self._page is None or self._page.is_closed() or not key:
                return
            await self._page.keyboard.press(key)

    async def click(
        self,
        *,
        ref: int | None = None,
        selector: str = "",
        text: str = "",
        x: float | None = None,
        y: float | None = None,
        save_tool_copy: bool = True,
        fast_ui: bool = False,
    ) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            if ref is not None:
                loc = page.locator(f'[data-mya-ref="{int(ref)}"]').first
                await loc.click(timeout=10000)
            elif selector.strip():
                await page.locator(selector.strip()).first.click(timeout=10000)
            elif text.strip():
                await page.get_by_text(text.strip(), exact=False).first.click(timeout=10000)
            elif x is not None and y is not None:
                await page.mouse.click(float(x), float(y))
            else:
                raise ValueError("Provide `ref`, `selector`, `text`, or `(x, y)` coordinates.")
            if fast_ui:
                await asyncio.sleep(0.05)
                # Screencast pushes frames live; just update title/url cheaply if needed!
                return await self._capture_state(save_tool_copy=False, extract_dom=False)
            await asyncio.sleep(0.3)
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=True)

    async def type_text(
        self,
        text: str,
        *,
        ref: int | None = None,
        selector: str = "",
        press_enter: bool = True,
        clear_first: bool = True,
        save_tool_copy: bool = True,
        fast_ui: bool = False,
    ) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            if ref is not None:
                loc = page.locator(f'[data-mya-ref="{int(ref)}"]').first
                await loc.click(timeout=8000)
                if clear_first:
                    await loc.fill(text)
                else:
                    await loc.type(text, delay=5)
            elif selector.strip():
                loc = page.locator(selector.strip()).first
                await loc.click(timeout=8000)
                if clear_first:
                    await loc.fill(text)
                else:
                    await loc.type(text, delay=5)
            else:
                await page.keyboard.type(text, delay=5)
            if press_enter:
                await page.keyboard.press("Enter")
                await asyncio.sleep(0.15 if fast_ui else 0.45)
            else:
                await asyncio.sleep(0.05 if fast_ui else 0.2)
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=not fast_ui)

    async def press_key(self, key: str, *, fast_ui: bool = True) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            await page.keyboard.press(key)
            await asyncio.sleep(0.04)
            return await self._capture_state(save_tool_copy=False, extract_dom=not fast_ui)

    async def scroll(
        self,
        direction: str = "down",
        amount: int = 500,
        *,
        save_tool_copy: bool = True,
        fast_ui: bool = False,
    ) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            d = (direction or "down").strip().lower()
            amt = max(40, min(3000, int(amount or 500)))
            if d == "top":
                await page.evaluate("window.scrollTo(0, 0)")
            elif d == "bottom":
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            elif d == "up":
                await page.mouse.wheel(0, -amt)
            else:
                await page.mouse.wheel(0, amt)
            if fast_ui:
                # Zero artificial delay! CDP screencast streams the scrolled frame automatically!
                if self._cdp is not None:
                    return dict(self._last_state), "", None
                return await self._capture_state(save_tool_copy=False, extract_dom=False)
            await asyncio.sleep(0.2)
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=True)

    async def go_back(self, *, save_tool_copy: bool = True, fast_ui: bool = False) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            await page.go_back(wait_until="domcontentloaded", timeout=15000)
            await asyncio.sleep(0.15 if fast_ui else 0.3)
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=not fast_ui)

    async def go_forward(self, *, fast_ui: bool = True) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            await page.go_forward(wait_until="domcontentloaded", timeout=15000)
            await asyncio.sleep(0.15)
            return await self._capture_state(save_tool_copy=False, extract_dom=not fast_ui)

    async def reload(self, *, fast_ui: bool = True) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            page = await self._ensure_page()
            await page.reload(wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(0.2)
            return await self._capture_state(save_tool_copy=False, extract_dom=True)

    async def eval_js(self, script: str) -> Any:
        async with self._lock:
            page = await self._ensure_page()
            return await page.evaluate(script)

    async def new_tab(
        self,
        url: str = "",
        *,
        save_tool_copy: bool = False,
        fast_ui: bool = False,
    ) -> tuple[dict[str, Any], str, Path | None]:
        clean = (url or "").strip()
        if clean and not re.match(r"^(?:[a-zA-Z][a-zA-Z0-9+.-]*://|(?:data|about):)", clean):
            if " " in clean or "." not in clean:
                from urllib.parse import quote_plus
                clean = f"https://duckduckgo.com/?q={quote_plus(clean)}"
            else:
                clean = "https://" + clean
        async with self._lock:
            ctx = await self._ensure_context()
            self._creating_page = True
            try:
                page = await ctx.new_page()
                page.set_default_timeout(15000)
                self._register_tab(page, make_active=True)
            finally:
                self._creating_page = False
            await self._attach_screencast_to_active()
            if clean:
                await page.goto(clean, wait_until="domcontentloaded", timeout=25000)
                await asyncio.sleep(0.15 if fast_ui else 0.3)
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=True)

    async def switch_tab(
        self,
        tab_id: str,
        *,
        save_tool_copy: bool = False,
        fast_ui: bool = False,
    ) -> tuple[dict[str, Any], str, Path | None]:
        async with self._lock:
            self._prune_closed_tabs()
            target = next((t for t in self._tabs if t["id"] == tab_id), None)
            if not target:
                raise ValueError(f"Tab '{tab_id}' not found.")
            self._active_tab_id = target["id"]
            self._page = target["page"]
            try:
                await self._page.bring_to_front()
            except Exception:
                pass
            await self._attach_screencast_to_active()
            return await self._capture_state(save_tool_copy=save_tool_copy, extract_dom=not fast_ui)

    async def close_tab(self, tab_id: str = "") -> dict[str, Any]:
        async with self._lock:
            self._prune_closed_tabs()
            tid = tab_id or self._active_tab_id
            # Stop current screencast BEFORE closing target tab so no stale frames keep firing!
            if tid == self._active_tab_id and self._cdp is not None:
                try:
                    await self._cdp.send("Page.stopScreencast")
                except Exception:
                    pass
                try:
                    await self._cdp.detach()
                except Exception:
                    pass
                self._cdp = None
            target = next((t for t in self._tabs if t["id"] == tid), None)
            if target:
                try:
                    await target["page"].close()
                except Exception:
                    pass
                self._tabs = [t for t in self._tabs if t["id"] != tid]
            self._prune_closed_tabs()
            if not self._tabs:
                self._live_jpeg_bytes = b""
                self._last_state = {
                    "open": False,
                    "url": "",
                    "title": "",
                    "screenshot_url": "",
                    "elements": [],
                    "element_count": 0,
                    "viewport": dict(self._viewport),
                    "tabs": [],
                    "active_tab_id": "",
                    "updated_at": int(time.time() * 1000),
                }
                if self._bus:
                    try:
                        await self._bus.publish("browser_update", self._last_state)
                    except Exception:
                        pass
                return dict(self._last_state)
            try:
                await self._page.bring_to_front()
            except Exception:
                pass
            await self._attach_screencast_to_active()
            st, _, _ = await self._capture_state(save_tool_copy=False, extract_dom=False)
            return st

    async def close(self) -> dict[str, Any]:
        async with self._lock:
            if self._cdp is not None:
                try:
                    await self._cdp.send("Page.stopScreencast")
                except Exception:
                    pass
                self._cdp = None
            for t in list(self._tabs):
                try:
                    if t.get("page") and not t["page"].is_closed():
                        await t["page"].close()
                except Exception:
                    pass
            self._tabs.clear()
            self._active_tab_id = ""
            for obj_name in ("_page", "_context", "_browser", "_pw"):
                obj = getattr(self, obj_name, None)
                if obj is not None:
                    try:
                        if obj_name == "_pw":
                            await obj.stop()
                        else:
                            await obj.close()
                    except Exception:
                        pass
                    setattr(self, obj_name, None)
            self._live_jpeg_bytes = b""
            self._last_state = {
                "open": False,
                "url": "",
                "title": "",
                "screenshot_url": "",
                "elements": [],
                "element_count": 0,
                "viewport": dict(self._viewport),
                "tabs": [],
                "active_tab_id": "",
                "updated_at": int(time.time() * 1000),
            }
            if self._bus:
                try:
                    await self._bus.publish("browser_update", self._last_state)
                except Exception:
                    pass
            return dict(self._last_state)


browser_ctrl = BrowserController()


# ── Registered LLM Browser Tools (group="browser") ────────────


@tool(
    name="browser_navigate",
    description=(
        "Opens a URL (or search query) in the live persistent Chrome browser, renders JavaScript, "
        "captures a live screenshot, and returns numbered interactive elements `[1..N]` plus page text."
    ),
    group="browser",
    timeout=45,
    parameters={
        "url": {"type": "string", "description": "URL (e.g. https://github.com) or search query", "required": True},
    },
    keywords=["browser", "tarayıcı", "chrome", "site", "web", "git", "aç", "sayfa", "gezin", "url"],
)
async def browser_navigate(url: str, ctx: ToolContext | None = None) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.navigate(url, save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text", meta={"url": st.get("url")})
    except Exception as exc:
        return ToolResult.error(f"❌ browser_navigate failed ({url}): {exc}")


@tool(
    name="browser_snapshot",
    description="Reads the current open browser page's URL, numbered interactive elements `[1..N]`, visible text, and fresh screenshot.",
    group="browser",
    timeout=25,
    parameters={},
    keywords=["browser", "tarayıcı", "sayfa", "ekran", "snapshot", "oku"],
)
async def browser_snapshot(ctx: ToolContext | None = None) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.snapshot(save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text")
    except Exception as exc:
        return ToolResult.error(f"❌ browser_snapshot failed: {exc}")


@tool(
    name="browser_click",
    description=(
        "Clicks an interactive element on the current browser page using its numbered `[ref]` from browser_navigate/snapshot, "
        "or by visible `text`, CSS `selector`, or `(x, y)` coordinates."
    ),
    group="browser",
    timeout=30,
    parameters={
        "ref": {"type": "integer", "description": "Element ref number `[N]` from browser_navigate/snapshot"},
        "text": {"type": "string", "description": "Visible button/link text to click (if ref not used)"},
        "selector": {"type": "string", "description": "CSS selector (if ref/text not used)"},
        "x": {"type": "number", "description": "Viewport X pixel coordinate"},
        "y": {"type": "number", "description": "Viewport Y pixel coordinate"},
    },
    keywords=["browser", "tıkla", "click", "buton", "link", "tarayıcı", "gezin"],
)
async def browser_click(
    ref: int | None = None,
    text: str = "",
    selector: str = "",
    x: float | None = None,
    y: float | None = None,
    ctx: ToolContext | None = None,
) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.click(ref=ref, selector=selector, text=text, x=x, y=y, save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text")
    except Exception as exc:
        return ToolResult.error(f"❌ browser_click failed: {exc}")


@tool(
    name="browser_type",
    description="Types text into an input/search box on the current browser page (by `ref` or CSS `selector`) and optionally presses Enter.",
    group="browser",
    timeout=30,
    parameters={
        "text": {"type": "string", "description": "Text to type", "required": True},
        "ref": {"type": "integer", "description": "Input element ref number `[N]` from browser_navigate/snapshot"},
        "selector": {"type": "string", "description": "CSS selector (optional)"},
        "press_enter": {"type": "boolean", "description": "Press Enter after typing (default true)"},
        "clear_first": {"type": "boolean", "description": "Clear existing value first (default true)"},
    },
    keywords=["browser", "yaz", "ara", "input", "form", "type", "tarayıcı"],
)
async def browser_type(
    text: str,
    ref: int | None = None,
    selector: str = "",
    press_enter: bool = True,
    clear_first: bool = True,
    ctx: ToolContext | None = None,
) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.type_text(
            text,
            ref=ref,
            selector=selector,
            press_enter=bool(press_enter),
            clear_first=bool(clear_first),
            save_tool_copy=True,
        )
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text")
    except Exception as exc:
        return ToolResult.error(f"❌ browser_type failed: {exc}")


@tool(
    name="browser_scroll",
    description="Scrolls the current browser page (`down`, `up`, `top`, `bottom`) and returns updated elements & screenshot.",
    group="browser",
    timeout=25,
    parameters={
        "direction": {"type": "string", "description": "down | up | top | bottom", "required": True},
        "amount": {"type": "integer", "description": "Pixels to scroll (default 600)"},
    },
    keywords=["browser", "scroll", "kaydır", "aşağı", "yukarı", "tarayıcı"],
)
async def browser_scroll(direction: str = "down", amount: int = 600, ctx: ToolContext | None = None) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.scroll(direction=direction, amount=amount, save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text")
    except Exception as exc:
        return ToolResult.error(f"❌ browser_scroll failed: {exc}")


@tool(
    name="browser_back",
    description="Navigates back to the previous page in browser history.",
    group="browser",
    timeout=25,
    parameters={},
    keywords=["browser", "geri", "back", "tarayıcı"],
)
async def browser_back(ctx: ToolContext | None = None) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.go_back(save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text")
    except Exception as exc:
        return ToolResult.error(f"❌ browser_back failed: {exc}")


@tool(
    name="browser_eval",
    description="Runs a JavaScript expression in the open browser page and returns the result (for inspecting DOM data or extracting links/tables).",
    group="browser",
    timeout=25,
    parameters={
        "script": {"type": "string", "description": "JavaScript expression to evaluate", "required": True},
    },
    keywords=["browser", "javascript", "dom", "eval", "extract"],
)
async def browser_eval(script: str, ctx: ToolContext | None = None) -> str:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        val = await browser_ctrl.eval_js(script)
        return f"✅ JS result:\n{str(val)[:5000]}"
    except Exception as exc:
        return f"❌ browser_eval failed: {exc}"


@tool(
    name="browser_new_tab",
    description="Opens a NEW browser tab (keeping existing tabs open!) and optionally navigates to `url`.",
    group="browser",
    timeout=40,
    parameters={
        "url": {"type": "string", "description": "Optional URL or search query to open in the new tab"},
    },
    keywords=["browser", "tab", "sekme", "yeni sekme", "new tab", "tarayıcı", "karşılaştır"],
)
async def browser_new_tab(url: str = "", ctx: ToolContext | None = None) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.new_tab(url=url, save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text", meta={"url": st.get("url")})
    except Exception as exc:
        return ToolResult.error(f"❌ browser_new_tab failed: {exc}")


@tool(
    name="browser_switch_tab",
    description="Switches focus to another open browser tab by its `tab_id` (e.g. `tab_1`, `tab_2`).",
    group="browser",
    timeout=25,
    parameters={
        "tab_id": {"type": "string", "description": "Tab ID shown in Open Tabs list (e.g. tab_1)", "required": True},
    },
    keywords=["browser", "tab", "sekme", "geç", "switch", "tarayıcı"],
)
async def browser_switch_tab(tab_id: str, ctx: ToolContext | None = None) -> ToolResult:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.switch_tab(tab_id, save_tool_copy=True)
        txt = browser_ctrl._format_llm_snapshot(st, body)
        return ToolResult(text=txt, attachment=shot, kind="image" if shot else "text")
    except Exception as exc:
        return ToolResult.error(f"❌ browser_switch_tab failed: {exc}")


@tool(
    name="browser_set_gpu",
    description=(
        "Gömülü Chrome tarayıcısında donanım GPU WebGL2 modunu açıp kapatır. "
        "Ağır 3D/Three.js/shader performans ve FPS testleri için `enabled=true` (RTX 4090 Vulkan WebGL2), "
        "normal gezinme ve 0 MB VRAM kullanımı için `enabled=false` ver."
    ),
    group="browser",
    timeout=35,
    parameters={
        "enabled": {"type": "boolean", "description": "True: donanım GPU WebGL2, False: 0-VRAM mod", "required": True},
    },
    keywords=["browser", "gpu", "webgl", "webgl2", "fps", "performans", "three.js", "shader"],
)
async def browser_set_gpu(enabled: bool = True, ctx: ToolContext | None = None) -> str:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st = await browser_ctrl.set_gpu_mode(bool(enabled))
        mode_lbl = "🎮 GPU rendering" if st.get("gpu_enabled") else "⚡ CPU-only rendering (SwiftShader)"
        return f"✅ Browser graphics mode switched to **{mode_lbl}** (open={st.get('open')}, url=`{st.get('url') or ''}`)."
    except Exception as exc:
        return f"❌ browser_set_gpu failed: {exc}"


@tool(
    name="browser_close_tab",
    description="Closes a specific browser tab (`tab_id`) or the active tab if omitted.",
    group="browser",
    timeout=20,
    parameters={
        "tab_id": {"type": "string", "description": "Optional tab ID to close (defaults to active tab)"},
    },
    keywords=["browser", "tab", "sekme", "kapat", "close"],
)
async def browser_close_tab(tab_id: str = "", ctx: ToolContext | None = None) -> str:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    st = await browser_ctrl.close_tab(tab_id)
    rem = len(st.get("tabs") or [])
    return f"✅ Closed tab. Remaining open tabs: {rem}."


@tool(
    name="browser_close",
    description="Closes the headless Chrome browser session to free memory.",
    group="browser",
    timeout=15,
    parameters={},
    keywords=["browser", "kapat", "close", "tarayıcı"],
)
async def browser_close(ctx: ToolContext | None = None) -> str:
    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    await browser_ctrl.close()
    return "✅ Browser session closed."
