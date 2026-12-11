"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class FridgeSimulation:
    def simulate_store(self, params):
        return {
            "operation": "store",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "stored": True},
        }

    def simulate_retrieve(self, params):
        return {
            "operation": "retrieve",
            "parameters": params["step"]["parameters"],
            "data": {**params["input_data"], "stored": False},
        }
