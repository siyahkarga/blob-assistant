"""
Blob Assistant — Signal setup without editing files.

* `known_accounts()` — Signal numbers signal-cli already knows on this computer (registered or linked before).
* `start_link()` — link Blob Assistant to your phone as a new device (like Signal Desktop): signal-cli prints a
  `sgnl://linkdevice?…` address, shown as a QR code that you scan in Signal → Settings → Linked devices. When the
  phone accepts, signal-cli prints the account number and `link_state()` reports it.

Your phone stays the main device; Blob Assistant gets your contact list from it and sends as you.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from config.settings import settings

log = logging.getLogger("my_assistant.channels.signal_setup")

_LINK_URI_RE = re.compile(r"(sgnl://linkdevice\?\S+|tsdevice:/?\?\S+)")
_ASSOC_RE = re.compile(r"Associated with:\s*(\+?\d{6,})")


def cli_bin() -> Path:
    return Path(settings.get("channels.signal.signal_cli_bin", "~/.signal-cli/bin/signal-cli")).expanduser()


def cli_installed() -> bool:
    p = cli_bin()
    return p.exists() and os.access(p, os.X_OK)


def java_env() -> dict[str, str]:
    """Environment for signal-cli: prefer a private Java runtime in ~/.local/java when one is there."""
    env = os.environ.copy()
    base = Path.home() / ".local" / "java"
    if base.is_dir():
        for jdk in sorted(base.iterdir(), reverse=True):
            if (jdk / "bin" / "java").exists():
                env["JAVA_HOME"] = str(jdk)
                env["PATH"] = f"{jdk / 'bin'}:{env.get('PATH', '')}"
                break
    env["SIGNAL_CLI_OPTS"] = "-Djava.net.preferIPv4Stack=true"
    return env


def data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "signal-cli" / "data"


def account_details() -> list[dict[str, Any]]:
    """Signal accounts signal-cli has on this computer, and whether each still works (`registered`)."""
    try:
        raw = json.loads((data_dir() / "accounts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[dict[str, Any]] = []
    for acc in raw.get("accounts", []) or []:
        num = str(acc.get("number") or "").strip()
        if not num:
            continue
        registered = True
        try:
            data = json.loads((data_dir() / str(acc.get("path") or "")).read_text(encoding="utf-8"))
            registered = bool(data.get("registered", True))
        except (OSError, ValueError):
            pass
        same = next((a for a in out if a["number"] == num), None)
        if same:  # the same number linked again: it works if any of its entries does
            same["registered"] = same["registered"] or registered
        else:
            out.append({"number": num, "registered": registered})
    return out


def known_accounts() -> list[str]:
    return [a["number"] for a in account_details()]


def account_registered(number: str) -> bool:
    for a in account_details():
        if a["number"] == number:
            return bool(a["registered"])
    return True  # unknown here: let signal-cli decide


def qr_svg(text: str) -> str:
    """An SVG QR code for `text`, or "" when the optional `qrcode` package is missing."""
    try:
        import qrcode
        import qrcode.image.svg
    except Exception:
        return ""
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode("utf-8")
    return svg[svg.find("<svg"):] if "<svg" in svg else svg


class _LinkSession:
    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.uri = ""
        self.number = ""
        self.error = ""
        self.status = "none"  # none | starting | waiting | done | error | cancelled
        self.started = 0.0
        self._task: asyncio.Task | None = None
        self._uri_ready = asyncio.Event()


_link: _LinkSession | None = None


async def _read_link_output(sess: _LinkSession) -> None:
    assert sess.proc and sess.proc.stdout
    tail: list[str] = []
    try:
        while True:
            raw = await sess.proc.stdout.readline()
            if not raw:
                break
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            tail = (tail + [line])[-6:]
            m = _LINK_URI_RE.search(line)
            if m and not sess.uri:
                sess.uri = m.group(1)
                sess.status = "waiting"
                sess._uri_ready.set()
                continue
            m = _ASSOC_RE.search(line)
            if m:
                sess.number = m.group(1)
        rc = await sess.proc.wait()
        if sess.status == "cancelled":
            return
        working = [a["number"] for a in account_details() if a["registered"]]
        if rc == 0 and (sess.number or working):
            sess.number = sess.number or working[-1]
            sess.status = "done"
        else:
            sess.status = "error"
            sess.error = " · ".join(tail[-3:]) or f"signal-cli exited with {rc}"
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        sess.status = "error"
        sess.error = str(exc)
    finally:
        sess._uri_ready.set()


async def start_link(device_name: str = "Blob Assistant") -> dict[str, Any]:
    global _link
    if not cli_installed():
        raise RuntimeError(f"signal-cli is not installed (looked for {cli_bin()})")
    if _link and _link.status in ("starting", "waiting") and time.time() - _link.started < 600:
        return link_state()
    await cancel_link()
    sess = _LinkSession()
    sess.status = "starting"
    sess.started = time.time()
    sess.proc = await asyncio.create_subprocess_exec(
        str(cli_bin()), "link", "-n", device_name,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=java_env(),
    )
    sess._task = asyncio.create_task(_read_link_output(sess))
    _link = sess
    try:
        await asyncio.wait_for(sess._uri_ready.wait(), timeout=40)
    except asyncio.TimeoutError:
        sess.status = "error"
        sess.error = "signal-cli did not print a link address in time"
    return link_state()


def link_state() -> dict[str, Any]:
    s = _link
    if not s:
        return {"status": "none"}
    return {
        "status": s.status,
        "uri": s.uri if s.status == "waiting" else "",
        "qr_svg": qr_svg(s.uri) if (s.uri and s.status == "waiting") else "",
        "number": s.number,
        "error": s.error,
    }


async def cancel_link() -> None:
    global _link
    s = _link
    if not s:
        return
    if s.status in ("starting", "waiting"):
        s.status = "cancelled"
    if s.proc and s.proc.returncode is None:
        try:
            s.proc.terminate()
            await asyncio.wait_for(s.proc.wait(), timeout=5)
        except Exception:
            try:
                s.proc.kill()
            except Exception:
                pass
    if s._task:
        s._task.cancel()
    _link = None


def contact_name(c: dict[str, Any]) -> str:
    """Best display name of a signal-cli contact: your own name for them, else their profile name."""
    prof = c.get("profile") or {}
    for cand in (
        c.get("name"),
        c.get("nickName"),
        " ".join(x for x in (c.get("givenName"), c.get("familyName")) if x),
        " ".join(x for x in (prof.get("givenName"), prof.get("familyName")) if x),
        c.get("username"),
    ):
        if cand and str(cand).strip():
            return " ".join(str(cand).split())
    return ""
