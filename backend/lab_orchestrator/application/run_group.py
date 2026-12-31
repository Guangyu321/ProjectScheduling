"""Station-local arbitration. Only the controller thread mutates a group."""

from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass, field

from ..core.exceptions import ConflictError
from ..execution.engine import Engine
from ..devices.drivers import DeviceRouter


@dataclass
class Batch:
    record: dict
    engine: Engine
    router: DeviceRouter
    planned_times: dict[str, tuple[float, float]] = field(default_factory=dict)

    def close(self):
        """
        关闭批次引擎，即使引擎关闭失败也释放设备路由。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        try:
            self.engine.close()
        finally:
            self.router.close()


class RunGroup:
    # Each simulated batch owns a router and a connection per device.
    limit = 4

    def __init__(self):
        """
        初始化并行批次集合及轮转调度的起始序号。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self.members = {}
        self.turn = 0

    def close(self):
        """
        清空并行组并逐一释放各批次持有的资源。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        with ExitStack() as stack:
            for batch in self.members.values():
                stack.callback(batch.close)
            self.members.clear()

    def add(self, batch):
        """
        按运行标识将批次加入并行组。
        Args:
            batch (Batch): 包含批次记录、执行引擎和设备路由的对象。
        Returns:
            None: 无返回值。
        """
        self.members[batch.record["run_id"]] = batch

    def finished(self):
        """
        检查组内所有批次是否均可被替换。
        Args:
            无。
        Returns:
            bool: 所有批次均已结束并释放锁或组为空时为 True。
        """
        return all(b.engine.can_replace() for b in self.members.values())

    def order(self):
        """
        按轮转顺序列出本轮批次并移动下轮起点。
        Args:
            无。
        Returns:
            list[Batch]: 本轮调度顺序，空组返回空列表。
        """
        batches = list(self.members.values())
        if not batches:
            return []
        start = self.turn % len(batches)
        self.turn += 1
        return batches[start:] + batches[:start]

    def check_admission(self, workflow):
        """
        接纳新批次前检查并行数量、起始板位锁和起止板位容量。
        Args:
            workflow (dict): 含样品板及其起止板位的待提交工作流。
        Returns:
            None: 无返回值。
        """
        if len(self.members) >= self.limit:
            raise ConflictError("并行组最多四个批次，请等待组内批次结束")
        occupied = Counter()
        final = Counter()
        held = set()
        for batch in self.members.values():
            engine = batch.engine
            locks, positions = engine.resource_state()
            if engine.run_state() == "cancelled" and not locks:
                continue  # Cancelled samples are removed from this simulation.
            held.update(locks)
            occupied.update(positions)
            final.update(p["final_location"] for p in engine.workflow()["plates"])
        scheduler = next(iter(self.members.values())).engine.scheduler
        for plate in workflow["plates"]:
            source, target = plate["initial_location"], plate["final_location"]
            occupied[source] += 1
            final[target] += 1
            if "location:" + source in held:
                raise ConflictError(f"起始板位正在使用，请稍后再试 ({source})")
            for location, count in (
                (source, occupied[source]),
                (target, final[target]),
            ):
                capacity = scheduler.plate_capacities[location]
                if capacity is not None and count > capacity:
                    raise ConflictError(f"并行批次板位容量不足 ({location})")

    def prepare(self, engine):
        """
        在单写控制线程中刷新其他批次的锁、板位和堆栈顺序，直至本次操作结束须保持独占。
        Args:
            engine (Engine): 即将执行调度或控制操作的批次引擎。
        Returns:
            None: 无返回值。
        """
        scheduler = engine.scheduler
        scheduler.grouped = len(self.members) > 1
        scheduler.peer_locks = set()
        scheduler.peer_positions = []
        scheduler.earlier_stacks = set()
        earlier = True
        for peer in self.members.values():
            if peer.engine is engine:
                earlier = False
                continue
            locks, positions = peer.engine.resource_state()
            if peer.engine.run_state() == "cancelled" and not locks:
                continue
            scheduler.peer_locks.update(locks)
            scheduler.peer_positions.extend(positions)
            if earlier:
                scheduler.earlier_stacks.update(
                    scheduler.stack_ports.intersection(positions)
                )

    def describe(self):
        """
        列出并行组各批次的运行概况。
        Args:
            无。
        Returns:
            list: 各批次的运行标识、名称、状态和虚拟时间。
        """
        return [
            {
                "run_id": key,
                "name": batch.record["workflow_name"],
                "state": batch.engine.run_state(),
                "sim_time": batch.engine.now,
            }
            for key, batch in self.members.items()
        ]
