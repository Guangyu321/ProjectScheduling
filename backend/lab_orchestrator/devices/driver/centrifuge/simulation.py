"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class CentrifugeSimulation:
    def simulate_centrifuge(self, params):
        settings = params["step"]["parameters"]
        return {
            "operation": "centrifuge",
            "parameters": settings,
            "data": {
                **params["input_data"],
                "centrifuge_method": settings["method_id"],
            },
        }
