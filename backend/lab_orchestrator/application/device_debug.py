"""Examples that run on a fresh software simulator for one configured device."""

from contextlib import closing
from uuid import uuid4

from ..devices.driver.registry import create_device

# Display name and optional editable method preset, keyed by capability.
DEMOS = {
    "plate.transport": ("模拟转运", ""),
    "liquid.transfer": ("模拟移液", "TRANSFER-DEMO"),
    "plate.seal": ("模拟封膜", ""),
    "plate.peel": ("模拟撕膜", ""),
    "plate.shake": ("模拟振荡", "SHAKE-DEMO"),
    "storage.store": ("模拟存入", ""),
    "storage.retrieve": ("模拟取出", ""),
    "stack.present": ("模拟供板", ""),
    "fluorescence.measure": ("模拟荧光读数", "READ-DEMO"),
    "plate.centrifuge": ("模拟离心", "SPIN-DEMO"),
    "identity.scan": ("模拟扫码", ""),
}


def debug_options(device, transport):
    """
    根据设备能力和可达板位生成单机调试选项。
    Args:
        device (dict): 目标设备配置。
        transport (dict): 机械臂及其可达板位的配置。
    Returns:
        list: 可模拟的动作及其参数约束，无可用动作时为空列表。
    """
    if device["driver"] != "simulated":
        return []

    targets = (
        transport["reachable_locations"]
        if device["id"] == transport["robot_id"]
        else []
    )
    custom_actions = {
        action["id"]: action["name"] for action in device.get("custom_actions", [])
    }
    demos = []
    for capability in device["capabilities"]:
        input_data = {"sample_id": "DEMO-001"}
        parameter = None
        if capability in DEMOS:
            label, method = DEMOS[capability]
            if method:
                parameter = {"key": "method_id", "label": "方法编号", "default": method}
            if capability == "plate.transport":
                if not targets:
                    continue
                parameter = {
                    "key": "target",
                    "label": "目标板位",
                    "default": targets[0],
                    "choices": targets,
                }
            if capability == "identity.scan":
                parameter = {
                    "key": "expected_barcode",
                    "label": "模拟条码",
                    "default": "DEMO-001",
                }
            if capability == "fluorescence.measure":
                input_data["simulated_value"] = 100.0
        elif capability in custom_actions:
            label = custom_actions[capability]
            parameter = {
                "key": "method_id",
                "label": "方法编号",
                "default": "CUSTOM-DEMO",
            }
        else:
            continue
        demos.append(
            {
                "capability": capability,
                "label": label,
                "parameter": parameter,
                "input_data": input_data,
            }
        )
    return demos


def run_device_demo(device, transport, capability, parameter_value, input_data):
    """
    在独立模拟设备上运行一次调试动作并关闭设备。
    Args:
        device (dict): 目标设备配置。
        transport (dict): 机械臂及其可达板位的配置。
        capability (str): 要调试的设备能力标识。
        parameter_value (str 或 None): 动作所需的条码、方法或目标板位，无参数时可为空。
        input_data (dict): 传给本次模拟的 JSON 输入对象。
    Returns:
        dict: 含输入、参数、输出及虚拟起止时间的模拟记录。
    """
    demo = next(
        (
            item
            for item in debug_options(device, transport)
            if item["capability"] == capability
        ),
        None,
    )
    if demo is None:
        raise ValueError("这台设备没有对应的模拟动作")
    if not isinstance(input_data, dict):
        raise ValueError("输入数据必须是 JSON 对象")

    step = {
        "id": "debug-step",
        "device_id": device["id"],
        "plate_id": "debug-plate",
        "kind": "process",
        "capability": capability,
        "estimated_duration_s": 1,
        "parameters": {},
    }
    parameter = demo["parameter"]
    if parameter is not None:
        value = parameter_value.strip() if isinstance(parameter_value, str) else ""
        if not value or len(value) > 160:
            raise ValueError(f"请填写有效的{parameter['label']}（最多 160 字符）")
        if parameter["key"] == "target":
            if value not in parameter["choices"]:
                raise ValueError("所选目标板位不可达")
            step["kind"] = "transport"
            step["target"] = value
        step["parameters"][parameter["key"]] = value

    with closing(create_device(device)) as simulator:
        simulator.init_driver(device["id"])
        evidence = simulator.simulate_task(
            {
                "command_id": f"debug-{uuid4().hex}",
                "device_name": device["id"],
                "now": 0,
                "input_data": input_data,
                "step": step,
            }
        )
    return evidence["result"]["simulation"]
