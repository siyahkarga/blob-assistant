"""
Blob Assistant — In-app updater.

  check()  → asks GitHub for the newest release (falls back to the newest tag) and compares versions.
  apply()  → updates the program files, refreshes Python dependencies, then restarts the assistant.

How the files are updated depends on how the program was installed:
  * git     — installed by the one-line installer (a git checkout): `git fetch --tags` + checkout of the tag
  * archive — installed from a zip/tarball (marker file `.blob_install`): download + extract over the folder
  * dev     — a working copy without either: updates are disabled so local work is never overwritten

Your data (chats, keys, settings, projects) lives outside the program folder and is never touched.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

from config.settings import PROJECT_ROOT, settings
from core.version import DEFAULT_REPO, __version__

log = logging.getLogger("my_assistant.updater")

_CACHE: dict[str, Any] = {"ts": 0.0, "result": None}
_LOCK = asyncio.Lock()


def parse_version(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (v or "").split("-")[0].split("+")[0])
    return tuple(int(n) for n in nums[:3]) + (0,) * (3 - len(nums[:3]))


def repo() -> str:
    return str(settings.get("update.repo", DEFAULT_REPO) or DEFAULT_REPO).strip().strip("/")


def install_kind(root: Path = PROJECT_ROOT) -> str:
    if (root / ".git").exists() and shutil.which("git"):
        return "git"
    if (root / ".blob_install").exists():
        return "archive"
    return "dev"


async def check(force: bool = False) -> dict[str, Any]:
    """Latest available version (cached for 6 hours unless `force`)."""
    async with _LOCK:
        if not force and _CACHE["result"] and time.time() - _CACHE["ts"] < 6 * 3600:
            return dict(_CACHE["result"])
        result: dict[str, Any] = {
            "current": __version__,
            "latest": None,
            "update_available": False,
            "install_kind": install_kind(),
            "repo": repo(),
            "notes": "",
            "url": f"https://github.com/{repo()}/releases",
            "error": "",
        }
        headers = {"Accept": "application/vnd.github+json", "User-Agent": f"BlobAssistant/{__version__}"}
        try:
            async with httpx.AsyncClient(timeout=10.0, headers=headers, follow_redirects=True) as client:
                r = await client.get(f"https://api.github.com/repos/{repo()}/releases/latest")
                if r.status_code == 200:
                    data = r.json()
                    result["latest"] = str(data.get("tag_name") or "").lstrip("v")
                    result["notes"] = str(data.get("body") or "")[:4000]
                    result["url"] = data.get("html_url") or result["url"]
                    result["zip_url"] = data.get("zipball_url")
                    result["tag"] = data.get("tag_name")
                else:
                    t = await client.get(f"https://api.github.com/repos/{repo()}/tags")
                    if t.status_code == 200 and t.json():
                        tag = t.json()[0]
                        result["latest"] = str(tag.get("name") or "").lstrip("v")
                        result["zip_url"] = tag.get("zipball_url")
                        result["tag"] = tag.get("name")
                    else:
                        result["error"] = f"No release found on github.com/{repo()} (HTTP {r.status_code})"
        except Exception as exc:
            result["error"] = f"Update check failed: {exc}"
        if result["latest"]:
            result["update_available"] = parse_version(result["latest"]) > parse_version(__version__)
        _CACHE.update(ts=time.time(), result=result)
        return dict(result)


def _run(cmd: list[str], cwd: Path) -> str:
    r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {(r.stderr or r.stdout)[-800:]}")
    return r.stdout


async def apply(publish=None) -> dict[str, Any]:
    """Download the newest version, install its dependencies and schedule a restart."""

    async def _say(step: str, **kw) -> None:
        log.info("Update: %s", step)
        if publish:
            try:
                await publish("update_progress", {"step": step, **kw})
            except Exception:
                pass

    info = await check(force=True)
    kind = info["install_kind"]
    if kind == "dev":
        return {"ok": False, "error": "This is a development copy (no git checkout / installer marker); automatic update is disabled."}
    if not info.get("update_available"):
        return {"ok": True, "updated": False, "message": f"Already up to date ({__version__})."}
    tag = info.get("tag") or f"v{info['latest']}"
    root = PROJECT_ROOT

    if kind == "git":
        await _say("Downloading the new version (git)…")
        await asyncio.to_thread(_run, ["git", "fetch", "--tags", "--force", "origin"], root)
        await asyncio.to_thread(_run, ["git", "checkout", "--force", tag], root)
    else:
        await _say("Downloading the new version…")
        async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as client:
            r = await client.get(info["zip_url"], headers={"User-Agent": f"BlobAssistant/{__version__}"})
            r.raise_for_status()
            payload = r.content
        await _say("Installing the new files…")

        def _extract() -> None:
            with zipfile.ZipFile(io.BytesIO(payload)) as zf, tempfile.TemporaryDirectory() as td:
                zf.extractall(td)  # noqa: S202 (trusted GitHub archive of our own repo)
                tops = [p for p in Path(td).iterdir() if p.is_dir()]
                src = tops[0] if len(tops) == 1 else Path(td)
                for item in src.iterdir():
                    dst = root / item.name
                    if item.name in (".venv", ".blob_install"):
                        continue
                    if item.is_dir():
                        shutil.copytree(item, dst, dirs_exist_ok=True)
                    else:
                        shutil.copy2(item, dst)

        await asyncio.to_thread(_extract)

    await _say("Updating Python packages…")
    await asyncio.to_thread(_run, [sys.executable, "-m", "pip", "install", "-q", "-r", str(root / "requirements.txt")], root)

    await _say("Restarting…", restarting=True)
    ctl = root / "scripts" / "my_assistant_ctl.py"
    kwargs: dict[str, Any] = {"start_new_session": True} if sys.platform != "win32" else {
        "creationflags": getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    }
    subprocess.Popen(
        [sys.executable, str(ctl), "restart", "--no-open", "--delay", "1.5"],
        cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs,
    )
    return {"ok": True, "updated": True, "from": __version__, "to": info["latest"]}
