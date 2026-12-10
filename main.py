"""
Blob Assistant — Main Entrypoint.
Starts the Core Daemon (FastAPI + WebSocket + WebApp PWA + Signal/WhatsApp/Telegram Bridges).
"""

from __future__ import annotations

import argparse
import logging
import os

import uvicorn

from config.settings import settings


def configure_logging() -> None:
    log_file = settings.data_path("logs", "my_assistant.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


def main() -> None:
    os.environ.setdefault("TMPDIR", settings.get("app.tmp_dir"))
    configure_logging()

    parser = argparse.ArgumentParser(description="My_Assistant Core Daemon")
    parser.add_argument("--host", default=settings.get("app.host", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(settings.get("app.port", 8090)))
    parser.add_argument("--no-channels", action="store_true", help="Run WebApp/Core only without messaging bridges")
    args = parser.parse_args()

    from core.daemon import AssistantRuntime, create_app

    rt = AssistantRuntime(start_channels=not args.no_channels, main_daemon=True, port=args.port)
    app = create_app(rt)

    print(f"\n🚀 My_Assistant Core hazır → http://{args.host}:{args.port}")
    print(f"📁 Veri diski: {settings.get('app.data_dir')}\n")
    # Open WebSocket handlers (live browser frames, chat events) never finish on their own; give them a
    # few seconds on shutdown instead of waiting forever, so "Shut down" exits promptly and cleanly.
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", timeout_graceful_shutdown=4)


if __name__ == "__main__":
    main()
