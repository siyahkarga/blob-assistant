"""
Blob Assistant — per-turn checkpoints (undo for file changes).

Before every Agent turn the project folder is snapshotted into a *shadow* git repository that lives outside the
project (`<data>/checkpoints/<hash>/`), so the user's own git history is never touched. Restoring a checkpoint puts
the project's files back to how they were before that turn; the state just before the restore is snapshotted too,
so a restore can itself be undone.

What is covered: every file in the project folder that is not ignored by the project's own `.gitignore`, by the
built-in excludes below (dependencies, build output, model weights …), or larger than `checkpoints.max_file_mb`.
What is not: files the agent changed outside the project folder, and programs' internal state (a Blender scene that
was never saved, a database server …).
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Any

from config.settings import settings

log = logging.getLogger("my_assistant.checkpoints")

_EXCLUDES = """
# Built-in excludes of Blob Assistant checkpoints (the project's own .gitignore applies too)
node_modules/
.venv/
venv/
env/
__pycache__/
*.pyc
.mypy_cache/
.pytest_cache/
.ruff_cache/
.tox/
.next/
.nuxt/
.cache/
.gradle/
target/
dist/
build/
*.gguf
*.safetensors
*.ckpt
*.pt
*.pth
*.onnx
*.iso
*.blend1
*.blend2
"""

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "Blob Assistant",
    "GIT_AUTHOR_EMAIL": "checkpoints@blob-assistant.local",
    "GIT_COMMITTER_NAME": "Blob Assistant",
    "GIT_COMMITTER_EMAIL": "checkpoints@blob-assistant.local",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


class CheckpointError(RuntimeError):
    pass


def _norm(ws: str | Path) -> Path:
    return Path(ws).expanduser().resolve()


def workspace_allowed(ws: str | Path) -> bool:
    """Never snapshot a whole home folder or a filesystem root."""
    try:
        p = _norm(ws)
    except Exception:
        return False
    if not p.is_dir():
        return False
    home = Path.home().resolve()
    if p == home or p == Path(p.anchor) or len(p.parts) <= 2:
        return False
    return True


class CheckpointStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else settings.data_path("checkpoints", "x").parent
        self.root.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # ── plumbing ───────────────────────────────────────────────────────────

    @property
    def max_file_bytes(self) -> int:
        return int(float(settings.get("checkpoints.max_file_mb", 20)) * 1024 * 1024)

    @property
    def max_files(self) -> int:
        return int(settings.get("checkpoints.max_files", 20000))

    def git_dir(self, ws: str | Path) -> Path:
        key = hashlib.sha256(str(_norm(ws)).encode("utf-8")).hexdigest()[:20]
        return self.root / key

    def _lock(self, ws: str | Path) -> threading.Lock:
        k = str(self.git_dir(ws))
        with self._guard:
            return self._locks.setdefault(k, threading.Lock())

    def _git(
        self,
        ws: str | Path,
        *args: str,
        input_bytes: bytes | None = None,
        timeout: float = 60,
        check: bool = True,
    ) -> subprocess.CompletedProcess:
        env = {**os.environ, **_GIT_ENV, "GIT_DIR": str(self.git_dir(ws)), "GIT_WORK_TREE": str(_norm(ws))}
        env.pop("GIT_INDEX_FILE", None)
        proc = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "core.quotepath=false", *args],
            cwd=str(_norm(ws)),
            env=env,
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
        )
        if check and proc.returncode != 0:
            raise CheckpointError(
                f"git {args[0]} failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace').strip()[:400]}"
            )
        return proc

    def _ensure_repo(self, ws: str | Path) -> None:
        gd = self.git_dir(ws)
        if not (gd / "HEAD").exists():
            gd.mkdir(parents=True, exist_ok=True)
            self._git(ws, "init", "-q")
            self._git(ws, "config", "core.bare", "false")
            self._git(ws, "config", "gc.auto", "0")
            (gd / "blob-workspace.txt").write_text(str(_norm(ws)) + "\n", encoding="utf-8")
        info = gd / "info"
        info.mkdir(exist_ok=True)
        excl = info / "exclude"
        if not excl.exists() or excl.read_text(encoding="utf-8") != _EXCLUDES:
            excl.write_text(_EXCLUDES, encoding="utf-8")

    def _head(self, ws: str | Path) -> str:
        p = self._git(ws, "rev-parse", "-q", "--verify", "refs/heads/main^{commit}", check=False)
        return p.stdout.decode().strip() if p.returncode == 0 else ""

    def _stage_all(self, ws: str | Path) -> int:
        """Stage the project folder; returns the number of files in the snapshot."""
        wsp = _norm(ws)
        # Tracked files: modifications and deletions
        self._git(ws, "add", "-u", timeout=120)
        # New files: respect ignore rules, the size cap and the file-count cap
        out = self._git(ws, "ls-files", "-z", "--others", "--exclude-standard", timeout=120).stdout
        new_files = [f for f in out.decode("utf-8", "surrogateescape").split("\0") if f]
        tracked = self._git(ws, "ls-files", "-z", timeout=60).stdout.count(b"\0")
        if tracked + len(new_files) > self.max_files:
            raise CheckpointError(
                f"project has more than {self.max_files} files; checkpoints are off for it "
                "(raise checkpoints.max_files or add a .gitignore)"
            )
        keep: list[str] = []
        cap = self.max_file_bytes
        for rel in new_files:
            try:
                st = (wsp / rel).lstat()
            except OSError:
                continue
            if st.st_size <= cap:
                keep.append(rel)
        if keep:
            payload = ("\0".join(keep) + "\0").encode("utf-8", "surrogateescape")
            self._git(
                ws, "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul",
                input_bytes=payload, timeout=180,
            )
        return tracked + len(keep)

    # ── public API ─────────────────────────────────────────────────────────

    def snapshot(self, ws: str | Path, label: str = "") -> dict[str, Any]:
        """Snapshot the project folder. Returns {commit, files, unchanged}."""
        if not workspace_allowed(ws):
            raise CheckpointError("this folder is too broad for checkpoints (home folder or filesystem root)")
        with self._lock(ws):
            self._ensure_repo(ws)
            n_files = self._stage_all(ws)
            tree = self._git(ws, "write-tree").stdout.decode().strip()
            parent = self._head(ws)
            if parent:
                ptree = self._git(ws, "rev-parse", f"{parent}^{{tree}}").stdout.decode().strip()
                if ptree == tree:
                    return {"commit": parent, "files": n_files, "unchanged": True}
            args = ["commit-tree", tree, "-m", (label or "checkpoint")[:500]]
            if parent:
                args[2:2] = ["-p", parent]
            commit = self._git(ws, *args).stdout.decode().strip()
            self._git(ws, "update-ref", "refs/heads/main", commit)
            return {"commit": commit, "files": n_files, "unchanged": False}

    def changed_files(self, ws: str | Path, from_commit: str, to_commit: str | None = None) -> list[dict[str, str]]:
        """Files that differ between a checkpoint and a later one (default: the folder as it is now)."""
        with self._lock(ws):
            self._ensure_repo(ws)
            if to_commit:
                target = to_commit
            else:
                self._stage_all(ws)
                target = self._git(ws, "write-tree").stdout.decode().strip()
            out = self._git(ws, "diff", "--name-status", "-z", "--no-renames", from_commit, target).stdout
        parts = [p for p in out.decode("utf-8", "surrogateescape").split("\0") if p]
        res: list[dict[str, str]] = []
        for i in range(0, len(parts) - 1, 2):
            code = parts[i][:1]
            res.append({"status": {"A": "added", "D": "deleted", "M": "modified"}.get(code, code), "path": parts[i + 1]})
        return res

    def restore(self, ws: str | Path, commit: str) -> dict[str, Any]:
        """Put the project's files back to `commit`. Snapshots the current state first (returned as `backup`)."""
        backup = self.snapshot(ws, label=f"before restore to {commit[:12]}")
        wsp = _norm(ws)
        with self._lock(ws):
            diff = self._git(
                ws, "diff", "--name-status", "-z", "--no-renames", commit, backup["commit"]
            ).stdout.decode("utf-8", "surrogateescape").split("\0")
            diff = [d for d in diff if d]
            removed: list[str] = []
            restored: list[str] = []
            for i in range(0, len(diff) - 1, 2):
                code, rel = diff[i][:1], diff[i + 1]
                if code == "A":  # created after the checkpoint → remove
                    p = wsp / rel
                    try:
                        if p.is_file() or p.is_symlink():
                            p.unlink()
                            removed.append(rel)
                    except OSError as exc:
                        log.warning("Could not remove %s: %s", p, exc)
                else:
                    restored.append(rel)
            if restored:
                payload = ("\0".join(restored) + "\0").encode("utf-8", "surrogateescape")
                self._git(
                    ws, "restore", f"--source={commit}", "--worktree", "--pathspec-from-file=-",
                    "--pathspec-file-nul", input_bytes=payload, timeout=180,
                )
            # Remove folders the removed files left empty (never the project folder itself)
            for rel in sorted({str(Path(r).parent) for r in removed}, key=len, reverse=True):
                d = wsp / rel
                while d != wsp and d.is_dir():
                    try:
                        d.rmdir()
                    except OSError:
                        break
                    d = d.parent
            # The index follows the restored state so the next snapshot diffs correctly
            self._git(ws, "read-tree", commit)
        return {"backup": backup["commit"], "restored": restored, "removed": removed}


_store: CheckpointStore | None = None


def store() -> CheckpointStore:
    global _store
    if _store is None:
        _store = CheckpointStore()
    return _store


def enabled() -> bool:
    return bool(settings.get("checkpoints.enabled", True))
