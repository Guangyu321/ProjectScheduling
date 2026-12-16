"""Uniform lifecycle and explicit action dispatch for simulated devices."""

import copy
from collections import deque
from enum import Enum
import json
import math
from ...persistence.storage import encode


class CommonStatus(str, Enum):
    uninitialized = "uninitialized"
    idle = "idle"
    busy = "busy"
    paused = "paused"
    error = "error"
    offline = "offline"
    unknown = "unknown"


def finite_time(value):
    """
    判断输入能否作为有限且非负的模拟时间。
    Args:
        value (object): 待检查的时间值。
    Returns:
        bool: 输入是非负有限整数或浮点数时为 True，布尔值除外。
    """
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


class DriverBase:
    """One instance per configured device. Subclasses implement named actions.

    This base implements simulation only: a callback describes a scheduled
    outcome. DriverAdapter exposes it only when virtual time reaches ended.
    Real hardware needs a different execution/clock integration.
    """

    actions = {}
    simulation_only = True

    def __init__(self, config, refresh_data_cb=None):
        """
        复制设备配置，注册自定义动作并初始化状态和调试记录。
        Args:
            config (dict): 含设备标识、类型和能力列表的配置。
            refresh_data_cb (Callable 或 None): 接收设备名称和新状态的回调，默认为 None。
        Returns:
            None: 无返回值。
        """
        self.config = copy.deepcopy(config)
        self.actions = dict(type(self).actions)
        for action in self.config.get("custom_actions", []):
            self.actions.setdefault(action["id"], "simulate_custom_action")
        self.device_name = self.config["id"]
        if not isinstance(self.device_name, str) or not self.device_name.strip():
            raise ValueError("Device id must be non-empty")
        self.device_names = (self.device_name,)
        self.refresh_data_cb = refresh_data_cb
        self.status = CommonStatus.uninitialized
        self._closed = False
        self._initialized = False
        self._notification_error = None
        self._simulation_data = deque(maxlen=100)

    def simulate_custom_action(self, params):
        """
        模拟用户定义的设备动作。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 动作能力标识、完成标志和所用方法标识。
        """
        step = params["step"]
        return {
            "operation": step["capability"],
            "data": {"completed": True, "method_id": step["parameters"]["method_id"]},
        }

    def _check_name(self, device_name):
        """
        核对请求中的设备名称与当前实例标识，不匹配时抛出异常。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            None: 无返回值。
        """
        if device_name != self.device_name:
            raise ValueError("Device name does not match this driver instance")

    def init_driver(self, device_name):
        """
        初始化未关闭的设备并将状态更新为空闲。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            bool: 初始化成功时返回 True。
        """
        self._check_name(device_name)
        if self._closed:
            raise RuntimeError("Device is closed")
        self._initialized = True
        self.update_status(device_name, CommonStatus.idle)
        return True

    def update_status(self, device_name, status):
        """
        更新设备状态，状态变化时通知观察者并记录通知异常。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
            status (CommonStatus 或 str): 新设备状态枚举或对应字符串。
        Returns:
            None: 无返回值。
        """
        self._check_name(device_name)
        status = CommonStatus(status)
        if self.status == status:
            return
        self.status = status
        if self.refresh_data_cb:
            try:
                self.refresh_data_cb(device_name, status)
            except Exception as exc:
                # UI observers cannot undo an accepted device action.
                self._notification_error = f"{type(exc).__name__}: {exc}"

    def update_status_hook(self, device_name):
        """
        核对设备名称并读取当前状态。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            CommonStatus: 当前驱动实例的状态枚举。
        """
        self._check_name(device_name)
        return self.status

    def validate_task(self, params):
        """
        校验设备是否就绪、步骤能力、命令标识、模拟时间和 JSON 输入。
        Args:
            params (dict): 含命令标识、设备名称、步骤、虚拟时间和可选输入数据的任务。
        Returns:
            None: 无返回值。
        """
        self._check_name(params.get("device_name"))
        if self._closed or not self._initialized:
            raise RuntimeError("Device is closed or not initialized")
        step = params.get("step")
        if not isinstance(step, dict) or step.get("device_id") != self.device_name:
            raise ValueError("Step must target this device")
        capability = step.get("capability")
        if (
            capability not in self.actions
            or capability not in self.config["capabilities"]
        ):
            raise ValueError(f"Unsupported device capability: {capability}")
        if not isinstance(step.get("parameters"), dict):
            raise ValueError("Step parameters must be a dictionary")
        self._data_snapshot(step["parameters"])
        for value in (params.get("command_id"), step.get("id"), step.get("plate_id")):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Command, step and plate identities are required")
        now = params.get("now")
        duration = step.get("estimated_duration_s")
        if (
            not finite_time(now)
            or not finite_time(duration)
            or not finite_time(now + duration)
        ):
            raise ValueError("Simulation times must be finite and non-negative")
        self._data_snapshot(params.get("input_data", step.get("input_data", {})))

    def do_task(self, params, complete_cb):
        """
        执行设备动作，记录输入输出快照并通过回调报告预计完成时间和结果。
        Args:
            params (dict): 含命令标识、设备名称、步骤、虚拟时间和可选输入数据的任务。
            complete_cb (Callable): 接收状态、结束时间和动作结果的完成回调。
        Returns:
            None: 无返回值。
        """
        params = copy.deepcopy(params)
        self.validate_task(params)
        if not callable(complete_cb):
            raise ValueError("Completion callback must be callable")
        params["input_data"] = self._data_snapshot(
            params.get("input_data", params["step"].get("input_data", {}))
        )
        params["step"]["parameters"] = self._data_snapshot(params["step"]["parameters"])
        input_snapshot = copy.deepcopy(params["input_data"])
        parameter_snapshot = copy.deepcopy(params["step"]["parameters"])
        self.update_status(self.device_name, CommonStatus.busy)
        step = params["step"]
        try:
            # Names come exclusively from subclass source, never from input.
            result = getattr(self, self.actions[step["capability"]])(params)
            if not isinstance(result, dict):
                raise ValueError("Device action must return a result dictionary")
            result = self._data_snapshot(result)
            trace = {
                "command_id": params["command_id"],
                "device_name": self.device_name,
                "capability": step["capability"],
                "input_data": input_snapshot,
                "parameters": parameter_snapshot,
                "output_data": copy.deepcopy(result.get("data", result)),
                "started": params["now"],
                "ended": params["now"] + step["estimated_duration_s"],
                "state": "scheduled",
            }
            result = {
                **result,
                "simulated": True,
                "step_id": step["id"],
                "plate_id": step["plate_id"],
            }
            result["simulation"] = trace
            result = self._data_snapshot(result)
            self._simulation_data.append(copy.deepcopy(result["simulation"]))
            complete_cb(
                {
                    "state": "succeeded",
                    "ended": params["now"] + step["estimated_duration_s"],
                    "result": result,
                }
            )
        except Exception:
            self.update_status(self.device_name, CommonStatus.error)
            raise

    @staticmethod
    def _data_snapshot(data):
        """
        通过 JSON 序列化检查并复制调试数据。
        Args:
            data (dict): 待验证的参数、输入数据或动作结果。
        Returns:
            dict: 可持久化且与原始输入分离的 JSON 对象。
        """
        if not isinstance(data, dict):
            raise ValueError("Simulation data must be a JSON object")
        try:
            serialized = encode(data)
            serialized.encode("utf-8")
            return json.loads(serialized)
        except (
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
            UnicodeError,
        ) as exc:
            raise ValueError("Simulation data must be finite, UTF-8 JSON") from exc

    def simulate_task(self, params):
        """
        同步调用设备动作获取模拟凭据，不写入命令账本或推进虚拟时间。
        Args:
            params (dict): 含命令标识、设备名称、步骤、虚拟时间和可选输入数据的任务。
        Returns:
            dict: 包含预计结束时间、执行状态和动作结果的独立副本。
        """
        completions = []
        self.do_task(params, completions.append)
        if len(completions) != 1:
            raise RuntimeError("Direct simulation requires one synchronous completion")
        return copy.deepcopy(completions[0])

    def get_simulation_data(self, command_id=None):
        """
        复制最近的模拟调试记录，按命令查询时优先取最新一条。
        Args:
            command_id (str 或 None): 要查找的命令标识，省略时查询全部记录，默认为 None。
        Returns:
            list、dict 或 None: 全部记录（最多 100 条）、指定命令的最新记录或未命中时的 None。
        """
        if command_id is None:
            return copy.deepcopy(list(self._simulation_data))
        return next(
            (
                copy.deepcopy(row)
                for row in reversed(self._simulation_data)
                if row["command_id"] == command_id
            ),
            None,
        )

    def clear_simulation_data(self):
        """
        仅清空当前设备内存中的调试记录，保留持久化执行账本。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        self._simulation_data.clear()

    def pause_task(self, device_name) -> bool:
        """
        核对设备名称并报告模拟驱动的暂停能力。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            bool: 固定返回 False，表示不支持暂停动作。
        """
        self._check_name(device_name)
        return False

    def stop_task(self, device_name) -> bool:
        """
        核对设备名称并报告模拟驱动的停止能力。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            bool: 固定返回 False，表示不支持停止动作。
        """
        self._check_name(device_name)
        return False

    def continue_task(self, device_name) -> bool:
        """
        核对设备名称并报告模拟驱动的继续执行能力。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            bool: 固定返回 False，表示不支持继续已暂停的动作。
        """
        self._check_name(device_name)
        return False

    def sync_data(self, device_name):
        """
        读取设备状态、观察者通知错误和最新模拟记录。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            dict: 包含设备名称、状态和最近一次模拟数据副本的快照。
        """
        self._check_name(device_name)
        return {
            "device_name": self.device_name,
            "status": self.status.value,
            "notification_error": self._notification_error,
            "simulation": (
                copy.deepcopy(self._simulation_data[-1])
                if self._simulation_data
                else None
            ),
        }

    def reset_alarm(self, device_name):
        """
        核对设备名称并报告模拟驱动的报警复位能力。
        Args:
            device_name (str): 必须与当前实例匹配的设备标识。
        Returns:
            bool: 固定返回 False，表示不支持报警复位。
        """
        self._check_name(device_name)
        return False

    def close(self):
        """
        关闭设备实例，重复调用时保持关闭状态。
        Args:
            无。
        Returns:
            None: 无返回值。
        """
        if not self._closed:
            self._closed = True
            self.update_status(self.device_name, CommonStatus.offline)
