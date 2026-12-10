from central_api import CentralAPI
import json

central = CentralAPI()

serial = input("Enter switch serial: ").strip()

result = central.get_switch_status(serial)

print(json.dumps(result, indent=4))