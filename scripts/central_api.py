import requests

from central_auth import CentralAuth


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

        # Attempt token refresh once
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

        try:
            return response.json()

        except ValueError:
            raise RuntimeError(
                "Central API returned invalid JSON"
            )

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