"""Isolated scanner -> liquid handler -> reader simulation data-flow example.

This exercises the real device-local simulation methods, without starting the
API, dispatching a batch, or contacting hardware.
"""

from contextlib import ExitStack
import copy
import json
from pathlib import Path

from ..devices.driver.registry import create_device


def run_dataflow_debug(input_data=None):
    """
    将扫码、移液和荧光检测的模拟输出依次传给下一台设备。
    Args:
        input_data (dict 或 None): 首台设备的输入，缺省时使用示例样品和读数，默认为 None。
    Returns:
        dict: 初始输入、最终输出和各设备的调试记录。
    """
    data = copy.deepcopy(
        input_data
        if input_data is not None
        else {"sample_id": "sample_01", "simulated_value": 250.0}
    )
    original = copy.deepcopy(data)
    stages = [
        ("scanner", "scanner_1", "identity.scan", {"expected_barcode": "SAMPLE-001"}),
        (
            "liquid_handler",
            "liquid_handler_1",
            "liquid.transfer",
            {"method_id": "TRANSFER-DEMO"},
        ),
        ("fluorometer", "reader_1", "fluorescence.measure", {"method_id": "READ-DEMO"}),
    ]
    traces = []
    now = 0.0
    with ExitStack() as resources:
        for index, (kind, name, capability, settings) in enumerate(stages, 1):
            device = create_device(
                {"id": name, "kind": kind, "capabilities": [capability]}
            )
            resources.callback(device.close)
            if device.init_driver(name) is not True:
                raise RuntimeError(f"Device initialization failed: {name}")
            command_id = f"debug-{index}"
            evidence = device.simulate_task(
                {
                    "command_id": command_id,
                    "device_name": name,
                    "now": now,
                    "input_data": data,
                    "step": {
                        "id": f"step-{index}",
                        "device_id": name,
                        "plate_id": "plate_01",
                        "kind": "process",
                        "capability": capability,
                        "estimated_duration_s": 1,
                        "parameters": settings,
                    },
                }
            )
            traces.append(device.get_simulation_data(command_id))
            data = evidence["result"]["data"]
            now = evidence["ended"]
    return {
        "mode": "device-dataflow-debug",
        "input_data": original,
        "output_data": data,
        "traces": traces,
    }


def main():
    """
    运行三台模拟设备的数据传递示例并打印调试结果。
    Args:
        无。
    Returns:
        None: 无返回值。
    """
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Input JSON object (optional)")
    parser.add_argument(
        "--output", type=Path, help="Save the input/output trace as JSON"
    )
    args = parser.parse_args()
    input_data = (
        json.loads(args.input.read_text(encoding="utf-8")) if args.input else None
    )
    report = run_dataflow_debug(input_data)
    body = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body, encoding="utf-8")
    print(body)


if __name__ == "__main__":
    main()
