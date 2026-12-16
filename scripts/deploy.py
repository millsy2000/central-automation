import argparse
import sys
from pathlib import Path
import os

import yaml

from central_api import CentralAPI


BASE_DIR = Path(__file__).resolve().parent.parent


def load_yaml(path):

    with open(path, "r", encoding="utf-8") as file:
        return yaml.safe_load(file)


def deploy_template(central, inventory, apply):

    group = inventory["central"]["group"]
    template = inventory["template"]

    template_name = template["name"]

    template_path = (
        BASE_DIR / "templates" / f"{template_name}.arubatemplate"
    )

    if not template_path.exists():
        raise FileNotFoundError(template_path)

    content = template_path.read_text(
        encoding="utf-8"
    )

    print(f"Group: {group}")
    print(f"Template: {template_name}")
    print(f"Size: {len(content)} characters")

    if not apply:
        print("[DRY RUN] Template deployment skipped.")
        return

    result = central.update_template(
        group=group,
        template_name=template_name,
        template_content=content,
        device_type=template.get("device_type", "CX"),
        version=template.get("version", "ALL"),
        model=template.get("model", "ALL")
    )

    print(f"Template API result: {result}")


def deploy_variables(
    central,
    inventory,
    environment,
    apply,
    target_serials=None
):

    variables_path = (
        BASE_DIR
        / "environments"
        / environment
        / "variables.yml"
    )

    data = load_yaml(variables_path)

    devices = data.get("devices", {})

    if not isinstance(devices, dict) or not devices:
        raise ValueError("No device variables defined")

    allowed_serials = {
        device["serial"]
        for device in inventory.get("devices", [])
    }

    # Validate all devices in variables.yml
    unknown_devices = set(devices) - allowed_serials

    if unknown_devices:
        raise ValueError(
            f"Devices outside inventory: {sorted(unknown_devices)}"
        )

    # Determine deployment targets
    if target_serials is None:
        selected_serials = list(devices)
    else:
        if len(target_serials) != len(set(target_serials)):
            raise ValueError("Duplicate serial numbers supplied")

        missing = set(target_serials) - set(devices)

        if missing:
            raise ValueError(
                f"Devices missing from variables.yml: {sorted(missing)}"
            )

        selected_serials = target_serials

    # Validate the complete selection before any API updates
    for serial in selected_serials:

        device_data = devices[serial]

        if not isinstance(device_data, dict):
            raise ValueError(
                f"Invalid variable entry for {serial}"
            )

        variables = device_data.get("variables")

        if not isinstance(variables, dict) or not variables:
            raise ValueError(
                f"Missing or empty variables for {serial}"
            )

    print(
        f"Deploying variables to {len(selected_serials)} device(s)"
    )

    # Execute deployment
    for serial in selected_serials:

        variables = devices[serial]["variables"]

        print(f"\nDevice: {serial}")
        print(f"Variables: {list(variables.keys())}")

        if not apply:
            print("[DRY RUN] Variable update skipped.")
            continue

        result = central.update_device_variables(
            serial,
            variables
        )

        print(f"Variable API result: {result}")


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--environment",
        choices=["nonprod", "prod"],
        required=True
    )

    parser.add_argument(
        "--operation",
        choices=["template", "variables"],
        required=True
    )

    parser.add_argument(
        "--apply",
        action="store_true"
    )

    parser.add_argument(
        "--serial",
        nargs="+",
        default=None,
        help="Optional list of device serial numbers"
    )

    args = parser.parse_args()

    # Initial deployment safeguard
    if args.environment == "prod" and args.apply:
        if os.getenv("CENTRAL_PROD_APPROVED") != "true":
            raise RuntimeError(
                "Production deployment is not authorised"
            )

    if args.serial is not None and args.operation != "variables":
        parser.error(
            "--serial is only supported for variable deployments"
        )

    inventory_path = (
        BASE_DIR
        / "environments"
        / args.environment
        / "inventory.yml"
    )

    inventory = load_yaml(inventory_path)

    expected_groups = {
        "nonprod": "CX-ACCESS-NONPROD",
        "prod": "CX-ACCESS-PROD"
    }

    expected_group = expected_groups[args.environment]

    if inventory["central"]["group"] != expected_group:
        raise ValueError(
            "Environment-to-group mapping mismatch"
        )

    central = CentralAPI()

    if args.operation == "template":

        deploy_template(
            central,
            inventory,
            args.apply
        )

    elif args.operation == "variables":

        deploy_variables(
            central,
            inventory,
            args.environment,
            args.apply,
            target_serials=args.serial
        )


if __name__ == "__main__":

    try:
        main()

    except Exception as error:
        print(f"[ERROR] {error}")
        sys.exit(1)