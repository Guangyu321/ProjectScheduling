"""Device-local simulated input/output; no scheduler or database dependencies.

Edit simulate_* here to model this device's data. input_data is an isolated
JSON object; result['data'] is the payload available to the next debug step.
"""


class ScannerSimulation:
    def simulate_scan(self, params):
        barcode = params["input_data"].get(
            "barcode", params["step"]["parameters"]["expected_barcode"]
        )
        return {
            "barcode": barcode,
            "data": {**params["input_data"], "barcode": barcode},
        }
