#!/usr/bin/env python3
"""Isolated real launcher/GUI route harness for the browser upgrade regression."""

from pathlib import Path
import sys

from fastapi.staticfiles import StaticFiles

from lele_manager import launcher
from lele_manager.api import server


def main() -> int:
    gui = Path(sys.argv[1]).resolve()
    launch_url = Path(sys.argv[2])
    legacy = sys.argv[3] == "legacy"
    # The normal E2E server has already built the GUI. Replace only this
    # child process's served directory; never replace the real package files.
    assert server.GUI_DIR is not None
    server._gui_dir = gui
    mount = next(route for route in server.app.routes if getattr(route, "name", None) == "gui-assets")
    mount.app = StaticFiles(directory=gui / "assets")
    if legacy:
        @server.app.middleware("http")
        async def cache_fixture(request, call_next):
            response = await call_next(request)
            if request.url.path == "/app/":
                # Force a stale legacy document deterministically, rather than
                # relying on a particular browser's heuristic freshness policy.
                response.headers["Cache-Control"] = "public, max-age=3600"
            elif request.url.path.startswith("/app/assets/"):
                response.headers["Cache-Control"] = "no-store"
            return response

    def record_url(url: str) -> bool:
        launch_url.write_text(url, encoding="utf-8")
        return True

    launcher.webbrowser.open = record_url
    return launcher.main()


if __name__ == "__main__":
    raise SystemExit(main())
