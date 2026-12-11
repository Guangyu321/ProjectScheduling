"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class LiquidHandlerSimulation:
    def simulate_transfer(self, params):
        settings = params["step"]["parameters"]
        return {
            "operation": "transfer",
            "parameters": settings,
            "data": {
                **params["input_data"],
                "liquid_transfer": {"method_id": settings["method_id"]},
            },
        }
