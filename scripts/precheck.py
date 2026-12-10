"""Read-only pre-deployment connectivity and configuration-health baseline.

Run just before deploy.py. The baseline contains only non-secret metadata.
Requires central_api.py and network_checks.py in the same scripts directory.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import yaml
from central_api import CentralAPI
from network_checks import check_device_connectivity, get_configuration_health, SUCCESS

ROOT = Path(__file__).resolve().parent.parent
GROUPS = {"nonprod": "CX-ACCESS-NONPROD", "prod": "CX-ACCESS-PROD"}


def read_yaml(path):
    if not path.is_file():
        raise ValueError(f"Required file missing: {path}")
    with path.open(encoding="utf-8") as stream:
        return yaml.safe_load(stream) or {}


def select_devices(environment, operation):
    env_dir = ROOT / "environments" / environment
    inventory = read_yaml(env_dir / "inventory.yml")
    group = inventory.get("central", {}).get("group")
    if inventory.get("environment") != environment or group != GROUPS[environment]:
        raise ValueError("Environment/group mapping mismatch")
    items = inventory.get("devices", [])
    if not isinstance(items, list):
        raise ValueError("Inventory devices must be a list")
    serials = [item.get("serial") for item in items if isinstance(item, dict)]
    if len(serials) != len(items) or any(not isinstance(s, str) or not s.strip() for s in serials):
        raise ValueError("Every inventory device must have a serial")
    if len(set(serials)) != len(serials):
        raise ValueError("Duplicate inventory serial")
    if operation == "variables":
        data = read_yaml(env_dir / "variables.yml")
        devices = data.get("devices", {})
        if not isinstance(devices, dict) or not devices:
            raise ValueError("No device variables defined")
        if set(devices) - set(serials):
            raise ValueError("Variables include device outside inventory")
        serials = list(devices)
    if not serials:
        raise ValueError("No target devices; populate inventory before verification")
    # Template name is taken from inventory, not hardcoded.
    template = inventory.get("template", {}).get("name")
    if not isinstance(template, str) or not template:
        raise ValueError("Inventory template name missing")
    return group, template, serials


def run(environment, operation, output, require_healthy=False):
    group, template, serials = select_devices(environment, operation)
    api = CentralAPI()
    results = []
    for serial in serials:
        connectivity = check_device_connectivity(api, serial, group)
        # Do not request full configuration or detailed errors in a precheck.
        configuration = get_configuration_health(api, serial, group, template=template)
        health = configuration["health"]
        summary = configuration["summary"]
        record = {
            "serial": serial,
            "connectivity_status": connectivity["status"],
            "configuration_status": health["status"],
            "configuration_reason": health["reason"],
            "configuration_error": summary.get("configuration_error"),
            "template_error": summary.get("template_error"),
            "template_name": summary.get("template"),
            "template_hash": summary.get("template_hash"),
            "monitor_age_seconds": connectivity.get("monitor_age_seconds"),
            "monitor_fresh": connectivity.get("checks", {}).get("fresh"),
        }
        results.append(record)
        print(f"{serial}: connectivity={record['connectivity_status']}, "
              f"configuration={record['configuration_status']} "
              "(freshness informational)")
    if any(r["connectivity_status"] != "PASS" for r in results):
        raise RuntimeError("Mandatory pre-deployment connectivity check failed")
    # Existing config errors are recorded by default, not automatically hidden.
    # For stricter deployments, enable --require-healthy.
    if require_healthy and any(r["configuration_status"] != SUCCESS for r in results):
        raise RuntimeError("Pre-existing configuration error or unknown health status")
    baseline = {
        "environment": environment,
        "group": group,
        "operation": operation,
        "template": template,
        "deployment_start": int(time.time()),
        "devices": [{"serial": r["serial"], "precheck_status": r["connectivity_status"],
                     "configuration_baseline": r} for r in results],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    print(f"Precheck completed. Baseline: {output}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--environment", required=True, choices=GROUPS)
    parser.add_argument("--operation", required=True, choices=("template", "variables"))
    parser.add_argument("--output", default="deployment-baseline.json")
    parser.add_argument("--require-healthy", action="store_true",
                        help="Block deployment if Central reports errors or unknown health")
    args = parser.parse_args()
    try:
        run(args.environment, args.operation, Path(args.output), args.require_healthy)
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
