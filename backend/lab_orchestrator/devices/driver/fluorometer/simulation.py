"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class FluorometerSimulation:
    def simulate_measure(self, params):
        """
        读取输入中的 simulated_value 模拟荧光检测，缺省读数为 100.0。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 以 SIM_AU 为单位的读数、方法标识及含 measurement 的输出数据。
        """
        measurement = {
            "value": params["input_data"].get("simulated_value", 100.0),
            "unit": "SIM_AU",
            "method_id": params["step"]["parameters"]["method_id"],
        }
        return {
            **measurement,
            "data": {**params["input_data"], "measurement": measurement},
        }
