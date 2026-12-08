import requests

from central_api import CentralAPI


EXPECTED_GROUPS = [
    "CX-ACCESS-NONPROD",
    "CX-ACCESS-PROD"
]


def main():
    print("Connecting to Aruba Central...")

    try:
        central = CentralAPI()

        groups = central.get_groups()

        print("Authentication successful.")
        print("Group retrieval successful.")

        print("\nAvailable groups:")
        print(groups)

        print("\nChecking template group configuration...")

        result = central.get_template_group_modes(
            EXPECTED_GROUPS
        )
        import json

        print("\nTemplate Group API Response:")
        print(json.dumps(result, indent=4))

        returned_groups = {
            item["group"]: item
            for item in result.get("data", [])
        }

        failed = False

        for group in EXPECTED_GROUPS:
            info = returned_groups.get(group)

            if info is None:
                print(f"[FAIL] {group}: Group not found")
                failed = True
                continue

            wired_template = info.get(
                "template_details", {}
            ).get("Wired")

            if wired_template is True:
                print(
                    f"[PASS] {group}: "
                    "Wired template mode enabled"
                )
            else:
                print(
                    f"[FAIL] {group}: "
                    "Wired template mode not enabled"
                )
                failed = True

        if failed:
            raise SystemExit(1)

        print("\nAll connectivity checks passed.")

    except requests.exceptions.HTTPError as error:
        print(f"API HTTP error: {error}")
        raise SystemExit(1)

    except requests.exceptions.RequestException as error:
        print(f"Connection error: {error}")
        raise SystemExit(1)

    except (ValueError, KeyError, TypeError) as error:
        print(f"Configuration or response error: {error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()