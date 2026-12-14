#!/bin/sh
# Build the LGPL PyAV wheel for linux-x86_64 from the pinned FFmpeg development
# package, inside Ubuntu 22.04 (glibc 2.35; the wheel is tagged manylinux_2_34, the floor Harmonia's Linux lock resolves for). Run from the
# repository root by .github/workflows/pyav-wheel.yml:
#
#   docker run --rm -v "$PWD":/src -w /src -e HOST_UID -e HOST_GID ubuntu:22.04 \
#       sh ci/pyav-wheel-linux.sh /src/dist
#
# Output: <out>/av-*.whl, <out>/../pyav-work/linux-x86_64/{build.log,verify.json}
set -eu
OUT="${1:?usage: pyav-wheel-linux.sh <out dir>}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
give_back() {
    if [ -n "${HOST_UID:-}" ]; then
        chown -R "$HOST_UID:${HOST_GID:-$HOST_UID}" "$OUT" /src/pyav-work 2>/dev/null || true
    fi
}
trap give_back EXIT
export DEBIAN_FRONTEND=noninteractive
apt-get update
# Compiler and tools for PyAV's Cython extension and auditwheel; FFmpeg and its
# libraries come prebuilt in the development package.
apt-get install -y --no-install-recommends ca-certificates curl git build-essential pkg-config file patchelf python3 python3-pip
python3 -m pip install -q "tomli>=2"  # Ubuntu 22.04's python3 is 3.10: no tomllib
curl -LsSf https://astral.sh/uv/0.11.14/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
export UV_CACHE_DIR=/tmp/uv-cache
python3 "$HERE/build_pyav_wheel.py" --platform linux-x86_64 --out "$OUT" --work /src/pyav-work --cache /tmp/pyav-cache
