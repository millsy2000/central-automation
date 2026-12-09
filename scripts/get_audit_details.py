from central_api import CentralAPI
import json

central = CentralAPI()

id = input("Enter ID: ").strip()

result = central.get_audit_details(id)

print(json.dumps(result, indent=4))