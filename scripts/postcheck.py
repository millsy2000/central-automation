"""Aruba Central Classic post-deployment / current-state verification.

Works with the existing precheck.py baseline and network_checks.py.
No audit-event correlation and no requirement for a template hash change.

Modes:
  deploy   : Poll health and intended state after a deployment.
  validate : Poll current health and intended state without a deployment.

Caveat: healthy Central status and matching Central variables do not prove
that a particular deployment completed or that the switch running config
contains every intended command.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import yaml
from central_api import CentralAPI
from network_checks import check_device_connectivity, get_configuration_health

ROOT = Path(__file__).resolve().parent.parent
FAILURE_MARKER = 'note: config push failed.'
MAC_RE = re.compile(r'^(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$')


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
            raise ValueError(f'Invalid variables for {serial}')
        result[serial] = entry['variables']
    return result


def unwrap_variables(payload, serial):
    if not isinstance(payload, dict) or payload.get('device_serial') != serial:
        raise ValueError('Unexpected device variable response or serial mismatch')
    data = payload.get('data')
    if not isinstance(data, dict) or not isinstance(data.get('variables'), dict):
        raise ValueError('Unexpected device variable response schema')
    return data['variables']


def normalise_variable(value):
    if isinstance(value, str) and MAC_RE.fullmatch(value):
        return value.lower()
    return value


def sanitise_error(text):
    """Conservative redaction; never include raw configuration sections."""
    lines = []
    for line in str(text).splitlines():
        if re.search(r'(?i)password|secret|token|private.key|community', line):
            lines.append('[REDACTED]')
        else:
            lines.append(line[:400])
    return '\n'.join(lines)[:2500]


def check_once(api, baseline, device, desired):
    serial, group = device['serial'], baseline['group']
    connectivity = check_device_connectivity(api, serial, group)
    config = get_configuration_health(api, serial, group,
                                      template=baseline['template'],
                                      include_failure_details=False)
    summary, health = config['summary'], config['health']
    evidence = {
        'template_hash_before': device.get('configuration_baseline', {}).get('template_hash'),
        'template_hash_after': summary.get('template_hash'),
    }
    reasons = []
    if connectivity['status'] != 'PASS':
        reasons.append('Connectivity/group verification not yet healthy')

    # Fetch details only when Central reports a configuration/template error.
    config_error = summary.get('configuration_error') is True
    template_error = summary.get('template_error') is True
    if config_error or template_error:
        details = get_configuration_health(api, serial, group,
                                           template=baseline['template'],
                                           include_failure_details=True)
        error_text = details['health'].get('error_details', '')
        if error_text:
            evidence['configuration_error_details'] = sanitise_error(error_text)
        if FAILURE_MARKER in error_text.lower():
            reasons.append('Central reports a failed configuration push')
            evidence['failure_marker_seen'] = True
            return {
                "serial": serial,
                "state": "FAILED",
                "reasons": reasons,
                "connectivity": connectivity["status"],
                "configuration_health": health["status"],
                "evidence": evidence
            }
        else:
            reasons.append('Central reports an error; deployment may still be processing')
            evidence["failure_marker_seen"] = True
            
    elif health['status'] != 'SUCCESS':
        reasons.append(health['reason'])

    if baseline['operation'] == 'variables':
        actual = unwrap_variables(api.get_device_variables(serial), serial)
        mismatched = [key for key, value in desired[serial].items()
                      if key not in actual or normalise_variable(actual[key]) != normalise_variable(value)]
        evidence['variable_keys_checked'] = sorted(desired[serial])
        evidence['mismatched_variable_keys'] = sorted(mismatched)
        if mismatched:
            reasons.append('Expected device variables not yet present in Central')

    # A changed hash is useful metadata, but is not mandatory.
    evidence['template_hash_changed'] = (
        evidence['template_hash_before'] != evidence['template_hash_after']
        if evidence['template_hash_before'] and evidence['template_hash_after'] else None
    )
    return {
        'serial': serial,
        'state': 'HEALTHY' if not reasons else 'PENDING',
        'reasons': reasons,
        'connectivity': connectivity['status'],
        'configuration_health': health['status'],
        'evidence': evidence,
    }


def run(baseline_path, mode, timeout, interval, healthy_samples, output):
    baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
    devices = baseline.get('devices', [])
    operation = baseline.get('operation')
    if not devices or operation not in ('template', 'variables'):
        raise ValueError('Invalid baseline or deployment operation')
    serials = [d['serial'] for d in devices]
    if len(set(serials)) != len(serials):
        raise ValueError('Duplicate serials in baseline')
    desired = {}
    if operation == 'variables':
        desired = expected_variables(baseline['environment'])
        if set(desired) != set(serials):
            raise ValueError('Variable targets differ from baseline')

    api = CentralAPI()
    deadline = time.monotonic() + timeout
    streaks = {serial: 0 for serial in serials}
    final = {}
    attempts = 0
    while True:
        attempts += 1
        print(f'[CHECK {attempts}] mode={mode}', flush=True)
        for device in devices:
            serial = device['serial']
            if final.get(serial, {}).get("state") in ("PASS", "FAILED"):
                continue
            result = check_once(api, baseline, device, desired)
            if result['state'] == 'HEALTHY':
                streaks[serial] += 1
                result['state'] = 'PASS' if streaks[serial] >= healthy_samples else 'PENDING'
                if result['state'] == 'PENDING':
                    result['reasons'] = [f'Healthy observation {streaks[serial]}/{healthy_samples}']
            else:
                streaks[serial] = 0
            result['healthy_observations'] = streaks[serial]
            final[serial] = result
            print(f"  {serial}: {result['state']} "
                  f"(connectivity={result['connectivity']}, "
                  f"configuration={result['configuration_health']})", flush=True)
            for reason in result['reasons']:
                print(f'    {reason}', flush=True)
            if result['evidence'].get('failure_marker_seen'):
                print("    [FAIL] Central configuration push failed.", flush=True)
                details = result["evidence"].get("configuration_error_details")
                if details:
                    print(details, flush=True)
                
        if any(final[s]["state"] == "FAILED" for s in serials):
            print(
                "[FAIL] Explicit configuration push failure detected.",
                flush=True
            )
            break
        if all(final[s]['state'] == 'PASS' for s in serials):
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print('[TIMEOUT] Verification did not reach confirmed health.', flush=True)
            break
        sleep_for = min(interval, remaining)
        print(f'[WAIT] Next check in {sleep_for:.0f}s ({remaining:.0f}s remaining).', flush=True)
        time.sleep(sleep_for)

    results = []
    for serial in serials:
        result = final[serial]
        if result['state'] != 'PASS':
            result['state'] = 'FAILED'
            result['reasons'].append('Verification timed out')
        results.append(result)
    status = 'PASS' if all(r['state'] == 'PASS' for r in results) else 'FAIL'
    report = {
        'environment': baseline['environment'], 'group': baseline['group'],
        'operation': operation, 'mode': mode, 'status': status,
        'verification_scope': 'Central current-state health; not confirmed switch running-config convergence',
        'attempts': attempts, 'devices': results,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(f'[RESULT] {status}; report: {output}', flush=True)
    return 0 if status == 'PASS' else 1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--baseline', default='deployment-baseline.json')
    parser.add_argument('--mode', choices=('deploy', 'validate'), default='deploy')
    parser.add_argument('--timeout', type=int, default=360)
    parser.add_argument('--interval', type=int, default=10)
    parser.add_argument('--healthy-samples', type=int, default=2)
    parser.add_argument('--output', default='deployment-results.json')
    args = parser.parse_args()
    if min(args.timeout, args.interval, args.healthy_samples) < 1:
        parser.error('timeout, interval and healthy-samples must be positive')
    try:
        return run(Path(args.baseline), args.mode, args.timeout,
                   args.interval, args.healthy_samples, Path(args.output))
#    except Exception as exc:
#        # Do not print raw HTTP exception URLs or configuration bodies.
#        print(f'[FAIL] Postcheck encountered an error ({type(exc).__name__}).', file=sys.stderr)
#        return 1
    except Exception as exc:
    
        print(
            f"[FAIL] Postcheck error type: {type(exc).__name__}",
            file=sys.stderr
        )
    
        print(
            f"[FAIL] Error details: {str(exc)}",
            file=sys.stderr
        )
    
        return 1

if __name__ == '__main__':
    sys.exit(main())