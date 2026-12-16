"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class FridgeSimulation:
    def simulate_store(self, params):
        """
        模拟冷藏入库，将输入数据的存放标记设为真。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 入库操作、步骤参数和 stored 为 True 的输出数据。
        """
        return {
            "operation": "store",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "stored": True},
        }

    def simulate_retrieve(self, params):
        """
        模拟冷藏出库，将输入数据的存放标记设为假。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 出库操作、步骤参数和 stored 为 False 的输出数据。
        """
        return {
            "operation": "retrieve",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "stored": False},
        }
