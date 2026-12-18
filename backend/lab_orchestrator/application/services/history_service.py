"""Batch summaries and event history."""

from ..station import Station


class HistoryService:
    def __init__(self, station: Station):
        """
        初始化当前工作站的批次历史服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
        Returns:
            None: 无返回值。
        """
        self.station = station

    def save_summary(self, batch=None):
        """
        只读取批次状态和步骤计数，避免为历史摘要加载执行明细。
        Args:
            batch (Batch 或 None): 要更新摘要的批次，省略时使用当前选中的批次，默认为 None。
        Returns:
            None: 无返回值。
        """
        if not self.station.engine:
            return
        engine = batch.engine if batch else self.station.engine
        record = batch.record if batch else self.station.current
        summary = {**record, **engine.summary()}
        with self.station.panel.transaction():
            self.station.panel.update_summary(summary)
