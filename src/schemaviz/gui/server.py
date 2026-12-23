"""A small HTTP server for the browser interface.

It listens on the local machine only. Every API request needs a random token that is
part of the address printed at startup, so other websites and other users of the
machine cannot use it. Checking the Host header stops DNS rebinding.
"""

from __future__ import annotations

import json
import secrets
import sys
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any

from ..errors import SchemaVizError
from .service import Body, Service, describe_error

HOST = "127.0.0.1"
MAX_BODY = 2_000_000
_TYPES = {
    "html": "text/html; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "svg": "image/svg+xml",
}
_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class GuiServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows would let a second process share the port.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, port: int = 0, service: Service | None = None) -> None:
        super().__init__((HOST, port), _Handler)
        self.token = secrets.token_urlsafe(24)
        self.service = service or Service()
        s = self.service
        self.routes: dict[str, Callable[[Body], Body]] = {
            "state": s.state,
            "connections/test": s.test_connection,
            "connections/save": s.save_profile,
            "connections/delete": s.delete_profile,
            "connect": s.connect,
            "disconnect": s.disconnect,
            "schema": s.schema,
            "generators": s.generators,
            "plan": s.plan,
            "preview": s.preview,
            "config/export": s.export_config,
            "config/import": s.import_config,
            "jobs/start": s.start_job,
            "jobs/get": s.job,
            "jobs/cancel": s.cancel_job,
        }

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def url(self) -> str:
        # A fragment is never sent over the network or written to a log.
        return f"http://{HOST}:{self.port}/#token={self.token}"


class _Handler(BaseHTTPRequestHandler):
    server: GuiServer
    server_version = "SchemaViz"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        """Requests are not logged."""

    def _send(self, status: HTTPStatus, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in _HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode()
        self._send(status, body, "application/json; charset=utf-8")

    def _refuse(self, status: HTTPStatus, message: str) -> None:
        self.close_connection = True
        self._json(status, {"error": {"message": message, "suggestion": None}})

    def _local(self) -> bool:
        names = {f"{HOST}:{self.server.port}", f"localhost:{self.server.port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in names and (
            origin is None or origin.removeprefix("http://") in names
        )

    def do_GET(self) -> None:
        if not self._local():
            return self._refuse(HTTPStatus.FORBIDDEN, "This address is not allowed.")
        name = self.path.partition("?")[0].lstrip("/") or "index.html"
        folder = resources.files(__package__) / "static"
        # Only files that are listed can be read, so a path cannot leave the folder.
        for item in folder.iterdir():
            if item.name == name:
                kind = _TYPES.get(name.rpartition(".")[2], "application/octet-stream")
                return self._send(HTTPStatus.OK, item.read_bytes(), kind)
        return self._refuse(HTTPStatus.NOT_FOUND, "Not found.")

    def do_POST(self) -> None:
        if not self._local():
            return self._refuse(HTTPStatus.FORBIDDEN, "This address is not allowed.")
        given = self.headers.get("X-SchemaViz-Token") or ""
        if not secrets.compare_digest(given.encode(), self.server.token.encode()):
            return self._refuse(
                HTTPStatus.UNAUTHORIZED,
                "This page has no valid session. Open the address printed in the terminal.",
            )
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "The request is too large.")
        action = self.server.routes.get(self.path.removeprefix("/api/"))
        raw = self.rfile.read(length)
        if action is None:
            return self._refuse(HTTPStatus.NOT_FOUND, "Not found.")
        try:
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._refuse(HTTPStatus.BAD_REQUEST, "The request is not valid JSON.")
        try:
            return self._json(HTTPStatus.OK, action(body))
        except SchemaVizError as exc:
            return self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": describe_error(exc)})
        except Exception as exc:
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": describe_error(exc)})


def serve(
    port: int = 0, *, open_browser: bool = True, announce: Callable[[str], None] = print
) -> None:
    """Run until interrupted."""
    server = GuiServer(port)
    announce(server.url)
    if open_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.service.close()
        server.server_close()
