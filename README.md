# DAMON Perf Physical-Address Sample Producer Test Harness

Build and run a 2-NUMA x86-64 Linux guest on stock `qemu-system-x86_64`
to validate DAMON's perf physical-address sample producer (`hw_sample`),
`damo` policy generation, `node_eligible_mem_bp` push-pull target ratio
steering, and `damon:damos_quota_goal` tracing.

## Submodules

- `linux`: `damon-perf-sources-v5` on `sj/damon/next` (the 6-patch
  hardware-sampled perf producer RFC v5 plus the companion
  `node_eligible_mem_bp`, `damos_quota_goal` tracepoint, and
  report-queue hardening patches).
- `damo`: `damon-hw-sampling-v5` (`reports/producers/<N>/perf_event/`
  and `filter_producer_id` support).

## Host requirements

A Linux `x86_64` host, plus stock `qemu-system-x86_64` (TCG; no
nested KVM or special hardware required):

```text
git build-essential python3 flex bison bc perl curl cpio gzip
libelf-dev libssl-dev qemu-system-x86
```

## Quick start

```sh
git clone https://github.com/ravis-opensrc/damon-perf-sources.git
cd damon-perf-sources
./run.sh --check
./run.sh
```

No separate submodule step is needed: `run.sh` initializes the
`linux` and `damo` submodules at their pinned commits on first build.

Useful options:

```sh
./run.sh --kunit                       # Also run DAMON KUnit tests
./run.sh --targets 6000,8000,3000      # Custom 3-phase Node-0 target_bp sequence
./run.sh --phase-secs 25,20,25         # Custom per-phase durations (seconds)
./run.sh --no-launch                   # Build bzImage, damo plan, and initramfs only
./run.sh --rebuild                     # Force a clean kernel rebuild
```

## What the VM run verifies

1. **Reports & producer ABI:** Per-counter perf stats, monotonic
   `producer_id`, legacy `user_report` submit, `-EINVAL` validation
   (`sample_period_events=1`, invalid event names), and `-EBUSY` guards while
   armed (`nr_producers` resize and `perf_event/type` writes).
2. **`damo` integration:** Runs `damo`'s unit tests, round-trips
   `configs/policy.json` through `damo`'s parser and sysfs writer, and
   translates the pinned numeric perf model to v6 named events and
   `sample_period_events`, omits implicit `sample_phys_addr`, and replays
   the generated writes inside the guest.
3. **3-phase `node_eligible_mem_bp` push-pull migration:** Starts a
   2-NUMA hot/cold workload (`32 MiB` hot + `32 MiB` cold allocated on
   Node 1) sampled via `PERF_COUNT_SW_PAGE_FAULTS_MIN` into an
   `hw_sample` perf producer, and dynamically updates `target_bp` three
   times (`6000/4000` -> `8000/2000` -> `3000/7000`), verifying hot
   pages track the target while cold pages remain on Node 1 and
   `damon:damos_quota_goal` trace events fire.
4. **Producer isolation:** Updates `filter_producer_id` to a non-matching
   ID (`999999`), verifies zero bytes migrated while `submit_ok` keeps
   increasing, and disarms cleanly.

## License

This harness is [GPL-3.0-only](LICENSE). The `linux` and `damo`
submodules retain their own licenses.
