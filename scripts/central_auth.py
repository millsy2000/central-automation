import os
import requests


class CentralAuth:

    def __init__(self):

        self.base_url = os.getenv(
            "CENTRAL_BASE_URL", ""
        ).rstrip("/")

        self.client_id = os.getenv("CENTRAL_CLIENT_ID")
        self.client_secret = os.getenv("CENTRAL_CLIENT_SECRET")
        self.access_token = os.getenv("CENTRAL_ACCESS_TOKEN")
        self.refresh_token = os.getenv("CENTRAL_REFRESH_TOKEN")

        if not self.base_url.startswith("https://"):
            raise ValueError(
                "CENTRAL_BASE_URL must use HTTPS"
            )

        required = {
            "CENTRAL_CLIENT_ID": self.client_id,
            "CENTRAL_CLIENT_SECRET": self.client_secret,
            "CENTRAL_REFRESH_TOKEN": self.refresh_token
        }

        for name, value in required.items():
            if not value:
                raise ValueError(
                    f"Missing environment variable: {name}"
                )

    def get_headers(self):

        if not self.access_token:
            raise ValueError(
                "No access token available"
            )

        return {
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json"
        }

    def refresh(self):

        print("Refreshing Aruba Central OAuth token...")

        endpoint = f"{self.base_url}/oauth2/token"

        params = {
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token
        }

        try:
            response = requests.post(
                endpoint,
                params=params,
                headers={
                    "Accept": "application/json"
                },
                timeout=30
            )

        except requests.exceptions.RequestException:
            raise RuntimeError(
                "OAuth refresh connection failed"
            ) from None

        if not response.ok:

            error_code = "unknown"
            error_description = "No details provided"

            try:
                error_data = response.json()

                if isinstance(error_data, dict):
                    error_code = error_data.get(
                        "error", "unknown"
                    )

                    error_description = error_data.get(
                        "error_description",
                        error_data.get(
                            "detail", "No details provided"
                        )
                    )

            except ValueError:
                pass

            # Do not expose raw requests exceptions:
            # they may contain credential-bearing URLs.
            raise RuntimeError(
                f"OAuth refresh failed "
                f"(HTTP {response.status_code}): "
                f"{error_code} - {error_description}"
            )

        try:
            token_data = response.json()

        except ValueError:
            raise RuntimeError(
                "OAuth refresh returned invalid JSON"
            ) from None

        new_access_token = token_data.get("access_token")
        new_refresh_token = token_data.get("refresh_token")

        if not new_access_token or not new_refresh_token:
            raise RuntimeError(
                "OAuth response missing required tokens"
            )

        self.access_token = new_access_token
        self.refresh_token = new_refresh_token

        print("OAuth token refresh successful.")