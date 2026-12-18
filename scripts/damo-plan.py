#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Generate a DAMON policy via the damo submodule and export its ordered
sysfs write plan (with symbolic placeholders for live VM NUMA ranges and
kernel-assigned producer_id).
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

SENTINEL_N0_START = 1110004096
SENTINEL_N0_END = 1110536870912
SENTINEL_N1_START = 2220536870912
SENTINEL_N1_END = 2221073606656
SENTINEL_PROD_ID = 987654


def touch(path, content='0\n'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        f.write(content)


def build_producer_dir(pdir, pid):
    touch(os.path.join(pdir, 'producer_id'), '%d\n' % pid)
    touch(os.path.join(pdir, 'producer_state'), 'off\n')
    touch(os.path.join(pdir, 'report_type'), 'user_report\n')
    touch(os.path.join(pdir, 'addr_start'), '0\n')
    touch(os.path.join(pdir, 'addr_end'), '0\n')
    pe = os.path.join(pdir, 'perf_event')
    for attr in [
        'type', 'config', 'config1', 'config2',
        'sample_period', 'freq', 'sample_freq',
        'sample_phys_addr', 'precise_ip', 'wakeup_events',
        'exclude_kernel', 'exclude_hv', 'single_instance', 'stats',
    ]:
        touch(os.path.join(pe, attr), '0\n')


def build_probe_filter_dir(fdir):
    for f in ['type', 'matching', 'allow', 'path', 'min', 'max',
              'filter_report_type', 'filter_producer_id']:
        touch(os.path.join(fdir, f), '0\n')


def build_probe_dir(pdir):
    touch(os.path.join(pdir, 'weight'), '1\n')
    touch(os.path.join(pdir, 'preps', 'nr_preps'), '0\n')
    touch(os.path.join(pdir, 'filters', 'nr_filters'), '0\n')


def build_scheme_filter_dir(fdir):
    for f in ['type', 'matching', 'allow', 'memcg_path',
              'addr_start', 'addr_end', 'damon_target_idx',
              'min', 'max']:
        touch(os.path.join(fdir, f), '0\n')


def build_goal_dir(gdir):
    for f in ['target_metric', 'complement', 'nid', 'path',
              'target_value', 'current_value']:
        touch(os.path.join(gdir, f), '0\n')


def build_scheme_dir(sdir):
    touch(os.path.join(sdir, 'action'), 'stat\n')
    touch(os.path.join(sdir, 'apply_interval_us'), '0\n')
    touch(os.path.join(sdir, 'target_nid'), '0\n')
    touch(os.path.join(sdir, 'dests', 'nr_dests'), '0\n')
    ap = os.path.join(sdir, 'access_pattern')
    for sub in ['sz', 'nr_accesses', 'age']:
        touch(os.path.join(ap, sub, 'min'), '0\n')
        touch(os.path.join(ap, sub, 'max'), '0\n')
    q = os.path.join(sdir, 'quotas')
    for f in ['ms', 'bytes', 'reset_interval_ms', 'effective_bytes',
              'fail_charge_num', 'fail_charge_denom', 'goal_tuner']:
        touch(os.path.join(q, f), '0\n')
    touch(os.path.join(q, 'goals', 'nr_goals'), '0\n')
    for f in ['sz_permil', 'nr_accesses_permil', 'age_permil']:
        touch(os.path.join(q, 'weights', f), '0\n')
    wm = os.path.join(sdir, 'watermarks')
    for f in ['metric', 'interval_us', 'high', 'mid', 'low']:
        touch(os.path.join(wm, f), '0\n')
    for fdir in ['filters', 'core_filters', 'ops_filters']:
        touch(os.path.join(sdir, fdir, 'nr_filters'), '0\n')
    st = os.path.join(sdir, 'stats')
    for f in ['nr_tried', 'sz_tried', 'nr_applied', 'sz_applied',
              'sz_ops_filter_passed', 'qt_exceeds', 'nr_snapshots',
              'max_nr_snapshots']:
        touch(os.path.join(st, f), '0\n')


def build_target_dir(tdir):
    touch(os.path.join(tdir, 'pid_target'), '0\n')
    touch(os.path.join(tdir, 'obsolete_target'), 'N\n')
    touch(os.path.join(tdir, 'regions', 'nr_regions'), '0\n')


def build_context_dir(cdir):
    touch(os.path.join(cdir, 'operations'), 'paddr\n')
    touch(os.path.join(cdir, 'addr_unit'), '1\n')
    touch(os.path.join(cdir, 'pause'), 'N\n')
    ma = os.path.join(cdir, 'monitoring_attrs')
    for f in ['sample_us', 'aggr_us', 'update_us']:
        touch(os.path.join(ma, 'intervals', f), '0\n')
    for f in ['access_bp', 'aggrs', 'min_sample_us', 'max_sample_us']:
        touch(os.path.join(ma, 'intervals', 'intervals_goal', f), '0\n')
    for f in ['min', 'max']:
        touch(os.path.join(ma, 'nr_regions', f), '0\n')
    touch(os.path.join(ma, 'probes', 'nr_probes'), '0\n')
    touch(os.path.join(ma, 'sample', 'primitives', 'page_table'), 'Y\n')
    touch(os.path.join(ma, 'sample', 'primitives', 'page_fault'), 'N\n')
    touch(os.path.join(ma, 'sample', 'filters', 'nr_filters'), '0\n')
    touch(os.path.join(cdir, 'targets', 'nr_targets'), '0\n')
    touch(os.path.join(cdir, 'schemes', 'nr_schemes'), '0\n')


def build_kdamond_dir(kdir):
    touch(os.path.join(kdir, 'state'), 'off\n')
    touch(os.path.join(kdir, 'pid'), '-1\n')
    touch(os.path.join(kdir, 'refresh_ms'), '0\n')
    touch(os.path.join(kdir, 'contexts', 'nr_contexts'), '0\n')


def substitute_sentinels(val):
    repl = {
        str(SENTINEL_N0_START): '__N0_START__',
        str(SENTINEL_N0_END): '__N0_END__',
        str(SENTINEL_N1_START): '__N1_START__',
        str(SENTINEL_N1_END): '__N1_END__',
        str(SENTINEL_PROD_ID): '__PROD0_ID__',
    }
    return repl.get(val, val)


def v6_perf_write(path, value):
    """Translate the pinned damo model at the kernel write boundary."""
    if '/perf_event/' not in path:
        return path, value
    attr = path.rsplit('/', 1)[-1]
    if attr == 'sample_phys_addr':
        if value != '1':
            raise ValueError('v6 requires implicit physical address sampling')
        return None
    if attr == 'sample_period':
        path += '_events'
    elif attr == 'type':
        if value != '1':
            raise ValueError('this harness supports software events only')
        value = 'software'
    elif attr == 'config':
        if value != '5':
            raise ValueError('this harness supports minor-faults only')
        value = 'minor-faults'
    return path, value


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--damo-src', required=True)
    ap.add_argument('--policy', required=True)
    ap.add_argument('--out-json', required=True)
    ap.add_argument('--out-writes', required=True)
    ap.add_argument('--out-env', required=True)
    ap.add_argument('--targets', default='')
    ap.add_argument('--phase-secs', default='')
    args = ap.parse_args()

    sys.path.insert(0, os.path.abspath(args.damo_src))
    import _damo_fs
    import _damon
    import _damon_args
    import _damon_report
    import _damon_sysfs

    with open(args.policy, 'r') as f:
        cfg = json.load(f)

    phases = cfg['phases']
    if args.targets:
        parts = [int(x) for x in args.targets.split(',')]
        if len(parts) != 3 or any(p < 0 or p > 10000 for p in parts):
            raise SystemExit('--targets must be three comma-separated bp values in 0..10000')
        for idx, pval in enumerate(parts):
            phases[idx]['pull_target_bp'] = pval
            phases[idx]['push_target_bp'] = 10000 - pval
    if args.phase_secs:
        secs = [int(x) for x in args.phase_secs.split(',')]
        if len(secs) != 3 or any(s <= 0 for s in secs):
            raise SystemExit('--phase-secs must be three positive integers')
        for idx, sval in enumerate(secs):
            phases[idx]['duration_s'] = sval

    pe_cfg = cfg['producer']['perf_event']
    mon = cfg['monitoring']
    q_cfg = cfg['quotas']
    p1 = phases[0]

    producer = _damon_report.Producer(
        state=_damon_report.producer_state_on,
        report_type=cfg['producer']['report_type'],
        perf_event=_damon_report.DamonPerfEventAttr(
            type=pe_cfg['type'],
            config=pe_cfg['config'],
            sample_period=pe_cfg['sample_period'],
            freq=pe_cfg['freq'],
            sample_phys_addr=pe_cfg['sample_phys_addr'],
            exclude_kernel=pe_cfg['exclude_kernel'],
            exclude_hv=pe_cfg['exclude_hv'],
        ),
    )

    def make_scheme(target_nid, goal_nid, target_bp):
        return _damon.Damos(
            action='migrate_hot',
            target_nid=target_nid,
            access_pattern=_damon.DamosAccessPattern(
                sz_bytes=['4096', 'max'],
                nr_accesses=['0%', '100%'],
                nr_accesses_unit=_damon.unit_percent,
                age=['0', 'max'],
                age_unit=_damon.unit_aggr_intervals,
            ),
            quotas=_damon.DamosQuotas(
                sz_bytes=q_cfg['sz_bytes'],
                reset_interval_ms=q_cfg['reset_interval_ms'],
                goals=[_damon.DamosQuotaGoal(
                    metric=_damon.qgoal_node_eligible_mem_bp,
                    nid=goal_nid,
                    target_value=str(target_bp),
                )],
                goal_tuner=q_cfg['goal_tuner'],
            ),
            filters=[_damon.DamosFilter(
                filter_type='probe_hits_wsum',
                matching=False,
                allow=False,
                probe_hits_wsum_range=[
                    str(mon['probe_hits_wsum_min']),
                    str(mon['probe_hits_wsum_max']),
                ],
            )],
        )

    kdamond = _damon.Kdamond(
        state='off',
        pid=None,
        contexts=[_damon.DamonCtx(
            ops='paddr',
            targets=[_damon.DamonTarget(
                pid=None,
                regions=[
                    _damon.DamonRegion(SENTINEL_N0_START, SENTINEL_N0_END),
                    _damon.DamonRegion(SENTINEL_N1_START, SENTINEL_N1_END),
                ],
            )],
            intervals=_damon.DamonIntervals(
                sample=mon['sample_us'],
                aggr=mon['aggr_us'],
                ops_update=mon['ops_update_us'],
            ),
            nr_regions=_damon.DamonNrRegionsRange(
                mon['min_nr_regions'], mon['max_nr_regions']),
            probes=[_damon.DamonProbe(
                preps=[],
                filters=[_damon.DamonFilter(
                    filter_type='report_made',
                    matching=True,
                    allow=True,
                    filter_report_type='hw_sample',
                    filter_producer_id=SENTINEL_PROD_ID,
                )],
                weight=mon['probe_weight'],
            )],
            schemes=[
                make_scheme(0, 0, p1['pull_target_bp']),
                make_scheme(1, 1, p1['push_target_bp']),
            ],
        )],
    )

    spec = {
        'kdamonds': [kdamond.to_kvpairs()],
        'report_producers': [producer.to_kvpairs()],
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, 'w') as f:
        json.dump(spec, f, indent=2)
        f.write('\n')

    # Round-trip through JSON and damo's real kvpairs parser + sysfs writer
    # against a mock tree (no PyYAML dependency required).
    with open(args.out_json, 'r') as f:
        parsed = json.load(f)
    producers = [_damon_report.Producer.from_kvpairs(kv)
                 for kv in parsed['report_producers']]
    kdamonds = [_damon.Kdamond.from_kvpairs(kv)
                for kv in parsed['kdamonds']]

    tmpdir = tempfile.mkdtemp(prefix='damo-plan-mock-')
    try:
        admin = os.path.join(tmpdir, 'kernel/mm/damon/admin')
        touch(os.path.join(admin, 'kdamonds', 'nr_kdamonds'), '0\n')
        touch(os.path.join(admin, 'reports', 'producers', 'nr_producers'), '0\n')

        _damon_sysfs.sysfs_root = tmpdir
        writes = []
        next_prod_id = [1]
        orig_write = _damo_fs.write_file

        def materialize_children(filepath, val_int):
            parent = os.path.dirname(filepath)
            base = os.path.basename(filepath)
            for idx in range(val_int):
                cdir = os.path.join(parent, str(idx))
                if base == 'nr_producers':
                    build_producer_dir(cdir, next_prod_id[0])
                    next_prod_id[0] += 1
                elif base == 'nr_kdamonds':
                    build_kdamond_dir(cdir)
                elif base == 'nr_contexts':
                    build_context_dir(cdir)
                elif base == 'nr_targets':
                    build_target_dir(cdir)
                elif base == 'nr_regions':
                    touch(os.path.join(cdir, 'start'), '0\n')
                    touch(os.path.join(cdir, 'end'), '0\n')
                elif base == 'nr_probes':
                    build_probe_dir(cdir)
                elif base == 'nr_schemes':
                    build_scheme_dir(cdir)
                elif base == 'nr_goals':
                    build_goal_dir(cdir)
                elif base == 'nr_filters':
                    if '/probes/' in parent:
                        build_probe_filter_dir(cdir)
                    elif '/schemes/' in parent:
                        build_scheme_filter_dir(cdir)

        phase_tag = ['PRODUCER_START']

        def hooked_write(filepath, content):
            rel = os.path.relpath(filepath, tmpdir)
            real_path = '/sys/' + rel
            if 'sample_weight_struct' in real_path:
                raise RuntimeError('forbidden attribute emitted: %s' % real_path)
            val = substitute_sentinels(content.strip())
            translated = v6_perf_write(real_path, val)
            if translated is not None:
                writes.append((phase_tag[0], *translated))
            err_w = orig_write(filepath, content)
            if err_w is not None:
                return err_w
            base = os.path.basename(filepath)
            if base.startswith('nr_'):
                materialize_children(filepath, int(content.strip()))
            return None

        _damo_fs.write_file = hooked_write

        phase_tag[0] = 'PRODUCER_START'
        ids, err = _damon_report.arm_producers(producers)
        if err is not None:
            raise RuntimeError('arm_producers failed: %s' % err)

        phase_tag[0] = 'KDAMOND_STAGE'
        err = _damon_sysfs.write_kdamonds_dir(
            _damon_sysfs.get_kdamonds_dir(), kdamonds)
        if err is not None:
            raise RuntimeError('write_kdamonds_dir failed: %s' % err)

        phase_tag[0] = 'KDAMOND_ON'
        err = _damon_sysfs.turn_damon_on(list(range(len(kdamonds))))
        if err is not None:
            raise RuntimeError('turn_damon_on failed: %s' % err)

        phase_tag[0] = 'STOP'
        err = _damon_sysfs.turn_damon_off(list(range(len(kdamonds))))
        if err is not None:
            raise RuntimeError('turn_damon_off failed: %s' % err)
        err = _damon_report.stop_producers()
        if err is not None:
            raise RuntimeError('stop_producers failed: %s' % err)

        with open(args.out_writes, 'w') as f:
            for ph, p, v in writes:
                f.write('%s\t%s\t%s\n' % (ph, p, v))

        with open(args.out_env, 'w') as f:
            f.write('WORKLOAD_MB=%d\n' % int(cfg.get('workload_mb', 32)))
            for idx, ph in enumerate(phases, 1):
                f.write('P%d_NAME=%s\n' % (idx, ph['name']))
                f.write('P%d_PULL=%d\n' % (idx, int(ph['pull_target_bp'])))
                f.write('P%d_PUSH=%d\n' % (idx, int(ph['push_target_bp'])))
                f.write('P%d_SECS=%d\n' % (idx, int(ph['duration_s'])))

        print('DAMO_PLAN_OK writes=%d producer_ids=%s' % (len(writes), ids))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == '__main__':
    main()
