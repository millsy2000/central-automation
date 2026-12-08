from central_api import CentralAPI


def main():

    central = CentralAPI()

    print("Simulating expired access token...")

    # Modify only the in-memory token
    central.auth.access_token = "invalid-test-token"

    print("Requesting Central groups...")

    groups = central.get_groups()

    print("\nAutomatic refresh successful.")

    print(
        f"Groups retrieved: {groups.get('total')}"
    )


if __name__ == "__main__":
    main()