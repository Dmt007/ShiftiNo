import errno
import hashlib
import os
import socket
import sys
import webbrowser
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.server import ThreadingHTTPServer
from pathlib import Path

from shiftino_platform.admin import Handler, run_panel
from shiftino_platform.db import Database
from shiftino_platform.runtime import ensure_runtime_directories
from tools.import_shift_export import main as import_shift_export


ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
HOST = "127.0.0.1"
PANEL_PORT = 8790
PANEL_PORT_COUNT = 20


class DesktopServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def build_id() -> str:
    digest = hashlib.sha256(os.fsencode(ROOT))
    if getattr(sys, "frozen", False):
        with open(sys.executable, "rb") as binary:
            digest.update(hashlib.file_digest(binary, "sha256").digest())
    else:
        for path in [Path(__file__), *sorted((ROOT / "shiftino_platform").glob("*.py"))]:
            digest.update(path.read_bytes())
    return digest.hexdigest()


def probe(port: int, method: str, path: str) -> tuple[int, str, bytes]:
    try:
        with closing(HTTPConnection(HOST, port, timeout=1)) as conn:
            conn.request(method, path)
            response = conn.getresponse()
            return response.status, response.getheader("X-Shiftino-Build", ""), response.read(8192)
    except (OSError, HTTPException):
        return 0, "", b""


def find_server(version: str) -> tuple[DesktopServer | None, int]:
    class DesktopHandler(Handler):
        def do_HEAD(self):
            if self.path != "/api/panel-build":
                return self.send_error(404)
            self.send_response(204)
            self.send_header("X-Shiftino-Build", version)
            self.end_headers()

    for port in range(PANEL_PORT, PANEL_PORT + PANEL_PORT_COUNT):
        try:
            return DesktopServer((HOST, port), DesktopHandler), port
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) not in {10013, 10048}:
                raise
        _, running, _ = probe(port, "HEAD", "/api/panel-build")
        if running == version:
            return None, port
    raise OSError(f"No available Shiftino panel port in {PANEL_PORT}–{PANEL_PORT + PANEL_PORT_COUNT - 1}.")


def earlier_panel_running(port: int) -> bool:
    for other in range(PANEL_PORT, port):
        status, _, page = probe(other, "GET", "/plans")
        if (b"<title>Daily plans" in page and b"Shiftino</title>" in page) or status == 401:
            return True
    return False


def main():
    if sys.argv[1:2] == ["--import-shift-export"]:
        del sys.argv[1]
        import_shift_export()
        return
    server, port = find_server(build_id())
    path = "/plans" if port != PANEL_PORT or "--plans" in sys.argv[1:] else "/"
    url = f"http://{HOST}:{port}{path}"
    if server is None:
        webbrowser.open(url)
        return
    data_directory = ensure_runtime_directories()
    with server, closing(Database(data_directory / "shiftino.db")) as db:
        db.init()
        webbrowser.open(url)
        run_panel(db, server, should_sync=lambda: not earlier_panel_running(port))


if __name__ == "__main__":
    main()
