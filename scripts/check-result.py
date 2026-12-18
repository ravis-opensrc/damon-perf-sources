#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Parse guest serial log and verify ABI checks, 3-phase target_bp movement,
producer isolation, and clean completion markers.
"""
import re
import sys


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: check-result.py SERIAL_LOG')

    text = open(sys.argv[1], 'r', errors='replace').read()
    required = [
        'CHECK_ABSENT sample_weight_struct=0',
        'CHECK_ABSENT sample_phys_addr=0',
        'CHECK1 PASS',
        'CHECK_ISOLATION PASS',
        'DAMON_PERF_SOURCES_E2E PASS',
    ]
    missing = [m for m in required if m not in text]
    if missing:
        print('RESULT FAIL: missing markers: %s' % ', '.join(missing), file=sys.stderr)
        sys.exit(1)

    phase_re = re.compile(
        r'PHASE_SUMMARY phase=(p[123]) target_pull=(\d+) target_push=(\d+) '
        r'hot_near_bp=(\d+) peak_hot_near_bp=(\d+) cold_n0=(\d+) cold_n1=(\d+) '
        r'ring_dropped=(\d+)'
    )
    phases = {}
    for m in phase_re.finditer(text):
        phases[m.group(1)] = {
            'target_pull': int(m.group(2)),
            'target_push': int(m.group(3)),
            'hot_near_bp': int(m.group(4)),
            'peak_hot_near_bp': int(m.group(5)),
            'cold_n0': int(m.group(6)),
            'cold_n1': int(m.group(7)),
            'ring_dropped': int(m.group(8)),
        }

    if set(phases.keys()) != {'p1', 'p2', 'p3'}:
        print('RESULT FAIL: expected 3 phase summaries, got %s' % sorted(phases.keys()),
              file=sys.stderr)
        sys.exit(1)

    p1, p2, p3 = [phases[name] for name in ('p1', 'p2', 'p3')]
    errors = []
    if any(p['ring_dropped'] for p in phases.values()):
        errors.append('perf ring drops')
    if p1['target_pull'] > 0 and p1['peak_hot_near_bp'] <= 2000:
        errors.append('initial hot migration absent')
    if (p2['target_pull'] > p1['target_pull'] and
            p2['peak_hot_near_bp'] <= p1['hot_near_bp']):
        errors.append('higher target did not increase hot placement')
    if (p3['target_pull'] < p2['target_pull'] and
            p3['hot_near_bp'] >= p2['peak_hot_near_bp']):
        errors.append('lower target did not reduce hot placement')
    if p3['cold_n1'] <= p3['cold_n0']:
        errors.append('cold pages not retained on node 1')
    isolation = re.search(
        r'CHECK_ISOLATION PASS s0_delta=0 s1_delta=0 submit_ok_delta=(\d+)', text)
    if not isolation or int(isolation.group(1)) <= 0:
        errors.append('missing positive producer activity during isolation')
    if 'DAMON_PERF_SOURCES_E2E FAIL' in text:
        errors.append('guest failure marker')
    if errors:
        raise SystemExit('RESULT FAIL: ' + ', '.join(errors))

    ev_m = re.search(r'TOTAL_DAMOS_QUOTA_GOAL_EVENTS=(\d+)', text)
    goal_events = int(ev_m.group(1)) if ev_m else 0
    if goal_events <= 0:
        print('RESULT FAIL: expected > 0 damos_quota_goal trace events, got %d' % goal_events,
              file=sys.stderr)
        sys.exit(1)

    print('=== DAMON perf-sources 3-Phase Target BP Summary ===')
    for pname in ('p1', 'p2', 'p3'):
        d = phases[pname]
        print('  %s: target_pull=%d target_push=%d -> hot_near_bp=%d (peak=%d) '
              'cold_n0=%d cold_n1=%d ring_dropped=%d' % (
                  pname, d['target_pull'], d['target_push'], d['hot_near_bp'],
                  d['peak_hot_near_bp'], d['cold_n0'], d['cold_n1'], d['ring_dropped']))
    print('  damos_quota_goal trace events: %d' % goal_events)
    print('RESULT PASS')


if __name__ == '__main__':
    main()
