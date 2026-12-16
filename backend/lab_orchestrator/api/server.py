"""Loopback-only JSON API; the frontend runs as a separate service."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import errno
import os
import socket
from pymysql import MySQLError
from ..persistence.database import Database, config, definitions, initialize
import secrets
from pathlib import Path
from urllib.parse import urlsplit, unquote, parse_qsl
from ..persistence.storage import DatabaseInUseError
from ..execution.controls import ConflictError
from ..application.device_configuration import DeviceNotFoundError
from ..application.service import PanelService, BatchNotFoundError
from ..paths import DEFAULT_DATA_DIR

DEFAULT_FRONTEND_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
DEFAULT_DATA = DEFAULT_DATA_DIR


def validate_origin(origin):
    """
    校验前端来源是否为不带路径的 HTTP 或 HTTPS 来源。
    Args:
        origin (str): 包含协议、主机和可选端口的来源地址。
    Returns:
        str: 通过校验的原始来源。
    """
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
        """
        绑定本机监听端口，在 Windows 上启用独占地址模式。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(service, port=8765, frontend_origins=None):
    """
    创建仅监听本机的 API 服务器并注册控制令牌和实例标识。
    Args:
        service (PanelService): 处理查询与控制请求的后台服务。
        port (int): 监听端口，传入 0 时由系统分配，默认为 8765。
        frontend_origins (Iterable[str] 或 None): 允许访问的前端来源，未指定时使用默认列表，默认为 None。
    Returns:
        LocalHTTPServer: 已绑定端口、等待启动服务循环的服务器。
    """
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
            """
            忽略 HTTP 处理器的默认访问日志。
            Args:
                *args (tuple): 日志格式字符串和待格式化的参数。
            Returns:
                None: 无返回值。
            """
            pass

        def send(self, status, data, content_type="application/json; charset=utf-8"):
            """
            将响应体写入客户端，并为受信任的来源设置跨域响应头。
            Args:
                status (int): HTTP 状态码。
                data (bytes 或 JSON 可序列化对象): 响应内容，字节串直接写出。
                content_type (str): 响应的媒体类型和字符编码，默认为 'application/json; charset=utf-8'。
            Returns:
                None: 无返回值。
            """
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
            """
            检查 Host 请求头是否指向当前端口的本机地址。
            Args:
                无。
            Returns:
                bool: 主机为 localhost 或 127.0.0.1 且端口匹配时为 True。
            """
            port = self.server.server_address[1]
            return self.headers.get("Host") in (
                f"127.0.0.1:{port}",
                f"localhost:{port}",
            )

        def valid_origin(self):
            """
            检查请求来源是否允许访问本机服务。
            Args:
                无。
            Returns:
                bool: 来源缺省、与服务同源或位于允许列表时为 True。
            """
            origin = self.headers.get("Origin")
            port = self.server.server_address[1]
            return (
                origin is None
                or origin in allowed_origins
                or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
            )

        def do_OPTIONS(self):
            """
            校验跨域预检请求的来源、路径、方法和请求头并发送响应。
            Args:
                无。
            Returns:
                None: 无返回值。
            """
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
            """
            校验本机请求后查询工作站、流程、设备或运行记录并发送响应。
            Args:
                无。
            Returns:
                None: 无返回值。
            """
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
                queries = {
                    "/api/v1/history": "history",
                    "/api/v1/events": "events",
                    "/api/v1/alarms/history": "alarm_history",
                    "/api/v1/alarms/live": "live_alarms",
                    "/api/v1/devices": "devices",
                    "/api/v1/simulations": "simulations",
                    "/api/v1/recipes/draft": "draft",
                }
                if path in queries:
                    params = dict(
                        parse_qsl(urlsplit(self.path).query, max_num_fields=12)
                    )
                    if set(params) - {
                        "q",
                        "state",
                        "kind",
                        "run_id",
                        "start",
                        "end",
                        "limit",
                        "offset",
                    }:
                        raise ValueError("查询参数无效")
                    return self.send(200, service.call(queries[path], **params))
                if path == "/api/v1/drivers":
                    return self.send(200, service.call("drivers"))
                if path == "/api/v1/recipes":
                    return self.send(200, service.call("recipes"))
                if path == "/api/v1/recipes/catalog":
                    return self.send(200, service.call("recipe_catalog"))
                parts = [unquote(part) for part in path.split("/") if part]
                if (
                    len(parts) == 5
                    and parts[:3] == ["api", "v1", "devices"]
                    and parts[4] == "debug"
                ):
                    return self.send(
                        200, service.call("debug_device", device_id=parts[3])
                    )
                if len(parts) == 4 and parts[:3] == ["api", "v1", "devices"]:
                    return self.send(200, service.call("device", device_id=parts[3]))
                self.send(404, {"error": "Not found"})
            except DeviceNotFoundError as exc:
                self.send(404, {"error": str(exc)})
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
            except Exception as exc:
                self.send(500, {"error": str(exc)})

        def do_POST(self):
            """
            验证来源、控制令牌和 JSON 请求体，分派写操作并发送响应。
            Args:
                无。
            Returns:
                None: 无返回值。
            """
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
                if (
                    len(parts) == 5
                    and parts[:3] == ["api", "v1", "devices"]
                    and parts[4] == "debug"
                ):
                    if set(payload) != {
                        "capability",
                        "parameter_value",
                        "input_data",
                        "expected_revision",
                    }:
                        raise ValueError("设备调试请求字段无效")
                    return self.send(
                        200,
                        service.call(
                            "debug_device", device_id=parts[3], submission=payload
                        ),
                    )
                if parts == ["api", "v1", "recipes", "draft"]:
                    if set(payload) != {"actor", "operation", "data"}:
                        raise ValueError("草稿请求字段无效")
                    return self.send(200, service.call("save_draft", **payload))
                if parts[:3] == ["api", "v1", "simulations"]:
                    action = "create" if len(parts) == 3 else parts[-1]
                    if len(parts) > 4 or action not in ("create", "update", "delete"):
                        raise ValueError("模拟流程操作无效")
                    fields = {"actor", "expected_version"}
                    if action != "create":
                        fields.add("recipe_id")
                    if action != "delete":
                        fields.add("recipe")
                    if set(payload) != fields:
                        raise ValueError("模拟流程请求字段无效")
                    return self.send(
                        200, service.call(action + "_simulation", **payload)
                    )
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
                if (
                    parts[:3] == ["api", "v1", "recipes"]
                    and len(parts) == 4
                    and parts[3] in ("validate-action", "save-action")
                ):
                    if set(payload) != {"step"}:
                        raise ValueError("请提交一个自定义动作")
                    action = (
                        "save_custom_action"
                        if parts[3] == "save-action"
                        else "validate_custom_action"
                    )
                    return self.send(200, service.call(action, **payload))
                if parts == ["api", "v1", "recipes"]:
                    if set(payload) - {"operation"} != {
                        "recipe",
                        "actor",
                        "expected_version",
                    }:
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
                if (
                    parts[:3] == ["api", "v1", "runs"]
                    and len(parts) == 5
                    and parts[4] == "terminate"
                ):
                    if set(payload) != {"actor"}:
                        raise ValueError("Termination requires only the operator name")
                    return self.send(
                        200, service.call("terminate", run_id=parts[3], **payload)
                    )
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
                    and parts[4] in ("resolve", "handle")
                ):
                    fields = {"actor", "expected_version", "decision", "reason"}
                    action = "handle_fault"
                    if parts[4] == "resolve":
                        fields.add("evidence")
                        action = "resolve"
                    if set(payload) - fields:
                        raise ValueError("Unsupported recovery fields")
                    return self.send(
                        200, service.call(action, command_id=parts[3], **payload)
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
    """
    对照数据库中的监听记录和本机接口返回的实例标识，判断能否复用服务。
    Args:
        database (str 或 Path): 控制台数据库的逻辑路径。
        options (dict): 包含端口和配置来源的启动选项。
    Returns:
        bool: 启动选项与运行实例均匹配时为 True，无法核实时为 False。
    """
    port = options["port"]
    if not 0 < port <= 65535:
        return False
    try:
        with closing(Database(database)) as db:
            row = db.execute(
                "SELECT value FROM meta WHERE scope_id=@scope_id AND name='http_listener'"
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
    except (OSError, HTTPException, MySQLError, ValueError):
        return False


def main():
    """
    解析启动参数，复用匹配的服务或启动本机 API，并在退出时释放资源。
    Args:
        无。
    Returns:
        None: 无返回值。
    """
    import argparse

    parser = argparse.ArgumentParser(description="Local laboratory simulation JSON API")
    parser.add_argument(
        "--init-db",
        action="store_true",
        help="检查 MySQL 连接并建表，不创建工作站或启动服务",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    parser.add_argument(
        "--simulations", help="Directory of simulation recipe JSON files"
    )
    parser.add_argument(
        "--workcell", help="Path to an extended simulation workcell JSON file"
    )
    parser.add_argument(
        "--frontend-origin",
        action="append",
        help="Allowed frontend origin; repeat for multiple origins (default: local port 5173)",
    )
    args = parser.parse_args()
    if args.init_db:
        try:
            settings = config()
            initialize(**settings)
            with closing(Database(DEFAULT_DATA / "panel")) as db:
                db.execute("CREATE TEMPORARY TABLE labflow_check (id INT PRIMARY KEY)")
                with db:
                    db.execute("INSERT INTO labflow_check VALUES(1)")
                    db.execute("UPDATE labflow_check SET id=2 WHERE id=1")
                    db.execute("DELETE FROM labflow_check WHERE id=2")
                version = db.execute("SELECT VERSION()").fetchone()[0]
                count = db.execute("SELECT COUNT(*) FROM batches").fetchone()[0]
        except (MySQLError, OSError, ValueError, TypeError) as exc:
            parser.error(
                f"MySQL 初始化失败，请检查 .runtime/mysql.json、目标数据库和权限。{exc}"
            )
        print(
            f"MySQL {version} 连接成功，{settings['host']}:{settings['port']}/{settings['database']}，"
            f"已检查 {len(definitions())} 张表，已有 {count} 个批次。"
        )
        return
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
        "simulations": (
            str(Path(args.simulations).resolve()) if args.simulations else None
        ),
        "workcell": (
            str(Path(args.workcell).resolve()) if args.workcell is not None else None
        ),
        "origins": origins,
    }
    service = None
    server = None
    try:
        try:
            service = PanelService(
                args.data,
                workcell_path=args.workcell,
                simulations_path=args.simulations,
            )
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
        except MySQLError as exc:
            parser.error(
                f"后端未启动，请检查 .runtime/mysql.json、MySQL 连接和建表权限。{exc}"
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
