"""Compare per-device variable mappings between two Git commits.

Exit nonzero for removed devices or missing/invalid current configuration.
Output a JSON array of serials, safe for GitHub Actions consumption.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml


def git_file(ref, path):
    p = subprocess.run(['git', 'show', f'{ref}:{path}'], capture_output=True, text=True)
    if p.returncode:
        return None
    return p.stdout


def parse_devices(text, label):
    if text is None:
        return {}
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict) or not isinstance(data.get('devices', {}), dict):
        raise ValueError(f'{label}: expected devices mapping')
    devices = data.get('devices', {})
    for serial, entry in devices.items():
        if not isinstance(serial, str) or not isinstance(entry, dict) or not isinstance(entry.get('variables'), dict):
            raise ValueError(f'{label}: invalid device entry')
    return devices


def changed_serials(before, after):
    removed = set(before) - set(after)
    if removed:
        raise ValueError(f'Device entries removed: {sorted(removed)}; PATCH cannot remove variables')
    return sorted(s for s in after if s not in before or before[s].get('variables') != after[s].get('variables'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--environment', required=True, choices=('nonprod', 'prod'))
    parser.add_argument('--before', required=True)
    parser.add_argument('--after', required=True)
    args = parser.parse_args()
    path = f'environments/{args.environment}/variables.yml'
    # Require current file; a deleted file should never silently skip deployment.
    current = git_file(args.after, path)
    if current is None:
        raise ValueError(f'{path} absent at selected commit')
    old = parse_devices(git_file(args.before, path), 'previous')
    new = parse_devices(current, 'current')
    print(json.dumps(changed_serials(old, new)))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'[FAIL] Device change detection: {exc}', file=sys.stderr)
        sys.exit(1)
