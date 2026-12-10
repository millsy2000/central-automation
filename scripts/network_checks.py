"""Read-only Aruba Central Classic connectivity and configuration checks.

Compatible with the existing CentralAPI methods. Multipart configuration
responses are parsed without returning or logging full device configurations.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from email import policy
from email.parser import BytesParser
from typing import Any

from central_api import CentralAPI

SUCCESS, FAILED, PENDING, UNKNOWN = "SUCCESS", "FAILED", "PENDING", "UNKNOWN"


def check_device_connectivity(api: CentralAPI, serial: str, group: str,
                              max_age_seconds: int = 300) -> dict[str, Any]:
    device = api.get_switch_status(serial)
    if not isinstance(device, dict):
        raise RuntimeError("Unexpected switch monitoring response")
    try:
        age = int(time.time()) - int(device.get("updated_at"))
    except (TypeError, ValueError):
        age = None
    checks = {
        "serial_matches": device.get("serial") == serial,
        "group_matches": device.get("group_name") == group,
        "is_cx": device.get("switch_type") == "ArubaCX",
        "online": device.get("status") == "Up",
        "fresh": age is not None and -60 <= age <= max_age_seconds,
    }
    mandatory = ("serial_matches", "group_matches", "is_cx", "online")
    return {"serial": serial, "group": group,
            "status": "PASS" if all(checks[key] for key in mandatory) else "FAIL",
            "checks": checks, "monitor_age_seconds": age}


def _parse_parts(response: str | bytes) -> dict[str, bytes]:
    """Parse the raw multipart body, inferring its boundary from the first line.

    The existing CentralAPI.get() returns only str/bytes, not HTTP headers.
    For this specific Central response, the first line contains the boundary.
    """
    if isinstance(response, str):
        raw = response.encode("utf-8")
    elif isinstance(response, bytes):
        raw = response
    else:
        raise TypeError("Configuration details must be str or bytes")
    first = raw.splitlines()[0].strip() if raw else b""
    if not first.startswith(b"--") or first.endswith(b"--"):
        raise ValueError("Missing multipart boundary in configuration response")
    boundary = first[2:]
    if not boundary or len(boundary) > 200 or not re.fullmatch(rb"[A-Za-z0-9'()+_,./:=?-]+", boundary):
        raise ValueError("Invalid multipart boundary")
    # Parse MIME with the original boundary; no hardcoded separator or text split.
    envelope = (b'MIME-Version: 1.0\r\nContent-Type: multipart/form-data; boundary="'
                + boundary + b'"\r\n\r\n' + raw)
    message = BytesParser(policy=policy.default).parsebytes(envelope)
    if not message.is_multipart():
        raise ValueError("Invalid multipart configuration response")
    parts: dict[str, bytes] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        if name in parts:
            raise ValueError("Duplicate multipart section")
        # Do not keep running or Central-side configuration in memory/output.
        if name not in ("Summary", "Configuration_error_details"):
            continue
        payload = part.get_payload(decode=True)
        if payload is None:
            raise ValueError("Invalid multipart section payload")
        parts[name] = payload
    return parts


def parse_configuration_details(response: str | bytes,
                                include_errors: bool = True) -> dict[str, Any]:
    """Extract safe summary fields and optional failure details only."""
    parts = _parse_parts(response)
    if "Summary" not in parts:
        raise ValueError("Configuration response missing Summary section")
    try:
        summary = json.loads(parts["Summary"].decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid Summary JSON") from exc
    if not isinstance(summary, dict):
        raise ValueError("Summary must be a JSON object")
    result = {
        "serial": summary.get("Device_serial"),
        "group": summary.get("Group"),
        "device_type": summary.get("Device_type"),
        "template": summary.get("Template_name"),
        "template_hash": summary.get("Template_hash"),
        "configuration_error": summary.get("Configuration_error_status"),
        "template_error": summary.get("Template_error_status"),
        "override_status": summary.get("Override_status"),
    }
    if include_errors and "Configuration_error_details" in parts:
        # This section may contain configuration fragments. Avoid publishing it
        # unredacted in public-repository GitHub Actions logs or artifacts.
        result["error_details"] = parts["Configuration_error_details"].decode("utf-8", errors="replace").strip()
    return result


def evaluate_configuration_health(summary: dict[str, Any], serial: str | None = None,
                                  group: str | None = None,
                                  template: str | None = None) -> dict[str, str]:
    if serial is not None and summary.get("serial") != serial:
        return {"status": FAILED, "reason": "Device serial mismatch"}
    if group is not None and summary.get("group") != group:
        return {"status": FAILED, "reason": "Device group mismatch"}
    if template is not None and summary.get("template") != template:
        return {"status": FAILED, "reason": "Template association mismatch"}
    if summary.get("configuration_error") is True or summary.get("template_error") is True:
        return {"status": FAILED, "reason": "Central reports configuration or template error"}
    if summary.get("configuration_error") is False and summary.get("template_error") is False:
        return {"status": SUCCESS, "reason": "No reported configuration/template errors"}
    return {"status": UNKNOWN, "reason": "Missing or unexpected error status"}


def get_configuration_health(api: CentralAPI, serial: str, group: str,
                             template: str | None = None,
                             include_failure_details: bool = False) -> dict[str, Any]:
    response = api.get_device_configuration_details(serial, details=False)
    summary = parse_configuration_details(response, include_errors=False)
    health = evaluate_configuration_health(summary, serial, group, template)
    if include_failure_details and health["status"] == FAILED:
        detailed = api.get_device_configuration_details(serial, details=True)
        detail_summary = parse_configuration_details(detailed, include_errors=True)
        if detail_summary.get("error_details"):
            health["error_details"] = detail_summary["error_details"]
    return {"summary": summary, "health": health}

# Legacy audit helpers retained for compatibility with the existing postcheck.py.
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
    if page_size < 1 or max_pages < 1:
        raise ValueError("Invalid pagination parameters")
    events = []
    offset = 0
    seen_ids = set()
    for _ in range(max_pages):
        result = api.get_audit_trail(group, limit=page_size, offset=offset)
        if not isinstance(result, dict) or not isinstance(result.get("events"), list):
            raise RuntimeError("Unexpected audit response")
        page = result["events"]
        for event in page:
            if not isinstance(event, dict) or event.get("id") in seen_ids:
                continue
            seen_ids.add(event.get("id"))
            try:
                ts = int(event.get("ts"))
            except (ValueError, TypeError):
                continue
            if ts >= since:
                events.append(event)
        if not result.get("remaining_records") or not page:
            return events
        offset += len(page)
    raise RuntimeError("Audit pagination limit reached")


def find_deployment_result(events: list[dict[str, Any]], serial: str,
                           since: int, operation: str | None = None) -> dict[str, Any]:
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
    applications = [(ts, e) for ts, e in relevant if str(e.get("description", "")).lower().startswith("applying template")]
    if not applications:
        return {"status": PENDING, "reason": "No application event yet", "event": None}
    if len(applications) != 1:
        return {"status": UNKNOWN, "reason": "Ambiguous: multiple application events", "event": None}
    terminal = [(ts, e) for ts, e in relevant if ts >= applications[0][0] and classify_config_event(e) in (SUCCESS, FAILED)]
    if not terminal:
        return {"status": PENDING, "reason": "Awaiting terminal event", "event": None}
    if len(terminal) != 1:
        return {"status": UNKNOWN, "reason": "Ambiguous: multiple terminal events", "event": None}
    return {"status": classify_config_event(terminal[0][1]), "reason": terminal[0][1].get("description"), "event": terminal[0][1]}


def get_failure_details(api: CentralAPI, event: dict[str, Any]) -> dict[str, str]:
    if not event.get("has_details") or not event.get("id"):
        return {"header": "", "details": "No detailed audit record available"}
    response = api.get_audit_details(event["id"])
    data = response.get("data", {})
    body = data.get("body", [])
    return {"header": str(data.get("header", "")), "details": "\n".join(map(str, body)) if isinstance(body, list) else str(body)}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serial", required=True)
    parser.add_argument("--group", default="CX-ACCESS-NONPROD")
    parser.add_argument("--template", default=None)
    parser.add_argument("--details", action="store_true", help="Fetch error details on failure only")
    args = parser.parse_args()
    api = CentralAPI()
    connectivity = check_device_connectivity(api, args.serial, args.group)
    configuration = get_configuration_health(api, args.serial, args.group, args.template, args.details)
    # Deliberately do not print error details: they may contain sensitive config.
    configuration["health"].pop("error_details", None)
    print(json.dumps({"connectivity": connectivity, "configuration": configuration}, indent=2))
    return 0 if connectivity["status"] == "PASS" and configuration["health"]["status"] == SUCCESS else 1


if __name__ == "__main__":
    raise SystemExit(main())
