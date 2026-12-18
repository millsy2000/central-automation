#!/usr/bin/env python3
"""Compare Git-approved production template and variables with Central Classic.
Read-only. Exit 0=clean, 1=drift, 2=error. Requires PyYAML.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from email.parser import BytesParser
from email.policy import default
from pathlib import Path

import yaml
from central_api import CentralAPI


def git_text(sha, path):
    result = subprocess.run(['git', 'show', f'{sha}:{path}'], check=True,
                            capture_output=True)
    return result.stdout.decode('utf-8-sig')


def normalize(text):
    return text.replace('\r\n', '\n').replace('\r', '\n')


def parse_template(raw):
    """CentralAPI.get_template returns bytes for multipart or str for text/plain."""
    if isinstance(raw, str):
        return raw
    if not isinstance(raw, bytes):
        raise ValueError('Unexpected Central template response type')
    # A multipart response normally starts with --boundary. Derive boundary
    # from the first line because CentralAPI.get() returns body, not headers.
    first = raw.splitlines()[0] if raw else b''
    if first.startswith(b'--') and len(first) > 2:
        boundary = first[2:]
        if boundary.endswith(b'--'):
            raise ValueError('Empty multipart response')
        header = b'Content-Type: multipart/form-data; boundary="' + boundary + b'"\r\nMIME-Version: 1.0\r\n\r\n'
        message = BytesParser(policy=default).parsebytes(header + raw)
        if not message.is_multipart():
            raise ValueError('Malformed multipart template response')
        parts = list(message.iter_parts())
        if len(parts) != 1:
            raise ValueError(f'Expected one template part, got {len(parts)}')
        payload = parts[0].get_payload(decode=True)
        if payload is None:
            raise ValueError('Empty template payload')
        return payload.decode('utf-8-sig')
    return raw.decode('utf-8-sig')


def variables_from_response(body, serial):
    if not isinstance(body, dict):
        raise ValueError(f'Unexpected variable response for {serial}')
    if body.get('device_serial') not in (None, serial):
        raise ValueError(f'Variable response serial mismatch for {serial}')
    variables = body.get('data', {}).get('variables')
    if not isinstance(variables, dict):
        raise ValueError(f'No valid variables dictionary returned for {serial}')
    return variables


def compare_variables(expected, actual):
    # Compare explicitly Git-managed _sys_ variables. Ignore only Central-only
    # keys starting _sys_. _a_sys_ keys are NOT ignored.
    missing = sorted(set(expected) - set(actual))
    modified = sorted(k for k in set(expected) & set(actual)
                      if expected[k] != actual[k])
    unexpected = sorted(k for k in set(actual) - set(expected)
                        if not k.startswith('_sys_'))
    return {'missing': missing, 'modified': modified, 'unexpected': unexpected,
            'drift': bool(missing or modified or unexpected)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--expected-sha', required=True)
    parser.add_argument('--template-path', default='templates/CX-ACCESS.arubatemplate')
    parser.add_argument('--variables-path', default='environments/prod/variables.yml')
    parser.add_argument('--group', default='CX-ACCESS-PROD')
    parser.add_argument('--template-name', default='CX-ACCESS')
    parser.add_argument('--output', default='drift-results.json')
    args = parser.parse_args()
    report = {'status': 'ERROR', 'baseline_sha': args.expected_sha,
              'group': args.group, 'template': args.template_name}
    try:
        if not re.fullmatch(r'[0-9a-fA-F]{40}', args.expected_sha):
            raise ValueError('expected-sha must be a 40-character SHA')
        expected_template = normalize(git_text(args.expected_sha, args.template_path))
        inventory = yaml.safe_load(git_text(args.expected_sha, args.variables_path))
        if not isinstance(inventory, dict) or not isinstance(inventory.get('devices'), dict):
            raise ValueError('Git variables file must contain devices mapping')
        api = CentralAPI()
        actual_template = normalize(parse_template(api.get_template(args.group, args.template_name)))
        report['template_result'] = {
            'drift': expected_template != actual_template,
            'expected_sha256': hashlib.sha256(expected_template.encode()).hexdigest(),
            'actual_sha256': hashlib.sha256(actual_template.encode()).hexdigest(),
        }
        report['device_results'] = {}
        for serial, entry in sorted(inventory['devices'].items()):
            if not isinstance(entry, dict) or not isinstance(entry.get('variables'), dict):
                raise ValueError(f'Invalid Git variables for {serial}')
            actual = variables_from_response(api.get_device_variables(serial), serial)
            report['device_results'][serial] = compare_variables(entry['variables'], actual)
        report['status'] = 'DRIFT' if (report['template_result']['drift'] or any(
            v['drift'] for v in report['device_results'].values())) else 'PASS'
    except Exception as exc:
        # Avoid logging exception bodies that could contain API-returned secrets.
        report['status'] = 'ERROR'
        report['error_type'] = type(exc).__name__
        print(f'[ERROR] Drift check could not complete: {type(exc).__name__}', file=sys.stderr)
    Path(args.output).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(f"Central configuration drift: {report['status']}")
    if 'template_result' in report:
        print('Template drift:', report['template_result']['drift'])
    for serial, result in report.get('device_results', {}).items():
        print(f"{serial}: {'DRIFT' if result['drift'] else 'PASS'}")
    return {'PASS': 0, 'DRIFT': 1, 'ERROR': 2}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
