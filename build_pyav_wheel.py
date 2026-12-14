#!/usr/bin/env python3
"""Build the LGPL-only PyAV wheel for one platform from the pinned FFmpeg development package.

    python build_pyav_wheel.py --platform linux-x86_64 --out DIST
    python build_pyav_wheel.py --platform windows-x86_64 --out DIST

Downloads the pinned ``ffmpeg-dev-*`` package (sha256-checked), runs the LGPL
guards on it, builds PyAV from its pinned sdist against it, repairs the wheel
(auditwheel / delvewheel) and verifies it in a fresh venv with ``verify_av.py``
(every library LGPL 2.1+, no GPL flag or file, an aiortc data channel works).
The finished wheel is the only file written to ``--out``.

Needs ``uv`` on PATH. Windows: a shell with the MSVC environment loaded (x64) and
a CPython x64. Linux: ``ci/pyav-wheel-linux.sh`` (Ubuntu 22.04, wheel tagged manylinux_2_34).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harmonia_components import platforms, pyav_wheel  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", help="target platform id (default: this machine)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--work", type=Path, help="build tree (default: <out>/../pyav-work)")
    ap.add_argument("--cache", type=Path, help="download cache (default: <work>/cache)")
    ap.add_argument("--no-aiortc-smoke", action="store_true", help="skip the aiortc data-channel test (local runs only)")
    args = ap.parse_args(argv)
    platform = platforms.validate(args.platform) if args.platform else platforms.current_platform()
    out = args.out.resolve()
    work = (args.work or out.parent / "pyav-work").resolve()
    cache = (args.cache or work / "cache").resolve()
    pyav_wheel.WheelBuild(platform, out, work, cache, not args.no_aiortc_smoke).run_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
