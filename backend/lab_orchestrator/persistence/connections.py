"""每个账本独占会话。只收集进程内汇总值，不保留 SQL、参数或连接配置。"""

from collections import Counter
from contextlib import contextmanager, suppress
from functools import lru_cache
from threading import Lock
from time import perf_counter_ns

from sqlalchemy import URL, create_engine, event
from sqlalchemy.exc import DBAPIError, InterfaceError, ResourceClosedError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool


class Statistics:
    def __init__(self):
        """
        初始化数据库连接与查询的进程内统计计数器和互斥锁。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.lock = Lock()
        self.active = Counter()
        self.opened = self.closed = self.peak = self.connect_errors = 0
        self.queries = self.query_errors = self.total_ns = self.max_ns = 0
        self.disconnects = 0

    def snapshot(self):
        """
        在锁内汇总连接数、失败次数和查询时延。
        Args:
            无。
        Returns:
            dict: 分角色连接统计以及以毫秒计的总计、平均及最大耗时。
        """
        with self.lock:
            return {
                "active": self.opened - self.closed,
                "by_role": dict(+self.active),
                "peak": self.peak,
                "opened": self.opened,
                "closed": self.closed,
                "connect_errors": self.connect_errors,
                "disconnects": self.disconnects,
                "queries": self.queries,
                "query_errors": self.query_errors,
                "total_ms": round(self.total_ns / 1e6, 3),
                "avg_ms": round(self.total_ns / max(1, self.queries) / 1e6, 3),
                "max_ms": round(self.max_ns / 1e6, 3),
            }


statistics = Statistics()


@lru_cache(maxsize=16)
def engine_for(host, port, user, password, database, migration=False):
    # 每个账本独占物理连接。归还连接时必须释放命名锁并销毁临时表。
    """
    按连接参数缓存 SQLAlchemy 引擎，每个账本独占物理连接。
    Args:
        host (str): MySQL 服务地址。
        port (int): MySQL 服务的监听端口。
        user (str): 数据库用户名。
        password (str): 数据库连接密码。
        database (str 或 None): 数据库名，建库前可为空。
        migration (bool): 是否使用迁移操作所需的较长读取超时，默认为 False。
    Returns:
        Engine: 通过 NullPool 管理连接的 MySQL 引擎。
    """
    return create_engine(
        URL.create(
            "mysql+pymysql",
            username=user,
            password=password,
            host=host,
            port=port,
            database=database,
            query={"charset": "utf8mb4"},
        ),
        poolclass=NullPool,
        hide_parameters=True,
        connect_args=dict(
            connect_timeout=5, read_timeout=120 if migration else 25, write_timeout=25
        ),
    )


def reject_write(conn, clauseelement, multiparams, params, execution_options):
    # 同时保护 ORM、批量更新、隐式 flush 及通过 Core 发出的语句。
    """
    在只读连接执行前拦截所有非查询语句。
    Args:
        conn (Connection): 即将执行语句的连接。
        clauseelement (ClauseElement): SQLAlchemy 待执行语句。
        multiparams (Sequence): 批量执行时的多组参数。
        params (Mapping): 单次执行的参数映射。
        execution_options (Mapping): 当前语句的执行选项。
    Returns:
        None: 无返回值。
    """
    if not clauseelement.is_select:
        raise PermissionError("查询账本仅允许读取")


class LedgerSession:
    """固定连接上的 ORM 会话。独立操作及时提交，显式事务由调用方决定边界。"""

    def __init__(self, settings, role):
        """
        为账本创建独占连接和 ORM 会话，读者角色额外安装写入拦截器。
        Args:
            settings (dict): 包含主机、端口、库名和认证信息的 MySQL 连接配置。
            role (str): 账本的连接角色，用于区分权限和统计用途。
        Returns:
            None: 无返回值。
        """
        self.role = role
        self._explicit = False
        try:
            self.connection = engine_for(
                **settings, migration=role == "migration"
            ).connect()
        except Exception:
            with statistics.lock:
                statistics.connect_errors += 1
            raise
        self._session = Session(
            bind=self.connection, expire_on_commit=False, autoflush=False
        )
        if role == "reader":
            event.listen(self.connection, "before_execute", reject_write)
        with statistics.lock:
            statistics.active[role] += 1
            statistics.opened += 1
            statistics.peak = max(
                statistics.peak, statistics.opened - statistics.closed
            )

    def close(self):
        """
        释放 ORM 会话和物理连接，首次关闭时更新连接统计。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        conn, self.connection = self.connection, None
        if conn is None:
            return
        try:
            try:
                self._session.close()
            finally:
                conn.close()
        finally:
            with statistics.lock:
                statistics.active[self.role] -= 1
                statistics.closed += 1

    @contextmanager
    def _operation(self):
        """
        检查连接有效性并记录操作耗时，断连后废弃会话以防重放。
        Args:
            无。
        Returns:
            ContextManager: 包围单次账本操作的计时与错误处理上下文。
        """
        conn = self.connection
        if conn is None or conn.closed or conn.invalidated:
            self.close()
            raise ResourceClosedError("账本连接已失效，禁止自动重连")
        start = perf_counter_ns()
        failed = lost = False
        try:
            yield
        except BaseException as exc:
            failed = True
            lost = conn.invalidated or (
                isinstance(exc, DBAPIError)
                and (
                    exc.connection_invalidated
                    or isinstance(exc, InterfaceError)
                    or getattr(exc.orig, "args", ())[:1]
                    in ((2006,), (2013,), (2055,), (4031,))
                )
            )
            if lost:
                with suppress(Exception):
                    self.close()
            raise
        finally:
            elapsed = perf_counter_ns() - start
            with statistics.lock:
                statistics.queries += 1
                statistics.query_errors += int(failed)
                statistics.disconnects += int(bool(lost))
                statistics.total_ns += elapsed
                statistics.max_ns = max(statistics.max_ns, elapsed)

    def __enter__(self):
        """
        开始显式事务并将提交与回滚交给上下文管理器。
        Args:
            无。
        Returns:
            LedgerSession: 当前事务所属的账本会话。
        """
        with self._operation():
            self._session.begin()
            self._explicit = True
        return self

    def __exit__(self, exc_type, exc, tb):
        """
        正常退出时提交，异常退出时回滚，事务结束失败时关闭连接并保留原始异常。
        Args:
            exc_type (type 或 None): 退出时的异常类型，正常退出时为空。
            exc (BaseException 或 None): 触发回滚的异常实例。
            tb (TracebackType 或 None): 异常对应的调用栈。
        Returns:
            None: 无返回值。
        """
        self._explicit = False
        if self.connection is None and exc_type is not None:
            return
        try:
            with self._operation():
                if exc_type is None:
                    self._session.commit()
                else:
                    self._session.rollback()
        except BaseException:
            # 提交或回滚结果未知，废弃整个账本，保留触发回滚的原始错误。
            with suppress(Exception):
                self.close()
            if exc_type is None:
                raise

    def _execute(self, stmt, params=None):
        """
        在现有事务或自动开启的单次事务内执行 SQLAlchemy 语句。
        Args:
            stmt (Executable): 待执行的 SQLAlchemy 语句。
            params (dict、list 或 None): 绑定参数或批量执行的多组参数，默认为 None。
        Returns:
            list[Row] 或 None: 查询返回行列表，其他操作返回 None。
        """
        if not self._explicit:
            with self:
                return self._execute(stmt, params)
        with self._operation():
            result = self._session.execute(stmt, params)
            if stmt.is_select:
                return [Row(row) for row in result.mappings()]
            return None

    def scalar(self, stmt):
        """
        读取查询结果首行首列的值。
        Args:
            stmt (Executable): 待执行的 SQLAlchemy 语句。
        Returns:
            object 或 None: 首个标量值，没有记录时为 None。
        """
        rows = self._execute(stmt)
        return rows[0][0] if rows else None


class Row(dict):
    """兼容现有 API 需要的可变字典及单列索引。"""

    def __getitem__(self, key):
        """
        按字段名或列序号读取查询行。
        Args:
            key (str 或 int): 列名或从零开始的列序号。
        Returns:
            object: 指定字段的值。
        """
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)
