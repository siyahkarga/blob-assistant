"""
Blob Assistant — Settings loader.
Loads ~/.my_assistant.env (plus any extra env files listed in `app.extra_env_files`),
merges config/default_config.yaml with the user's ~/.my_assistant/config.yaml, and ensures the
data/tmp/cache directories exist. Nothing personal lives inside the program folder.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"
PERSONAS_DIR = CONFIG_DIR / "personas"
PLAYBOOKS_DIR = CONFIG_DIR / "app_playbooks"
DEFAULT_CONFIG_PATH = CONFIG_DIR / "default_config.yaml"
# Runtime changes made from the UI are stored per user (never inside the program folder)
LOCAL_CONFIG_PATH = Path.home() / ".my_assistant" / "local_config.yaml"
LEGACY_REPO_LOCAL_CONFIG_PATH = CONFIG_DIR / "local_config.yaml"
MCP_CONFIG_PATH = CONFIG_DIR / "mcp.yaml"

# Per-user configuration directory (strictly outside the Git repository!)
USER_HOME_DIR = Path.home() / ".my_assistant"
USER_CONFIG_PATH = USER_HOME_DIR / "config.yaml"
USER_PLAYBOOKS_DIR = USER_HOME_DIR / "playbooks"
# Private personas (not shipped with the program). Overridable for tests.
USER_PERSONAS_DIR = Path(os.environ.get("MY_ASSISTANT_USER_PERSONAS_DIR") or (USER_HOME_DIR / "personas"))
USER_PROMPT_PATH = USER_HOME_DIR / "USER.md"
USER_MCP_CONFIG_PATH = USER_HOME_DIR / "mcp.yaml"

ENV_FILE = Path.home() / ".my_assistant.env"


def _load_env_file(path: Path, override: bool = False) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if not k:
            continue
        if override or k not in os.environ:
            os.environ[k] = v


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Settings:
    """Centralized, reloadable runtime configuration."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        _load_env_file(ENV_FILE, override=False)

        base = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")) or {}
        if USER_CONFIG_PATH.exists():
            user_cfg = yaml.safe_load(USER_CONFIG_PATH.read_text(encoding="utf-8")) or {}
            base = _deep_merge(base, user_cfg)
        for local_path in (LEGACY_REPO_LOCAL_CONFIG_PATH, LOCAL_CONFIG_PATH):
            if local_path.exists():
                local = yaml.safe_load(local_path.read_text(encoding="utf-8")) or {}
                base = _deep_merge(base, local)
        # Optional extra env files (e.g. keys kept from an older setup) — never override existing env
        for extra in (base.get("app", {}) or {}).get("extra_env_files", []) or []:
            _load_env_file(Path(str(extra)).expanduser(), override=False)

        # Environment overrides for critical runtime paths & endpoints
        if os.getenv("MY_ASSISTANT_DATA_DIR"):
            base["app"]["data_dir"] = os.environ["MY_ASSISTANT_DATA_DIR"]
        if os.getenv("MY_ASSISTANT_PORT"):
            base["app"]["port"] = int(os.environ["MY_ASSISTANT_PORT"])
        if os.getenv("MY_ASSISTANT_HOST"):
            base["app"]["host"] = os.environ["MY_ASSISTANT_HOST"]
        if os.getenv("OLLAMA_URL"):
            base["llm"]["ollama_url"] = os.environ["OLLAMA_URL"]

        # Ensure data disk directories exist
        for key in ("data_dir", "tmp_dir", "cache_dir"):
            p = Path(base["app"][key]).expanduser()
            p.mkdir(parents=True, exist_ok=True)
            base["app"][key] = str(p)

        for sub in ("db", "images", "renders", "audio", "screenshots", "logs"):
            (Path(base["app"]["data_dir"]) / sub).mkdir(parents=True, exist_ok=True)

        self._data = base

    @property
    def raw(self) -> dict[str, Any]:
        return self._data

    def get(self, dotted_path: str, default: Any = None) -> Any:
        cur: Any = self._data
        for part in dotted_path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur

    def set_local(self, dotted_path: str, value: Any) -> None:
        """Persist a runtime configuration change to config/local_config.yaml."""
        local: dict[str, Any] = {}
        if LOCAL_CONFIG_PATH.exists():
            local = yaml.safe_load(LOCAL_CONFIG_PATH.read_text(encoding="utf-8")) or {}
        parts = dotted_path.split(".")
        cur = local
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value
        LOCAL_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_CONFIG_PATH.write_text(
            yaml.safe_dump(local, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        self.reload()

    def data_path(self, *parts: str) -> Path:
        p = Path(self.get("app.data_dir")).joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def tmp_path(self, *parts: str) -> Path:
        p = Path(self.get("app.tmp_dir")).joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def env(self, key: str, default: str = "") -> str:
        return os.environ.get(key, default)

    def save_env(self, key: str, value: str) -> None:
        os.environ[key] = value
        lines: list[str] = []
        if ENV_FILE.exists():
            lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        found = False
        for idx, line in enumerate(lines):
            if line.strip().startswith(f"{key}="):
                lines[idx] = f"{key}={value}"
                found = True
                break
        if not found:
            lines.append(f"{key}={value}")
        ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            ENV_FILE.chmod(0o600)
        except OSError:
            pass


settings = Settings()
