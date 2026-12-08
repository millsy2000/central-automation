import os
import requests

from dotenv import load_dotenv


class CentralAPI:
    def __init__(self):
        load_dotenv()

        self.base_url = os.getenv(
            "CENTRAL_BASE_URL", ""
        ).rstrip("/")

        self.access_token = os.getenv(
            "CENTRAL_ACCESS_TOKEN"
        )

        if not self.base_url.startswith("https://"):
            raise ValueError(
                "CENTRAL_BASE_URL must be a valid HTTPS URL"
            )

        if not self.access_token:
            raise ValueError(
                "CENTRAL_ACCESS_TOKEN is not configured"
            )

        self.session = requests.Session()

        self.session.headers.update({
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json"
        })

#    def get(self, endpoint, params=None):
#        if not endpoint.startswith("/") or endpoint.startswith("//"):
#            raise ValueError("Endpoint must be an absolute API path")
#
#        url = f"{self.base_url}{endpoint}"
#
#        response = self.session.get(
#            url,
#            params=params,
#            timeout=30
#        )
#
#        response.raise_for_status()
#
#        return response.json()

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
            params={"groups": ",".join(groups)}
        )
    def get(self, endpoint, params=None):
     if not endpoint.startswith("/") or endpoint.startswith("//"):
         raise ValueError("Endpoint must be an absolute API path")
 
     url = f"{self.base_url}{endpoint}"
 
     response = self.session.get(
         url,
         params=params,
         timeout=30
     )
 
     print(f"\nRequest URL: {response.url}")
     print(f"HTTP Status: {response.status_code}")
     print(f"Content-Type: {response.headers.get('Content-Type')}")
 
     if not response.ok:
         print("\nAPI Error Response:")
         print(response.text[:2000])
 
     response.raise_for_status()
 
     return response.json()