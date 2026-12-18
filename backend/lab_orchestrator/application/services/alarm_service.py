"""Alarm queries and operator recovery decisions."""

from ..station import Station


class AlarmService:
    def __init__(self, station: Station):
        """
        初始化当前工作站的报警处理服务。
        Args:
            station (Station): 控制线程持有的工作站及其当前批次。
        Returns:
            None: 无返回值。
        """
        self.station = station

    CONTROL_ACTIONS = ("acknowledge_alarm", "resolve", "handle_fault", "recover")

    def control(self, action, payload):
        """
        将报警确认、故障处理或恢复请求交给执行引擎。
        Args:
            action (str): 请求的服务操作名称。
            payload (dict): 与本次操作对应的请求字段。
        Returns:
            dict 或 None: 报警处理后的快照，执行 recover 重新核查时返回 None。
        """
        engine = self.station.engine
        if action == "recover":
            engine.recheck(payload.get("actor"), payload.get("expected_version"))
            self.station.error = None
        elif action in self.CONTROL_ACTIONS:
            snapshot = getattr(engine, action)(**payload)
            if action == "handle_fault" or payload.get("decision") in (
                "retry",
                "abandon",
                "end",
            ):
                self.station.error = None
            return snapshot
        else:
            raise ValueError("Unknown alarm action")
