#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
ulimit -n 65536 2>/dev/null || true

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
build=$root/build
prefix=$root/install
jobs=
check=0
launch=1
rebuild=0
full=0
run_kunit=0
targets=
phase_secs=

usage() {
    cat <<'EOF'
Usage: ./run.sh [options]
  --check                  Check host prerequisites and submodule pins
  --no-launch              Build kernel, damo plan, and initramfs only
  --kunit                  Also run DAMON KUnit tests (x86_64) before VM boot
  --rebuild                Force kernel rebuild
  --prefix DIR             Install artifacts in DIR (default: ./install)
  --jobs N                 Limit parallel build jobs
  --full-submodules        Initialize missing submodules without shallow clones
  --targets P1,P2,P3       Three Node-0 target_bp values (default: 6000,8000,3000)
  --phase-secs S1,S2,S3    Three phase durations in seconds (default: 300,300,300)
  --help                   Show this help
EOF
}

die() { printf 'damon-perf-sources: %s\n' "$*" >&2; exit 1; }
require_arg() { [[ $# -gt 1 && -n $2 && $2 != --* ]] || die "$1 requires a value"; }

while (( $# )); do
    case $1 in
        --help|-h) usage; exit 0 ;;
        --check) check=1 ;;
        --no-launch) launch=0 ;;
        --kunit) run_kunit=1 ;;
        --rebuild) rebuild=1 ;;
        --full-submodules) full=1 ;;
        --prefix|--jobs|--targets|--phase-secs)
            require_arg "$@"
            case $1 in
                --prefix) prefix=$2 ;;
                --jobs) jobs=$2 ;;
                --targets) targets=$2 ;;
                --phase-secs) phase_secs=$2 ;;
            esac
            shift ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
done

[[ $(uname -s) == Linux ]] ||
    die "Linux host (x86_64 or arm64 with x86_64 cross-toolchain) is required"
host_arch=$(uname -m)
missing=()
for tool in git make python3 flex bison bc perl curl sha256sum timeout flock tar gzip cpio; do
    command -v "$tool" >/dev/null || missing+=("$tool")
done
if [[ $host_arch == x86_64 ]]; then
    command -v "${CC:-gcc}" >/dev/null || missing+=("${CC:-gcc}")
elif [[ $host_arch == aarch64 ]]; then
    command -v x86_64-linux-gnu-gcc >/dev/null || missing+=("x86_64-linux-gnu-gcc")
else
    die "unsupported host architecture: $host_arch"
fi
if (( launch )); then
    command -v qemu-system-x86_64 >/dev/null || missing+=("qemu-system-x86_64")
fi
if (( ${#missing[@]} )); then
    printf 'Missing prerequisites:\n' >&2
    printf '  - %s\n' "${missing[@]}" >&2
    exit 1
fi

prefix=$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$prefix")
[[ $prefix != / && $prefix != "$root" && $root != "$prefix/"* ]] ||
    die "use a dedicated install prefix"

modules=(linux damo)
check_module() {
    local name=$1 pin actual
    pin=$(git -C "$root" rev-parse "HEAD:$name")
    if [[ ! -e $root/$name/.git ]]; then
        if [[ -d $root/$name && -n $(ls -A -- "$root/$name") ]]; then
            die "$name is uninitialized but its directory is not empty"
        fi
        return
    fi
    actual=$(git -C "$root/$name" rev-parse HEAD)
    [[ $actual == "$pin" ]] || die "$name is at $actual, expected $pin"
    [[ -z $(git -C "$root/$name" status --porcelain --untracked-files=all) ]] ||
        die "$name has local changes; commit or move them before building"
}
for module in "${modules[@]}"; do check_module "$module"; done

if (( check )); then
    printf 'Prerequisites and checkout checks passed. Missing submodules initialize on build.\n'
    exit 0
fi

mkdir -p -- "$build" "$prefix" "$root/logs"
exec 9>"$build/run.lock"
flock -n 9 || die "another build or run owns $build"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
logs=$(mktemp -d "$root/logs/$stamp.XXXXXXXX")

for module in "${modules[@]}"; do
    check_module "$module"
    if [[ ! -e $root/$module/.git ]]; then
        if (( full )); then
            git -C "$root" submodule update --init --no-recommend-shallow -- "$module"
        else
            git -C "$root" submodule update --init --depth 1 -- "$module"
        fi
    fi
    check_module "$module"
done

jobs=${jobs:-$(getconf _NPROCESSORS_ONLN)}
printf 'Logs directory: %s\n' "$logs"

bash "$root/scripts/build-kernel.sh" "$root" "$build" "$prefix" "$jobs" "$rebuild" \
    2>&1 | tee "$logs/build.log"

if (( run_kunit )); then
    kunit_cross=()
    [[ $host_arch == aarch64 ]] && kunit_cross=(--cross_compile=x86_64-linux-gnu-)
    kunit_features=(
        --kconfig_add=CONFIG_SMP=y
        --kconfig_add=CONFIG_NUMA=y
        --kconfig_add=CONFIG_PERF_EVENTS=y
        --kconfig_add=CONFIG_DAMON_PERF_SOURCE=y
    )
    kunit_dir=$(mktemp -d "${TMPDIR:-/tmp}/damon-kunit.XXXXXXXX")
    trap 'rm -rf -- "$kunit_dir"' EXIT
    (
        cd "$root/linux"
        ./tools/testing/kunit/kunit.py config \
            --arch=x86_64 "${kunit_cross[@]}" "${kunit_features[@]}" \
            --kunitconfig=mm/damon/tests/.kunitconfig \
            --build_dir="$kunit_dir"
        if [[ $host_arch == aarch64 ]]; then
            make -C "$root/linux" O="$kunit_dir" ARCH=x86_64 \
                CROSS_COMPILE=x86_64-linux-gnu- -j1 tools/objtool
        fi
        ./tools/testing/kunit/kunit.py run \
            --arch=x86_64 "${kunit_cross[@]}" "${kunit_features[@]}" \
            --kunitconfig=mm/damon/tests/.kunitconfig \
            --build_dir="$kunit_dir" \
            --jobs="$jobs" 'damon*'
    ) 2>&1 | tee "$logs/kunit.log"
    rm -rf -- "$kunit_dir"
    trap - EXIT
fi

# Validate damo unit tests and generate ordered sysfs writes from configs/policy.json.
python3 -m unittest discover -s "$root/damo/tests/unit" -p "test_*.py" \
    2>&1 | tee "$logs/damo-unit.log"

plan_args=(
    --damo-src "$root/damo/src"
    --policy "$root/configs/policy.json"
    --out-json "$build/policy-damo.json"
    --out-writes "$build/damo-sysfs-writes.tsv"
    --out-env "$build/phases.env"
)
[[ -n $targets ]] && plan_args+=(--targets "$targets")
[[ -n $phase_secs ]] && plan_args+=(--phase-secs "$phase_secs")
python3 "$root/scripts/damo-plan.py" "${plan_args[@]}" 2>&1 | tee -a "$logs/build.log"

bash "$root/scripts/build-initramfs.sh" "$root" "$build" \
    "$build/damo-sysfs-writes.tsv" "$build/phases.env" \
    2>&1 | tee -a "$logs/build.log"

(( launch )) || { printf 'Build complete: %s\n' "$prefix"; exit 0; }

printf 'Guest serial log: %s/serial.log\n' "$logs"
timeout 1200s qemu-system-x86_64 \
    -machine pc,accel=tcg -smp 2 -m 1024M \
    -object memory-backend-ram,size=512M,id=m0 \
    -object memory-backend-ram,size=512M,id=m1 \
    -numa node,nodeid=0,cpus=0,memdev=m0 \
    -numa node,nodeid=1,cpus=1,memdev=m1 \
    -display none -monitor none -serial stdio -no-reboot \
    -kernel "$prefix/boot/bzImage" \
    -initrd "$build/initramfs.cpio.gz" \
    -append "console=ttyS0 panic=-1" \
    </dev/null 2>"$logs/qemu.log" | tee "$logs/serial.log"

python3 "$root/scripts/check-result.py" "$logs/serial.log"
