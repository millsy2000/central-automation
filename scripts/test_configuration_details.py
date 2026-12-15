from central_api import CentralAPI


def main():

    central = CentralAPI()

    serial = "VN68M1100Z"

    print("Retrieving configuration summary...")

    result = central.get_device_configuration_details(
        serial,
        details=True
    )

    print(f"Response type: {type(result).__name__}")

    if isinstance(result, bytes):
        print(f"Response size: {len(result)} bytes")
    else:
        print(result)


if __name__ == "__main__":
    main()