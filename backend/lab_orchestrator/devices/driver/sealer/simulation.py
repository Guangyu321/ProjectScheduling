"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class SealerSimulation:
    def simulate_seal(self, params):
        return {
            "operation": "seal",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "sealed": True},
        }
