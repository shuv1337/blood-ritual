#!/usr/bin/env bash
set -euo pipefail
export TMPDIR=/mnt/data/tmp XDG_CACHE_HOME=/mnt/data/cache/blood-ritual
export BLOOD_PKG_CACHE="$XDG_CACHE_HOME/pkgs" BLOOD_JOBS=2
umask 077
here=$(dirname "$(realpath "$0")")
bin=/mnt/data/build/blood-ritual/ritual
test -x "$bin"
uptime
if ! awk '$1 < 4.8 {exit 0} {exit 1}' /proc/loadavg; then
    echo "Benchmark requires one-minute load below 4.8" >&2
    exit 1
fi
dir=$(mktemp -d /mnt/data/tmp/blood-ritual-bench-XXXXXXXX)
cleanup() {
    [[ "$(realpath -m "${dir:?}")" == /mnt/data/tmp/blood-ritual-bench-* ]] &&
        rm -rf -- "${dir:?}"
}
trap cleanup EXIT
cd "${dir:?}"
export TMPDIR="$dir"
python3 -IB "$here/measure.py" "$bin"
