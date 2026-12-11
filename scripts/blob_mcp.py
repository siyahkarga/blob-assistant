#!/usr/bin/env python3
"""
Blob Assistant — stdio bridge for its MCP server.

MCP clients that start a local command (Codex, OpenCode, pi, Hermes, Claude Desktop …) run this script; it forwards
each JSON-RPC message from stdin to the running Blob Assistant (`POST /mcp`) and writes the answer to stdout.
Only the Python standard library is used, so any Python 3.8+ works.

    python3 scripts/blob_mcp.py [--url http://127.0.0.1:8090/mcp] [--token-file ~/.my_assistant/mcp_token]

The token comes from $BLOB_MCP_TOKEN or the token file that Blob Assistant writes when the MCP server is turned on
(Settings → Add-ons → MCP server).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def _token(path: str) -> str:
    env = os.environ.get("BLOB_MCP_TOKEN", "").strip()
    if env:
        return env
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _error(req_id, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": message}}


def main() -> int:
    ap = argparse.ArgumentParser(description="stdio bridge to Blob Assistant's MCP server")
    ap.add_argument("--url", default=os.environ.get("BLOB_MCP_URL", "http://127.0.0.1:8090/mcp"))
    ap.add_argument("--token-file", default="~/.my_assistant/mcp_token")
    ap.add_argument("--timeout", type=float, default=900.0, help="seconds to wait for one tool call (approvals can take a while)")
    args = ap.parse_args()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}) + "\n")
            sys.stdout.flush()
            continue
        req_id = msg.get("id") if isinstance(msg, dict) else None
        token = _token(args.token_file)
        req = urllib.request.Request(
            args.url,
            data=json.dumps(msg).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        reply = None
        try:
            with urllib.request.urlopen(req, timeout=args.timeout) as resp:
                raw = resp.read()
                if resp.status != 202 and raw:
                    reply = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            hint = {
                401: "Blob Assistant rejected the token. Turn the MCP server on in Settings → Add-ons, or set BLOB_MCP_TOKEN.",
                404: "Blob Assistant's MCP server is off. Turn it on in Settings → Add-ons → MCP server.",
            }.get(exc.code, f"HTTP {exc.code}")
            reply = _error(req_id, hint) if req_id is not None else None
        except Exception as exc:  # Blob Assistant not running, timeout …
            reply = _error(req_id, f"Blob Assistant is not reachable at {args.url}: {exc}") if req_id is not None else None
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
