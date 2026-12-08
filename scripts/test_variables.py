import json

from central_api import CentralAPI


def main():

    serial = input(
        "Enter Aruba CX device serial number: "
    ).strip()

    if not serial:
        raise ValueError(
            "Device serial number cannot be empty"
        )

    central = CentralAPI()

    print(f"\nRetrieving variables for {serial}...")

    variables = central.get_device_variables(serial)

    if isinstance(variables, dict):
        print(json.dumps(variables, indent=4))

    elif isinstance(variables, str):
        print(variables)

    else:
        print(variables)


if __name__ == "__main__":
    main()