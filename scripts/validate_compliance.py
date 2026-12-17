#!/usr/bin/env python3
"""Static, source-only Aruba CX template compliance checks.

This does not evaluate Aruba Central conditionals or device variables.
Requires PyYAML: pip install pyyaml
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml


def load_policy(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list) or not data["rules"]:
        raise ValueError("Policy must contain a non-empty 'rules' list")
    seen = set()
    for rule in data["rules"]:
        if not isinstance(rule, dict) or not all(k in rule for k in ("id", "description", "type", "pattern")):
            raise ValueError("Each rule needs id, description, type and pattern")
        if not all(isinstance(rule[k], str) and rule[k].strip() for k in ("id", "description", "type", "pattern")):
            raise ValueError("Rule fields must be non-empty strings")
        if rule["id"] in seen:
            raise ValueError(f"Duplicate rule id: {rule['id']}")
        seen.add(rule["id"])
        if rule["type"] not in ("required", "prohibited", "optional"):
            raise ValueError(f"Unsupported rule type for {rule['id']}: {rule['type']}")
        try:
            re.compile(rule["pattern"])
        except re.error as exc:
            raise ValueError(f"Invalid regex for {rule['id']}: {exc}") from exc
    return data["rules"]


def active_source_lines(text):
    """Remove blank lines and full-line comments; retain all conditional branches.

    This is intentionally not a Central template renderer. A prohibited command
    in any branch is flagged; a required command in any branch counts as present.
    """
    return [(n, line) for n, line in enumerate(text.splitlines(), 1)
            if line.strip() and not line.lstrip().startswith(("#", "!"))]


def validate(text, rules):
    lines = active_source_lines(text)
    results = []
    for rule in rules:
        rx = re.compile(rule["pattern"])
        matches = [n for n, line in lines if rx.search(line)]
        passed = (bool(matches) if rule["type"] == "required" else
                  not bool(matches) if rule["type"] == "prohibited" else True)
        results.append({
            "id": rule["id"], "description": rule["description"],
            "type": rule["type"], "passed": passed,
            "matching_lines": matches,
            "present": bool(matches),
        })
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", required=True, type=Path)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--output", default="compliance-results.json", type=Path)
    args = parser.parse_args()
    try:
        text = args.template.read_text(encoding="utf-8")
        rules = load_policy(args.policy)
        results = validate(text, rules)
        report = {
            "template": str(args.template), "policy": str(args.policy),
            "scope": "static_template_source_only",
            "note": "Conditional branches are not evaluated; PASS does not prove per-device compliance.",
            "passed": all(r["passed"] for r in results), "results": results,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for r in results:
            status = "OPTIONAL" if r["type"] == "optional" else ("PASS" if r["passed"] else "FAIL")
            print(f"[{status}] {r['id']}: {r['description']} (present: {r['present']}, lines: {r['matching_lines']})")
        print(f"Static compliance: {'PASS' if report['passed'] else 'FAIL'} | report: {args.output}")
        return 0 if report["passed"] else 1
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"[ERROR] Compliance validation could not run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
