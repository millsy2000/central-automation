from central_api import CentralAPI
import json

central = CentralAPI()

group = input("Enter group: ").strip()

result = central.get_audit_trail(group)

print(json.dumps(result, indent=4))