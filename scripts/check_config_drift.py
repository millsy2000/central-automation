#!/usr/bin/env python3
"""Read-only Git vs Central Classic drift check. 0=PASS, 1=DRIFT, 2=ERROR."""
import argparse
import difflib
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

SENSITIVE = re.compile(r'password|passwd|pwd|secret|token|private.?key|community|credential', re.I)

def git_text(sha, path):
    return subprocess.run(['git', 'show', f'{sha}:{path}'], capture_output=True,
                          check=True).stdout.decode('utf-8-sig')

def normalize(s):
    return s.replace('\r\n', '\n').replace('\r', '\n')

def parse_template(raw):
    if isinstance(raw, str):
        return raw
    if not isinstance(raw, bytes) or not raw:
        raise ValueError('Unexpected template response')
    first = raw.splitlines()[0]
    if first.startswith(b'--'):
        boundary = first[2:]
        header = b'Content-Type: multipart/form-data; boundary="' + boundary + b'"\r\nMIME-Version: 1.0\r\n\r\n'
        msg = BytesParser(policy=default).parsebytes(header + raw)
        parts = list(msg.iter_parts()) if msg.is_multipart() else []
        if len(parts) != 1:
            raise ValueError('Expected one multipart template part')
        return parts[0].get_payload(decode=True).decode('utf-8-sig')
    return raw.decode('utf-8-sig')

def safe_value(key, value):
    return '[REDACTED]' if SENSITIVE.search(key) else value

def safe_line(line):
    return '[REDACTED SENSITIVE LINE]\n' if SENSITIVE.search(line) else line

def template_diff(before, after):
    a = [safe_line(x) for x in before.splitlines(keepends=True)]
    b = [safe_line(x) for x in after.splitlines(keepends=True)]
    return ''.join(difflib.unified_diff(a, b, fromfile='Git expected',
                                        tofile='Central actual', n=3))

def compare_variables(expected, actual):
    missing = sorted(expected.keys() - actual.keys())
    modified = sorted(k for k in expected.keys() & actual.keys() if expected[k] != actual[k])
    unexpected = sorted(k for k in actual.keys() - expected.keys() if not k.startswith('_sys_'))
    details = {
        'missing': {k: {'expected': safe_value(k, expected[k]), 'actual': None} for k in missing},
        'modified': {k: {'expected': safe_value(k, expected[k]), 'actual': safe_value(k, actual[k])} for k in modified},
        'unexpected': {k: {'expected': None, 'actual': safe_value(k, actual[k])} for k in unexpected},
    }
    return {'drift': bool(missing or modified or unexpected), 'missing': missing,
            'modified': modified, 'unexpected': unexpected, 'details': details}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--expected-sha', required=True)
    ap.add_argument('--template-path', default='templates/CX-ACCESS.arubatemplate')
    ap.add_argument('--variables-path', default='environments/prod/variables.yml')
    ap.add_argument('--group', default='CX-ACCESS-PROD')
    ap.add_argument('--template-name', default='CX-ACCESS')
    ap.add_argument('--output', default='drift-results.json')
    a = ap.parse_args()
    report = {'status': 'ERROR', 'baseline_sha': a.expected_sha,
              'group': a.group, 'template': a.template_name}
    try:
        if not re.fullmatch(r'[0-9a-fA-F]{40}', a.expected_sha):
            raise ValueError('Invalid baseline SHA')
        before = normalize(git_text(a.expected_sha, a.template_path))
        inventory = yaml.safe_load(git_text(a.expected_sha, a.variables_path))
        if not isinstance(inventory, dict) or not isinstance(inventory.get('devices'), dict):
            raise ValueError('Invalid Git devices inventory')
        api = CentralAPI()
        after = normalize(parse_template(api.get_template(a.group, a.template_name)))
        report['template_result'] = {
            'drift': before != after,
            'expected_sha256': hashlib.sha256(before.encode()).hexdigest(),
            'actual_sha256': hashlib.sha256(after.encode()).hexdigest(),
            'unified_diff': template_diff(before, after) if before != after else '',
        }
        report['device_results'] = {}
        for serial, entry in sorted(inventory['devices'].items()):
            expected = entry['variables']
            if not isinstance(expected, dict):
                raise ValueError('Invalid Git variables mapping')
            response = api.get_device_variables(serial)
            if not isinstance(response, dict) or response.get('device_serial') not in (None, serial):
                raise ValueError('Unexpected device variables response')
            actual = response.get('data', {}).get('variables')
            if not isinstance(actual, dict):
                raise ValueError('Invalid Central variables mapping')
            report['device_results'][serial] = compare_variables(expected, actual)
        report['status'] = 'DRIFT' if report['template_result']['drift'] or any(
            v['drift'] for v in report['device_results'].values()) else 'PASS'
    except Exception as exc:
        report['status'] = 'ERROR'
        report['error_type'] = type(exc).__name__
        print(f'[ERROR] Drift check incomplete ({type(exc).__name__})', file=sys.stderr)
    Path(a.output).write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('Central configuration drift:', report['status'])
    if report.get('template_result', {}).get('drift'):
        print(report['template_result']['unified_diff'])
    for serial, result in report.get('device_results', {}).items():
        print(serial, 'DRIFT' if result['drift'] else 'PASS')
        for category, changes in result['details'].items():
            for key, pair in changes.items():
                print(f"  {category}: {key}: expected={pair['expected']!r}, actual={pair['actual']!r}")
    return {'PASS': 0, 'DRIFT': 1, 'ERROR': 2}[report['status']]

if __name__ == '__main__':
    sys.exit(main())
