"""Post-deployment verification using Aruba Central Classic configuration health.

Requires central_api.py and network_checks.py in the same scripts directory.
Run after precheck.py and deploy.py. No audit-event correlation is used.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml
from central_api import CentralAPI
from network_checks import check_device_connectivity, get_configuration_health, SUCCESS

ROOT = Path(__file__).resolve().parent.parent


def redact_error(text):
    """Best-effort masking for CLI errors. Review reports before sharing."""
    lines = []
    for line in str(text).splitlines():
        if re.search(r"(?i)\b(password|secret|token|private.key)\b", line):
            lines.append('[REDACTED: possible credential-bearing line]')
        else:
            lines.append(line[:500])
    return '\n'.join(lines)[:3000]


def expected_variables(environment):
    path = ROOT / 'environments' / environment / 'variables.yml'
    with path.open(encoding='utf-8') as stream:
        data = yaml.safe_load(stream) or {}
    devices = data.get('devices', {})
    if not isinstance(devices, dict):
        raise ValueError('Invalid variables inventory')
    result = {}
    for serial, entry in devices.items():
        if not isinstance(entry, dict) or not isinstance(entry.get('variables'), dict):
            raise ValueError(f'Invalid variables entry for {serial}')
        result[serial] = entry['variables']
    return result


def unwrap_variables(payload, serial):
    if not isinstance(payload, dict) or payload.get('device_serial') != serial:
        raise ValueError('Unexpected device variable response or serial mismatch')
    data = payload.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('variables'), dict):
        raise ValueError('Unexpected device variable response schema')
    return data['variables']


def check_once(api, baseline, device, desired, allow_unchanged_hash):
    serial, group = device['serial'], baseline['group']
    connectivity = check_device_connectivity(api, serial, group)
    config = get_configuration_health(api, serial, group,
                                      template=baseline['template'],
                                      include_failure_details=False)
    health, summary = config['health'], config['summary']
    reasons = []
    evidence = {'template_hash_before': device.get('configuration_baseline', {}).get('template_hash'),
                'template_hash_after': summary.get('template_hash')}
    if connectivity['status'] != 'PASS':
        reasons.append('Connectivity/group check failed')
    if health['status'] != SUCCESS:
        reasons.append(health['reason'])

    # A definite Central configuration error is terminal, not a reason to poll
    # until the timeout. Obtain detailed errors only in this case.
    error_flag = summary.get('configuration_error') is True or summary.get('template_error') is True
    if error_flag:
        try:
            details = get_configuration_health(api, serial, group,
                                               template=baseline['template'],
                                               include_failure_details=True)
            text = details['health'].get('error_details', '')
            if text:
                evidence['configuration_error_details'] = redact_error(text)
        except Exception:
            evidence['configuration_error_details'] = 'Details unavailable'
        return {'serial': serial, 'state': 'FAILED', 'reasons': reasons,
                'connectivity': connectivity['status'], 'health': health['status'],
                'evidence': evidence}

    if baseline['operation'] == 'template':
        old_hash, new_hash = evidence['template_hash_before'], evidence['template_hash_after']
        if not old_hash or not new_hash:
            reasons.append('Template hash missing')
        elif old_hash == new_hash and not allow_unchanged_hash:
            reasons.append('Waiting for template hash change')
        elif old_hash == new_hash:
            evidence['note'] = 'Unchanged hash: only configuration health verified'
    else:
        actual = unwrap_variables(api.get_device_variables(serial), serial)
        mismatched = [key for key, value in desired[serial].items() if actual.get(key) != value]
        evidence['variable_keys_checked'] = sorted(desired[serial])
        evidence['mismatched_variable_keys'] = sorted(mismatched)
        if mismatched:
            reasons.append('Waiting for expected variable values in Central')

    # Connectivity failure or unknown health may recover during polling.
    state = 'PASS' if not reasons else 'PENDING'
    return {'serial': serial, 'state': state, 'reasons': reasons,
            'connectivity': connectivity['status'], 'health': health['status'],
            'evidence': evidence}


def run(baseline_path, timeout, interval, output, allow_unchanged_hash):
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    devices = baseline.get('devices', [])
    operation = baseline.get('operation')
    if not devices or operation not in ('template', 'variables'):
        raise ValueError('Invalid deployment baseline')
    desired = {}
    if operation == 'variables':
        desired = expected_variables(baseline['environment'])
        if set(desired) != {d['serial'] for d in devices}:
            raise ValueError('Variable targets differ from baseline')
    api = CentralAPI()
    deadline = time.monotonic() + timeout
    attempts = 0
    latest = {}
    while True:
        attempts += 1
        print(f'[CHECK {attempts}] Checking {len(devices)} device(s)...', flush=True)
        for device in devices:
            serial = device['serial']
            if latest.get(serial, {}).get('state') in ('PASS', 'FAILED'):
                continue
            result = check_once(api, baseline, device, desired, allow_unchanged_hash)
            latest[serial] = result
            print(f"  {serial}: {result['state']} "
                  f"(connectivity={result['connectivity']}, health={result['health']})", flush=True)
            for reason in result['reasons']:
                print(f'    {reason}', flush=True)
            if result['state'] == 'FAILED' and result['evidence'].get('configuration_error_details'):
                print('    Central configuration error:', flush=True)
                print(result['evidence']['configuration_error_details'], flush=True)
        if all(latest[d['serial']]['state'] in ('PASS', 'FAILED') for d in devices):
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print('[TIMEOUT] Verification did not reach a terminal state.', flush=True)
            break
        print(f'[WAIT] Rechecking in {min(interval, remaining):.0f}s; {remaining:.0f}s remaining.', flush=True)
        time.sleep(min(interval, remaining))

    results = []
    for device in devices:
        result = latest[device['serial']]
        if result['state'] == 'PENDING':
            result['state'] = 'FAILED'
            result['reasons'].append('Verification timed out')
        results.append(result)
    status = 'PASS' if all(r['state'] == 'PASS' for r in results) else 'FAIL'
    report = {'environment': baseline['environment'], 'group': baseline['group'],
              'operation': operation, 'status': status, 'attempts': attempts,
              'devices': results}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(f'[RESULT] {status}; report: {output}', flush=True)
    return 0 if status == 'PASS' else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', default='deployment-baseline.json')
    parser.add_argument('--output', default='deployment-results.json')
    parser.add_argument('--timeout', type=int, default=180)
    parser.add_argument('--interval', type=int, default=15)
    parser.add_argument('--allow-unchanged-hash', action='store_true')
    args = parser.parse_args()
    if args.timeout < 1 or args.interval < 1:
        parser.error('timeout and interval must be positive')
    try:
        return run(Path(args.baseline), args.timeout, args.interval,
                   Path(args.output), args.allow_unchanged_hash)
    except Exception as exc:
        print(f'[FAIL] Postcheck: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())