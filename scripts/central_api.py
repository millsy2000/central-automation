import requests

from central_auth import CentralAuth
from urllib.parse import quote


class CentralAPI:

    def __init__(self):

        self.auth = CentralAuth()

        self.base_url = self.auth.base_url

        self.session = requests.Session()

    def get(self, endpoint, params=None):
    
        if not endpoint.startswith("/") or endpoint.startswith("//"):
            raise ValueError(
                "Endpoint must be an absolute API path"
            )
    
        url = f"{self.base_url}{endpoint}"
    
        response = self.session.get(
            url,
            headers=self.auth.get_headers(),
            params=params,
            timeout=30
        )
    
        if response.status_code == 401:
    
            print(
                "Access token rejected. "
                "Attempting OAuth refresh..."
            )
    
            self.auth.refresh()
    
            response = self.session.get(
                url,
                headers=self.auth.get_headers(),
                params=params,
                timeout=30
            )
    
        if not response.ok:
            raise RuntimeError(
                f"Central API request failed "
                f"(HTTP {response.status_code}) "
                f"for endpoint {endpoint}"
            )
    
        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()
    
        if "json" in content_type:
            try:
                return response.json()
            except ValueError:
                raise RuntimeError(
                    "Central API returned invalid JSON"
                ) from None
    
        if "multipart/" in content_type:
            return response.content
    
        if content_type.startswith("text/"):
            return response.text
    
        return response.content

    def get_groups(self):

        return self.get(
            "/configuration/v2/groups",
            params={
                "limit": 100,
                "offset": 0
            }
        )

    def get_template_group_modes(self, groups):

        return self.get(
            "/configuration/v2/groups/template_info",
            params={
                "groups": ",".join(groups)
            }
        )

    def get_templates(self, group):
        """
        Retrieve all templates belonging to a Central group.
        """
    
        group = quote(group, safe="")
    
        return self.get(
            f"/configuration/v1/groups/{group}/templates?limit=20&offset=0",

        )
    
    
    def get_template(self, group, name):
        """
        Retrieve the configuration text of a specific template.
        """
    
        group = quote(group, safe="")
        name = quote(name, safe="")
    
        return self.get(
            f"/configuration/v1/groups/{group}/templates/{name}"
        )

    def get_device_variables(self, serial):
        """
        Retrieve template variables for an individual device.
        """
    
        serial = quote(serial, safe="")
    
        return self.get(
            f"/configuration/v1/devices/{serial}/template_variables"
        )

    def patch(self, endpoint, params=None, json_data=None, files=None):
    
        if not endpoint.startswith("/") or endpoint.startswith("//"):
            raise ValueError("Invalid API endpoint")
    
        url = f"{self.base_url}{endpoint}"
    
        def send_request():
            return self.session.patch(
                url,
                headers=self.auth.get_headers(),
                params=params,
                json=json_data,
                files=files,
                timeout=60
            )
    
        response = send_request()
    
        if response.status_code == 401:
    
            print("Access token rejected. Refreshing...")
    
            self.auth.refresh()
    
            response = send_request()
    
        if response.status_code == 304:
            return {"status": "not_modified"}
    
        if not response.ok:
            raise RuntimeError(
                f"Central PATCH failed "
                f"(HTTP {response.status_code}) "
                f"for {endpoint}: "
                f"{response.text[:500]}"
            )
    
        if not response.content:
            return {"status": "success"}
    
        try:
            return response.json()
        except ValueError:
            return {"status": "success"}

    def update_template(
        self,
        group,
        template_name,
        template_content,
        device_type="CX",
        version="ALL",
        model="ALL"
    ):
    
        group = quote(group, safe="")
    
        endpoint = (
            f"/configuration/v1/groups/{group}/templates"
        )
    
        params = {
            "name": template_name,
            "device_type": device_type,
            "version": version,
            "model": model
        }
    
        files = {
            "template": (
                f"{template_name}.txt",
                template_content.encode("utf-8"),
                "text/plain"
            )
        }
    
        return self.patch(
            endpoint,
            params=params,
            files=files
        )

    def update_device_variables(self, serial, variables):
    
        if not isinstance(variables, dict) or not variables:
            raise ValueError(
                "Device variables must be a non-empty dictionary"
            )
    
        serial = quote(serial, safe="")
    
        endpoint = (
            f"/configuration/v1/devices/"
            f"{serial}/template_variables"
        )
    
        payload = {
            "variables": variables
        }
    
        return self.patch(
            endpoint,
            json_data=payload
        )

    def get_switch_status(self, serial):
    
        from urllib.parse import quote
    
        serial = quote(serial, safe="")
    
        return self.get(
            f"/monitoring/v1/switches/{serial}"
        )
    
    def get_audit_trail(self, group, limit=100, offset=0):
    
        return self.get(
            "/auditlogs/v1/events",
            params={
                "limit": limit,
                "offset": offset,
                "group_name": group
            }
        )
    
    def get_audit_details(self, event_id):
    
        from urllib.parse import quote
    
        event_id = quote(event_id, safe="")
    
        return self.get(
            f"/auditlogs/v1/event_details/{event_id}"
        )

    def get_device_configuration_details(self, serial, details=False):
        """
        Retrieve configuration details for a device
        managed by an Aruba Central template group.
    
        details=False: Configuration summary only.
        details=True: Include running configuration,
                      Central-side configuration and errors.
        """
    
        from urllib.parse import quote
    
        serial = quote(serial, safe="")
    
        return self.get(
            f"/configuration/v1/devices/{serial}/config_details?details={details}",
            params={
                "details": str(details).lower()
            }
        )