import json

from central_api import CentralAPI


GROUPS = [
    "CX-ACCESS-NONPROD",
    "CX-ACCESS-PROD"
]


def main():

    central = CentralAPI()

    for group in GROUPS:

        print(f"\n{'=' * 60}")
        print(f"Group: {group}")
        print(f"{'=' * 60}")

        try:
            templates = central.get_templates(group)

            print("\nTemplates:")

            if isinstance(templates, dict):
                print(json.dumps(templates, indent=4))

            elif isinstance(templates, str):
                print(templates)

            else:
                print(templates)

        except Exception as error:
            print(f"[FAIL] {group}: {error}")


if __name__ == "__main__":
    main()