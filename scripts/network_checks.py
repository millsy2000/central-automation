"""Read-only Aruba Central Classic switch and audit verification helpers.

Works with the existing CentralAPI methods:
  get_switch_status(serial)
  get_audit_trail(group, limit=100, offset=0)
  get_audit_details(event_id)

The audit trail has no demonstrated transaction ID. Do not treat an unrelated
success event as proof of a deployment. Use a captured start timestamp and
serialize changes targeting the same switch.
"""

from __future__ import annotations

import argparse
import json
import time
from typing import Any

from central_api import CentralAPI

SUCCESS = "SUCCESS"
FAILED = "FAILED"
PENDING = "PENDING"
UNKNOWN = "UNKNOWN"


def check_device_connectivity(api: CentralAPI, serial: str, group: str,
                              max_age_seconds: int = 300) -> dict[str, Any]:
    """Fail closed when the switch is not currently reported Up in its group."""
    device = api.get_switch_status(serial)
    if not isinstance(device, dict):
        raise RuntimeError("Unexpected switch monitoring response")
    now = int(time.time())
    updated = device.get("updated_at")
    try:
        age = now - int(updated)
    except (TypeError, ValueError):
        raise RuntimeError("Switch monitoring timestamp missing or invalid") from None
    checks = {
        "serial_matches": device.get("serial") == serial,
        "group_matches": device.get("group_name") == group,
        "is_cx": device.get("switch_type") == "ArubaCX",
        "online": device.get("status") == "Up",
        "fresh": -60 <= age <= max_age_seconds,
    }

    mandatory_checks = [
        "serial_matches",
        "group_matches",
        "is_cx",
        "online"
    ]
    
    status = (
        "PASS"
        if all(checks[name] for name in mandatory_checks)
        else "FAIL"
    )
    
    return {
        "serial": serial,
        "group": group,
        "status": status,
        "checks": checks,
        "monitor_age_seconds": age,
    }


def classify_config_event(event: dict[str, Any]) -> str:
    if event.get("classification") != "Configuration":
        return UNKNOWN
    description = str(event.get("description", "")).strip().lower()
    if description == "config push successful":
        return SUCCESS
    if "fail" in description or "error" in description:
        return FAILED
    if description == "config push queued" or description.startswith("applying template"):
        return PENDING
    return UNKNOWN


def get_recent_audit_events(api: CentralAPI, group: str, since: int,
                            page_size: int = 100, max_pages: int = 10) -> list[dict[str, Any]]:
    """Page through events; retain only events at/after since.

    Stops at the maximum pages, rather than claiming an exhaustive history.
    """
    if page_size < 1 or max_pages < 1:
        raise ValueError("page_size and max_pages must be positive")
    events = []
    offset = 0
    seen_ids = set()
    for _ in range(max_pages):
        result = api.get_audit_trail(group, limit=page_size, offset=offset)
        if not isinstance(result, dict) or not isinstance(result.get("events"), list):
            raise RuntimeError("Unexpected audit response")
        page = result["events"]
        for event in page:
            if not isinstance(event, dict):
                continue
            event_id = event.get("id")
            if event_id in seen_ids:
                continue
            seen_ids.add(event_id)
            try:
                timestamp = int(event.get("ts"))
            except (TypeError, ValueError):
                continue
            if timestamp >= since:
                events.append(event)
        if not result.get("remaining_records") or not page:
            return events
        offset += len(page)
    raise RuntimeError("Audit pagination limit reached; cannot verify complete event window")


def find_deployment_result(events: list[dict[str, Any]], serial: str,
                           since: int, operation: str | None = None) -> dict[str, Any]:
    """Conservatively correlate a push to an application event after since.

    Requires a matching 'Applying template' event, then a later terminal event.
    Without a transaction ID, concurrent updates remain ambiguous.
    """
    relevant = []
    for event in events:
        if event.get("target") != serial or event.get("classification") != "Configuration":
            continue
        try:
            ts = int(event.get("ts"))
        except (TypeError, ValueError):
            continue
        if ts >= since:
            relevant.append((ts, event))
    applications = [(ts, e) for ts, e in relevant
                    if str(e.get("description", "")).lower().startswith("applying template")]
    if not applications:
        return {"status": PENDING, "reason": "No matching application event yet", "event": None}
    # Multiple applications may reflect unrelated concurrent deployments.
    if len(applications) != 1:
        return {"status": UNKNOWN, "reason": "Ambiguous: multiple application events", "event": None}
    applied_at = applications[0][0]
    terminal = [(ts, e) for ts, e in relevant if ts >= applied_at
                and classify_config_event(e) in (SUCCESS, FAILED)]
    if not terminal:
        return {"status": PENDING, "reason": "Awaiting terminal configuration event", "event": None}
    terminal.sort(key=lambda pair: pair[0])
    if len(terminal) != 1:
        return {"status": UNKNOWN, "reason": "Ambiguous: multiple terminal events", "event": None}
    event = terminal[0][1]
    return {"status": classify_config_event(event), "reason": event.get("description"), "event": event}


def get_failure_details(api: CentralAPI, event: dict[str, Any]) -> dict[str, str]:
    if not event.get("has_details") or not event.get("id"):
        return {"header": "", "details": "No detailed audit record available"}
    result = api.get_audit_details(event["id"])
    if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
        raise RuntimeError("Unexpected audit detail response")
    data = result["data"]
    body = data.get("body", [])
    return {"header": str(data.get("header", "")),
            "details": "\n".join(str(item) for item in body) if isinstance(body, list) else str(body)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only switch and audit checks")
    parser.add_argument("--group", default="CX-ACCESS-NONPROD")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--since", type=int, help="Unix timestamp when deployment started")
    args = parser.parse_args()
    api = CentralAPI()
    connectivity = check_device_connectivity(api, args.serial, args.group)
    print(json.dumps({"connectivity": connectivity}, indent=2))
    if args.since is not None:
        events = get_recent_audit_events(api, args.group, args.since)
        outcome = find_deployment_result(events, args.serial, args.since)
        if outcome["status"] == FAILED and outcome.get("event"):
            outcome["failure_details"] = get_failure_details(api, outcome["event"])
        print(json.dumps({"audit_result": outcome}, indent=2))
        return 0 if connectivity["status"] == "PASS" and outcome["status"] == SUCCESS else 1
    return 0 if connectivity["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
