"""Baseline-aware Aruba Central post-deployment verification."""
import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import yaml
from central_api import CentralAPI
from network_checks import check_device_connectivity, get_configuration_health

ROOT = Path(__file__).resolve().parent.parent
FAILURE_MARKER = "note: config push failed."
MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def fingerprint_error(text):
    if not text or not str(text).strip():
        return None
    normalised = "\n".join(line.rstrip() for line in str(text).strip().splitlines())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def sanitise_error(text):
    lines = []
    for line in str(text).splitlines():
        if re.search(r"(?i)password|secret|token|private.key|community", line):
            lines.append("[REDACTED]")
        else:
            lines.append(line[:400])
    return "\n".join(lines)[:2500]


def normalise_variable(value):
    return value.lower() if isinstance(value, str) and MAC_RE.fullmatch(value) else value


def expected_variables(environment):
    with (ROOT / "environments" / environment / "variables.yml").open(encoding="utf-8") as stream:
        devices = (yaml.safe_load(stream) or {}).get("devices", {})
    if not isinstance(devices, dict):
        raise ValueError("Invalid variables inventory")
    return {serial: entry["variables"] for serial, entry in devices.items()}


def unwrap_variables(payload, serial):
    if not isinstance(payload, dict) or payload.get("device_serial") != serial:
        raise ValueError("Unexpected variable response or serial mismatch")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("variables"), dict):
        raise ValueError("Unexpected device variable response schema")
    return data["variables"]


def inspect_device(api, baseline, device, desired, deployment_seen, mode):
    serial, group = device["serial"], baseline["group"]
    before = device.get("configuration_baseline", {})
    connectivity = check_device_connectivity(api, serial, group)
    current = get_configuration_health(api, serial, group, template=baseline["template"],
                                       include_failure_details=False)
    summary, health = current["summary"], current["health"]
    error_flag = summary.get("configuration_error") is True or summary.get("template_error") is True
    error_text = ""
    if error_flag:
        detailed = get_configuration_health(api, serial, group, template=baseline["template"],
                                            include_failure_details=True)
        error_text = detailed["health"].get("error_details", "") or ""
    current_fp = fingerprint_error(error_text)
    explicit_failure = FAILURE_MARKER in error_text.lower()

    evidence = {
        "template_hash_before": before.get("template_hash"),
        "template_hash_after": summary.get("template_hash"),
        "error_fingerprint_before": before.get("error_fingerprint"),
        "error_fingerprint_after": current_fp,
        "explicit_failure_before": before.get("explicit_push_failure", False),
        "explicit_failure_after": explicit_failure,
    }

    variable_signal = False
    variable_mismatches = []
    if baseline["operation"] == "variables":
        actual = unwrap_variables(api.get_device_variables(serial), serial)
        variable_mismatches = [key for key, value in desired[serial].items()
                               if key not in actual or normalise_variable(actual[key]) != normalise_variable(value)]
        evidence["variable_keys_checked"] = sorted(desired[serial])
        evidence["mismatched_variable_keys"] = sorted(variable_mismatches)
        variable_signal = not variable_mismatches

    state_transition = (
        before.get("configuration_error") != summary.get("configuration_error")
        or before.get("template_error") != summary.get("template_error")
        or before.get("template_hash") != summary.get("template_hash")
        or before.get("error_fingerprint") != current_fp
        or variable_signal
    )
    deployment_seen = deployment_seen or state_transition or mode == "validate"
    evidence["deployment_activity_observed"] = deployment_seen

    reasons = []
    if connectivity["status"] != "PASS":
        reasons.append("Connectivity/group verification not healthy")

    if explicit_failure:
        same_historical_failure = (
            not deployment_seen
            and before.get("explicit_push_failure") is True
            and before.get("error_fingerprint") == current_fp
        )
        if same_historical_failure:
            reasons.append("Historical push failure unchanged; awaiting deployment activity")
            return "PENDING", reasons, evidence, deployment_seen
        evidence["configuration_error_details"] = sanitise_error(error_text)
        reasons.append("Central reports a failed configuration push")
        return "FAILED", reasons, evidence, deployment_seen

    if error_flag:
        reasons.append("Central reports processing/error status without a terminal failure marker")
        return "PENDING", reasons, evidence, deployment_seen

    if health["status"] != "SUCCESS":
        reasons.append(health["reason"])
        return "PENDING", reasons, evidence, deployment_seen

    if baseline["operation"] == "variables" and variable_mismatches:
        reasons.append("Expected variables not yet present in Central")
        return "PENDING", reasons, evidence, deployment_seen

    if mode == "deploy" and not deployment_seen:
        reasons.append("Current state is healthy, but no deployment activity has been observed")
        return "PENDING", reasons, evidence, deployment_seen

    return "HEALTHY", reasons, evidence, deployment_seen


def run(baseline_path, mode, timeout, interval, healthy_samples, output):
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    devices = baseline.get("devices", [])
    if not devices or baseline.get("operation") not in ("template", "variables"):
        raise ValueError("Invalid baseline")
    serials = [d["serial"] for d in devices]

    desired = {}
    
    if baseline["operation"] == "variables":
    
        all_variables = expected_variables(baseline["environment"])

        # Ensure every selected device has variables defined
        missing = set(serials) - set(all_variables)
        if missing:
            raise ValueError(
                f"Baseline devices missing from variables.yml: "
                f"{sorted(missing)}"
            )

        # Only compare devices selected during precheck
        desired = {
            serial: all_variables[serial]
            for serial in serials
        }

    api = CentralAPI()
    deadline = time.monotonic() + timeout
    streaks = {serial: 0 for serial in serials}
    deployment_seen = {serial: False for serial in serials}
    final = {}
    attempts = 0

    while True:
        attempts += 1
        print(f"[CHECK {attempts}] mode={mode}", flush=True)
        for device in devices:
            serial = device["serial"]
            if final.get(serial, {}).get("state") in ("PASS", "FAILED"):
                continue
            state, reasons, evidence, deployment_seen[serial] = inspect_device(
                api, baseline, device, desired, deployment_seen[serial], mode)
            if state == "HEALTHY":
                streaks[serial] += 1
                state = "PASS" if streaks[serial] >= healthy_samples else "PENDING"
                if state == "PENDING":
                    reasons = [f"Healthy observation {streaks[serial]}/{healthy_samples}"]
            else:
                streaks[serial] = 0
            final[serial] = {
                "serial": serial, "state": state, "reasons": reasons,
                "healthy_observations": streaks[serial], "evidence": evidence,
            }
            print(f"  {serial}: {state}", flush=True)
            for reason in reasons:
                print(f"    {reason}", flush=True)
            if state == "FAILED" and evidence.get("configuration_error_details"):
                print(evidence["configuration_error_details"], flush=True)

        if any(final[s]["state"] == "FAILED" for s in serials):
            print("[FAIL] Terminal configuration failure detected.", flush=True)
            break
        if all(final[s]["state"] == "PASS" for s in serials):
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print("[TIMEOUT] Verification did not reach a terminal state.", flush=True)
            break
        sleep_for = min(interval, remaining)
        print(f"[WAIT] Next check in {sleep_for:.0f}s ({remaining:.0f}s remaining).", flush=True)
        time.sleep(sleep_for)

    results = []
    for serial in serials:
        result = final[serial]
        if result["state"] != "PASS":
            result["state"] = "FAILED"
            if "Verification timed out" not in result["reasons"] and not result["evidence"].get("explicit_failure_after"):
                result["reasons"].append("Verification timed out")
        results.append(result)
    status = "PASS" if all(r["state"] == "PASS" for r in results) else "FAIL"
    report = {
        "environment": baseline["environment"], "group": baseline["group"],
        "operation": baseline["operation"], "mode": mode, "status": status,
        "attempts": attempts, "devices": results,
    }
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[RESULT] {status}; report: {output}", flush=True)
    return 0 if status == "PASS" else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", default="deployment-baseline.json")
    parser.add_argument("--mode", choices=("deploy", "validate"), default="deploy")
    parser.add_argument("--timeout", type=int, default=360)
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--healthy-samples", type=int, default=2)
    parser.add_argument("--output", default="deployment-results.json")
    args = parser.parse_args()
    try:
        return run(Path(args.baseline), args.mode, args.timeout, args.interval,
                   args.healthy_samples, Path(args.output))
    except Exception as exc:
        print(f"[FAIL] Postcheck error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
