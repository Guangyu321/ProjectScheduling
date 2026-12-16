"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class ShakerSimulation:
    def simulate_shake(self, params):
        """
        按步骤指定的方法模拟振荡。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 振荡操作、参数及含 shake_method 的输出数据。
        """
        settings = params["step"]["parameters"]
        return {
            "operation": "shake",
            "parameters": settings,
            "data": {**params["input_data"], "shake_method": settings["method_id"]},
        }
