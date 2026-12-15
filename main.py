"""
Blob Assistant — Main Entrypoint.
Starts the Core Daemon (FastAPI + WebSocket + WebApp PWA + Signal/WhatsApp/Telegram Bridges).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

# Console/log output may be redirected to a file with a legacy code page (Windows): never crash on
# non-ASCII text such as emoji or Turkish letters.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except Exception:
        pass

import uvicorn  # noqa: E402

from config.settings import settings  # noqa: E402


def configure_logging() -> None:
    """Log lines are written by a background thread: a slow or busy disk never stalls the server itself."""
    import atexit
    import logging.handlers
    import queue

    log_file = settings.data_path("logs", "my_assistant.log")
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    sinks: list[logging.Handler] = [logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")]
    for h in sinks:
        h.setFormatter(fmt)
    q: queue.SimpleQueue = queue.SimpleQueue()
    listener = logging.handlers.QueueListener(q, *sinks, respect_handler_level=True)
    listener.start()
    atexit.register(listener.stop)
    qh = logging.handlers.QueueHandler(q)
    qh.setFormatter(logging.Formatter("%(message)s"))  # the sinks add time, level and name (once)
    logging.basicConfig(level=logging.INFO, handlers=[qh])
    # One line per Ollama status poll (every few seconds) is noise, and every line is a disk write
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> None:
    os.environ.setdefault("TMPDIR", settings.get("app.tmp_dir"))
    configure_logging()

    parser = argparse.ArgumentParser(description="Blob Assistant")
    parser.add_argument("--host", default=settings.get("app.host", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(settings.get("app.port", 8090)))
    parser.add_argument("--no-channels", action="store_true", help="Run WebApp/Core only without messaging bridges")
    args = parser.parse_args()

    from core.daemon import AssistantRuntime, create_app

    rt = AssistantRuntime(start_channels=not args.no_channels, main_daemon=True, port=args.port)
    app = create_app(rt)

    print(f"\nBlob Assistant ready: http://{args.host}:{args.port}")
    print(f"Data folder: {settings.get('app.data_dir')}\n", flush=True)
    # Open WebSocket handlers (live browser frames, chat events) never finish on their own; give them a
    # few seconds on shutdown instead of waiting forever, so "Shut down" exits promptly and cleanly.
    # Holding the Server instance lets /api/system/shutdown request a graceful exit cross-platform
    # (on Windows, os.kill(..., SIGTERM) calls TerminateProcess and skips lifespan cleanup).
    config = uvicorn.Config(app, host=args.host, port=args.port, log_level="info", timeout_graceful_shutdown=4)
    server = uvicorn.Server(config)
    app.state.uvicorn_server = server
    server.run()


if __name__ == "__main__":
    main()
