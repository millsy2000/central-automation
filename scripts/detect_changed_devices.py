"""Detect added/modified device variables between Git revisions.

Print ONLY a JSON array of device serials needing PATCH to stdout.
Removed devices are reported as notices on stderr and are not deployed.
"""
import argparse
import json
import subprocess
import sys

import yaml


def git_file(ref, path):
    result = subprocess.run(
        ['git', 'show', f'{ref}:{path}'],
        capture_output=True, text=True, check=False,
    )
    return result.stdout if result.returncode == 0 else None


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


def detect_changes(before, after):
    removed = sorted(set(before) - set(after))
    changed = sorted(
        serial for serial in after
        if serial not in before or before[serial]['variables'] != after[serial]['variables']
    )
    return changed, removed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--environment', required=True, choices=('nonprod', 'prod'))
    parser.add_argument('--before', required=True)
    parser.add_argument('--after', required=True)
    args = parser.parse_args()

    path = f'environments/{args.environment}/variables.yml'
    current = git_file(args.after, path)
    if current is None:
        raise ValueError(f'{path} absent at selected commit')
    before = parse_devices(git_file(args.before, path), 'previous')
    after = parse_devices(current, 'current')
    changed, removed = detect_changes(before, after)

    if removed:
        print(
            '[NOTICE] Removed from variables.yml (no Central API deletion performed): '
            + ', '.join(removed), file=sys.stderr,
        )
    # Keep stdout machine-readable for SERIALS=$(python ...).
    print(json.dumps(changed))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'[FAIL] Device change detection: {exc}', file=sys.stderr)
        sys.exit(1)
