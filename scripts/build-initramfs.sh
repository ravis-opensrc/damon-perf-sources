#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail

die() { printf 'build-initramfs: %s\n' "$*" >&2; exit 1; }
[[ $# == 4 ]] || die 'usage: build-initramfs.sh ROOT BUILD WRITES_TSV PHASES_ENV'

ROOT=$(cd "$1" && pwd -P)
BUILD=$(cd "$2" && pwd -P)
WRITES_TSV=$3
PHASES_ENV=$4

ALPINE_URL="https://dl-cdn.alpinelinux.org/alpine/v3.21/releases/x86_64/alpine-minirootfs-3.21.3-x86_64.tar.gz"
ALPINE_SHA="1a694899e406ce55d32334c47ac0b2efb6c06d7e878102d1840892ad44cd5239"

HOST_ARCH=$(uname -m)
if [[ $HOST_ARCH == x86_64 ]]; then
    X86_CC=${CC:-gcc}
elif [[ $HOST_ARCH == aarch64 ]]; then
    X86_CC=x86_64-linux-gnu-gcc
else
    die "unsupported host architecture: $HOST_ARCH"
fi
command -v "$X86_CC" >/dev/null || die "missing x86_64 C compiler: $X86_CC"

CACHE=$BUILD/.rootfs-cache
mkdir -p "$CACHE"
TARBALL=$CACHE/alpine-minirootfs-3.21.3-x86_64.tar.gz

if [[ ! -f $TARBALL ]] || ! printf '%s  %s\n' "$ALPINE_SHA" "$TARBALL" | sha256sum --status -c -; then
    tmp=$TARBALL.tmp.$$
    trap 'rm -f "$tmp"' EXIT
    curl -fsSL "$ALPINE_URL" -o "$tmp"
    printf '%s  %s\n' "$ALPINE_SHA" "$tmp" | sha256sum --status -c - ||
        die 'SHA-256 verification failed for Alpine minirootfs'
    mv "$tmp" "$TARBALL"
    trap - EXIT
fi

STAGE=$(mktemp -d "${TMPDIR:-/tmp}/damon-initramfs.XXXXXXXX")
trap 'chmod -R u+w "$STAGE" 2>/dev/null || true; rm -rf "$STAGE"' EXIT

tar --no-same-owner --no-same-permissions -xzf "$TARBALL" -C "$STAGE"
chmod -R u+w "$STAGE"
chmod 0755 "$STAGE/bin/busybox"
mkdir -p "$STAGE"/{proc,sys,dev,tmp,run,etc/damon}

"$X86_CC" -O2 -Wall -Wextra -static -o "$STAGE/bin/numa_workload" "$ROOT/workloads/numa_workload.c"
install -m 0755 "$ROOT/guest/init" "$STAGE/init"
install -m 0644 "$WRITES_TSV" "$STAGE/etc/damon/damo-sysfs-writes.tsv"
install -m 0644 "$PHASES_ENV" "$STAGE/etc/damon/phases.env"

(
    cd "$STAGE"
    find . -print0 | cpio --null -ov --format=newc 2>/dev/null | gzip -9 > "$BUILD/initramfs.cpio.gz.tmp"
)
mv "$BUILD/initramfs.cpio.gz.tmp" "$BUILD/initramfs.cpio.gz"
printf 'build-initramfs: built %s (%s bytes)\n' \
    "$BUILD/initramfs.cpio.gz" "$(stat -c '%s' "$BUILD/initramfs.cpio.gz")"
