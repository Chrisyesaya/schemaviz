from __future__ import annotations

import os
import threading
from collections.abc import Iterator

import pytest

from schemaviz.gui import GuiServer


@pytest.fixture
def gui(tmp_path, monkeypatch) -> Iterator[GuiServer]:
    monkeypatch.setenv("SCHEMAVIZ_HOME", str(tmp_path / "home"))
    server = GuiServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.service.close()
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="session")
def browser():
    """Chromium from Playwright, or an installed browser named in SCHEMAVIZ_TEST_BROWSER."""
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch(channel=os.environ.get("SCHEMAVIZ_TEST_BROWSER"))
        except api.Error as exc:
            if os.environ.get("CI"):
                raise
            pytest.skip(f"no browser: {str(exc).splitlines()[0]}")
        yield instance
        instance.close()
