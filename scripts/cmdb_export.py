"""Generate a simulated CMDB ingestion payload from approved Git inventory.

Does not contact any CMDB. Does not export template variables or credentials.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
GROUP = 'CX-ACCESS-PROD'


def build_records(inventory, serials, commit):
    if inventory.get('environment') != 'prod' or inventory.get('central', {}).get('group') != GROUP:
        raise ValueError('Production inventory/group mismatch')
    devices = inventory.get('devices', [])
    if not isinstance(devices, list):
        raise ValueError('Invalid devices list')
    by_serial = {}
    for device in devices:
        if not isinstance(device, dict) or not device.get('serial') or not device.get('name'):
            raise ValueError('Each device requires name and serial')
        if device['serial'] in by_serial:
            raise ValueError('Duplicate inventory serial')
        by_serial[device['serial']] = device
    if len(serials) != len(set(serials)):
        raise ValueError('Duplicate requested serial')
    unknown = set(serials) - set(by_serial)
    if unknown:
        raise ValueError(f'Serial not found in inventory: {sorted(unknown)}')
    return [{
        'serial_number': serial,
        'name': by_serial[serial]['name'],
        'environment': 'prod',
        'management_platform': 'Aruba Central Classic',
        'central_group': GROUP,
        'template_name': inventory['template']['name'],
        'source_commit': commit,
        'record_action': 'upsert',
    } for serial in serials]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--serial', nargs='+', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--output', default='cmdb-onboarding.json')
    args = parser.parse_args()
    with (ROOT / 'environments/prod/inventory.yml').open(encoding='utf-8') as f:
        inventory = yaml.safe_load(f) or {}
    records = build_records(inventory, args.serial, args.commit)
    payload = {
        'simulation': True,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'records': records,
    }
    Path(args.output).write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    print('SIMULATED CMDB INGESTION PAYLOAD (no CMDB API called)')
    print(json.dumps(payload, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'[FAIL] CMDB export: {exc}', file=sys.stderr)
        sys.exit(1)
