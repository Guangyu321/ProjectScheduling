"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class LiquidHandlerSimulation:
    def simulate_transfer(self, params):
        """
        按步骤指定的方法模拟移液。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 移液操作、参数及含 liquid_transfer 方法信息的输出数据。
        """
        settings = params["step"]["parameters"]
        return {
            "operation": "transfer",
            "parameters": settings,
            "data": {
                **params["input_data"],
                "liquid_transfer": {"method_id": settings["method_id"]},
            },
        }
