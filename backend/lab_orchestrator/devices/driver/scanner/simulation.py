"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class ScannerSimulation:
    def simulate_scan(self, params):
        """
        优先读取输入条码，缺省时使用步骤中的预期条码。
        Args:
            params (dict): 含动作参数 step.parameters 和输入数据 input_data 的模拟任务。
        Returns:
            dict: 条码及写入 barcode 字段的输出数据。
        """
        barcode = params["input_data"].get(
            "barcode", params["step"]["parameters"]["expected_barcode"]
        )
        return {
            "barcode": barcode,
            "data": {**params["input_data"], "barcode": barcode},
        }
