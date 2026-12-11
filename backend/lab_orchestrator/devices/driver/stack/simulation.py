"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class StackSimulation:
    def simulate_present(self, params):
        return {
            "operation": "present",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "presented": True},
        }
