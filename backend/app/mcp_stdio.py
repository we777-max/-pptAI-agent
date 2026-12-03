"""Stdio MCP server launcher for local MCP clients (Claude Desktop, Cursor, etc.).

Usage:
    python -m app.mcp_stdio
"""
from __future__ import annotations

import json
import sys

from .api.mcp_server import handle_mcp_message
from .config import get_settings
from .db import Base, engine


def main() -> None:
    settings = get_settings()
    if settings.auto_create_tables:
        Base.metadata.create_all(bind=engine)
    base_url = (settings.public_base_url or "http://127.0.0.1:3000").rstrip("/")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        response = handle_mcp_message(message, settings=settings, base_url=base_url)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
