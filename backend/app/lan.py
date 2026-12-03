"""Serve the built UI and API from one LAN address, without a dev server."""
from pathlib import Path

from fastapi.staticfiles import StaticFiles

from .main import app

web_dist = Path(__file__).resolve().parents[2] / "web" / "dist"
if not (web_dist / "index.html").is_file():
    raise RuntimeError("Frontend build missing. Run start-lan.ps1 first.")

# API routes and /healthz were registered first and take precedence.
app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
