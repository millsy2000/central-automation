import sys
from pathlib import Path

import yaml


BASE_DIR = Path(__file__).resolve().parent.parent

ENVIRONMENTS = {
    "nonprod": "CX-ACCESS-NONPROD",
    "prod": "CX-ACCESS-PROD"
}


def validate_environment(environment, expected_group):

    print(f"\nValidating {environment}...")

    env_path = BASE_DIR / "environments" / environment

    inventory_path = env_path / "inventory.yml"
    variables_path = env_path / "variables.yml"

    with open(inventory_path, encoding="utf-8") as f:
        inventory = yaml.safe_load(f)

    if inventory["environment"] != environment:
        raise ValueError("Environment mismatch")

    if inventory["central"]["group"] != expected_group:
        raise ValueError("Central group mismatch")

    template_name = inventory["template"]["name"]

    template_path = (
        BASE_DIR / "templates" / f"{template_name}.arubatemplate"
    )

    if not template_path.is_file():
        raise FileNotFoundError(template_path)

    content = template_path.read_text(encoding="utf-8")

    if not content.strip():
        raise ValueError("Template is empty")

    if variables_path.exists():

        with open(variables_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        configured_devices = data.get("devices", {})

        allowed_serials = {
            device["serial"]
            for device in inventory.get("devices", [])
        }

        for serial, device_data in configured_devices.items():

            if serial not in allowed_serials:
                raise ValueError(
                    f"Unknown device serial: {serial}"
                )

            variables = device_data.get("variables")

            if not isinstance(variables, dict):
                raise ValueError(
                    f"Invalid variables for {serial}"
                )

    print(f"[PASS] {environment}")


def main():

    try:

        for environment, group in ENVIRONMENTS.items():
            validate_environment(environment, group)

        print("\nAll validation checks passed.")

    except Exception as error:

        print(f"[FAIL] {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
