"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class RobotSimulation:
    def simulate_transport(self, params):
        """
        模拟机械臂转运并同步输出数据中的当前位置。
        Args:
            params (dict): 含 step.target 目标板位和 input_data 输入数据的任务。
        Returns:
            dict: confirmed_location 和更新了 location 的输出数据。
        """
        target = params["step"]["target"]
        return {
            "confirmed_location": target,
            "data": {**params["input_data"], "location": target},
        }
