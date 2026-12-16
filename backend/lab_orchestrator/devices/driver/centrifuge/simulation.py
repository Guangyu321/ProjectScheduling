"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class CentrifugeSimulation:
    def simulate_centrifuge(self, params):
        """
        按步骤指定的方法模拟离心。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 包含操作名、参数和新增 centrifuge_method 的输出数据。
        """
        settings = params["step"]["parameters"]
        return {
            "operation": "centrifuge",
            "parameters": settings,
            "data": {
                **params["input_data"],
                "centrifuge_method": settings["method_id"],
            },
        }
