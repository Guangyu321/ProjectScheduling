"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class PeelerSimulation:
    def simulate_peel(self, params):
        """
        模拟撕膜并更新样品板的密封标记。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 撕膜操作、步骤参数和 sealed 为 False 的输出数据。
        """
        return {
            "operation": "peel",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "sealed": False},
        }
