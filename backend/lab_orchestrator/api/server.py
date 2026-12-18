"""Uvicorn 单进程启动入口，保留本机控制台的端口和实例复用协议。"""

from contextlib import closing
import errno
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import socket
import threading

from sqlalchemy.exc import SQLAlchemyError
import uvicorn

from ..application.service import PanelService
from ..core.config import DEFAULT_FRONTEND_ORIGINS, mysql_config
from ..core.logging import configure_logging
from ..core.paths import DEFAULT_DATA_DIR
from ..persistence.database import Database, provision
from ..persistence.migration import MigrationError
from ..persistence.storage import DatabaseInUseError
from .app import create_app
from .middleware import validate_origin

DEFAULT_DATA = DEFAULT_DATA_DIR


class LocalHTTPServer:
    """兼容原有嵌入式调用。先占用端口，确保注册监听记录前能检测冲突。"""

    def __init__(self, app, port):
        """
        配置单进程 Uvicorn 服务并提前绑定本机监听端口。
        Args:
            app (FastAPI): 当前服务使用的应用实例。
            port (int): 本机监听端口，传入 0 时由系统分配。
        Returns:
            None: 无返回值。
        """
        self.app = app
        self.instance = app.state.instance
        self._stopped = threading.Event()
        self._stopped.set()
        self._server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                workers=1,
                proxy_headers=False,
                access_log=False,
                log_config=None,
                ws="websockets-sansio",
                ws_max_size=4096,
                http="h11",
            )
        )
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.socket.bind(("127.0.0.1", port))
            self.socket.listen()
            self.socket.setblocking(False)
            self.server_address = self.socket.getsockname()
        except BaseException:
            self.socket.close()
            raise

    def serve_forever(self):
        """
        在已绑定的套接字上运行服务，退出时关闭套接字并通知等待方。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._stopped.clear()
        try:
            self._server.run(sockets=[self.socket])
        finally:
            self.socket.close()
            self._stopped.set()

    def shutdown(self):
        """
        请求 Uvicorn 退出并等待停止信号，超过 30 秒时报告失败。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._server.should_exit = True
        if not self._stopped.wait(timeout=30):
            raise RuntimeError("HTTP server did not shut down")

    def server_close(self):
        """
        停止服务并释放监听套接字。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.shutdown()
        self.socket.close()


def create_server(service, port=8765, frontend_origins=None):
    """
    使用已有工作站服务和来源配置创建本机 HTTP 服务器。
    Args:
        service (PanelService): 当前应用绑定的工作站服务。
        port (int): 本机监听端口，传入 0 时由系统分配，默认为 8765。
        frontend_origins (Iterable[str] 或 None): 允许访问的前端来源，省略时采用默认列表，默认为 None。
    Returns:
        LocalHTTPServer: 已绑定端口、等待进入服务循环的实例。
    """
    return LocalHTTPServer(create_app(service, frontend_origins), port)


def matches_running_backend(database, options, scope=None):
    """
    对照数据库中的监听记录和本机接口返回的实例标识，判断能否复用服务。
    Args:
        database (str 或 Path): 控制台数据库的逻辑路径。
        options (dict): 包含端口和配置来源的启动选项。
        scope (str 或 None): 控制线程实际占用的范围，默认为 None 时按路径匹配。
    Returns:
        bool: 启动选项与运行实例均匹配时为 True，无法核实时为 False。
    """
    port = options["port"]
    if not 0 < port <= 65535:
        return False
    try:
        with closing(Database(database)) as db:
            value = db.listener(scope or db.scope)
        listener = json.loads(value) if value else {}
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
    except (OSError, HTTPException, SQLAlchemyError, ValueError):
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
        help="创建缺失的 MySQL 库并初始化表结构，不导入数据或启动服务",
    )
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", default=str(DEFAULT_DATA))
    parser.add_argument(
        "--simulations",
        help="Optional simulation recipe directory imported only on first initialization",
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
    configure_logging()
    if args.init_db:
        try:
            settings = mysql_config()
            schema_version = provision(settings)
            with closing(Database(DEFAULT_DATA / "panel")) as db:
                version, count = db.check()
        except (MigrationError, SQLAlchemyError, OSError, ValueError, TypeError) as exc:
            parser.error(
                f"MySQL 初始化失败，请检查 backend/mysql.json、目标数据库和权限。{exc}"
            )
        print(
            f"MySQL {version} 连接成功，{settings['host']}:{settings['port']}/{settings['database']}，"
            f"数据库结构版本 {schema_version}，已有 {count} 个批次。"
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
            if matches_running_backend(exc.path, options, exc.scope):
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
        except (MigrationError, SQLAlchemyError) as exc:
            parser.error(
                f"后端未启动，请检查 backend/mysql.json、MySQL 连接和建表权限。{exc}"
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
