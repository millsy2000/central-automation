from central_api import CentralAPI


def main():

    print("Initialising Aruba Central API client...")

    central = CentralAPI()

    print("Testing OAuth token refresh...")

    central.refresh_access_token()

    print("Testing API connectivity with new token...")

    groups = central.get_groups()

    print("API connectivity successful.")

    print("\nAvailable groups:")

    for group in groups.get("data", []):
        print(group)


if __name__ == "__main__":
    main()
