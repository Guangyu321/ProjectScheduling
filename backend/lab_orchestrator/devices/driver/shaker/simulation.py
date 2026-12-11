"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class ShakerSimulation:
    def simulate_shake(self, params):
        settings = params["step"]["parameters"]
        return {
            "operation": "shake",
            "parameters": settings,
            "data": {**params["input_data"], "shake_method": settings["method_id"]},
        }
