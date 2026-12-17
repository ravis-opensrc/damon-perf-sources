#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail

die() { printf 'build-kernel: %s\n' "$*" >&2; exit 1; }
[[ $# == 5 ]] || die 'usage: build-kernel.sh ROOT BUILD PREFIX JOBS REBUILD(0|1)'

ROOT=$(cd "$1" && pwd -P)
mkdir -p "$2" "$3"
BUILD=$(cd "$2" && pwd -P)
PREFIX=$(cd "$3" && pwd -P)
JOBS=$4
REBUILD=$5

[[ $(uname -s) == Linux ]] || die 'Linux host or Linux VM required'
HOST_ARCH=$(uname -m)
CROSS_ARGS=()
if [[ $HOST_ARCH == x86_64 ]]; then
    TARGET_CC=${CC:-gcc}
elif [[ $HOST_ARCH == aarch64 ]]; then
    command -v x86_64-linux-gnu-gcc >/dev/null ||
        die 'arm64 host requires x86_64-linux-gnu-gcc cross-compiler'
    CROSS_ARGS=(CROSS_COMPILE=x86_64-linux-gnu-)
    TARGET_CC=x86_64-linux-gnu-gcc
else
    die "unsupported host architecture: $HOST_ARCH"
fi

STATE=$BUILD/.state
mkdir -p "$STATE"
trap 'rm -f "$STATE"/*.tmp' EXIT

fragment=$ROOT/configs/linux.config.fragment
[[ -s $fragment ]] || die "missing fragment: $fragment"

linux_pin=$(git -C "$ROOT/linux" rev-parse HEAD)
{
    printf 'schema=1\ncommit=%s\nhost_arch=%s\ncc=%s\n' \
        "$linux_pin" "$HOST_ARCH" "$("$TARGET_CC" --version | head -n 1)"
    sha256sum "$fragment" "$ROOT/scripts/build-kernel.sh"
} >"$STATE/linux.inputs.tmp"

if [[ $REBUILD == 0 && -f $STATE/linux.inputs && -f $STATE/linux.outputs ]] &&
   cmp -s "$STATE/linux.inputs.tmp" "$STATE/linux.inputs" &&
   sha256sum --status -c "$STATE/linux.outputs"; then
    printf 'build-kernel: verified cached bzImage (%s)\n' "$PREFIX/boot/bzImage"
    exit 0
fi

rm -rf "$BUILD/linux"
mkdir -p "$BUILD/linux"

linux_make() {
    make -C "$ROOT/linux" O="$BUILD/linux" ARCH=x86_64 "${CROSS_ARGS[@]}" "$@"
}

(
    cd "$ROOT/linux"
    bash scripts/kconfig/merge_config.sh -m -O "$BUILD/linux" \
        arch/x86/configs/x86_64_defconfig \
        kernel/configs/kvm_guest.config \
        "$fragment"
)
linux_make olddefconfig

while IFS= read -r line || [[ -n $line ]]; do
    [[ $line =~ ^CONFIG_[A-Z0-9_]+=[ym]$ ]] || continue
    grep -qxF "$line" "$BUILD/linux/.config" ||
        die "kernel config option lost after olddefconfig: $line"
done <"$fragment"

if [[ $HOST_ARCH == aarch64 ]]; then
    # Serializing objtool avoids occasional parallel cross-host races.
    linux_make -j1 tools/objtool
fi
linux_make -j"$JOBS" bzImage

[[ -s $BUILD/linux/arch/x86/boot/bzImage ]] || die 'bzImage not produced'
install -D -m 644 "$BUILD/linux/arch/x86/boot/bzImage" "$PREFIX/boot/bzImage"
sha256sum "$PREFIX/boot/bzImage" "$BUILD/linux/.config" >"$STATE/linux.outputs.tmp"
mv "$STATE/linux.outputs.tmp" "$STATE/linux.outputs"
mv "$STATE/linux.inputs.tmp" "$STATE/linux.inputs"
printf 'build-kernel: installed %s\n' "$PREFIX/boot/bzImage"
