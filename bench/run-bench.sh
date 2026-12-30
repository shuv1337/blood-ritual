#!/usr/bin/env bash
set -euo pipefail
export TMPDIR=/mnt/data/tmp XDG_CACHE_HOME=/mnt/data/cache/blood-ritual
export BLOOD_PKG_CACHE="$XDG_CACHE_HOME/pkgs" BLOOD_JOBS=2
umask 077
here=$(dirname "$(realpath "$0")")
bin=${RITUAL_BIN:-/mnt/data/build/blood-ritual/ritual}
bin=$(realpath "$bin")
test -x "$bin"
# The Ritual CLI reports its own version only. Use the checkout's pin for local builds.
blood_version=${RITUAL_BLOOD_VERSION:-$(awk -F'"' '/^[[:space:]]*toolchain:/ {print $2}' "$here/../package.blood")}
test -n "$blood_version"
for name in RITUAL_BASELINE RITUAL_V010; do
    if [[ -n ${!name:-} ]]; then
        export "$name=$(realpath "${!name}")"
        test -x "${!name}"
    fi
done
uptime >&2
dir=$(mktemp -d /mnt/data/tmp/blood-ritual-bench-XXXXXXXX)
cleanup() {
    [[ "$(realpath -m "${dir:?}")" == /mnt/data/tmp/blood-ritual-bench-* ]] &&
        rm -rf -- "${dir:?}"
}
trap cleanup EXIT
cd "${dir:?}"
export TMPDIR="$dir"
python3 -EsB "$here/measure.py" "$bin" "$blood_version"
