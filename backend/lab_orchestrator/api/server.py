"""Loopback-only JSON API; the frontend runs as a separate service."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import errno
import os
import socket
import sqlite3
import secrets
from pathlib import Path
from urllib.parse import urlsplit, unquote
from ..persistence.storage import DatabaseInUseError
from ..execution.controls import ConflictError
from ..application.device_configuration import DeviceNotFoundError
from ..application.service import PanelService, BatchNotFoundError
from ..paths import DEFAULT_DATA_DIR

DEFAULT_FRONTEND_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
DEFAULT_DATA = DEFAULT_DATA_DIR


def validate_origin(origin):
    parsed = urlsplit(origin)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or any(c.isspace() for c in origin)
    ):
        raise ValueError("Frontend origin must be an HTTP(S) origin without a path")
    parsed.port  # Validate malformed ports before opening any server socket.
    return origin


class LocalHTTPServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR can let two servers bind the same address.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(service, port=8765, frontend_origins=None):
    allowed_origins = frozenset(
        validate_origin(o)
        for o in (
            DEFAULT_FRONTEND_ORIGINS if frontend_origins is None else frontend_origins
        )
    )
    token = secrets.token_urlsafe(32)
    instance = secrets.token_urlsafe(16)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, data, content_type="application/json; charset=utf-8"):
            body = (
                data
                if isinstance(data, bytes)
                else json.dumps(data, ensure_ascii=False, allow_nan=False).encode(
                    "utf-8"
                )
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
            self.send_header("Vary", "Origin")
            origin = self.headers.get("Origin")
            if origin and self.valid_origin():
                self.send_header("Access-Control-Allow-Origin", origin)
                if self.command == "OPTIONS":
                    self.send_header(
                        "Access-Control-Allow-Methods", "GET, POST, OPTIONS"
                    )
                    self.send_header(
                        "Access-Control-Allow-Headers", "Content-Type, X-Control-Token"
                    )
                    self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def valid_host(self):
            port = self.server.server_address[1]
            return self.headers.get("Host") in (
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            )

        def valid_origin(self):
            origin = self.headers.get("Origin")
            port = self.server.server_address[1]
            return (
                origin is None
                or origin in allowed_origins
                or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
            )

        def do_OPTIONS(self):
            if not self.valid_host() or not self.valid_origin():
                return self.send(403, {"error": "Frontend origin is not allowed"})
            if not urlsplit(self.path).path.startswith("/api/v1/"):
                return self.send(404, {"error": "Not found"})
            method = self.headers.get("Access-Control-Request-Method")
            headers = {
                h.strip().lower()
                for h in self.headers.get("Access-Control-Request-Headers", "").split(
                    ","
                )
                if h.strip()
            }
            if method not in ("GET", "POST") or headers - {
                "content-type",
                "x-control-token",
            }:
                return self.send(
                    403, {"error": "Preflight method or headers are not allowed"}
                )
            self.send(204, b"")

        def do_GET(self):
            if not self.valid_host() or not self.valid_origin():
                return self.send(
                    403, {"error": "Local host or frontend origin is invalid"}
                )
            path = urlsplit(self.path).path
            try:
                if path == "/api/v1/bootstrap":
                    return self.send(
                        200,
                        {
                            **service.call("bootstrap"),
                            "control_token": token,
                            "server_instance": instance,
                        },
                    )
                if path == "/api/v1/state":
                    return self.send(200, service.call("state"))
                if path == "/api/v1/history":
                    return self.send(200, service.call("history"))
                if path == "/api/v1/alarms/history":
                    return self.send(200, service.call("alarm_history"))
                if path == "/api/v1/drivers":
                    return self.send(200, service.call("drivers"))
                if path == "/api/v1/recipes":
                    return self.send(200, service.call("recipes"))
                parts = [unquote(part) for part in path.split("/") if part]
                if len(parts) == 5 and parts[:3] == ["api", "v1", "devices"] and parts[4] == "debug":
                    return self.send(200, service.call("debug_device", device_id=parts[3]))
                if len(parts) == 4 and parts[:3] == ["api", "v1", "devices"]:
                    return self.send(200, service.call("device", device_id=parts[3]))
                self.send(404, {"error": "Not found"})
            except DeviceNotFoundError as exc:
                self.send(404, {"error": str(exc)})
            except Exception as exc:
                self.send(500, {"error": str(exc)})

        def do_POST(self):
            if (
                not self.valid_host()
                or not self.valid_origin()
                or not secrets.compare_digest(
                    self.headers.get("X-Control-Token", ""), token
                )
            ):
                return self.send(
                    403, {"error": "Local control token or origin is invalid"}
                )
            if (
                self.headers.get("Content-Type", "").split(";")[0].strip()
                != "application/json"
            ):
                return self.send(415, {"error": "JSON request body required"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self.send(400, {"error": "Invalid content length"})
            if length <= 0 or length > 1024 * 1024:
                return self.send(413, {"error": "Request body must be 1 byte to 1 MiB"})
            try:
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("Body must be a JSON object")
                parts = [unquote(p) for p in urlsplit(self.path).path.split("/") if p]
                if len(parts) == 5 and parts[:3] == ["api", "v1", "devices"] and parts[4] == "debug":
                    if set(payload) != {"capability", "parameter_value", "input_data", "expected_revision"}:
                        raise ValueError("设备调试请求字段无效")
                    return self.send(200, service.call("debug_device", device_id=parts[3], submission=payload))
                if parts == ["api", "v1", "runs"]:
                    if set(payload) - {
                        "actor",
                        "key",
                        "scenario",
                        "workflow",
                        "recipe",
                    }:
                        raise ValueError("Unsupported submission fields")
                    return self.send(201, service.call("create", **payload))
                if (
                    len(parts) == 5
                    and parts[:3] == ["api", "v1", "devices"]
                    and parts[4] == "availability"
                ):
                    if set(payload) != {"enabled", "actor"}:
                        raise ValueError("Availability requires enabled and actor")
                    return self.send(
                        200,
                        service.call(
                            "set_device_enabled", device_id=parts[3], **payload
                        ),
                    )
                if parts == ["api", "v1", "devices"]:
                    if set(payload) != {"actor", "expected_revision", "device"}:
                        raise ValueError("缺少新增设备所需字段")
                    return self.send(201, service.call("create_device", **payload))
                if (
                    len(parts) == 5
                    and parts[:3] == ["api", "v1", "devices"]
                    and parts[4] in ("configuration", "delete")
                ):
                    delete = parts[4] == "delete"
                    fields = {"actor", "expected_revision"} | (
                        set() if delete else {"device"}
                    )
                    if set(payload) != fields:
                        raise ValueError("设备配置请求字段无效")
                    action = "delete_device" if delete else "update_device"
                    return self.send(
                        200, service.call(action, device_id=parts[3], **payload)
                    )
                if parts == ["api", "v1", "recipes", "preview"]:
                    if set(payload) != {"recipe"}:
                        raise ValueError("Preview requires only recipe")
                    return self.send(200, service.call("preview_recipe", **payload))
                if parts == ["api", "v1", "recipes", "validate-action"]:
                    if set(payload) != {"step"}:
                        raise ValueError("请提交一个自定义动作")
                    return self.send(200, service.call("validate_custom_action", **payload))
                if parts == ["api", "v1", "recipes"]:
                    if set(payload) != {"recipe", "actor", "expected_version"}:
                        raise ValueError(
                            "Save requires recipe, actor and expected_version"
                        )
                    return self.send(201, service.call("save_recipe", **payload))
                if (
                    len(parts) == 4
                    and parts[:3] == ["api", "v1", "recipes"]
                    and parts[3] in ("rename", "delete")
                ):
                    action = parts[3]
                    fields = {"recipe_id", "actor", "expected_version"} | (
                        {"name"} if action == "rename" else {"version", "scope"}
                    )
                    if set(payload) != fields:
                        raise ValueError(
                            "Missing or unsupported template management fields"
                        )
                    return self.send(200, service.call(f"{action}_recipe", **payload))
                if type(payload.get("expected_version")) is not int:
                    raise ValueError("expected_version is required")
                if (
                    parts[:3] == ["api", "v1", "runs"]
                    and len(parts) == 5
                    and parts[4] in ("pause", "resume", "cancel", "recover")
                ):
                    allowed_fields = {"actor", "expected_version"} | (
                        {"reason"} if parts[4] == "cancel" else set()
                    )
                    if set(payload) - allowed_fields:
                        raise ValueError("Unsupported control fields")
                    return self.send(
                        200, service.call(parts[4], run_id=parts[3], **payload)
                    )
                if (
                    parts[:3] == ["api", "v1", "alarms"]
                    and len(parts) == 5
                    and parts[4] == "acknowledge"
                ):
                    if set(payload) - {"actor", "expected_version"}:
                        raise ValueError("Unsupported acknowledgement fields")
                    return self.send(
                        200,
                        service.call(
                            "acknowledge_alarm", command_id=parts[3], **payload
                        ),
                    )
                if (
                    parts[:3] == ["api", "v1", "recoveries"]
                    and len(parts) == 5
                    and parts[4] == "resolve"
                ):
                    if set(payload) - {
                        "actor",
                        "expected_version",
                        "decision",
                        "reason",
                        "evidence",
                    }:
                        raise ValueError("Unsupported recovery fields")
                    return self.send(
                        200, service.call("resolve", command_id=parts[3], **payload)
                    )
                self.send(404, {"error": "Not found"})
            except (BatchNotFoundError, DeviceNotFoundError) as exc:
                self.send(404, {"error": str(exc)})
            except ConflictError as exc:
                self.send(409, {"error": str(exc)})
            except (ValueError, TypeError, UnicodeError) as exc:
                self.send(422, {"error": str(exc)})
            except Exception as exc:
                self.send(500, {"error": str(exc)})

    server = LocalHTTPServer(("127.0.0.1", port), Handler)
    server.instance = instance
    return server


def matches_running_backend(database, options):
    port = options["port"]
    if not 0 < port <= 65535:
        return False
    try:
        with closing(
            sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            row = db.execute(
                "SELECT value FROM meta WHERE key='http_listener'"
            ).fetchone()
        listener = json.loads(row[0]) if row else {}
        if not isinstance(listener, dict) or any(
            listener.get(key) != value for key, value in options.items()
        ):
            return False
        instance = listener.get("instance")
        if not isinstance(instance, str) or not instance:
            return False
        with closing(HTTPConnection("127.0.0.1", port, timeout=2)) as connection:
            connection.request("GET", "/api/v1/bootstrap")
            response = connection.getresponse()
            if response.status != 200:
                return False
            bootstrap = json.loads(response.read(1024 * 1024))
        return (
            isinstance(bootstrap, dict) and bootstrap.get("server_instance") == instance
        )
    except (OSError, HTTPException, sqlite3.Error, ValueError):
        return False


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Local laboratory simulation JSON API")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    parser.add_argument(
        "--workcell", help="Path to an extended simulation workcell JSON file"
    )
    parser.add_argument(
        "--frontend-origin",
        action="append",
        help="Allowed frontend origin; repeat for multiple origins (default: local port 5173)",
    )
    args = parser.parse_args()
    try:
        origins = sorted(
            {
                validate_origin(origin)
                for origin in (
                    DEFAULT_FRONTEND_ORIGINS
                    if args.frontend_origin is None
                    else args.frontend_origin
                )
            }
        )
    except ValueError as exc:
        parser.error(str(exc))
    options = {
        "port": args.port,
        "workcell": (
            str(Path(args.workcell).resolve()) if args.workcell is not None else None
        ),
        "origins": origins,
    }
    service = None
    server = None
    try:
        try:
            service = PanelService(args.data, workcell_path=args.workcell)
        except DatabaseInUseError as exc:
            if matches_running_backend(exc.path, options):
                print(
                    f"后端已在运行，继续使用 http://127.0.0.1:{args.port}/api/v1/state",
                    flush=True,
                )
                return
            parser.error(
                f"后端未启动：运行数据正由另一个后台占用：{exc.path}\n"
                "请使用已运行的服务，或在原终端按 Ctrl+C 停止后再启动。"
                "独立实例需要同时使用不同的 --data 和 --port。"
            )
        except (OSError, ValueError, TypeError, KeyError) as exc:
            parser.error(f"后端未启动：工作站配置或运行数据无法加载：{exc}")
        try:
            server = create_server(service, args.port, frontend_origins=origins)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(
                exc, "winerror", None
            ) not in (10013, 10048):
                raise
            parser.error(
                f"后端未启动：端口 {args.port} 已被占用或被系统禁止。"
                "请先停止已有服务，或使用 --port 指定其他端口。"
            )
        service.call(
            "register_listener",
            **{
                **options,
                "port": server.server_address[1],
                "instance": server.instance,
            },
        )
        print(
            f"API: http://127.0.0.1:{server.server_address[1]}/api/v1/state", flush=True
        )
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if server:
            server.server_close()
        if service:
            service.close()


if __name__ == "__main__":
    main()
