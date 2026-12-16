"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class StackSimulation:
    def simulate_present(self, params):
        """
        模拟堆栈供板并更新输出标记。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 供板操作、步骤参数和 presented 为 True 的输出数据。
        """
        return {
            "operation": "present",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "presented": True},
        }
