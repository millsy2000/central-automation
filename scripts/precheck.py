"""Capture Aruba Central pre-deployment connectivity and configuration baseline."""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import yaml
from central_api import CentralAPI
from network_checks import check_device_connectivity, get_configuration_health

ROOT = Path(__file__).resolve().parent.parent
GROUPS = {"nonprod": "CX-ACCESS-NONPROD", "prod": "CX-ACCESS-PROD"}
FAILURE_MARKER = "note: config push failed."


def read_yaml(path):
    if not path.is_file():
        raise ValueError(f"Required file missing: {path}")
    with path.open(encoding="utf-8") as stream:
        return yaml.safe_load(stream) or {}


def fingerprint_error(text):
    """Fingerprint error state without persisting potentially sensitive text."""
    if not text or not str(text).strip():
        return None
    normalised = "\n".join(line.rstrip() for line in str(text).strip().splitlines())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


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
        devices = read_yaml(env_dir / "variables.yml").get("devices", {})
        if not isinstance(devices, dict) or not devices:
            raise ValueError("No device variables defined")
        if set(devices) - set(serials):
            raise ValueError("Variables include device outside inventory")
        serials = list(devices)
    if not serials:
        raise ValueError("No target devices")
    template = inventory.get("template", {}).get("name")
    if not template:
        raise ValueError("Inventory template name missing")
    return group, template, serials


def get_config_baseline(api, serial, group, template):
    initial = get_configuration_health(api, serial, group, template=template,
                                       include_failure_details=False)
    summary = initial["summary"]
    error_flag = summary.get("configuration_error") is True or summary.get("template_error") is True
    error_text = ""
    if error_flag:
        detailed = get_configuration_health(api, serial, group, template=template,
                                            include_failure_details=True)
        error_text = detailed["health"].get("error_details", "") or ""
    return {
        "configuration_status": initial["health"]["status"],
        "configuration_error": summary.get("configuration_error"),
        "template_error": summary.get("template_error"),
        "template_name": summary.get("template"),
        "template_hash": summary.get("template_hash"),
        "error_fingerprint": fingerprint_error(error_text),
        "explicit_push_failure": FAILURE_MARKER in error_text.lower(),
    }


def run(environment, operation, output, require_healthy=False):
    group, template, serials = select_devices(environment, operation)
    api = CentralAPI()
    results = []
    for serial in serials:
        connectivity = check_device_connectivity(api, serial, group)
        config = get_config_baseline(api, serial, group, template)
        record = {
            "serial": serial,
            "connectivity_status": connectivity["status"],
            "monitor_age_seconds": connectivity.get("monitor_age_seconds"),
            "monitor_fresh": connectivity.get("checks", {}).get("fresh"),
            **config,
        }
        results.append(record)
        print(f"{serial}: connectivity={record['connectivity_status']}, "
              f"configuration={record['configuration_status']}, "
              f"pre_existing_failure={record['explicit_push_failure']}")
    if any(r["connectivity_status"] != "PASS" for r in results):
        raise RuntimeError("Mandatory pre-deployment connectivity check failed")
    if require_healthy and any(r["configuration_status"] != "SUCCESS" for r in results):
        raise RuntimeError("Pre-existing configuration error or unknown health")
    baseline = {
        "environment": environment,
        "group": group,
        "operation": operation,
        "template": template,
        "deployment_start": int(time.time()),
        "devices": [{"serial": r["serial"], "precheck_status": r["connectivity_status"],
                     "configuration_baseline": r} for r in results],
    }
    output.write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    print(f"Precheck completed. Baseline: {output}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--environment", choices=GROUPS, required=True)
    parser.add_argument("--operation", choices=("template", "variables"), required=True)
    parser.add_argument("--output", default="deployment-baseline.json")
    parser.add_argument("--require-healthy", action="store_true")
    args = parser.parse_args()
    try:
        run(args.environment, args.operation, Path(args.output), args.require_healthy)
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
