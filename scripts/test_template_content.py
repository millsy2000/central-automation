from central_api import CentralAPI


def main():

    group = input(
        "Enter Central group name: "
    ).strip()

    template = input(
        "Enter template name: "
    ).strip()

    if not group or not template:
        raise ValueError(
            "Group and template name are required"
        )

    central = CentralAPI()

    result = central.get_template(
        group,
        template
    )

    print("\nTemplate response:")

    if isinstance(result, bytes):
        print(
            f"Received {len(result)} bytes "
            "of template data."
        )

    elif isinstance(result, str):
        print(result)

    else:
        print(result)


if __name__ == "__main__":
    main()