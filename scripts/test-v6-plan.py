#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Cheap regression checks for the v6 write boundary and serial parser."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('plan', ROOT / 'damo-plan.py')
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)


class V6HarnessTests(unittest.TestCase):
    def test_translation(self):
        prefix = '/sys/kernel/mm/damon/admin/reports/producers/0/perf_event/'
        for attr, val, expected in (
                ('type', '1', ('type', 'software')),
                ('config', '5', ('config', 'minor-faults')),
                ('sample_period', '1009', ('sample_period_events', '1009'))):
            self.assertEqual(plan.v6_perf_write(prefix + attr, val),
                             (prefix + expected[0], expected[1]))
        self.assertIsNone(plan.v6_perf_write(prefix + 'sample_phys_addr', '1'))
        for attr, value in [('type', '0'), ('config', '2'), ('sample_phys_addr', '0')]:
            with self.assertRaises(ValueError):
                plan.v6_perf_write(prefix + attr, value)
        self.assertEqual(plan.v6_perf_write('/sys/state', 'on'), ('/sys/state', 'on'))

    def test_serial_parser(self):
        lines = ['CHECK_ABSENT sample_weight_struct=0',
                 'CHECK_ABSENT sample_phys_addr=0', 'CHECK1 PASS',
                 'CHECK_ISOLATION PASS s0_delta=0 s1_delta=0 submit_ok_delta=5',
                 'TOTAL_DAMOS_QUOTA_GOAL_EVENTS=3', 'DAMON_PERF_SOURCES_E2E PASS']
        for name, target, end, peak in [('p1', 6000, 5000, 6000),
                                        ('p2', 8000, 7000, 8000),
                                        ('p3', 3000, 3000, 7000)]:
            lines.append(f'PHASE_SUMMARY phase={name} target_pull={target} '
                         f'target_push={10000-target} hot_near_bp={end} '
                         f'peak_hot_near_bp={peak} cold_n0=0 cold_n1=8192 ring_dropped=0')
        good = '\n'.join(lines)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'serial.log'
            for text, success in [(good, True),
                                  (good.replace('ring_dropped=0', 'ring_dropped=1'), False),
                                  (good.replace('submit_ok_delta=5', 'submit_ok_delta=0'), False),
                                  (good.replace('EVENTS=3', 'EVENTS=0'), False),
                                  (good + '\nDAMON_PERF_SOURCES_E2E FAIL', False)]:
                path.write_text(text)
                result = subprocess.run([sys.executable, str(ROOT / 'check-result.py'), str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
