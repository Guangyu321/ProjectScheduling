"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class FluorometerSimulation:
    def simulate_measure(self, params):
        measurement = {
            "value": params["input_data"].get("simulated_value", 100.0),
            "unit": "SIM_AU",
            "method_id": params["step"]["parameters"]["method_id"],
        }
        return {
            **measurement,
            "data": {**params["input_data"], "measurement": measurement},
        }
