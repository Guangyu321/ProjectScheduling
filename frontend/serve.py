"""Independent local static frontend server; no backend imports or data access."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import errno
import os
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit

DIST = Path(__file__).resolve().parent / "dist"
DEFAULT_API = "http://127.0.0.1:8765"


def validate_api_base(value):
    value = value.rstrip("/")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or any(c.isspace() or c in "\\;\"'" for c in value)
    ):
        raise ValueError(
            "API base must be an HTTP(S) origin without credentials or a path"
        )
    parsed.port
    return value


class LocalHTTPServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR can let two servers bind the same address.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(port=5173, api_base=DEFAULT_API):
    api_base = validate_api_base(api_base)
    ws_base = ("wss" if urlsplit(api_base).scheme == "https" else "ws") + "://" + urlsplit(api_base).netloc
    if not (DIST / "index.html").is_file():
        raise FileNotFoundError("Vue 构建文件不存在，请在 frontend 目录先运行 npm run build。")
    files = {
        "/": (DIST / "index.html", "text/html; charset=utf-8"),
        "/index.html": (DIST / "index.html", "text/html; charset=utf-8"),
        "/style.css": (DIST / "style.css", "text/css; charset=utf-8"),
        "/composer.css": (DIST / "composer.css", "text/css; charset=utf-8"),
    }
    asset_dir = DIST.resolve() / "assets"
    asset_types = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, content_type="text/plain; charset=utf-8"):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                f"img-src 'self' data:; connect-src 'self' {api_base} {ws_base}; frame-ancestors 'none'; base-uri 'self'",
            )
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_GET(self):
            port = self.server.server_address[1]
            if self.headers.get("Host") not in (
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            ):
                return self.send(403, "Invalid local host")
            path = urlsplit(self.path).path
            if path == "/config.json":
                return self.send(
                    200,
                    json.dumps({"apiBase": api_base}),
                    "application/json; charset=utf-8",
                )
            if path == "/favicon.ico":
                return self.send(204, b"", "image/x-icon")
            try:
                if path in files:
                    filename, mime = files[path]
                else:
                    asset = re.fullmatch(r"/assets/([A-Za-z0-9_.-]+\.(js|css))", path)
                    if not asset:
                        return self.send(404, "Not found")
                    filename = (asset_dir / asset[1]).resolve()
                    if filename.parent != asset_dir:
                        return self.send(404, "Not found")
                    mime = asset_types[asset[2]]
                content = filename.read_bytes()
            except FileNotFoundError:
                return self.send(404, "Not found")
            except OSError:
                return self.send(500, "Frontend asset unavailable")
            self.send(200, content, mime)

        do_HEAD = do_GET

    return LocalHTTPServer(("127.0.0.1", port), Handler)


def matches_running_frontend(port, api_base):
    if not 0 < port <= 65535:
        return False
    try:
        index = (DIST / 'index.html').read_bytes()
        with closing(HTTPConnection('127.0.0.1', port, timeout=2)) as connection:
            connection.request('GET', '/config.json')
            response = connection.getresponse()
            if response.status != 200 or json.loads(response.read(4096)) != {'apiBase': api_base}:
                return False
            connection.request('GET', '/')
            response = connection.getresponse()
            return response.status == 200 and response.read(len(index) + 1) == index
    except (OSError, HTTPException, ValueError):
        return False


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Standalone LabFlow frontend")
    parser.add_argument("--port", type=int, default=5173)
    parser.add_argument("--api-base", default=DEFAULT_API)
    args = parser.parse_args()
    try:
        api_base = validate_api_base(args.api_base)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        server = create_server(args.port, api_base)
    except FileNotFoundError as exc:
        parser.error(str(exc))
    except OSError as exc:
        if exc.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(
            exc, "winerror", None
        ) not in (10013, 10048):
            raise
        if matches_running_frontend(args.port, api_base):
            print(f"前端已在运行，继续使用 http://127.0.0.1:{args.port}/", flush=True)
            return
        parser.error(
            f"前端未启动：端口 {args.port} 已被占用或被系统禁止。"
            "请使用已运行的页面，或在原终端按 Ctrl+C 停止后再启动。"
            "也可使用 --port 指定其他端口，并同步后端 --frontend-origin。"
        )
    print(f"Frontend: http://127.0.0.1:{server.server_address[1]}", flush=True)
    print(f"API: {api_base}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
